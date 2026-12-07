"""GET /api/health: public "is it up?" check for the hosting platform.

It deliberately shows no model names, error messages or usage numbers; those are in the admin dashboard
(/api/admin/overview), which needs an admin account.
"""
from fastapi import APIRouter

from ..core.config import CONTACT, LLM_READY
from ..rag import pipeline

router = APIRouter(prefix="/api")


@router.get("/health")
def health():
    ok = pipeline.index_exists()
    r = pipeline.get_retriever() if ok else None
    return {"status": "ok" if ok else "index_missing", "chunks": len(r.chunks) if r else 0,
            "dense_retrieval": bool(r and r.dense_ok), "llm": LLM_READY, "contact": CONTACT}
