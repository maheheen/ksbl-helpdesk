"""All settings in one place. Everything that differs between a laptop and a server comes from environment
variables (or the .env file), so no code changes are needed to deploy."""
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _env_list(name: str, default: str) -> list[str]:
    return [x.strip() for x in os.getenv(name, default).split(",") if x.strip()]


def _env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


# ---- paths ------------------------------------------------------------------------------------------------
DATA = ROOT / "data"
INDEX_DIR = DATA / "index"
DB_PATH = Path(os.getenv("HELPDESK_DB", str(DATA / "helpdesk.db")))
STATIC = ROOT / "static"

# ---- LLM providers (strongest first; busy models are skipped automatically, see app/llm.py) ---------------
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip()
if GEMINI_MODEL.startswith("gemini-2"):          # gemini-2.x models are closed to new API keys
    GEMINI_MODEL = "gemini-3.8-flash"
FALLBACK_MODELS = _env_list("GEMINI_FALLBACK_MODELS", "gemini-3.8-flash,gemini-3.7-flash,gemini-3.6-flash,"
                            "gemini-3.5-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite")

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()          # free backup provider
GROQ_MODELS = _env_list("GROQ_MODELS", "qwen/qwen3.8-27b,openai/gpt-oss-120b,openai/gpt-oss-20b")

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()      # optional paid last resort (off when empty)
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "").strip()

LLM_READY = bool(GEMINI_API_KEY or GROQ_API_KEY or OPENAI_API_KEY)
LLM_HEALTH_MONITOR = _env_bool("LLM_HEALTH_MONITOR", True)    # background check of which models are answering
MODEL_COOLDOWN_S = 300          # how long a busy model is skipped
LLM_TIMEOUT_S = 20              # per request to one model
ANSWER_BUDGET_S = 30            # total time spent trying models for one question

# ---- embeddings and retrieval -----------------------------------------------------------------------------
EMBED_MODEL = os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-2").strip()
EMBED_DIM = 768
CHUNK_CHARS = int(os.getenv("CHUNK_CHARS", "900"))
CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", "150"))
TOP_K = int(os.getenv("TOP_K", "8"))

# ---- web app and safety -----------------------------------------------------------------------------------
MAX_QUESTION_CHARS = 500
RATE_LIMIT_PER_MIN = int(os.getenv("RATE_LIMIT_PER_MIN", "20"))
COOKIE_SECURE = _env_bool("COOKIE_SECURE", False)             # set to 1 when the site is served over HTTPS
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

CONTACT = {
    "admissions_email": "admissions@ksbl.edu.pk",
    "phone": "+92 (21) 111 11 KSBL (5725)",
    "tel": "+92 (21) 38771999",
    "address": "National Stadium Road, Opp. Liaquat National Hospital, Karachi 74800",
    "hours": "9:00 am – 5:00 pm, Monday to Friday",
}

logging.basicConfig(level=LOG_LEVEL, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
for _noisy in ("httpx", "httpx2", "httpcore", "google_genai"):     # one log line per API call is too much
    logging.getLogger(_noisy).setLevel(logging.WARNING)
