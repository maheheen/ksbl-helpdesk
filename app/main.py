"""FastAPI web app: the chat API, feedback, health/monitoring endpoints and the static web UI.

Flow of one question (POST /api/chat):
  rate limit -> retrieve passages (hybrid search, follow-up aware) -> LLM answer grounded in the passages
  -> keep only the sources the answer cites -> log it -> save it for signed-in users -> return JSON
"""
import logging
import re
import time
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import auth, db, llm
from .config import (CONTACT, INDEX_DIR, LLM_HEALTH_MONITOR, LLM_READY, MAX_QUESTION_CHARS, RATE_LIMIT_PER_MIN,
                     STATIC, TOP_K)
from .retriever import Retriever, tok
from .security import SECURITY_HEADERS, RateLimiter, client_ip

log = logging.getLogger("helpdesk")
chat_limiter = RateLimiter(RATE_LIMIT_PER_MIN, 60, "Too many questions. Please wait a minute and try again.")
_retriever: Retriever | None = None


def retriever() -> Retriever:
    """The search index, loaded once and shared by all requests."""
    global _retriever
    if _retriever is None:
        if not (INDEX_DIR / "chunks.jsonl").exists():
            raise HTTPException(503, "Search index not built. Run: python scripts/ingest.py")
        _retriever = Retriever()
    return _retriever


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init()
    if (INDEX_DIR / "chunks.jsonl").exists():
        r = retriever()
        log.info("index loaded: %d chunks, dense retrieval %s", len(r.chunks), "on" if r.dense_ok else "off")
    if LLM_HEALTH_MONITOR:
        llm.start_health_monitor()      # finds which models are answering right now, in the background
    yield


app = FastAPI(title="KSBL Student Helpdesk", lifespan=lifespan)
app.include_router(auth.router)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.update(SECURITY_HEADERS)
    return response


# ---- request / response models ----------------------------------------------------------------------------
class Msg(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    history: list[Msg] = Field(default_factory=list, max_length=50)
    conversation_id: int | None = None


class FeedbackIn(BaseModel):
    chat_id: int
    value: int = Field(ge=-1, le=1)


# ---- chat pipeline ----------------------------------------------------------------------------------------
FOLLOWUP = re.compile(r"^\s*(and|what about|how about|also|or|but|same|then|aur|or phir)\b|"
                      r"\b(it|its|this|that|they|them|those|these|he|she|his|her|iska|iski|uska|uski|woh|ye)\b", re.I)
CITATION = re.compile(r"\[(\d+)\]")


def is_followup(question: str) -> bool:
    """True for questions that only make sense with the previous one ('and for BSAI?', 'when is it?')."""
    return bool(FOLLOWUP.search(question)) or len(tok(question)) <= 1


def gather_passages(question: str, history: list[dict]) -> list[dict]:
    """Search for the question. For a follow-up, also search it together with the previous question and
    interleave the two result lists, the question's own results first, so a new topic is never hijacked."""
    passages = retriever().retrieve(question)
    prev_user = next((m["content"] for m in reversed(history) if m["role"] == "user"), "")
    if prev_user and is_followup(question):
        merged = retriever().retrieve(f"{prev_user} {question}")
        seen, mixed = set(), []
        for p in [x for pair in zip(passages, merged) for x in pair] + passages + merged:
            if p["id"] not in seen:
                seen.add(p["id"])
                mixed.append(p)
        passages = mixed[:max(len(passages), TOP_K)]
    return passages


def cited_sources(answer: str, passages: list[dict]) -> tuple[list[dict], dict]:
    """Sources shown under the answer: only the passages the answer cites, one entry per page.
    `refs` maps the answer's passage numbers to the numbers of the source list."""
    cited = sorted({int(n) for n in CITATION.findall(answer) if 0 < int(n) <= len(passages)})
    sources, url_idx, refs = [], {}, {}
    for n in cited:
        p = passages[n - 1]
        if p["url"] not in url_idx:
            url_idx[p["url"]] = len(sources) + 1
            sources.append({"title": p["title"], "url": p["url"], "category": p["category"]})
        refs[str(n)] = url_idx[p["url"]]
    return sources, refs


def answer_question(question: str, history: list[dict], passages: list[dict]) -> tuple[str, str]:
    """Returns (answer, mode). Falls back to showing the best passages if no LLM is reachable."""
    if not passages:
        return llm.not_found_message(), "not_found"
    if not LLM_READY:
        llm.LAST_ERROR = "No GEMINI_API_KEY or GROQ_API_KEY in .env (file missing or key lines blank)."
        return llm.extractive_answer(passages), "extractive"
    try:
        answer, model = llm.generate(question, history, passages)
        return answer, f"rag:{model}"
    except Exception as e:                      # every provider busy: still give the student something useful
        log.warning("LLM unavailable, keyword-search answer: %s", str(e)[:120])
        return llm.extractive_answer(passages), "extractive"


@app.post("/api/chat")
def chat(body: ChatIn, request: Request):
    chat_limiter.check(client_ip(request))
    t0 = time.time()
    question = body.message.strip()
    if not question:
        raise HTTPException(422, "Please type a question.")
    history = [m.model_dump() for m in body.history][-6:]
    flagged = int(bool(llm.INJECTION.search(question)))
    if flagged:
        log.warning("possible prompt injection: %r", question[:120])

    passages = gather_passages(question, history)
    answer, mode = answer_question(question, history, passages)
    sources, refs = cited_sources(answer, passages)
    ms = int((time.time() - t0) * 1000)
    chat_id = db.log_chat(question, answer, sources, mode, ms, flagged)

    conv_id = None                          # signed-in users get their conversation saved; guests never
    user = auth.current_user(request)
    if user:
        conv_id = body.conversation_id
        if not conv_id or not db.owns_conversation(user["id"], conv_id):
            conv_id = db.new_conversation(user["id"], question)
        db.add_message(conv_id, "user", question)
        db.add_message(conv_id, "assistant", answer, sources, refs, chat_id)
    return {"answer": answer, "sources": sources, "refs": refs, "chat_id": chat_id, "mode": mode,
            "latency_ms": ms, "conversation_id": conv_id}


# ---- feedback and monitoring ------------------------------------------------------------------------------
@app.post("/api/feedback")
def feedback(body: FeedbackIn):
    if not db.set_feedback(body.chat_id, body.value):
        raise HTTPException(404, "Unknown chat id.")
    return {"ok": True}


@app.get("/api/health")
def health():
    ok = (INDEX_DIR / "chunks.jsonl").exists()
    r = retriever() if ok else None
    return {"status": "ok" if ok else "index_missing", "chunks": len(r.chunks) if r else 0,
            "dense_retrieval": bool(r and r.dense_ok), "llm": LLM_READY, "models": llm.model_status(),
            "llm_error": llm.LAST_ERROR, "contact": CONTACT}


@app.get("/api/stats")
def stats():
    return db.stats()


# ---- web UI -----------------------------------------------------------------------------------------------
@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(STATIC / "img" / "favicon.ico")


@app.get("/", include_in_schema=False)
def index():
    # no-cache: browsers re-check the page on every visit, so a new deploy (new ?v= asset links) is seen at once
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=STATIC), name="static")
