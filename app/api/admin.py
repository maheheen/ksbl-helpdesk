"""Admin dashboard API (/api/admin/...). Every rule is enforced here on the server, never only in the browser.

Who can do what:
  admin  - see monitoring: usage, model health, unanswered questions, disliked answers, flagged questions,
           users and the audit log; disable or re-enable *student* accounts.
  owner  - everything an admin can, plus make students admins and admins students, disable admins, create a
           one-time password-reset link for an admin, and create their own recovery codes.
Nobody can change their own role or status, and nobody can touch an owner through the website.
Only accounts with a verified email (they have opened a link sent to that inbox) can be made admins.
Admins see the anonymous question log only: never who asked, and never anyone's saved conversations.
Every change is written to the audit log.
"""
import hmac

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool

from ..core import db
from ..core.config import ADMIN_RESET_LINK_MINUTES, LLM_READY, MAX_UPLOAD_BYTES
from ..core.security import RateLimiter, client_ip
from ..rag import documents, llm, pipeline
from ..schemas import DocStatusIn, PasswordConfirm, RoleChange, StatusChange
from .auth import STAFF, _hash, current_user, effective_role
from .recovery import new_recovery_codes, new_reset_link

router = APIRouter(prefix="/api/admin")
write_limiter = RateLimiter(30, 60, "Too many admin changes. Please wait a minute.")


def require_admin(request: Request) -> dict:
    u = current_user(request)
    if not u:
        raise HTTPException(401, "Please sign in.")
    if u["role"] not in STAFF:
        raise HTTPException(403, "Admins only.")
    return u


def require_owner(request: Request) -> dict:
    u = require_admin(request)
    if u["role"] != "owner":
        raise HTTPException(403, "Only an owner can change admin rights.")
    return u


def _target(user_id: int, actor: dict, request: Request) -> dict:
    """Load the account being changed, and refuse the changes nobody may make."""
    write_limiter.check(client_ip(request))
    row = db.get_user(user_id)
    if not row:
        raise HTTPException(404, "User not found.")
    target = {"id": row[0], "email": row[1], "role": effective_role(row[1], row[2]), "disabled": bool(row[3]),
              "verified": bool(row[4])}
    if target["id"] == actor["id"]:
        raise HTTPException(400, "You cannot change your own account here.")
    if target["role"] == "owner":
        raise HTTPException(403, "Owners are set in the server configuration and cannot be changed here.")
    return target


# ---- read-only monitoring ---------------------------------------------------------------------------------
@router.get("/me")
def whoami(u: dict = Depends(require_admin)):
    return {"email": u["email"], "role": u["role"]}


@router.get("/overview")
def overview(_: dict = Depends(require_admin)):
    ok = pipeline.index_exists()
    r = pipeline.get_retriever() if ok else None
    return {**db.overview(), "index_chunks": len(r.chunks) if r else 0, "dense_retrieval": bool(r and r.dense_ok),
            "llm_configured": LLM_READY, "models": llm.model_status(), "llm_error": llm.LAST_ERROR}


@router.get("/unanswered")
def unanswered(limit: int = Query(100, ge=1, le=500), _: dict = Depends(require_admin)):
    """Questions the bot could not answer: shows which information is missing from KSBL's pages."""
    return {"items": db.unanswered(limit)}


@router.get("/disliked")
def disliked(limit: int = Query(100, ge=1, le=500), _: dict = Depends(require_admin)):
    return {"items": db.disliked(limit)}


@router.get("/flagged")
def flagged(limit: int = Query(100, ge=1, le=500), _: dict = Depends(require_admin)):
    """Questions that looked like prompt-injection attempts."""
    return {"items": db.flagged(limit)}


@router.get("/users")
def users(_: dict = Depends(require_admin)):
    items = db.list_users()
    for it in items:
        it["role"] = effective_role(it["email"], it["role"])
    return {"items": items}


@router.get("/audit")
def audit(_: dict = Depends(require_admin)):
    return {"items": db.list_audit()}


# ---- changes ----------------------------------------------------------------------------------------------
@router.post("/users/{user_id}/role")
def change_role(user_id: int, body: RoleChange, request: Request, actor: dict = Depends(require_owner)):
    target = _target(user_id, actor, request)
    if target["role"] == body.role:
        return {"ok": True, "changed": False}
    if body.role == "admin" and not target["verified"]:
        # Anyone can sign up with any email address, so "dean@ksbl.edu.pk" in the list may not be the dean.
        # Only an account that has opened a link sent to that inbox can become an admin.
        raise HTTPException(409, "This email address is not verified yet, so it may not belong to the person you "
                                 "think. Ask them to sign out, click 'Forgot password?' and open the link we "
                                 "email them. Then you can make them an admin.")
    db.set_role(user_id, body.role)                 # also signs the user out: new rights need a new sign-in
    db.audit(actor["email"], "make_admin" if body.role == "admin" else "remove_admin", target["email"],
             f"{target['role']} -> {body.role}")
    return {"ok": True, "changed": True}


@router.post("/users/{user_id}/status")
def change_status(user_id: int, body: StatusChange, request: Request, actor: dict = Depends(require_admin)):
    target = _target(user_id, actor, request)
    if target["role"] == "admin" and actor["role"] != "owner":
        raise HTTPException(403, "Only an owner can disable or enable an admin.")
    if target["disabled"] == body.disabled:
        return {"ok": True, "changed": False}
    db.set_disabled(user_id, body.disabled)         # disabling also signs the user out everywhere
    db.audit(actor["email"], "disable" if body.disabled else "enable", target["email"], target["role"])
    return {"ok": True, "changed": True}


# ---- password recovery tools (owners only) ----------------------------------------------------------------
@router.post("/users/{user_id}/reset-link")
def admin_reset_link(user_id: int, request: Request, actor: dict = Depends(require_owner)):
    """A one-time link for an admin who forgot their password. Admins can never reset by email; the owner
    hands this link over in person (or by a channel they trust). It works once and expires in 60 minutes."""
    target = _target(user_id, actor, request)
    if target["role"] != "admin":
        raise HTTPException(400, "Students reset their password themselves with 'Forgot password?' on the sign-in page.")
    link = new_reset_link(user_id, "admin", ADMIN_RESET_LINK_MINUTES)
    db.audit(actor["email"], "admin_reset_link", target["email"], f"valid {ADMIN_RESET_LINK_MINUTES} min")
    return {"link": link, "expires_minutes": ADMIN_RESET_LINK_MINUTES}


@router.get("/recovery-codes")
def recovery_codes_status(actor: dict = Depends(require_owner)):
    return {"remaining": db.recovery_codes_left(actor["id"])}


@router.post("/recovery-codes")
def recovery_codes_create(body: PasswordConfirm, request: Request, actor: dict = Depends(require_owner)):
    """New one-time recovery codes for the signed-in owner (old ones stop working). Asks for the password again,
    so someone who only got hold of an open browser session cannot make themselves a way back in."""
    write_limiter.check(client_ip(request))
    row = db.get_user_by_email(actor["email"])
    if not hmac.compare_digest(_hash(body.password, row[3]), row[2]):
        raise HTTPException(401, "Your password is not correct.")
    codes = new_recovery_codes(actor["id"])
    db.audit(actor["email"], "recovery_codes_created", actor["email"], f"{len(codes)} codes")
    return {"codes": codes}


# ---- documents (notices, circulars, handbooks added by staff) --------------------------------------------------
def _doc_or_404(doc_id: int) -> dict:
    d = db.get_document(doc_id)
    if not d:
        raise HTTPException(404, "Document not found.")
    return d


@router.get("/documents")
def list_documents(_: dict = Depends(require_admin)):
    return {"items": db.list_documents(), "categories": documents.CATEGORIES, "max_mb": MAX_UPLOAD_BYTES // (1024 * 1024)}


@router.post("/documents")
async def upload_document(request: Request, title: str = Query(max_length=160), category: str = Query(max_length=60),
                          filename: str = Query(max_length=200), valid_for: str = Query("", max_length=60),
                          admin: dict = Depends(require_admin)):
    """The file is the raw request body (no multipart parser needed); its details travel in the query string."""
    write_limiter.check(client_ip(request))
    data = await request.body()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"File too large (limit {MAX_UPLOAD_BYTES // (1024 * 1024)} MB).")
    try:
        doc = await run_in_threadpool(documents.add, title, category, valid_for, filename, data, admin["email"])
    except documents.DocError as e:
        raise HTTPException(400, str(e))
    db.audit(admin["email"], "add_document", f"#{doc['id']} {doc['title']}", doc["filename"])
    pipeline.reset_retriever()
    return doc


@router.post("/documents/{doc_id}/status")
def document_status(doc_id: int, body: DocStatusIn, request: Request, admin: dict = Depends(require_admin)):
    write_limiter.check(client_ip(request))
    d = _doc_or_404(doc_id)
    db.set_document_status(doc_id, "hidden" if body.hidden else "active")
    db.audit(admin["email"], "hide_document" if body.hidden else "show_document", f"#{doc_id} {d['title']}", "")
    pipeline.reset_retriever()
    return {"ok": True}


@router.delete("/documents/{doc_id}")
def delete_document(doc_id: int, request: Request, admin: dict = Depends(require_admin)):
    write_limiter.check(client_ip(request))
    d = _doc_or_404(doc_id)
    db.delete_document(doc_id)
    documents.remove_files(doc_id)
    db.audit(admin["email"], "delete_document", f"#{doc_id} {d['title']}", d["filename"])
    pipeline.reset_retriever()
    return {"ok": True}


@router.post("/reindex")
def reindex(request: Request, admin: dict = Depends(require_admin)):
    """Rebuild the live search index now, and retry embedding for documents that are still keyword-only."""
    write_limiter.check(client_ip(request))
    retried = 0
    for d in db.list_documents():
        if not d["embedded"] and not d["embed_state"].startswith("embedding"):
            documents.start_embedding(d["id"]); retried += 1
    pipeline.reset_retriever()
    db.audit(admin["email"], "reindex", "search index", f"{retried} document(s) re-embedded")
    return {"ok": True, "retried": retried}
