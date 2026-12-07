"""Email accounts + guest mode. Passwords: PBKDF2-HMAC-SHA256 (stdlib). Sessions: random token in an HttpOnly cookie
(only its SHA-256 is stored). Guests have no account and nothing is saved to a history."""
import hashlib
import hmac
import re
import secrets

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import db
from .config import COOKIE_SECURE
from .security import RateLimiter, client_ip

router = APIRouter(prefix="/api")
COOKIE = "ksbl_session"
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")
PBKDF2_ROUNDS = 200_000
auth_limiter = RateLimiter(10, 300, "Too many attempts. Please wait a few minutes and try again.")


class Creds(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=200)


def _hash(pw: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), PBKDF2_ROUNDS).hex()


def _th(token: str) -> str:
    """Only this hash of the session token is stored, so a leaked database cannot be used to log in."""
    return hashlib.sha256(token.encode()).hexdigest()


def _throttle(request: Request):
    auth_limiter.check(client_ip(request))


def _login(response: Response, user_id: int):
    token = secrets.token_urlsafe(32)
    db.create_session(_th(token), user_id)
    response.set_cookie(COOKIE, token, max_age=30 * 86400, httponly=True, samesite="lax", path="/",
                        secure=COOKIE_SECURE)


def current_user(request: Request):
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    row = db.user_for_session(_th(token))
    return {"id": row[0], "email": row[1]} if row else None


def need_user(request: Request):
    u = current_user(request)
    if not u:
        raise HTTPException(401, "Please sign in to use saved history.")
    return u


@router.post("/auth/register")
def register(body: Creds, request: Request, response: Response):
    _throttle(request)
    email = body.email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "Please enter a valid email address.")
    if len(body.password) < 8:
        raise HTTPException(400, "Password must be at least 8 characters.")
    salt = secrets.token_hex(16)
    uid = db.create_user(email, _hash(body.password, salt), salt)
    if uid is None:
        raise HTTPException(409, "An account with this email already exists. Please sign in.")
    _login(response, uid)
    return {"email": email}


@router.post("/auth/login")
def login(body: Creds, request: Request, response: Response):
    _throttle(request)
    email = body.email.strip().lower()
    row = db.get_user_by_email(email)
    ok = False
    if row:
        ok = hmac.compare_digest(_hash(body.password, row[3]), row[2])
    else:
        _hash(body.password, "00" * 16)  # keep timing similar
    if not ok:
        raise HTTPException(401, "Incorrect email or password.")
    _login(response, row[0])
    return {"email": email}


@router.post("/auth/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE)
    if token:
        db.delete_session(_th(token))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/me")
def me(request: Request):
    u = current_user(request)
    return {"user": {"email": u["email"]} if u else None}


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
