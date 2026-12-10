"""SQLite storage: question log (monitoring and evaluation), accounts and roles, sessions, saved conversations
and the admin audit log.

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
    sources TEXT, mode TEXT, latency_ms INTEGER, flagged INTEGER DEFAULT 0, feedback INTEGER, vote_hash TEXT);
CREATE TABLE IF NOT EXISTS users(
    id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE NOT NULL, pw_hash TEXT NOT NULL, salt TEXT NOT NULL, ts REAL,
    role TEXT NOT NULL DEFAULT 'user', disabled INTEGER NOT NULL DEFAULT 0, verified INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions(
    token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, ts REAL, expires REAL);
CREATE TABLE IF NOT EXISTS conversations(
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, title TEXT, ts REAL, updated REAL);
CREATE TABLE IF NOT EXISTS messages(
    id INTEGER PRIMARY KEY AUTOINCREMENT, conv_id INTEGER NOT NULL, role TEXT, content TEXT,
    sources TEXT, refs TEXT, chat_id INTEGER, ts REAL);
CREATE TABLE IF NOT EXISTS admin_audit(
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, actor TEXT, action TEXT, target TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS reset_tokens(
    token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, kind TEXT NOT NULL, ts REAL, expires REAL);
CREATE TABLE IF NOT EXISTS recovery_codes(
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, code_hash TEXT NOT NULL, ts REAL);
CREATE TABLE IF NOT EXISTS documents(
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, category TEXT NOT NULL, valid_for TEXT NOT NULL DEFAULT '',
    filename TEXT NOT NULL, ext TEXT NOT NULL, sha256 TEXT NOT NULL, chars INTEGER, n_chunks INTEGER,
    status TEXT NOT NULL DEFAULT 'active', embedded INTEGER NOT NULL DEFAULT 0, embed_state TEXT NOT NULL DEFAULT '',
    uploaded_by TEXT, ts REAL);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_recovery_user ON recovery_codes(user_id);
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
        _migrate(c)
        c.commit()
    finally:
        c.close()
    _ready = True


def _migrate(c):
    """Add columns that older databases do not have yet (no data is lost)."""
    cols = {r[1] for r in c.execute("PRAGMA table_info(users)")}
    if "role" not in cols:
        c.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user'")
    if "disabled" not in cols:
        c.execute("ALTER TABLE users ADD COLUMN disabled INTEGER NOT NULL DEFAULT 0")
    if "verified" not in cols:          # 1 once the person has proved they can read the inbox (used an email link)
        c.execute("ALTER TABLE users ADD COLUMN verified INTEGER NOT NULL DEFAULT 0")
    if "vote_hash" not in {r[1] for r in c.execute("PRAGMA table_info(chat_log)")}:
        c.execute("ALTER TABLE chat_log ADD COLUMN vote_hash TEXT")


# ---- question log -----------------------------------------------------------------------------------------
def log_chat(question, answer, sources, mode, latency_ms, flagged=0, vote_hash=None) -> int:
    with _db() as c:
        cur = c.execute(
            "INSERT INTO chat_log(ts,question,answer,sources,mode,latency_ms,flagged,vote_hash) VALUES(?,?,?,?,?,?,?,?)",
            (time.time(), question, answer, json.dumps([s["url"] for s in sources]), mode, latency_ms, flagged,
             vote_hash))
        return cur.lastrowid


def set_feedback(chat_id: int, value: int, vote_hash: str | None = None, user_id: int | None = None) -> bool:
    """Record a vote, but only from whoever got that answer: the browser holding the answer's vote token, or the
    signed-in user whose saved conversation contains it. Chat ids are just counting numbers, so without this
    anyone could change the votes on everybody's answers."""
    with _db() as c:
        if vote_hash and c.execute("UPDATE chat_log SET feedback=? WHERE id=? AND vote_hash=?",
                                   (value, chat_id, vote_hash)).rowcount:
            return True
        if user_id is not None:
            return c.execute("UPDATE chat_log SET feedback=? WHERE id=? AND id IN (SELECT m.chat_id FROM messages m "
                             "JOIN conversations cv ON cv.id=m.conv_id WHERE cv.user_id=?)",
                             (value, chat_id, user_id)).rowcount > 0
        return False


def stats() -> dict:
    with _db() as c:
        n, avg, up, down, fl = c.execute(
            "SELECT COUNT(*), AVG(latency_ms), SUM(feedback=1), SUM(feedback=-1), SUM(flagged) FROM chat_log").fetchone()
    return {"questions": n, "avg_latency_ms": round(avg or 0), "thumbs_up": up or 0, "thumbs_down": down or 0,
            "flagged": fl or 0}


# ---- accounts and sessions --------------------------------------------------------------------------------
def create_user(email, pw_hash, salt, role="user"):
    """Returns the new user id, or None if the email is already registered."""
    with _db() as c:
        try:
            return c.execute("INSERT INTO users(email,pw_hash,salt,ts,role) VALUES(?,?,?,?,?)",
                             (email, pw_hash, salt, time.time(), role)).lastrowid
        except sqlite3.IntegrityError:
            return None


def get_user_by_email(email):
    with _db() as c:
        return c.execute("SELECT id,email,pw_hash,salt,role,disabled FROM users WHERE email=?", (email,)).fetchone()


def get_user(user_id):
    with _db() as c:
        return c.execute("SELECT id,email,role,disabled,verified FROM users WHERE id=?", (user_id,)).fetchone()


def set_verified(user_id):
    with _db() as c:
        c.execute("UPDATE users SET verified=1 WHERE id=?", (user_id,))


def claim_owner(user_id, pw_hash, salt):
    """Server console only (scripts/reset_owner_password.py): make the account an owner with a new password and
    throw away everything the previous holder of the account had (sessions, links, recovery codes)."""
    with _db() as c:
        c.execute("UPDATE users SET pw_hash=?, salt=?, role='owner', verified=1, disabled=0 WHERE id=?",
                  (pw_hash, salt, user_id))
        for table in ("sessions", "reset_tokens", "recovery_codes"):
            c.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))


def set_password(user_id, pw_hash, salt):
    with _db() as c:
        c.execute("UPDATE users SET pw_hash=?, salt=? WHERE id=?", (pw_hash, salt, user_id))


def create_session(token_hash, user_id, seconds):
    now = time.time()
    with _db() as c:
        c.execute("DELETE FROM sessions WHERE expires<?", (now,))
        c.execute("INSERT INTO sessions(token_hash,user_id,ts,expires) VALUES(?,?,?,?)",
                  (token_hash, user_id, now, now + seconds))


def user_for_session(token_hash):
    with _db() as c:
        return c.execute("SELECT u.id,u.email,u.role FROM sessions s JOIN users u ON u.id=s.user_id "
                         "WHERE s.token_hash=? AND s.expires>? AND u.disabled=0", (token_hash, time.time())).fetchone()


def delete_session(token_hash):
    with _db() as c:
        c.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))


def delete_user_sessions(user_id, keep_token_hash=None):
    """Sign a user out everywhere (after a password change, role change or disable)."""
    with _db() as c:
        c.execute("DELETE FROM sessions WHERE user_id=? AND token_hash IS NOT ?", (user_id, keep_token_hash))


# ---- password recovery ------------------------------------------------------------------------------------
def create_reset_token(token_hash, user_id, kind, seconds):
    """Store a one-time reset token (only its hash). Any older token of the user stops working."""
    now = time.time()
    with _db() as c:
        c.execute("DELETE FROM reset_tokens WHERE user_id=? OR expires<?", (user_id, now))
        c.execute("INSERT INTO reset_tokens(token_hash,user_id,kind,ts,expires) VALUES(?,?,?,?,?)",
                  (token_hash, user_id, kind, now, now + seconds))


def take_reset_token(token_hash):
    """Return (user_id, kind, expires) and delete the token, so it works exactly once; None if unknown/expired.
    The delete decides who wins: two requests with the same token cannot both succeed."""
    with _db() as c:
        row = c.execute("SELECT user_id,kind,expires FROM reset_tokens WHERE token_hash=?", (token_hash,)).fetchone()
        won = c.execute("DELETE FROM reset_tokens WHERE token_hash=?", (token_hash,)).rowcount
    if not row or not won or row[2] < time.time():
        return None
    return row[0], row[1], row[2]


def replace_recovery_codes(user_id, code_hashes):
    with _db() as c:
        c.execute("DELETE FROM recovery_codes WHERE user_id=?", (user_id,))
        c.executemany("INSERT INTO recovery_codes(user_id,code_hash,ts) VALUES(?,?,?)",
                      [(user_id, h, time.time()) for h in code_hashes])


def use_recovery_code(user_id, code_hash) -> bool:
    """Delete the matching code (each code works once). True if it existed."""
    with _db() as c:
        return c.execute("DELETE FROM recovery_codes WHERE user_id=? AND code_hash=?",
                         (user_id, code_hash)).rowcount > 0


def recovery_codes_left(user_id) -> int:
    with _db() as c:
        return c.execute("SELECT COUNT(*) FROM recovery_codes WHERE user_id=?", (user_id,)).fetchone()[0]


# ---- admin: users, roles, audit log, monitoring ----------------------------------------------------------
def list_users(limit=500):
    with _db() as c:
        rows = c.execute("SELECT id,email,role,disabled,ts,verified FROM users ORDER BY ts DESC LIMIT ?",
                         (limit,)).fetchall()
    return [{"id": r[0], "email": r[1], "role": r[2], "disabled": bool(r[3]), "created": r[4], "verified": bool(r[5])}
            for r in rows]


def set_role(user_id, role):
    with _db() as c:
        c.execute("UPDATE users SET role=? WHERE id=?", (role, user_id))
        c.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))     # new rights need a fresh sign-in


def set_disabled(user_id, disabled: bool):
    with _db() as c:
        c.execute("UPDATE users SET disabled=? WHERE id=?", (int(disabled), user_id))
        if disabled:
            c.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))


def audit(actor, action, target, detail=""):
    with _db() as c:
        c.execute("INSERT INTO admin_audit(ts,actor,action,target,detail) VALUES(?,?,?,?,?)",
                  (time.time(), actor, action, target, detail))


def list_audit(limit=200):
    with _db() as c:
        rows = c.execute("SELECT ts,actor,action,target,detail FROM admin_audit ORDER BY id DESC LIMIT ?",
                         (limit,)).fetchall()
    return [{"ts": r[0], "actor": r[1], "action": r[2], "target": r[3], "detail": r[4]} for r in rows]


_UNANSWERED = ("mode='not_found' OR answer LIKE '%could not find%' OR answer LIKE '%couldn''t find%' "
               "OR answer LIKE '%couldn’t find%' OR answer LIKE '%unable to find%'")


def _log_rows(where, limit):
    """Question-log entries for the admin dashboard. The log is anonymous: it has no user id or IP."""
    with _db() as c:
        rows = c.execute(f"SELECT id,ts,question,answer,mode,feedback,flagged FROM chat_log WHERE {where} "
                         "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [{"id": r[0], "ts": r[1], "question": r[2], "answer": r[3], "mode": r[4], "feedback": r[5],
             "flagged": bool(r[6])} for r in rows]


def unanswered(limit=100):
    return _log_rows(_UNANSWERED, limit)


def disliked(limit=100):
    return _log_rows("feedback=-1", limit)


def flagged(limit=100):
    return _log_rows("flagged=1", limit)


def overview():
    day_ago = time.time() - 86400
    with _db() as c:
        today = c.execute("SELECT COUNT(*) FROM chat_log WHERE ts>?", (day_ago,)).fetchone()[0]
        unans = c.execute(f"SELECT COUNT(*) FROM chat_log WHERE {_UNANSWERED}").fetchone()[0]
        modes = dict(c.execute("SELECT mode, COUNT(*) FROM chat_log GROUP BY mode ORDER BY 2 DESC").fetchall())
        users = dict(c.execute("SELECT role, COUNT(*) FROM users GROUP BY role").fetchall())
    return {**stats(), "questions_24h": today, "unanswered": unans, "answered_by": modes, "users_by_role": users}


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


# ---- documents uploaded by admins (the files and chunks live in data/uploads/<id>/, see rag/documents.py) -------
DOC_COLS = "id,title,category,valid_for,filename,ext,sha256,chars,n_chunks,status,embedded,embed_state,uploaded_by,ts"


def _doc(r):
    keys = DOC_COLS.split(",")
    d = dict(zip(keys, r))
    d["embedded"], d["sha256"] = bool(d["embedded"]), d["sha256"][:12]
    return d


def add_document(title, category, valid_for, filename, ext, sha256, chars, n_chunks, uploaded_by, embed_state) -> int:
    with _db() as c:
        return c.execute("INSERT INTO documents(title,category,valid_for,filename,ext,sha256,chars,n_chunks,uploaded_by,ts,embed_state)"
                         " VALUES(?,?,?,?,?,?,?,?,?,?,?)", (title, category, valid_for, filename, ext, sha256, chars, n_chunks,
                                                          uploaded_by, time.time(), embed_state)).lastrowid


def list_documents(active_only=False):
    with _db() as c:
        rows = c.execute(f"SELECT {DOC_COLS} FROM documents" + (" WHERE status='active'" if active_only else "") +
                         " ORDER BY id DESC").fetchall()
    return [_doc(r) for r in rows]


def get_document(doc_id):
    with _db() as c:
        r = c.execute(f"SELECT {DOC_COLS} FROM documents WHERE id=?", (doc_id,)).fetchone()
    return _doc(r) if r else None


def document_by_hash(sha256):
    with _db() as c:
        r = c.execute("SELECT id,title FROM documents WHERE sha256=?", (sha256,)).fetchone()
    return {"id": r[0], "title": r[1]} if r else None


def set_document_status(doc_id, status) -> bool:
    with _db() as c:
        return c.execute("UPDATE documents SET status=? WHERE id=?", (status, doc_id)).rowcount > 0


def set_document_embed(doc_id, embedded: bool, state: str):
    with _db() as c:
        c.execute("UPDATE documents SET embedded=?, embed_state=? WHERE id=?", (int(embedded), state[:200], doc_id))


def delete_document(doc_id) -> bool:
    with _db() as c:
        return c.execute("DELETE FROM documents WHERE id=?", (doc_id,)).rowcount > 0
