"""POST /api/chat (ask a question) and POST /api/feedback (thumbs up / down)."""
import hashlib
import logging
import secrets
import time

from fastapi import APIRouter, HTTPException, Request

from ..core import db
from ..core.config import RATE_LIMIT_PER_MIN
from ..core.security import RateLimiter, client_ip
from ..rag import pipeline, prompts
from ..schemas import ChatIn, FeedbackIn
from .auth import current_user

log = logging.getLogger("helpdesk.chat")
router = APIRouter(prefix="/api")
chat_limiter = RateLimiter(RATE_LIMIT_PER_MIN, 60, "Too many questions. Please wait a minute and try again.")
feedback_limiter = RateLimiter(30, 60, "Too many votes. Please wait a minute.")


@router.post("/chat")
def chat(body: ChatIn, request: Request):
    chat_limiter.check(client_ip(request))
    t0 = time.time()
    question = body.message.strip()
    if not question:
        raise HTTPException(422, "Please type a question.")
    history = [m.model_dump() for m in body.history][-6:]
    flagged = int(bool(prompts.INJECTION.search(question)))
    if flagged:
        log.warning("possible prompt injection: %r", question[:120])

    try:
        passages = pipeline.gather_passages(question, history)
    except pipeline.IndexMissing as e:
        raise HTTPException(503, str(e))
    answer, mode = pipeline.answer_question(question, history, passages)
    sources, refs = pipeline.cited_sources(answer, passages)
    ms = int((time.time() - t0) * 1000)
    vote_token = secrets.token_urlsafe(16)          # only the browser that got this answer can vote on it
    chat_id = db.log_chat(question, answer, sources, mode, ms, flagged, _sha(vote_token))

    conv_id = None                          # signed-in users get their conversation saved; guests never
    user = current_user(request)
    if user:
        conv_id = body.conversation_id
        if not conv_id or not db.owns_conversation(user["id"], conv_id):
            conv_id = db.new_conversation(user["id"], question)
        db.add_message(conv_id, "user", question)
        db.add_message(conv_id, "assistant", answer, sources, refs, chat_id)
    return {"answer": answer, "sources": sources, "refs": refs, "chat_id": chat_id, "vote_token": vote_token,
            "mode": mode, "latency_ms": ms, "conversation_id": conv_id}


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@router.post("/feedback")
def feedback(body: FeedbackIn, request: Request):
    feedback_limiter.check(client_ip(request))        # stops anyone flooding the stats with fake votes
    user = current_user(request)
    if not db.set_feedback(body.chat_id, body.value, _sha(body.vote_token) if body.vote_token else None,
                           user["id"] if user else None):
        raise HTTPException(404, "Unknown answer.")      # same reply for "no such id" and "not yours"
    return {"ok": True}
