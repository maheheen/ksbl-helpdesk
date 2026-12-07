"""Gemini embeddings, paced for the free tier (≈30k tokens/min) with retry/backoff."""
import logging
import re
import time

import numpy as np

from ..core.config import GEMINI_API_KEY, EMBED_MODEL, EMBED_DIM

log = logging.getLogger("helpdesk.embeddings")

_client = None


def client():
    global _client
    if _client is None:
        from google import genai
        _client = genai.Client(api_key=GEMINI_API_KEY)
    return _client


def _norm(m):
    m = np.asarray(m, dtype="float32")
    return m / (np.linalg.norm(m, axis=-1, keepdims=True) + 1e-9)


def embed(texts, task="RETRIEVAL_DOCUMENT", batch=20, pause=10, retries=6):
    """Embed texts in small batches. `pause` seconds between batches keeps us under the free-tier limit."""
    from google.genai import types
    vecs = []
    for i in range(0, len(texts), batch):
        part = texts[i:i + batch]
        for attempt in range(retries):
            try:
                # one Content per text: gemini-embedding-2 would otherwise merge a plain list into ONE vector
                r = client().models.embed_content(
                    model=EMBED_MODEL, contents=[types.Content(parts=[types.Part(text=t)]) for t in part],
                    config=types.EmbedContentConfig(task_type=task, output_dimensionality=EMBED_DIM))
                if len(r.embeddings) != len(part):
                    raise RuntimeError(f"expected {len(part)} embeddings, got {len(r.embeddings)}")
                vecs += [e.values for e in r.embeddings]
                break
            except Exception as e:
                msg = str(e)
                m = re.search(r"retry in ([\d.]+)s", msg, re.I)
                wait = int(float(m.group(1))) + 2 if m else 30 * (attempt + 1)
                log.warning("rate limit / error, waiting %ss (attempt %d/%d): %s", wait, attempt + 1, retries, msg[:80])
                time.sleep(wait)
        else:
            raise RuntimeError("Embedding quota exhausted")
        if len(texts) > batch:
            time.sleep(pause)
    return _norm(vecs)
