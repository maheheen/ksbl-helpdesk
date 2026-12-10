"""One question in, one grounded answer out: the RAG pipeline used by POST /api/chat.

  question (+ recent chat) -> gather_passages (hybrid search, follow-up aware)
                           -> answer_question (LLM chain, or an extractive fallback)
                           -> cited_sources (only the pages the answer actually used)

Plain functions with no web code, so they are easy to test and reuse (scripts, other front-ends).
"""
import logging
import re
import threading

from ..core.config import INDEX_DIR, LLM_READY, TOP_K
from . import llm, prompts
from .retriever import Retriever, tok

log = logging.getLogger("helpdesk.pipeline")

FOLLOWUP = re.compile(r"^\s*(and|what about|how about|also|or|but|same|then|aur|or phir)\b|"
                      r"\b(it|its|this|that|they|them|those|these|he|she|his|her|iska|iski|uska|uski|woh|ye)\b", re.I)
CITATION = re.compile(r"\[(\d+)\]")
DECLINED = re.compile(r"only help|could ?n[o']t find|can ?n[o']t find|unable to find|no information", re.I)

_retriever: Retriever | None = None
_lock = threading.Lock()


class IndexMissing(RuntimeError):
    """The search index has not been built (run scripts/ingest.py)."""


def index_exists() -> bool:
    return (INDEX_DIR / "chunks.jsonl").exists()


def get_retriever() -> Retriever:
    """The search index, loaded once and shared by all requests."""
    global _retriever
    if _retriever is None:
        with _lock:
            if _retriever is None:
                if not index_exists():
                    raise IndexMissing("Search index not built. Run: python scripts/ingest.py")
                _retriever = Retriever()
    return _retriever


def reset_retriever() -> None:
    """Forget the loaded index: the next question rebuilds it, so documents added, hidden or deleted by an admin
    are used at once (no restart needed)."""
    global _retriever
    _retriever = None


def is_followup(question: str) -> bool:
    """True for questions that only make sense with the previous one ('and for BSAI?', 'when is it?')."""
    return bool(FOLLOWUP.search(question)) or len(tok(question)) <= 1


def gather_passages(question: str, history: list[dict]) -> list[dict]:
    """Search for the question. For a follow-up, also search it together with the previous question and
    interleave the two result lists, the question's own results first, so a new topic is never hijacked."""
    retriever = get_retriever()
    passages = retriever.retrieve(question)
    prev_user = next((m["content"] for m in reversed(history) if m["role"] == "user"), "")
    if prev_user and is_followup(question):
        merged = retriever.retrieve(f"{prev_user} {question}")
        seen, mixed = set(), []
        for p in [x for pair in zip(passages, merged) for x in pair] + passages + merged:
            if p["id"] not in seen:
                seen.add(p["id"])
                mixed.append(p)
        passages = mixed[:max(len(passages), TOP_K)]
    return passages


def answer_question(question: str, history: list[dict], passages: list[dict]) -> tuple[str, str]:
    """Returns (answer, mode). Falls back to showing the best passages if no LLM is reachable."""
    if not passages:
        return prompts.not_found_message(), "not_found"
    if not LLM_READY:
        llm.LAST_ERROR = "No GEMINI_API_KEY or GROQ_API_KEY in .env (file missing or key lines blank)."
        return prompts.extractive_answer(passages), "extractive"
    try:
        answer, model = llm.generate(question, history, passages)
        return answer, f"rag:{model}"
    except Exception as e:                      # every provider busy: still give the student something useful
        log.warning("LLM unavailable, keyword-search answer: %s", str(e)[:120])
        return prompts.extractive_answer(passages), "extractive"


def cited_sources(answer: str, passages: list[dict]) -> tuple[list[dict], dict]:
    """Sources shown under the answer: only the passages the answer cites, one entry per page.
    `refs` maps the answer's passage numbers to the numbers of the source list.
    If a real answer forgot to cite (some backup models do), the best-ranked passage is shown, so a student can
    always check where a fact came from. Refusals and 'not found' answers get no sources."""
    cited = sorted({int(n) for n in CITATION.findall(answer) if 0 < int(n) <= len(passages)})
    if not cited and passages and not DECLINED.search(answer):
        cited = [1]
    sources, url_idx, refs = [], {}, {}
    for n in cited:
        p = passages[n - 1]
        if p["url"] not in url_idx:
            url_idx[p["url"]] = len(sources) + 1
            sources.append({"title": p["title"], "url": p["url"], "category": p["category"]})
        refs[str(n)] = url_idx[p["url"]]
    return sources, refs
