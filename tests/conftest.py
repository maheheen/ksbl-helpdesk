"""Test setup: a throw-away database, no API keys (so no network calls) and a fake LLM when needed.

The environment is set before the app is imported, because app/core/config.py reads it at import time.
"""
import os
import tempfile
from pathlib import Path

os.environ["HELPDESK_DB"] = str(Path(tempfile.mkdtemp()) / "test.db")
os.environ["LLM_HEALTH_MONITOR"] = "0"
os.environ["ADMIN_EMAILS"] = "owner@test.pk"                    # the test owner (server configuration)
os.environ["ADMIN_INITIAL_PASSWORD"] = "owner-password-123"
for key in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY"):
    os.environ[key] = ""            # empty strings win over .env (python-dotenv does not override)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402
from app.api import admin, auth, chat, recovery  # noqa: E402
from app.rag import llm, pipeline  # noqa: E402
from app.rag.retriever import Retriever  # noqa: E402


@pytest.fixture(scope="session")
def retriever():
    return Retriever(dense=False)


@pytest.fixture
def client():
    chat.chat_limiter.reset()
    chat.feedback_limiter.reset()
    auth.auth_limiter.reset()
    auth.failed_logins.reset()
    admin.write_limiter.reset()
    recovery.per_email.reset()
    with TestClient(main.app) as c:          # runs the start-up code (database, index)
        yield c


@pytest.fixture
def fake_llm(monkeypatch):
    """Pretend an LLM is configured. The fake answer cites passage [1] and records what it was asked."""
    calls = []

    def generate(question, history, passages):
        calls.append({"question": question, "history": history, "passages": passages})
        return f"Answer about: {passages[0]['title']} [1]", "fake-model"

    monkeypatch.setattr(pipeline, "LLM_READY", True)
    monkeypatch.setattr(llm, "generate", generate)
    return calls
