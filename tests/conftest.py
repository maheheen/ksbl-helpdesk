"""Test setup: a throw-away database, no API keys (so no network calls) and a fake LLM when needed.

The environment is set before the app is imported, because app/config.py reads it at import time.
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["HELPDESK_DB"] = str(Path(tempfile.mkdtemp()) / "test.db")
os.environ["LLM_HEALTH_MONITOR"] = "0"
for key in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY"):
    os.environ[key] = ""            # empty strings win over .env (python-dotenv does not override)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import auth, llm, main  # noqa: E402
from app.retriever import Retriever  # noqa: E402


@pytest.fixture(scope="session")
def retriever():
    return Retriever(dense=False)


@pytest.fixture
def client():
    main.chat_limiter.reset()
    auth.auth_limiter.reset()
    with TestClient(main.app) as c:          # runs the start-up code (database, index)
        yield c


@pytest.fixture
def fake_llm(monkeypatch):
    """Pretend an LLM is configured. The fake answer cites passage [1] and records what it was asked."""
    calls = []

    def generate(question, history, passages):
        calls.append({"question": question, "history": history, "passages": passages})
        return f"Answer about: {passages[0]['title']} [1]", "fake-model"

    monkeypatch.setattr(main, "LLM_READY", True)
    monkeypatch.setattr(llm, "generate", generate)
    return calls
