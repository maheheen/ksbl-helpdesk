"""Forgotten passwords. Three different ways, from easiest to most secure:

  student  "Forgot password?" -> one-time link by email (30 minutes, works once).
  admin    never by email (a hacked inbox must not mean a hacked admin): an owner creates a one-time link
           (60 minutes) in the dashboard and hands it over in person.
  owner    one-time recovery codes the owner saved earlier (like bank backup codes), or, if those are lost,
           scripts/reset_owner_password.py run on the server itself.

Common protections: tokens and codes are long random values and only their SHA-256 is stored; every token or
code works once; a reset signs the account out everywhere; replies never reveal whether an account exists;
links are built from PUBLIC_URL only (never from the request's Host header, which an attacker controls) and
carry the token after '#', so it is never sent to the server in a URL or written to access logs.
"""
import hashlib
import secrets
import time

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

from ..core import db, mailer
from ..core.config import (ADMIN_RESET_LINK_MINUTES, PUBLIC_URL, RECOVERY_CODE_COUNT, RESET_LINK_MINUTES)
from ..core.security import RateLimiter
from ..schemas import ForgotIn, RecoverIn, ResetIn
from .auth import (EMAIL_RE, MIN_OWNER_PASSWORD, MIN_PASSWORD, STAFF, _new_hash, _throttle, effective_role,
                   failed_logins)

router = APIRouter(prefix="/api/auth")
per_email = RateLimiter(1, 300, "")          # at most one reset email per address every 5 minutes (anti-spam)
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"      # no 0/O or 1/I/L to misread
FORGOT_REPLY = {"ok": True, "message": "If an account exists for this email, we have sent a link to reset the "
                                       "password. It works once and expires in 30 minutes."}


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_reset_link(user_id: int, kind: str, minutes: int) -> str:
    token = secrets.token_urlsafe(32)
    db.create_reset_token(_sha(token), user_id, kind, minutes * 60)
    return f"{PUBLIC_URL}/#reset={token}"


def new_recovery_codes(user_id: int) -> list[str]:
    """Make a fresh set of one-time codes (the old set stops working). Shown once, stored hashed."""
    codes = ["-".join("".join(secrets.choice(CODE_ALPHABET) for _ in range(4)) for _ in range(4))
             for _ in range(RECOVERY_CODE_COUNT)]                       # 16 random characters ~ 79 bits each
    db.replace_recovery_codes(user_id, [_sha(normalise_code(c)) for c in codes])
    return codes


def normalise_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


def _set_password(user_id: int, password: str):
    db.set_password(user_id, *_new_hash(password))
    db.delete_user_sessions(user_id)             # sign out everywhere: whoever had the old password is out


# ---- students: email link ---------------------------------------------------------------------------------
@router.post("/forgot")
def forgot(body: ForgotIn, request: Request, tasks: BackgroundTasks):
    _throttle(request)
    email = body.email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "Please enter a valid email address.")
    try:
        per_email.check(email)
    except HTTPException:
        return FORGOT_REPLY                      # quietly ignore repeats: same reply, no inbox flooding
    row = db.get_user_by_email(email)
    if row and not row[5]:
        role = effective_role(email, row[4])
        if role in STAFF:                        # tell the real owner of the inbox, but send no link
            tasks.add_task(mailer.send, email, "KSBL Helpdesk password",
                           "Someone asked to reset the password of this KSBL Helpdesk staff account.\n\n"
                           "For security, staff passwords cannot be reset by email. Admins: ask an owner for a "
                           "one-time reset link. Owners: use one of your recovery codes on the sign-in page.\n\n"
                           "If this was not you, you can ignore this email.")
        else:
            link = new_reset_link(row[0], "email", RESET_LINK_MINUTES)
            tasks.add_task(mailer.send, email, "Reset your KSBL Helpdesk password",
                           f"Open this link to choose a new password:\n\n{link}\n\n"
                           f"It works once and expires in {RESET_LINK_MINUTES} minutes. "
                           "If you did not ask for this, ignore this email; your password stays the same.")
    return FORGOT_REPLY                          # identical reply whether or not the account exists


# ---- students (email link) and admins (owner-issued link) -------------------------------------------------
@router.post("/reset")
def reset(body: ResetIn, request: Request):
    _throttle(request)
    taken = db.take_reset_token(_sha(body.token))          # deleted now: the link never works twice
    row = db.get_user(taken[0]) if taken else None
    invalid = HTTPException(400, "This reset link is invalid or has expired. Please ask for a new one.")
    if not row or row[3]:
        raise invalid
    role, kind = effective_role(row[1], row[2]), taken[1]
    # An email link only resets a student; an owner-issued link only resets an admin. (If a student became an
    # admin after asking, the email link no longer works.) Owners are never reset with a link.
    if (kind, role) not in (("email", "user"), ("admin", "admin")):
        raise invalid
    minimum = MIN_OWNER_PASSWORD if role in STAFF else MIN_PASSWORD
    if len(body.new_password) < minimum:
        # give the link back for a retry, with the time it had left (never longer: retries cannot keep it alive)
        db.create_reset_token(_sha(body.token), row[0], kind, taken[2] - time.time())
        raise HTTPException(400, f"The new password must be at least {minimum} characters.")
    _set_password(row[0], body.new_password)
    if kind == "email":
        db.set_verified(row[0])                   # they opened a link sent to the inbox: the email is theirs
    if role in STAFF:
        db.audit(row[1], "admin_password_reset", row[1], "owner-issued link")
    return {"ok": True, "message": "Your password has been changed. Please sign in."}


# ---- owners: recovery code --------------------------------------------------------------------------------
@router.post("/recover")
def recover(body: RecoverIn, request: Request):
    _throttle(request)
    email = body.email.strip().lower()
    if len(body.new_password) < MIN_OWNER_PASSWORD:      # checked first, so a typo does not waste a code
        raise HTTPException(400, f"The new password must be at least {MIN_OWNER_PASSWORD} characters.")
    key = "recover:" + email
    if failed_logins.blocked(key):
        raise HTTPException(429, "Too many wrong codes for this account. Please wait 15 minutes.")
    row = db.get_user_by_email(email)
    wrong = HTTPException(401, "The email or recovery code is not correct.")
    if not row or effective_role(email, row[4]) != "owner" \
            or not db.use_recovery_code(row[0], _sha(normalise_code(body.code))):
        failed_logins.hit(key)
        raise wrong
    _set_password(row[0], body.new_password)
    left = db.recovery_codes_left(row[0])
    db.audit(email, "owner_recovered", email, f"recovery code used, {left} left")
    return {"ok": True, "codes_left": left,
            "message": f"Your password has been changed. Please sign in. Recovery codes left: {left}."}
