"""Build the search index: chunk the corpus, embed with Gemini, save to data/index/.

Run:  python scripts/ingest.py            (BM25 + embeddings; needs GEMINI_API_KEY)
      python scripts/ingest.py --no-embed (keyword-only index, no key needed)

Embedding is RESUMABLE: progress is saved after every batch. If the free-tier quota runs out,
wait a few minutes (or until tomorrow) and simply run the same command again.
"""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
from app.rag.chunking import build_chunks
from app.core.config import INDEX_DIR, GEMINI_API_KEY, EMBED_MODEL

BATCH = 20


def main():
    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    chunks = build_chunks()
    (INDEX_DIR / "chunks.jsonl").write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in chunks), encoding="utf-8")
    from collections import Counter
    print(f"{len(chunks)} chunks | by category:", dict(Counter(c['category'] for c in chunks)))
    if "--no-embed" in sys.argv or not GEMINI_API_KEY:
        print("Skipping embeddings (no key or --no-embed). Keyword search will be used.")
        return

    from app.rag.embeddings import embed
    texts = [f"{c['title']} ({c['category']})\n{c['text']}" for c in chunks]
    partial = INDEX_DIR / "emb_partial.npy"
    pmeta = INDEX_DIR / "emb_partial.model"
    done = np.load(partial) if partial.exists() else np.zeros((0, 768), dtype="float32")
    if len(done) and (not pmeta.exists() or pmeta.read_text().strip() != EMBED_MODEL):
        print("Saved progress was made with a different embedding model: starting again.")
        done = done[:0]
    pmeta.write_text(EMBED_MODEL)
    if len(done) > len(texts): done = done[:0]
    print(f"Embedding {len(texts)} chunks ({len(done)} already done). Free tier is slow: about 6-8 minutes in total.", flush=True)
    try:
        for i in range(len(done), len(texts), BATCH):
            v = embed(texts[i:i + BATCH], batch=BATCH)
            done = np.vstack([done, v])
            np.save(partial, done)
            print(f"  {len(done)}/{len(texts)}", flush=True)
    except Exception as e:
        print(f"\nStopped at {len(done)}/{len(texts)}: {str(e)[:100]}")
        print("Progress is saved. Wait a few minutes (or until tomorrow if the daily quota is used) and run this command again.")
        sys.exit(1)
    np.save(INDEX_DIR / "embeddings.npy", done)
    (INDEX_DIR / "embeddings.model").write_text(EMBED_MODEL)   # the retriever checks queries use the same model
    for f in (partial, pmeta):
        try: f.unlink()
        except OSError: pass
    print("embeddings saved", done.shape)


if __name__ == "__main__":
    main()
