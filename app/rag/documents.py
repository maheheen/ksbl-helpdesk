"""Documents added by admins (Admin > Documents): notices, circulars, fee schedules, handbooks.

Each document is read into plain text, split into chunks and stored in data/uploads/<id>/:
    file.<ext>     the original, served at /documents/<id>/<name> while the document is active
    chunks.json    the chunks (same format as the website chunks)
    emb.npy        their embeddings (written once Gemini has embedded them; until then, or without a key,
                   the document is still found by keyword search)
The retriever adds every *active* document to the website index when it loads (see Retriever.__init__), so
hiding or deleting a document takes effect as soon as the retriever is rebuilt, with no restart.
Text from these files is treated as data by the answer prompt, exactly like text from web pages.
"""
import hashlib
import html
import io
import json
import logging
import re
import shutil
import threading
import zipfile

import numpy as np

from ..core import db
from ..core.config import EMBED_DIM, GEMINI_API_KEY, UPLOADS
from .chunking import split_text

log = logging.getLogger("helpdesk.documents")

CATEGORIES = ["Official Notice", "Admissions", "Fees & Scholarships", "Academic Calendar", "Student Handbook",
              "Programs", "Campus Life", "Contact", "Executive Education", "About KSBL"]
EXTS = {"pdf", "docx", "txt", "md"}
MAX_CHUNKS = 999                    # chunk ids are 1_000_000 + doc_id * 1000 + n
MAX_DOCX_XML = 40 * 1024 * 1024     # guard against zip bombs
_embed_lock = threading.Lock()


class DocError(ValueError):
    """A problem the admin can fix (wrong file type, no text in it...). The message is shown to them."""


def safe_name(name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", (name or "").split("/")[-1].split("\\")[-1]).strip(" .")
    return name[:120] or "document"


def extract_text(data: bytes, ext: str) -> str:
    if ext == "pdf":
        try:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise DocError("This PDF is password-protected. Remove the password and upload it again.")
            pages = [(p.extract_text() or "") for p in reader.pages]
        except DocError:
            raise
        except ImportError:
            raise DocError("PDF reading is not installed on the server (pip install pypdf).")
        except Exception:
            raise DocError("This PDF could not be read. It may be damaged.")
        text = "\n".join(pages)
    elif ext == "docx":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                info = z.getinfo("word/document.xml")
                if info.file_size > MAX_DOCX_XML:
                    raise DocError("This Word file is too large to read.")
                xml = z.read(info).decode("utf-8", "ignore")
        except DocError:
            raise
        except Exception:
            raise DocError("This Word file could not be read. Save it as .docx and try again.")
        xml = re.sub(r"</w:p>", "\n", xml)
        xml = re.sub(r"<w:tab/>", "\t", xml)
        xml = re.sub(r"<w:br[^>]*/>", "\n", xml)
        text = html.unescape(re.sub(r"<[^>]+>", "", xml))
    else:
        text = data.decode("utf-8", "ignore")
    text = re.sub(r"[ \t]+", " ", text.replace("\r", ""))
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    if len(text) < 80:
        raise DocError("No readable text found. A scanned PDF (pictures of pages) cannot be read; upload a text version.")
    return text


def _dir(doc_id):
    return UPLOADS / str(int(doc_id))


def chunk_dicts(doc_id, title, category, valid_for, filename, text):
    parts = [c for c in split_text(text) if len(c) >= 40]
    if not parts:
        raise DocError("No readable text found in this file.")
    if len(parts) > MAX_CHUNKS:
        raise DocError("This document is too long. Split it into smaller files.")
    label = f"{title} ({valid_for})" if valid_for else title
    url = f"/documents/{doc_id}/{filename}"
    return [{"id": 1_000_000 + doc_id * 1000 + i, "title": label, "url": url, "category": category,
             "chunk_no": i, "text": c, "doc_id": doc_id} for i, c in enumerate(parts)]


def add(title, category, valid_for, filename, data: bytes, actor: str) -> dict:
    """Validate, read, save and register one upload. Raises DocError with a message the admin can act on."""
    title, valid_for = re.sub(r"\s+", " ", title).strip(), re.sub(r"\s+", " ", valid_for).strip()
    filename = safe_name(filename)
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if not title:
        raise DocError("Give the document a title.")
    if category not in CATEGORIES:
        raise DocError("Choose a category from the list.")
    if ext not in EXTS:
        raise DocError("Only PDF, Word (.docx), .txt and .md files can be added.")
    if not data:
        raise DocError("The file is empty.")
    if ext == "pdf" and not data.startswith(b"%PDF"):
        raise DocError("This file is not a real PDF.")
    if ext == "docx" and not data.startswith(b"PK"):
        raise DocError("This file is not a real Word (.docx) file.")
    sha = hashlib.sha256(data).hexdigest()
    dup = db.document_by_hash(sha)
    if dup:
        raise DocError(f"This exact file is already added as \"{dup['title']}\".")
    text = extract_text(data, ext)
    doc_id = db.add_document(title, category, valid_for, filename, ext, sha, len(text), 0, actor, "pending")
    try:
        chunks = chunk_dicts(doc_id, title, category, valid_for, filename, text)
        d = _dir(doc_id)
        d.mkdir(parents=True, exist_ok=True)
        (d / f"file.{ext}").write_bytes(data)
        (d / "chunks.json").write_text(json.dumps(chunks), encoding="utf-8")
    except Exception:
        db.delete_document(doc_id)
        shutil.rmtree(_dir(doc_id), ignore_errors=True)
        raise
    with db._db() as c:
        c.execute("UPDATE documents SET n_chunks=? WHERE id=?", (len(chunks), doc_id))
    start_embedding(doc_id)
    return db.get_document(doc_id)


def start_embedding(doc_id, wait=False):
    """Embed the document's chunks in the background (the free tier is slow), then refresh the live index."""
    if not GEMINI_API_KEY:
        db.set_document_embed(doc_id, False, "keyword search only (no Gemini key)")
        return None
    db.set_document_embed(doc_id, False, "embedding...")
    t = threading.Thread(target=_embed_job, args=(doc_id,), daemon=True)
    t.start()
    if wait:
        t.join()
    return t


def _embed_job(doc_id):
    from . import pipeline
    from .embeddings import embed
    try:
        with _embed_lock:
            chunks = json.loads((_dir(doc_id) / "chunks.json").read_text(encoding="utf-8"))
            vecs = embed([f"{c['title']} ({c['category']})\n{c['text']}" for c in chunks])
            np.save(_dir(doc_id) / "emb.npy", np.asarray(vecs, dtype="float32"))
        db.set_document_embed(doc_id, True, "")
    except Exception as e:
        log.warning("embedding document %s failed: %s", doc_id, str(e)[:120])
        db.set_document_embed(doc_id, False, "keyword search only (embedding failed: use Re-index to retry)")
    pipeline.reset_retriever()


def load_extra():
    """(chunks, embeddings) of all active documents, in the order the retriever appends them."""
    chunks, mats = [], []
    for d in db.list_documents(active_only=True):
        try:
            cs = json.loads((_dir(d["id"]) / "chunks.json").read_text(encoding="utf-8"))
        except Exception:
            log.warning("document %s has no chunk file; skipped", d["id"])
            continue
        emb = None
        f = _dir(d["id"]) / "emb.npy"
        if f.exists():
            emb = np.load(f)
        if emb is None or len(emb) != len(cs):
            emb = np.zeros((len(cs), EMBED_DIM), dtype="float32")      # zero vector: dense score 0, BM25 still finds it
        chunks += cs
        mats.append(emb.astype("float32"))
    return chunks, (np.vstack(mats) if mats else np.zeros((0, EMBED_DIM), dtype="float32"))


def remove_files(doc_id):
    shutil.rmtree(_dir(doc_id), ignore_errors=True)


def original_path(doc_id, ext):
    return _dir(doc_id) / f"file.{ext}"
