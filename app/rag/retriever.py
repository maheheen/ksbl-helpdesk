"""Hybrid retriever for the KSBL helpdesk.

Three ranked signals are fused with Reciprocal Rank Fusion (RRF):
  1. BM25 keyword search over title + category + text, with a small KSBL glossary for query expansion
     ("BSCS" -> "computer science", "tuition" -> "fee", "timings" -> "office hours" ...).
  2. Dense search with Gemini embeddings (cosine similarity), when the embedding index exists.
  3. Intent routing: questions about fees, scholarships, deadlines, contact details or the academic calendar
     always get a candidate from the official page that owns that topic.
The best hits are then widened with the following chunk of the same page, so answers that straddle a chunk
boundary are not cut in half.
"""
import json
import logging
import math
import re
from collections import Counter
from functools import lru_cache
import numpy as np

from ..core.config import INDEX_DIR, GEMINI_API_KEY, TOP_K, EMBED_MODEL

log = logging.getLogger("helpdesk.retriever")

STOP = set("a an the of to in on for and or is are was were be been do does did how what when where which who whom "
           "i me my we our you your it its at by with from as can could would should will shall may about this that these "
           "those there their they them if so than then also any all has have had not no".split())


def stem(w):
    """Very light stemmer so 'fees'/'fee', 'scholarships'/'scholarship', 'programs'/'program' match."""
    if len(w) > 4 and w.endswith("ies"): return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"): return w[:-1]
    if len(w) > 5 and w.endswith("ing"): return w[:-3]
    return w


def tok(s):
    return [stem(w) for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in STOP]


# KSBL glossary: abbreviations and the words students use -> the words the official pages use.
GLOSSARY = [
    (r"\bbscs\b", "bs computer science"),
    (r"\bbsai\b", "bs artificial intelligence"),
    (r"\bbsaf\b|\bbs ?a ?& ?f\b", "bs accounting and finance"),
    (r"\bbsme\b|\bbsm ?& ?e\b", "bs management and entrepreneurship"),
    (r"\bmsba\b|\bms ?ba\b", "ms business analytics"),
    (r"\bemba\b|\bmeba\b", "executive mba meba"),
    (r"\bcs\b", "computer science"),
    (r"\bai\b", "artificial intelligence"),
    (r"\b(tuition|cost|costs|charges|price|expense|expenses|kitni fee|fees?)\b", "fee fees tuition per credit hour"),
    (r"\b(timings?|opening hours|working hours)\b", "office hours"),
    (r"\b(phone|number|call|email|e-mail|reach|contact)\b", "contact"),
    (r"\b(where|location|located|address)\b", "address location road"),
    (r"\b(scholarships?|financial aid|aid|discount|waiver|concession)\b", "scholarship financial assistance"),
    (r"\b(deadline|last date|due date)\b", "last date deadline"),
    (r"\b(entry test|entrance test|test|kuat)\b", "admission test kuat"),
    (r"\b(exam|exams|examination|paper|papers)\b", "exam assessment"),
    (r"\b(midterm|mid-term|mids)\b", "mid-term"),
    (r"\b(finals?)\b", "final assessment"),
    (r"\b(undergrad|undergraduate|bachelor|bachelors)\b", "undergraduate bs"),
    (r"\b(postgrad|graduate|masters?)\b", "graduate mba ms"),
    (r"\b(hostel|housing|accommodation|dorm)\b", "housing accommodation"),
    (r"\b(counsel+ing|therapy|psychologist|mental health)\b", "wellness centre counselling"),
    (r"\b(attendance|absent|absence)\b", "attendance"),
    (r"\b(gpa|cgpa)\b", "cgpa gpa"),
]

# Topic -> URL fragments of the page that is the official source for that topic.
INTENTS = [
    (re.compile(r"\b(fee|fees|tuition|cost|charges|price|per credit|payment|pay|bank|installment|refund\w*|housing)\b", re.I),
     ["/mba/fees/"]),
    (re.compile(r"\b(scholarship\w*|financial (aid|assistance)|needs?[- ]based|merit|medal\w*|discount|waiver|grand)\b", re.I),
     ["/mba/financial-assistance/"]),
    (re.compile(r"\b(deadline|last date|admission test|entry test|open house|apply|application|intake|spring 20\d\d|round \d|classes begin)\b", re.I),
     ["/admission-schedule/"]),
    (re.compile(r"\b(kuat|sat|gre|gmat|test scores?|eligib\w*|requirements?)\b", re.I),
     ["/mba/admissions/"]),
    (re.compile(r"\b(contact|phone|email|address|located|location|where is|office hours|timings?|hours)\b", re.I),
     ["/contact-us/"]),
    (re.compile(r"\b(calendar|mid-?terms?|final (exams?|assessments?)|add/?drop|withdraw\w*|commence\w*|fall 20\d\d|orientation)\b", re.I),
     ["Academic-Calendar", "Orientation-Plan"]),
    (re.compile(r"\b(counsel\w*|psycholog\w*|wellness|confidential|mental)\b", re.I),
     ["frequently-asked-questions", "wellness-centre"]),
]


def expand(query):
    """Append glossary words that are not already in the question (repeating a word would over-weight it)."""
    have = set(tok(query))
    extra = [w for pat, rep in GLOSSARY if re.search(pat, query, re.I) for w in rep.split() if stem(w) not in have]
    return query + (" " + " ".join(dict.fromkeys(extra)) if extra else "")


class BM25:
    def __init__(self, docs, k1=1.5, b=0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(d) for d in docs]
        self.len = np.array([len(d) for d in docs], dtype="float32")
        self.avg = self.len.mean() if len(docs) else 1
        df = Counter(w for d in self.tf for w in d)
        n = len(docs)
        self.idf = {w: math.log(1 + (n - c + 0.5) / (c + 0.5)) for w, c in df.items()}
        # inverted index: word -> [(doc, freq)], so scoring only touches documents that contain the word
        self.post = {}
        for i, tf in enumerate(self.tf):
            for w, f in tf.items():
                self.post.setdefault(w, []).append((i, f))

    def scores(self, q):
        s = np.zeros(len(self.tf), dtype="float32")
        for w in set(q):
            idf = self.idf.get(w)
            if idf is None:
                continue
            for i, f in self.post[w]:
                s[i] += idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.len[i] / self.avg))
        return s


@lru_cache(maxsize=512)
def _query_vector(query):
    """Query embeddings are cached: a repeated question costs no API quota."""
    from .embeddings import embed
    return embed([query], task="RETRIEVAL_QUERY")[0]


class Retriever:
    RRF_K = 60
    POOL = 40

    def __init__(self, chunks=None, dense=True, expand_query=True, routing=True, neighbours=True):
        base = chunks if chunks is not None else \
            [json.loads(l) for l in (INDEX_DIR / "chunks.jsonl").read_text(encoding="utf-8").splitlines()]
        self.expand_query, self.routing, self.neighbours = expand_query, routing, neighbours
        emb_file = INDEX_DIR / "embeddings.npy"
        self.emb = np.load(emb_file) if (dense and chunks is None and emb_file.exists()) else None
        meta = INDEX_DIR / "embeddings.model"
        if self.emb is not None and meta.exists() and meta.read_text().strip() != EMBED_MODEL:
            log.warning(f"embeddings.npy was built with {meta.read_text().strip()} but GEMINI_EMBED_MODEL={EMBED_MODEL}: "
                  "dense search disabled until you re-run scripts/ingest.py")
            self.emb = None
        if self.emb is not None and len(self.emb) != len(base):
            log.warning(f"embeddings.npy has {len(self.emb)} rows but there are {len(base)} chunks: re-run scripts/ingest.py")
            self.emb = None
        if chunks is None:      # documents uploaded by admins (Admin > Documents) are searched together with the website
            from .documents import load_extra
            extra, extra_emb = load_extra()
            if extra:
                base = base + extra
                if self.emb is not None:
                    self.emb = np.vstack([self.emb, extra_emb])
        self.chunks = base
        # Title + category are searchable too, so "fee" finds the Fees page.
        self.bm25 = BM25([tok(f"{c['title']} {c['category']} {c['text']}") for c in self.chunks])
        self.pos = {(c["url"], c["chunk_no"]): i for i, c in enumerate(self.chunks)}
        # chunks of each topic's official page, computed once (used by intent routing on every question)
        self.intent_rows = [[i for i, c in enumerate(self.chunks) if any(f.lower() in c["url"].lower() for f in frags)]
                            for _, frags in INTENTS]
        self.dense_ok = self.emb is not None and bool(GEMINI_API_KEY)

    PROGRAM_PAGES = ["bs-accounting-and-finance/", "bs-artificial-intelligence/", "bs-computer-science/", "ksbl.edu.pk/mba/",
                     "ms-business-analytics/", "specialization-program/", "ksbl.edu.pk/executive-education/"]
    LIST_Q = re.compile(r"\b(program|programme|degree|major|course)s?\b", re.I)
    # Only real "list the programs" questions: "which (undergraduate) programs...", "list all degrees", "programs offered".
    # (Generic words like "what" are not enough: "What CGPA do I need to graduate from a program?" is not a list question.)
    LIST_INTENT = re.compile(r"\b(list|all|offer|offers|offered|offering|available|options?)\b|"
                             r"\b(which|what|kaun ?se|konse)\s+(\w+\s+){0,2}(programs?|programmes?|degrees?|majors?)\b", re.I)
    SPECIFIC = re.compile(r"\b(bsai|bscs|mba|emba|artificial|computer science|accounting|finance|analytics|executive|specialization|fee|fees|admission|scholarship)\b", re.I)

    def is_program_list(self, query):
        return bool(self.LIST_Q.search(query) and self.LIST_INTENT.search(query) and not self.SPECIFIC.search(query))

    def program_overview(self):
        """Opening passage of every degree-program page, so 'list all programs' questions see all of them."""
        out = []
        for frag in self.PROGRAM_PAGES:
            rows = [c for c in self.chunks if c["url"].endswith(frag)]
            if rows:
                out.append(dict(min(rows, key=lambda c: c["chunk_no"]), score=1.0, bm25=0.0, dense=0.0))
        return out

    # ---- the three signals -------------------------------------------------------------------------------
    def _bm25_rank(self, query):
        q = tok(expand(query) if self.expand_query else query)
        bm = self.bm25.scores(q) if q else np.zeros(len(self.chunks), dtype="float32")
        return bm, {int(i): r for r, i in enumerate(np.argsort(-bm)[:self.POOL]) if bm[i] > 0}

    def _dense_rank(self, query):
        if not self.dense_ok:
            return {}, {}
        try:
            sims = self.emb @ _query_vector(query.strip().lower())
        except Exception as e:
            log.warning("dense retrieval unavailable, BM25 only: %s", str(e)[:100])
            return {}, {}
        top = np.argsort(-sims)[:self.POOL]
        return {int(i): r for r, i in enumerate(top)}, {int(i): float(sims[i]) for i in top}

    def _routed_rank(self, query, bm):
        """For each topic the question is about, the best-matching chunks of that topic's official page."""
        if not self.routing:
            return {}
        cand = []
        for (pat, _), rows in zip(INTENTS, self.intent_rows):
            if pat.search(query):
                cand += sorted(rows, key=lambda i: -bm[i])[:2]
        return {i: r for r, i in enumerate(dict.fromkeys(cand))}

    # ---- search --------------------------------------------------------------------------------------------
    def search(self, query, k=TOP_K):
        bm, rank_bm = self._bm25_rank(query)
        rank_dn, dense_sc = self._dense_rank(query)
        rank_rt = self._routed_rank(query, bm)
        fused = {}
        for ranks in (rank_bm, rank_dn, rank_rt):
            for i, r in ranks.items():
                fused[i] = fused.get(i, 0.0) + 1 / (self.RRF_K + r)
        top = sorted(fused, key=fused.get, reverse=True)[:k]
        chosen = set(top)
        out = []
        for rank, i in enumerate(top):
            c = dict(self.chunks[i])
            # widen the strongest hits with the next chunk of the same page (if it is not already a hit)
            if self.neighbours and rank < 3:
                j = self.pos.get((c["url"], c["chunk_no"] + 1))
                if j is not None and j not in chosen:
                    c["text"] = c["text"] + "\n" + self.chunks[j]["text"]
                    chosen.add(j)
            c.update(score=round(fused[i], 5), bm25=round(float(bm[i]), 2), dense=round(dense_sc.get(i, 0.0), 3))
            out.append(c)
        return out

    def retrieve(self, query, k=TOP_K):
        """What the app sends to the LLM: hybrid search, plus every program page for 'which programs' questions
        (no single page lists all programs)."""
        passages = self.search(query, k)
        if self.is_program_list(query):
            ov = self.program_overview()
            seen = {p["url"] for p in ov}
            passages = ov + [p for p in passages if p["url"] not in seen][: max(0, 9 - len(ov))]
        return passages
