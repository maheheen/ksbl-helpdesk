"""Load the crawled KSBL corpus and split it into overlapping, titled chunks."""
import json
import re
from pathlib import Path

from ..core.config import CHUNK_CHARS, CHUNK_OVERLAP, DATA

# Pages that duplicate others or add noise.
DROP_URLS = ("/executive-education-services-customized-programs/", "/open-enrollment/",
             "/executive-education-services/", "/commencement-2022/")


def category_for(url: str, title: str) -> str:
    u = url.lower()
    if "handbook" in u or "student-handbook" in u: return "Student Handbook"
    if "calendar" in u or "orientation" in u: return "Academic Calendar"
    if any(k in u for k in ("fees", "financial")): return "Fees & Scholarships"
    if any(k in u for k in ("admission", "information-sessions")): return "Admissions"
    if any(k in u for k in ("mba", "ms-business", "bs-", "meba", "ai-programs", "specialization")): return "Programs"
    if any(k in u for k in ("executive", "custom-programs", "open-enrollment", "blog/program")): return "Executive Education"
    if any(k in u for k in ("wellness", "campus", "societies", "student-", "life-at", "alumni")): return "Campus Life"
    if any(k in u for k in ("contact", "book-an-appointment", "walk-in")): return "Contact"
    if "/blog/" in u or "news" in u: return "News"
    return "About KSBL"


def load_documents():
    docs, seen = [], set()
    files = sorted((DATA / "pages").glob("*.json")) + sorted((DATA / "pdf_text").glob("*.json"))
    for f in files:
        d = json.loads(f.read_text(encoding="utf-8"))
        text = d["text"].strip()
        if len(text) < 300 or any(d["url"].endswith(x) or x in d["url"] for x in DROP_URLS):
            continue
        key = text[:400]
        if key in seen:
            continue
        seen.add(key)
        d["category"] = category_for(d["url"], d["title"])
        d["title"] = re.sub(r"\s*-\s*Karachi School of Business & Leadership.*$", "", d["title"]).strip()
        docs.append(d)
    return docs


def split_text(text: str, size=CHUNK_CHARS, overlap=CHUNK_OVERLAP):
    """Paragraph-aware splitter: pack lines into ~size chars, carry `overlap` chars forward."""
    lines = [l for l in text.splitlines() if l.strip()]
    chunks, cur = [], ""
    for line in lines:
        while len(line) > size * 1.5:          # very long line: hard split on sentence end
            cut = line.rfind(". ", 0, size)
            cut = cut + 1 if cut > size // 2 else size
            if cur: chunks.append(cur); cur = ""
            chunks.append(line[:cut]); line = line[cut:].strip()
        if len(cur) + len(line) + 1 > size and cur:
            chunks.append(cur)
            cur = cur[-overlap:] if overlap else ""
            sp = cur.find(" ")
            cur = cur[sp + 1:] if sp != -1 else cur
        cur = (cur + "\n" + line).strip()
    if cur: chunks.append(cur)
    return chunks


def build_chunks(size=CHUNK_CHARS, overlap=CHUNK_OVERLAP):
    out = []
    for d in load_documents():
        for i, c in enumerate(split_text(d["text"], size, overlap)):
            if len(c) < 80:
                continue
            out.append({
                "id": len(out), "title": d["title"], "url": d["url"],
                "category": d["category"], "chunk_no": i, "text": c,
            })
    return out
