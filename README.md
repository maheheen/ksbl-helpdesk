# KSBL Student Helpdesk — RAG chatbot

An AI helpdesk for the **Karachi School of Business & Leadership (KSBL)**. Students ask about admissions, fees,
scholarships, programs, exams, attendance and campus life; the bot answers **only from KSBL's own published
material** and cites its sources. English and Roman Urdu both work.

CS4106 Foundations of Generative AI — Enterprise GenAI application, Project 1 "AI-Powered University Helpdesk
Assistant" (**API-based + RAG**; no model was trained).

> New to the project? Read **[docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md)** — the whole system explained in plain words.
> Results and evaluation are in **[REPORT.md](REPORT.md)**.

## Features
- Answers grounded in 99 KSBL documents: 92 web pages + 7 official PDFs (Student Handbook, Academic Calendar, fees, scholarships …)
- Hybrid search: keywords (BM25) + meaning (Gemini embeddings) + topic routing + KSBL glossary (BSCS, KUAT, Roman Urdu)
- Every answer cites its sources; "not found" answers say so and give the Admissions contacts
- Understands follow-ups ("and for BSAI?") without mixing up new questions
- Health-monitored model chain: 6 Gemini models, then Groq as a free backup; keyword answers if every API is down
- Accounts (or guest mode), saved chat history, 👍/👎 feedback, light/dark theme, mobile layout, KSBL look and feel
- Safety: prompt-injection rules and logging, rate limits, HTML escaping, security headers, hashed passwords

## Run it locally

You need Python 3.11+ and a free Gemini key (<https://aistudio.google.com/apikey>). A free Groq key
(<https://console.groq.com/keys>) is optional but recommended as a backup.

**Windows (PowerShell)**
```powershell
cd ksbl-helpdesk
copy .env.example .env      # then open .env and paste your keys
.\run.ps1                   # creates .venv, installs, starts the server
```

**macOS / Linux**
```bash
cd ksbl-helpdesk
cp .env.example .env        # then open .env and paste your keys
./run.sh
```

Open <http://localhost:8000>. The search index (`data/index/`) is included, so no embedding step is needed.
Without any API key the app still works in keyword-search mode (it shows the best matching passages with citations).

## Configuration (`.env` or environment variables)

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `GEMINI_API_KEY` | yes* | – | Google AI Studio key: answers and embeddings |
| `GROQ_API_KEY` | no | – | Free backup provider, used when Gemini is overloaded |
| `GEMINI_MODEL` | no | `gemini-3.8-flash` | Preferred model; the app falls back to others automatically |
| `GEMINI_EMBED_MODEL` | no | `gemini-embedding-2` | Must match the model the index was built with |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | no | – | Optional paid last resort (off when empty) |
| `COOKIE_SECURE` | no | `0` | Set to `1` when served over HTTPS (deployment) |
| `HELPDESK_DB` | no | `data/helpdesk.db` | SQLite file for logs, accounts and saved chats |
| `RATE_LIMIT_PER_MIN` | no | `20` | Questions per minute per visitor |
| `LOG_LEVEL` | no | `INFO` | `DEBUG`, `INFO`, `WARNING` … |

\* At least one of `GEMINI_API_KEY` / `GROQ_API_KEY` is needed for AI answers.

## Tests

```bash
pip install -r requirements-dev.txt
pytest -q                                   # 69 automated tests, offline (the LLM is faked)
python scripts/evaluate.py --ablate         # retrieval accuracy + experiments (no key needed)
python scripts/evaluate.py --llm            # 41 real questions end-to-end (needs a key)
```
GitHub Actions runs `pytest` on every push (`.github/workflows/tests.yml`).

## Deploy

**Render (free, no Docker needed)** — push this folder to GitHub, then on <https://render.com> choose
*New → Blueprint* and pick the repository. `render.yaml` sets everything up; add `GEMINI_API_KEY` and
`GROQ_API_KEY` in the service's *Environment* tab. Health check: `/api/health`.

**Other hosts** — `Procfile` (Railway, Heroku-style) and `Dockerfile` (Fly.io, Hugging Face Spaces, any VPS) are included.
Start command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips="*"`.

> On free hosting the disk is temporary: the SQLite database (accounts, saved chats, logs) is reset when the
> service restarts. For permanent storage attach a disk and point `HELPDESK_DB` at it.

## Project layout

| Path | What it does |
|---|---|
| `app/main.py` | FastAPI app: `/api/chat` pipeline, feedback, health, stats, serves the UI |
| `app/retriever.py` | Hybrid search: BM25 + embeddings + intent routing + glossary, fused with RRF |
| `app/llm.py` | System prompt, model chain with health monitor (Gemini → Groq), answer clean-up |
| `app/embeddings.py` | Gemini embeddings (batched, rate-limit aware) |
| `app/chunking.py` | Loads the crawled pages/PDFs and splits them into ~900-character chunks |
| `app/auth.py`, `app/db.py` | Accounts, sessions, saved conversations, question log (SQLite) |
| `app/security.py`, `app/config.py` | Rate limiter, security headers; all settings |
| `scripts/` | `crawl.py`, `fetch_pdfs.py` (collect data), `ingest.py` (build index), `evaluate.py`, `check_gemini.py` |
| `static/` | Web UI (HTML/CSS/JS, KSBL theme) |
| `data/pages`, `data/pdf_text` | The crawled source text; `data/index/` the search index |
| `eval/` | Evaluation questions and results |
| `tests/` | Automated tests |

Refresh the knowledge base: `python scripts/crawl.py && python scripts/fetch_pdfs.py && python scripts/ingest.py`.

*Student project, not an official KSBL service. Always confirm fees, dates and policies with the KSBL Admissions office.*
