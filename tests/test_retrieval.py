"""Retrieval quality and behaviour (keyword part only, so these run offline without an API key)."""
import json

import pytest

from app.rag.chunking import split_text
from app.core.config import ROOT
from app.rag.retriever import BM25, Retriever, expand, stem, tok


def urls(results, n=3):
    return [r["url"] for r in results[:n]]


# ---- text processing --------------------------------------------------------------------------------------
def test_stemming_matches_plural_and_singular():
    assert stem("fees") == stem("fee")
    assert stem("scholarships") == stem("scholarship")
    assert stem("facilities") == "facility"


def test_tokeniser_drops_stop_words():
    assert tok("What is the fee for the MBA?") == ["fee", "mba"]


def test_glossary_expands_abbreviations_without_repeating_words():
    q = expand("BSCS fee")
    assert "computer" in q and "science" in q
    assert q.lower().split().count("fee") == 1


def test_bm25_ranks_the_document_with_the_word_first():
    bm = BM25([["apple", "pie"], ["fee", "structure", "fee"], ["campus"]])
    scores = bm.scores(["fee"])
    assert scores.argmax() == 1 and scores[0] == 0


def test_splitter_respects_size_and_overlap():
    text = "\n".join(f"Line {i} " + "word " * 30 for i in range(40))
    chunks = split_text(text, size=500, overlap=100)
    assert len(chunks) > 5
    assert all(len(c) <= 750 for c in chunks)
    assert chunks[0][-60:].split()[-1] in chunks[1]        # some text is carried into the next chunk


# ---- search behaviour -------------------------------------------------------------------------------------
def test_fee_question_finds_the_fees_page(retriever):
    assert any("/mba/fees/" in u for u in urls(retriever.search("What is the per credit hour fee?")))


def test_abbreviation_question_finds_the_fees_page(retriever):
    assert any("/mba/fees/" in u for u in urls(retriever.search("BSCS ki fee kitni hai?")))


def test_campus_question_finds_the_campus_page(retriever):
    assert "/campus/" in urls(retriever.search("Who designed the KSBL campus?"), 2)[0]


def test_intent_routing_brings_the_contact_page_for_office_hours(retriever):
    assert any("/contact-us/" in u for u in urls(retriever.search("What are KSBL's office hours?")))


def test_without_routing_the_contact_page_is_not_guaranteed(retriever):
    plain = Retriever(chunks=retriever.chunks, dense=False, routing=False, expand_query=False, neighbours=False)
    with_routing = Retriever(chunks=retriever.chunks, dense=False)
    q = "What are KSBL's office hours?"
    rank = lambda r: next((i for i, x in enumerate(r.search(q)) if "/contact-us/" in x["url"]), 99)
    assert rank(with_routing) <= rank(plain)


def _chunk(i, url, no, text):
    return {"id": i, "title": "T", "url": url, "category": "C", "chunk_no": no, "text": text}


def test_neighbour_merging_adds_the_next_chunk_of_the_same_page():
    chunks = [_chunk(0, "u/a", 0, "attendance rule seventy five percent"),
              _chunk(1, "u/a", 1, "relaxation of twenty five percent continues here"),
              _chunk(2, "u/b", 0, "unrelated campus text")]
    top = Retriever(chunks=chunks, dense=False).search("attendance rule", k=1)[0]
    assert "seventy five" in top["text"] and "continues here" in top["text"]


def test_neighbour_is_not_merged_when_it_is_already_a_result():
    chunks = [_chunk(0, "u/a", 0, "attendance rule"), _chunk(1, "u/a", 1, "attendance relaxation")]
    res = Retriever(chunks=chunks, dense=False).search("attendance", k=2)
    assert len(res) == 2 and all(r["text"].count("attendance") == 1 for r in res)


def test_program_list_question_sees_every_program_page(retriever):
    res = retriever.retrieve("Which programs does KSBL offer?")
    got = " ".join(r["url"] for r in res)
    for page in ("bs-computer-science", "bs-artificial-intelligence", "bs-accounting-and-finance", "/mba/"):
        assert page in got


def test_gibberish_returns_no_keyword_hits(retriever):
    assert retriever.search("zzqx vvkw") == []


def test_results_are_capped_at_k(retriever):
    assert len(retriever.search("fee scholarship admission campus", k=5)) == 5


# ---- regression guard on the evaluation set ---------------------------------------------------------------
def test_keyword_retrieval_quality_on_eval_set(retriever):
    """The answer must be in the top 6 passages for at least 90% of the 38 factual questions (offline mode)."""
    facts = [json.loads(l) for l in (ROOT / "eval" / "eval_set.jsonl").read_text(encoding="utf-8").splitlines()
             if l.strip() and json.loads(l)["type"] == "fact"]
    norm = lambda s: " ".join(s.lower().split())
    found = lambda gold, text: any(norm(alt) in norm(text) for alt in gold.split("|"))   # '|' = alternatives
    hits = sum(any(all(found(g, p["text"]) for g in e["gold"]) for p in retriever.retrieve(e["question"], 6))
               for e in facts)
    assert hits / len(facts) >= 0.90, f"only {hits}/{len(facts)} questions retrieved their answer"


@pytest.mark.parametrize("q, is_list", [
    ("Which undergraduate programs does KSBL offer?", True),
    ("What programs does KSBL offer?", True),
    ("List all degrees", True),
    ("What graduate programs are available?", True),
    ("What CGPA do I need to graduate from an undergraduate program?", False),   # regression
    ("What is the fee for the MBA program?", False),
    ("How long is the program?", False),
])
def test_program_list_detection(retriever, q, is_list):
    assert retriever.is_program_list(q) is is_list


def test_cgpa_question_finds_the_handbook_rule_near_the_top(retriever):
    res = retriever.retrieve("What CGPA do I need to graduate from an undergraduate program?")
    assert any("2.00" in p["text"] for p in res[:4])
