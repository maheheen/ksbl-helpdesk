"""Talking to the language models: the provider chain (Gemini, then Groq), health checks, cooldowns and
the time budget. What the model is told lives in prompts.py."""
import logging
import re
import time

from ..core.config import (GEMINI_API_KEY, GEMINI_MODEL, FALLBACK_MODELS, GROQ_API_KEY, GROQ_MODELS, OPENAI_API_KEY,
                           OPENAI_MODEL, MODEL_COOLDOWN_S, LLM_TIMEOUT_S, ANSWER_BUDGET_S)
from .embeddings import client
from .prompts import SYSTEM, build_prompt, clean_answer

log = logging.getLogger("helpdesk.llm")

LAST_ERROR = None  # shown by /api/health so a broken key/quota is easy to diagnose



# ---- model chain ----------------------------------------------------------------------------------------
# Strongest first. Gemini is the main provider; Groq (optional GROQ_API_KEY) is an independent backup, so a
# Gemini outage (free-tier 503 "high demand") does not take the helpdesk down.
_G_STRONG = [m for m in dict.fromkeys([GEMINI_MODEL, *FALLBACK_MODELS]) if "lite" not in m]
_G_LITE = [m for m in dict.fromkeys([GEMINI_MODEL, *FALLBACK_MODELS]) if "lite" in m]
_Q = [f"groq:{m}" for m in GROQ_MODELS]
# Order: free Gemini -> free Groq (8k tokens/min, about 1 question/min) -> paid OpenAI as the last resort.
CHAIN = (([*_G_STRONG, *_G_LITE] if GEMINI_API_KEY else [])
         + (_Q if GROQ_API_KEY else [])
         + ([f"openai:{OPENAI_MODEL}"] if OPENAI_API_KEY and OPENAI_MODEL else []))

_cooldown = {}   # model -> time until which it is skipped (overloaded / over quota / retired / timing out)
GROQ_URL = "https://api.groq.com/openai/v1"


def _models():
    now = time.time()
    ready = [m for m in CHAIN if _cooldown.get(m, 0) <= now]
    return ready or CHAIN          # if everything is cooling down, try them all anyway


def model_status():
    now = time.time()
    return {m: ("available" if _cooldown.get(m, 0) <= now else f"busy, retry in {int(_cooldown[m] - now)}s") for m in CHAIN}


def _call(model, system, prompt, max_tokens=2500, timeout_s=LLM_TIMEOUT_S):
    """One request to one model. Returns the answer text (raises on any error)."""
    if model.startswith(("groq:", "openai:")):
        import requests
        provider, name = model.split(":", 1)
        url, key = (GROQ_URL, GROQ_API_KEY) if provider == "groq" else ("https://api.openai.com/v1", OPENAI_API_KEY)
        body = {"model": name, "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
        if provider == "groq":     # Groq counts max_tokens against its 8k tokens/min free limit: keep it small
            body.update(temperature=0.2, max_tokens=min(max_tokens, 900))
        else:                      # newer OpenAI models take max_completion_tokens (and only the default temperature)
            body.update(max_completion_tokens=max(max_tokens, 4000))
        r = requests.post(f"{url}/chat/completions", timeout=timeout_s,
                          headers={"Authorization": f"Bearer {key}"}, json=body)
        if r.status_code != 200:
            raise RuntimeError(f"{provider} {r.status_code}: {r.text[:200]}")
        text = r.json()["choices"][0]["message"].get("content") or ""
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)   # reasoning models (Qwen) may include this
        return re.sub(r"【(\d+)[^】]*】", r"[\1]", text).strip()  # gpt-oss writes 【1】: make it [1]
    from google.genai import types
    r = client().models.generate_content(
        model=model, contents=prompt,
        config=types.GenerateContentConfig(system_instruction=system, temperature=0.2, max_output_tokens=max_tokens,
                                           http_options=types.HttpOptions(timeout=timeout_s * 1000)))
    return (r.text or "").strip()


def _probe(model):
    """One tiny request to see whether a model is answering right now."""
    try:
        ok = bool(_call(model, "You are a health check.", "Reply with the single word: ok", max_tokens=200, timeout_s=10))
    except Exception:
        ok = False
    if ok:
        _cooldown.pop(model, None)
    else:
        _cooldown[model] = time.time() + MODEL_COOLDOWN_S
    return ok


def _drop_retired_groq_models():
    """Groq retires models from time to time: keep only the ones its API lists as active."""
    global CHAIN
    try:
        import requests
        r = requests.get(f"{GROQ_URL}/models", headers={"Authorization": f"Bearer {GROQ_API_KEY}"}, timeout=10)
        live = {m["id"] for m in r.json().get("data", []) if m.get("active", True)}
        if live:
            CHAIN = [m for m in CHAIN if not m.startswith("groq:") or m[5:] in live]
    except Exception as e:
        log.warning("could not list Groq models: %s", str(e)[:100])


def _health_loop():
    """Background thread: check every model at start-up, then re-check busy ones every minute.
    Students therefore never wait for an overloaded model to time out."""
    from concurrent.futures import ThreadPoolExecutor
    if GROQ_API_KEY:
        _drop_retired_groq_models()
    with ThreadPoolExecutor(max(1, len(CHAIN))) as pool:     # all models at once: about 10 s in total
        list(pool.map(_probe, list(CHAIN)))
    log.info("LLM models: %s", model_status())
    while True:
        time.sleep(60)
        now = time.time()
        for m in list(CHAIN):
            if m in _cooldown and _cooldown[m] <= now:
                _probe(m)


def start_health_monitor():
    if CHAIN:
        import threading
        for m in CHAIN:            # "not checked yet" until the start-up probe says otherwise
            _cooldown[m] = time.time() + MODEL_COOLDOWN_S
        threading.Thread(target=_health_loop, daemon=True, name="llm-health").start()


def generate(question, history, passages):
    """Ask the strongest available model; fall back down the chain on overload, quota, retirement or timeout."""
    global LAST_ERROR
    prompt = build_prompt(question, history, passages)
    last, tried, t0 = None, [], time.time()
    first = _models()
    for model in first + [m for m in CHAIN if m not in first]:     # healthy models first, then the rest
        if tried and time.time() - t0 > ANSWER_BUDGET_S:          # never keep a student waiting for minutes
            break
        tried.append(model)
        try:
            text = clean_answer(_call(model, SYSTEM, prompt))
            if text:
                LAST_ERROR = None
                _cooldown.pop(model, None)
                return text, model
        except Exception as e:
            last = e
            _cooldown[model] = time.time() + MODEL_COOLDOWN_S
            log.warning("LLM %s failed: %s", model, str(e)[:100])
    LAST_ERROR = str(last)[:400]
    raise RuntimeError(f"LLM unavailable ({len(tried)} models tried): {str(last)[:120]}")
