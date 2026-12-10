"""All settings in one place. Everything that differs between a laptop and a server comes from environment
variables (or the .env file), so no code changes are needed to deploy."""
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]          # app/core/config.py -> project root
load_dotenv(ROOT / ".env")


def _env_list(name: str, default: str) -> list[str]:
    return [x.strip() for x in os.getenv(name, default).split(",") if x.strip()]


def _env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


# ---- paths ------------------------------------------------------------------------------------------------
DATA = ROOT / "data"
INDEX_DIR = DATA / "index"
DB_PATH = Path(os.getenv("HELPDESK_DB", str(DATA / "helpdesk.db")))
UPLOADS = Path(os.getenv("HELPDESK_UPLOADS", str(DATA / "uploads")))     # documents added by admins
STATIC = ROOT / "static"
ADMIN_UI = ROOT / "admin_ui"          # admin dashboard files: served to admins only, never public

# ---- LLM providers (strongest first; busy models are skipped automatically, see app/rag/llm.py) ---------------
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
# How many proxies in front of the app add themselves to X-Forwarded-For. 0 (default) = visitors connect directly,
# use the connection's address. On Render / Railway / Heroku-style hosts set 1. The real visitor address is then
# taken from the RIGHT end of the header (what our own proxy wrote), never the left end, which anyone can fake.
TRUSTED_PROXY_HOPS = int(os.getenv("TRUSTED_PROXY_HOPS", "0"))
MAX_UPLOAD_BYTES = 15 * 1024 * 1024     # one admin document (PDF / Word / text)
MAX_BODY_BYTES = 64 * 1024        # no API request needs more; bigger bodies are refused before they are read

# ---- roles: guest < student < admin < owner -----------------------------------------------------------------
# Owners are named here (server configuration), never through the website, so a hacked account cannot create
# owners. Owners can promote/demote admins. ADMIN_INITIAL_PASSWORD (12+ characters) creates the owner accounts
# at start-up if they do not exist yet; nobody can sign up with an owner email through the website.
OWNER_EMAILS = frozenset(e.lower() for e in _env_list("ADMIN_EMAILS", ""))
ADMIN_INITIAL_PASSWORD = os.getenv("ADMIN_INITIAL_PASSWORD", "")
API_DOCS = _env_bool("API_DOCS", False)       # /docs lists every endpoint: off unless you want it
# ---- password recovery ------------------------------------------------------------------------------------
# Students: one-time email link. Admins: one-time link created by an owner. Owners: one-time recovery codes,
# or scripts/reset_owner_password.py run on the server. Email is never used for admin or owner accounts.
PUBLIC_URL = os.getenv("PUBLIC_URL", "http://localhost:8000").rstrip("/")   # links in emails use ONLY this
HTTPS = PUBLIC_URL.startswith("https://")
# The login cookie is only sent over HTTPS when the site is HTTPS (on by itself; COOKIE_SECURE=1 forces it).
COOKIE_SECURE = _env_bool("COOKIE_SECURE", HTTPS)
SMTP_HOST = os.getenv("SMTP_HOST", "").strip()            # e.g. smtp.gmail.com (empty: links go to the log)
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "").strip()
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM = os.getenv("SMTP_FROM", SMTP_USER).strip()
RESET_LINK_MINUTES = 30           # student email links
ADMIN_RESET_LINK_MINUTES = 60     # owner-issued admin links
RECOVERY_CODE_COUNT = 8
SESSION_DAYS = 30                 # students
ADMIN_SESSION_HOURS = 12          # admins and owners sign in again every 12 hours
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
