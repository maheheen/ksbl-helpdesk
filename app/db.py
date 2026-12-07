"""SQLite storage: question log (monitoring and evaluation), accounts, sessions and saved conversations.

Every function opens a short-lived connection through `_db()`, which commits on success, rolls back on error
and always closes the connection. The schema is created once with `init()` at start-up.
"""
import json
import sqlite3
import time
from contextlib import contextmanager

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_log(
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, question TEXT, answer TEXT,
    sources TEXT, mode TEXT, latency_ms INTEGER, flagged INTEGER DEFAULT 0, feedback INTEGER);
CREATE TABLE IF NOT EXISTS users(
    id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE NOT NULL, pw_hash TEXT NOT NULL, salt TEXT NOT NULL, ts REAL);
CREATE TABLE IF NOT EXISTS sessions(
    token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, ts REAL, expires REAL);
CREATE TABLE IF NOT EXISTS conversations(
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, title TEXT, ts REAL, updated REAL);
CREATE TABLE IF NOT EXISTS messages(
    id INTEGER PRIMARY KEY AUTOINCREMENT, conv_id INTEGER NOT NULL, role TEXT, content TEXT,
    sources TEXT, refs TEXT, chat_id INTEGER, ts REAL);
CREATE INDEX IF NOT EXISTS idx_conv_user ON conversations(user_id, updated);
CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conv_id, id);
"""
_ready = False


@contextmanager
def _db():
    if not _ready:
        init()
    c = sqlite3.connect(DB_PATH, timeout=10)
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def init():
    """Create the database file and tables if they do not exist (safe to call more than once)."""
    global _ready
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=10)
    try:
        c.execute("PRAGMA journal_mode=WAL")      # readers do not block the writer
        c.executescript(SCHEMA)
        c.commit()
    finally:
        c.close()
    _ready = True


# ---- question log -----------------------------------------------------------------------------------------
def log_chat(question, answer, sources, mode, latency_ms, flagged=0) -> int:
    with _db() as c:
        cur = c.execute(
            "INSERT INTO chat_log(ts,question,answer,sources,mode,latency_ms,flagged) VALUES(?,?,?,?,?,?,?)",
            (time.time(), question, answer, json.dumps([s["url"] for s in sources]), mode, latency_ms, flagged))
        return cur.lastrowid


def set_feedback(chat_id: int, value: int) -> bool:
    with _db() as c:
        return c.execute("UPDATE chat_log SET feedback=? WHERE id=?", (value, chat_id)).rowcount > 0


def stats() -> dict:
    with _db() as c:
        n, avg, up, down, fl = c.execute(
            "SELECT COUNT(*), AVG(latency_ms), SUM(feedback=1), SUM(feedback=-1), SUM(flagged) FROM chat_log").fetchone()
    return {"questions": n, "avg_latency_ms": round(avg or 0), "thumbs_up": up or 0, "thumbs_down": down or 0,
            "flagged": fl or 0}


# ---- accounts and sessions --------------------------------------------------------------------------------
def create_user(email, pw_hash, salt):
    """Returns the new user id, or None if the email is already registered."""
    with _db() as c:
        try:
            return c.execute("INSERT INTO users(email,pw_hash,salt,ts) VALUES(?,?,?,?)",
                             (email, pw_hash, salt, time.time())).lastrowid
        except sqlite3.IntegrityError:
            return None


def get_user_by_email(email):
    with _db() as c:
        return c.execute("SELECT id,email,pw_hash,salt FROM users WHERE email=?", (email,)).fetchone()


def create_session(token_hash, user_id, days=30):
    now = time.time()
    with _db() as c:
        c.execute("DELETE FROM sessions WHERE expires<?", (now,))
        c.execute("INSERT INTO sessions(token_hash,user_id,ts,expires) VALUES(?,?,?,?)",
                  (token_hash, user_id, now, now + days * 86400))


def user_for_session(token_hash):
    with _db() as c:
        return c.execute("SELECT u.id,u.email FROM sessions s JOIN users u ON u.id=s.user_id "
                         "WHERE s.token_hash=? AND s.expires>?", (token_hash, time.time())).fetchone()


def delete_session(token_hash):
    with _db() as c:
        c.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))


# ---- saved conversations (signed-in users only) -----------------------------------------------------------
def new_conversation(user_id, title):
    now = time.time()
    with _db() as c:
        return c.execute("INSERT INTO conversations(user_id,title,ts,updated) VALUES(?,?,?,?)",
                         (user_id, title[:80], now, now)).lastrowid


def owns_conversation(user_id, conv_id) -> bool:
    with _db() as c:
        return c.execute("SELECT 1 FROM conversations WHERE id=? AND user_id=?", (conv_id, user_id)).fetchone() is not None


def add_message(conv_id, role, content, sources=None, refs=None, chat_id=None):
    now = time.time()
    with _db() as c:
        c.execute("INSERT INTO messages(conv_id,role,content,sources,refs,chat_id,ts) VALUES(?,?,?,?,?,?,?)",
                  (conv_id, role, content, json.dumps(sources or []), json.dumps(refs or {}), chat_id, now))
        c.execute("UPDATE conversations SET updated=? WHERE id=?", (now, conv_id))


def list_conversations(user_id):
    with _db() as c:
        rows = c.execute("SELECT id,title,updated FROM conversations WHERE user_id=? ORDER BY updated DESC LIMIT 100",
                         (user_id,)).fetchall()
    return [{"id": r[0], "title": r[1], "updated": r[2]} for r in rows]


def get_conversation(user_id, conv_id):
    """Messages of a conversation, or None if it does not exist or belongs to someone else."""
    if not owns_conversation(user_id, conv_id):
        return None
    with _db() as c:
        rows = c.execute("SELECT role,content,sources,refs,chat_id FROM messages WHERE conv_id=? ORDER BY id",
                         (conv_id,)).fetchall()
    return [{"role": r[0], "content": r[1], "sources": json.loads(r[2] or "[]"), "refs": json.loads(r[3] or "{}"),
             "chat_id": r[4]} for r in rows]


def delete_conversation(user_id, conv_id) -> bool:
    if not owns_conversation(user_id, conv_id):
        return False
    with _db() as c:
        c.execute("DELETE FROM messages WHERE conv_id=?", (conv_id,))
        c.execute("DELETE FROM conversations WHERE id=?", (conv_id,))
    return True
