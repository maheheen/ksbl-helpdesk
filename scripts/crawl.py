"""Crawl real content from ksbl.edu.pk into data/pages/*.json and data/ksbl_corpus.jsonl.

Run:  python scripts/crawl.py
"""
import json
import re
import sys
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data"
PAGES = OUT / "pages"
PAGES.mkdir(parents=True, exist_ok=True)

BASE = "https://www.ksbl.edu.pk"
HEADERS = {"User-Agent": "KSBL-Helpdesk-Student-Project/1.0 (university coursework)"}

# Skip test pages, galleries and other pages with no useful text.
SKIP = re.compile(
    r"(careers|test|sample-page|gallery|-new/?$|yearbook|commencement-gallery|"
    r"our-clients|cfo-conference|keynote-speaker)", re.I
)


def get(url, tries=3):
    for i in range(tries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=12)
            if r.status_code == 200:
                return r.text
        except requests.RequestException:
            pass
        time.sleep(1.5 * (i + 1))
    return None


def sitemap_urls(name):
    xml = get(f"{BASE}/{name}")
    return re.findall(r"<loc>([^<]+)</loc>", xml or "")


def clean_fallback(html):
    """Pages whose content sits inside <header>/<footer> (contact, campus, QEC...)."""
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "noscript", "form", "iframe", "svg", "select", "button"]):
        t.decompose()
    title = soup.find("h1") or soup.find("title")
    title = title.get_text(" ", strip=True) if title else ""
    lines = [l.strip() for l in soup.get_text("\n", strip=True).splitlines() if l.strip()]
    text = "\n".join(lines)
    # cut the mega-menu (starts "Programs\nMBA", ends with "Commencement Ceremony")
    m = re.search(r"Programs\nMBA\n", text)
    e = re.search(r"(8th|7th|6th)? ?Commencement Ceremony\n", text)
    if m and e and e.end() > m.start():
        text = text[:m.start()] + text[e.end():]
    text = re.sub(r"Search KSBL\nHome\nNews\nAlumni\nFuture of Work.*?Jobs\nContact Us\n", "", text, flags=re.S)
    text = re.sub(r"Life at KSBL\nCampus\nStudent Placements.*?Commencement Ceremony\n", "", text, flags=re.S)
    text = re.split(r"Karachi School of Business & Leadership\nAll Rights Reserved", text)[0]
    text = re.sub(r"(Programs\nMBA\nMS Business Analytics.*?Commencement Ceremony)", "", text, flags=re.S)
    return title, text.strip()


def clean(html, url):
    t, x = _clean(html, url)
    if len(x) < 200:
        t2, x2 = clean_fallback(html)
        if len(x2) > len(x):
            return (t2 or t), x2
    return t, x


def _clean(html, url):
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "noscript", "nav", "header", "footer",
                   "form", "iframe", "svg", "select", "button"]):
        t.decompose()
    title = (soup.find("h1") or soup.find("title"))
    title = title.get_text(" ", strip=True) if title else url
    main = soup.find("main") or soup.find(id=re.compile("content|main", re.I)) or soup.body
    # Convert tables to readable rows (fees, schedules)
    for tbl in main.find_all("table"):
        rows = []
        for tr in tbl.find_all("tr"):
            cells = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
            if any(cells):
                rows.append(" | ".join(cells))
        tbl.replace_with(soup.new_string("\n" + "\n".join(rows) + "\n"))
    text = main.get_text("\n", strip=True)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    # drop injected spam seen on the live site
    lines = [ln for ln in lines if not re.search(r"replica|vape|watches? ", ln, re.I)]
    # dedupe consecutive repeats
    out = []
    for ln in lines:
        if not out or out[-1] != ln:
            out.append(ln)
    return title, "\n".join(out)


def main():
    t0 = time.time()
    urls = [BASE + "/"]
    urls += sitemap_urls("page-sitemap.xml")
    urls += sitemap_urls("program-sitemap.xml")
    posts = sitemap_urls("post-sitemap.xml")
    urls += posts[-12:]  # a few recent news posts
    seen, docs = set(), []
    for u in urls:
        u = u.rstrip("/") + "/"
        if u in seen or (SKIP.search(u) and u != BASE + "/"):
            continue
        seen.add(u)
        slug0 = re.sub(r"[^a-z0-9]+", "-", u.replace(BASE, "").lower()).strip("-") or "home"
        cached = PAGES / f"{slug0}.json"
        if cached.exists():
            docs.append(json.loads(cached.read_text(encoding="utf-8")))
            continue
        if time.time() - t0 > 140:
            print("time budget hit; re-run to continue"); break
        html = get(u, tries=2)
        if not html:
            print("FAIL", u, file=sys.stderr)
            continue
        title, text = clean(html, u)
        if len(text) < 200:
            continue
        slug = re.sub(r"[^a-z0-9]+", "-", u.replace(BASE, "").lower()).strip("-") or "home"
        doc = {"url": u, "title": title, "text": text}
        (PAGES / f"{slug}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        docs.append(doc)
        print(f"ok {len(text):6d}  {u}")
        time.sleep(0.1)
    with open(OUT / "ksbl_corpus.jsonl", "w", encoding="utf-8") as f:
        for d in docs:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
    print(f"\n{len(docs)} pages saved")


if __name__ == "__main__":
    main()
