"""Entry point (`uvicorn app.main:app`): creates the FastAPI app and wires the pieces together.

  app/api/    HTTP routes (chat, accounts, admin dashboard, monitoring)
  app/rag/    the RAG engine (search, prompts, model chain)
  app/core/   settings, database, security helpers
  static/     the web UI
"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .api import admin, auth, chat, monitoring, recovery
from .core import db, mailer
from .core.config import ADMIN_UI, API_DOCS, LLM_HEALTH_MONITOR, STATIC
from .core.security import SECURITY_HEADERS, body_too_big, cross_site
from .rag import documents, llm, pipeline

log = logging.getLogger("helpdesk")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init()
    auth.ensure_owner_accounts()
    if not mailer.configured():
        log.warning("SMTP not configured: password-reset emails are NOT sent%s",
                    " (local mode: written to this log)" if mailer.is_local() else "")
    if pipeline.index_exists():
        r = pipeline.get_retriever()
        log.info("index loaded: %d chunks, dense retrieval %s", len(r.chunks), "on" if r.dense_ok else "off")
    else:
        log.warning("search index missing: run python scripts/ingest.py")
    if LLM_HEALTH_MONITOR:
        llm.start_health_monitor()      # finds which models are answering right now, in the background
    yield


app = FastAPI(title="KSBL Student Helpdesk", lifespan=lifespan,
              docs_url="/docs" if API_DOCS else None, redoc_url=None, openapi_url="/openapi.json" if API_DOCS else None)
for module in (chat, auth, recovery, admin, monitoring):
    app.include_router(module.router)


@app.middleware("http")
async def security_layer(request, call_next):
    if cross_site(request):                     # a form on another website trying to act as the user (CSRF)
        response = JSONResponse({"detail": "Cross-site request refused."}, status_code=403)
    elif status := body_too_big(request):       # a huge body would be read into memory before any check
        response = JSONResponse({"detail": "Request too large."}, status_code=status)
    else:
        response = await call_next(request)
    response.headers.update(SECURITY_HEADERS)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"     # answers and admin data are never cached
    return response


# ---- web UI -----------------------------------------------------------------------------------------------
@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(STATIC / "img" / "favicon.ico")


@app.get("/", include_in_schema=False)
def index():
    # no-cache: browsers re-check the page on every visit, so a new deploy (new ?v= asset links) is seen at once
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


# ---- admin dashboard: only signed-in admins and owners can even load it -----------------------------------
# Everyone else gets the same 404 as a page that does not exist, so the dashboard is invisible to them. Its
# files live in admin_ui/ (not in the public static/ folder). The data comes from /api/admin/*, which checks
# the role again on every request.
ADMIN_FILES = {"": ("admin.html", "text/html"), "admin.js": ("admin.js", "text/javascript"),
               "admin.css": ("admin.css", "text/css")}


@app.get("/admin", include_in_schema=False)
@app.get("/admin/{name}", include_in_schema=False)
def admin_ui(request: Request, name: str = ""):
    user = auth.current_user(request)
    if name not in ADMIN_FILES or not user or user["role"] not in auth.STAFF:
        raise HTTPException(404, "Not Found")
    filename, media = ADMIN_FILES[name]
    return FileResponse(ADMIN_UI / filename, media_type=media,
                        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


@app.get("/documents/{doc_id}/{name}", include_in_schema=False)
def public_document(doc_id: int, name: str):
    """The original of an active admin document (the 'source' link under an answer). Hidden ones are 404."""
    d = db.get_document(doc_id)
    if not d or d["status"] != "active" or d["filename"] != name:
        raise HTTPException(404, "Not Found")
    media = {"pdf": "application/pdf", "txt": "text/plain; charset=utf-8", "md": "text/plain; charset=utf-8",
             "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}[d["ext"]]
    return FileResponse(documents.original_path(doc_id, d["ext"]), media_type=media, filename=name if d["ext"] == "docx" else None,
                        content_disposition_type="attachment" if d["ext"] == "docx" else "inline")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
