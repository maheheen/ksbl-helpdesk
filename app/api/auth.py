"""Accounts, sessions and roles.

Roles: guest (no account) < user (student) < admin < owner.
  * Passwords: PBKDF2-HMAC-SHA256 with a random salt (stdlib); the password itself is never stored.
  * Sessions: a random token in an HttpOnly cookie; only its SHA-256 is stored, so a leaked database cannot be
    used to sign in. Admin sessions last 12 hours, student sessions 30 days.
  * The role is read from the database on every request (never from the cookie), so a demotion or a disabled
    account takes effect at once.
  * Owners are the emails in ADMIN_EMAILS (server configuration) whose account was CREATED as an owner (at
    start-up, or claimed with scripts/reset_owner_password.py on the server). An account someone registered
    earlier with that email stays a normal student, so nobody can pre-register an owner's email and inherit the
    owner rights later. Nobody can sign up with an owner email, and the website cannot make or unmake an owner.
  * Sign-in is limited per IP address AND per account (failed attempts only), so guessing one person's
    password from many addresses is slowed down as well.
"""
import hashlib
import hmac
import logging
import re
import secrets

from fastapi import APIRouter, HTTPException, Request, Response

from ..core import db
from ..core.config import (ADMIN_INITIAL_PASSWORD, ADMIN_SESSION_HOURS, COOKIE_SECURE, OWNER_EMAILS,
                           SESSION_DAYS)
from ..core.security import RateLimiter, client_ip
from ..schemas import Creds, PasswordChange

log = logging.getLogger("helpdesk.auth")
router = APIRouter(prefix="/api")
COOKIE = "ksbl_session"
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")
PBKDF2_ROUNDS = 200_000
MIN_PASSWORD = 8
MIN_OWNER_PASSWORD = 12
STAFF = ("admin", "owner")
auth_limiter = RateLimiter(10, 300, "Too many attempts. Please wait a few minutes and try again.")
failed_logins = RateLimiter(10, 900, "")          # per account: 10 wrong passwords, then 15 minutes' pause


# ---- helpers ----------------------------------------------------------------------------------------------
def _hash(pw: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), PBKDF2_ROUNDS).hex()


def _new_hash(pw: str) -> tuple[str, str]:
    salt = secrets.token_hex(16)
    return _hash(pw, salt), salt


def _th(token: str) -> str:
    """Only this hash of the session token is stored, so a leaked database cannot be used to log in."""
    return hashlib.sha256(token.encode()).hexdigest()


def effective_role(email: str, stored_role: str) -> str:
    """Owner = listed in ADMIN_EMAILS AND created as an owner. Taking an email out of ADMIN_EMAILS removes the
    owner rights at once; adding the email of an existing student account does NOT make that account an owner."""
    if stored_role == "owner":
        return "owner" if email in OWNER_EMAILS else "user"
    return stored_role if stored_role in ("user", "admin") else "user"


def _throttle(request: Request):
    auth_limiter.check(client_ip(request))


def _login(response: Response, user_id: int, role: str) -> str:
    """Start a fresh session (a new random token every time: no session fixation)."""
    seconds = ADMIN_SESSION_HOURS * 3600 if role in STAFF else SESSION_DAYS * 86400
    token = secrets.token_urlsafe(32)
    db.create_session(_th(token), user_id, seconds)
    response.set_cookie(COOKIE, token, max_age=seconds, httponly=True, samesite="lax", path="/",
                        secure=COOKIE_SECURE)
    return token


def current_user(request: Request):
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    row = db.user_for_session(_th(token))          # also refuses disabled accounts and expired sessions
    return {"id": row[0], "email": row[1], "role": effective_role(row[1], row[2])} if row else None


def need_user(request: Request):
    u = current_user(request)
    if not u:
        raise HTTPException(401, "Please sign in.")
    return u


def ensure_owner_accounts():
    """At start-up: create missing owner accounts from ADMIN_EMAILS + ADMIN_INITIAL_PASSWORD."""
    if not OWNER_EMAILS:
        return
    if len(ADMIN_INITIAL_PASSWORD) < MIN_OWNER_PASSWORD:
        missing = [e for e in OWNER_EMAILS if not db.get_user_by_email(e)]
        if missing:
            log.warning("owner accounts not created: set ADMIN_INITIAL_PASSWORD (at least %d characters)",
                        MIN_OWNER_PASSWORD)
        return
    for email in sorted(OWNER_EMAILS):
        row = db.get_user_by_email(email)
        if not row:
            h, salt = _new_hash(ADMIN_INITIAL_PASSWORD)
            db.create_user(email, h, salt, role="owner")
            log.info("owner account created for %s", email)
        elif row[4] != "owner":
            # Someone (maybe not the owner) registered this email before it was put in ADMIN_EMAILS. Giving that
            # account owner rights would hand them to whoever knows its password, so it stays a student.
            log.error("%s is in ADMIN_EMAILS but its account was not created as an owner, so it has NO owner "
                      "rights. To claim it, run on the server: python scripts/reset_owner_password.py %s",
                      email, email)


# ---- endpoints --------------------------------------------------------------------------------------------
@router.post("/auth/register")
def register(body: Creds, request: Request, response: Response):
    _throttle(request)
    email = body.email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "Please enter a valid email address.")
    if len(body.password) < MIN_PASSWORD:
        raise HTTPException(400, f"Password must be at least {MIN_PASSWORD} characters.")
    # Owner emails are reserved (else anyone could claim one before the owner does). Same message as a taken
    # email, so the reply does not reveal which addresses are owners.
    uid = None if email in OWNER_EMAILS else db.create_user(email, *_new_hash(body.password))
    if uid is None:
        raise HTTPException(409, "An account with this email already exists. Please sign in.")
    _login(response, uid, "user")
    return {"email": email, "role": "user"}


@router.post("/auth/login")
def login(body: Creds, request: Request, response: Response):
    _throttle(request)
    email = body.email.strip().lower()
    if failed_logins.blocked(email):
        raise HTTPException(429, "Too many wrong passwords for this account. Please wait 15 minutes, or use "
                                 "'Forgot password?'.")
    row = db.get_user_by_email(email)
    if row:
        ok = hmac.compare_digest(_hash(body.password, row[3]), row[2])
    else:
        _hash(body.password, "00" * 16)             # same work either way: timing does not reveal accounts
        ok = False
    if not ok:
        failed_logins.hit(email)                    # counted for made-up emails too: reveals nothing
        raise HTTPException(401, "Incorrect email or password.")
    if row[5]:                                      # told only after the right password: reveals nothing
        raise HTTPException(403, "This account has been disabled. Please contact the KSBL helpdesk team.")
    role = effective_role(email, row[4])
    _login(response, row[0], role)
    return {"email": email, "role": role}


@router.post("/auth/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE)
    if token:
        db.delete_session(_th(token))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.post("/auth/password")
def change_password(body: PasswordChange, request: Request, response: Response):
    """Change your password: needs the current one; signs out every other device."""
    _throttle(request)
    u = need_user(request)
    row = db.get_user_by_email(u["email"])
    if not hmac.compare_digest(_hash(body.current_password, row[3]), row[2]):
        raise HTTPException(401, "Your current password is not correct.")
    minimum = MIN_OWNER_PASSWORD if u["role"] in STAFF else MIN_PASSWORD
    if len(body.new_password) < minimum:
        raise HTTPException(400, f"The new password must be at least {minimum} characters.")
    db.set_password(u["id"], *_new_hash(body.new_password))
    db.delete_user_sessions(u["id"])
    _login(response, u["id"], u["role"])
    return {"ok": True}


@router.get("/auth/me")
def me(request: Request):
    u = current_user(request)
    return {"user": {"email": u["email"], "role": u["role"]} if u else None}


@router.get("/conversations")
def conversations(request: Request):
    return {"items": db.list_conversations(need_user(request)["id"])}


@router.get("/conversations/{cid}")
def conversation(cid: int, request: Request):
    msgs = db.get_conversation(need_user(request)["id"], cid)
    if msgs is None:
        raise HTTPException(404, "Conversation not found.")
    return {"messages": msgs}


@router.delete("/conversations/{cid}")
def delete_conversation(cid: int, request: Request):
    if not db.delete_conversation(need_user(request)["id"], cid):
        raise HTTPException(404, "Conversation not found.")
    return {"ok": True}
