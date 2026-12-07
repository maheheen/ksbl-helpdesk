# KSBL Student Helpdesk — RAG chatbot

An AI helpdesk for the **Karachi School of Business & Leadership (KSBL)**. Students ask about admissions, fees,
scholarships, programs, exams, attendance and campus life; the bot answers **only from KSBL's own published
material** and cites its sources. English and Roman Urdu both work.

CS4106 Foundations of Generative AI — Enterprise GenAI application, Project 1 "AI-Powered University Helpdesk
Assistant" (**API-based + RAG**; no model was trained).

> New to the project? Read **[docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md)** — the whole system explained in plain words.
> Results and evaluation are in **[docs/REPORT.md](docs/REPORT.md)**.

## Features
- Answers grounded in 99 KSBL documents: 92 web pages + 7 official PDFs (Student Handbook, Academic Calendar, fees, scholarships …)
- Hybrid search: keywords (BM25) + meaning (Gemini embeddings) + topic routing + KSBL glossary (BSCS, KUAT, Roman Urdu)
- Every answer cites its sources; "not found" answers say so and give the Admissions contacts
- Understands follow-ups ("and for BSAI?") without mixing up new questions
- Health-monitored model chain: 6 Gemini models, then Groq as a free backup; keyword answers if every API is down
- Admin dashboard with roles (student, admin, owner): unanswered questions, 👎 answers, model health, users, audit log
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
| `COOKIE_SECURE` | no | auto | HTTPS-only login cookie; on by itself when `PUBLIC_URL` starts with `https://` |
| `TRUSTED_PROXY_HOPS` | no | `0` | Set to `1` behind a hosting proxy (Render, Railway) so rate limits see the real visitor |
| `ADMIN_EMAILS` | no | – | Owner email(s) for the admin dashboard at `/admin`; owners can make other admins |
| `ADMIN_INITIAL_PASSWORD` | no | – | 12+ characters; creates the owner accounts at start-up (change it in the dashboard) |
| `API_DOCS` | no | `0` | `1` turns on the interactive API docs at `/docs` |
| `PUBLIC_URL` | for resets | `http://localhost:8000` | The site's real address; password-reset links are built only from this |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | for resets | – | Mail server for student reset emails (e.g. Gmail + app password). Empty: links go to the server log |
| `HELPDESK_DB` | no | `data/helpdesk.db` | SQLite file for logs, accounts and saved chats |
| `RATE_LIMIT_PER_MIN` | no | `20` | Questions per minute per visitor |
| `LOG_LEVEL` | no | `INFO` | `DEBUG`, `INFO`, `WARNING` … |

\* At least one of `GEMINI_API_KEY` / `GROQ_API_KEY` is needed for AI answers.

## Tests

```bash
pip install -r requirements-dev.txt
pytest -q                                   # 146 automated tests, offline (the LLM is faked)
python scripts/evaluate.py --ablate         # retrieval accuracy + experiments (no key needed)
python scripts/evaluate.py --llm            # 41 real questions end-to-end (needs a key)
```
GitHub Actions runs `pytest` on every push (`.github/workflows/tests.yml`).

## Deploy

**Render (free, no Docker needed)** — push this folder to GitHub, then on <https://render.com> choose
*New → Blueprint* and pick the repository. `render.yaml` sets everything up; add `GEMINI_API_KEY` and
`GROQ_API_KEY` in the service's *Environment* tab, plus `ADMIN_EMAILS` and `ADMIN_INITIAL_PASSWORD` for the admin
dashboard. Health check: `/api/health`.

**Other hosts** — `Procfile` (Railway, Heroku-style) and `Dockerfile` (Fly.io, Hugging Face Spaces, any VPS) are included.
Start command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`, with `TRUSTED_PROXY_HOPS=1`. (Do not use `--forwarded-allow-ips="*"`: it trusts the left-most X-Forwarded-For entry, which any visitor can fake to skip rate limits.)

> On free hosting the disk is temporary: the SQLite database (accounts, saved chats, logs) is reset when the
> service restarts. For permanent storage attach a disk and point `HELPDESK_DB` at it.

## Project layout

```
ksbl-helpdesk/
├── app/                      the Python backend (three layers, each only uses the ones below it)
│   ├── main.py               entry point: creates the FastAPI app, middleware, serves the UI
│   ├── schemas.py            request bodies (validated by Pydantic)
│   ├── api/                  1. HTTP layer: thin routes, no business logic
│   │   ├── chat.py           POST /api/chat, POST /api/feedback
│   │   ├── auth.py           sign up / log in / log out, password change, roles, saved conversations
│   │   ├── admin.py          admin dashboard API: monitoring, users, roles, audit log, recovery tools
│   │   ├── recovery.py       forgot password: email link, owner-issued admin link, owner recovery codes
│   │   └── monitoring.py     GET /api/health (public "is it up?" check)
│   ├── rag/                  2. the RAG engine: no web code, usable from scripts and tests
│   │   ├── pipeline.py       question -> passages -> answer -> cited sources
│   │   ├── retriever.py      hybrid search: BM25 + embeddings + routing + glossary, fused with RRF
│   │   ├── prompts.py        system prompt (12 rules), prompt builder, answer clean-up
│   │   ├── llm.py            model chain Gemini -> Groq, health monitor, cooldowns, time budget
│   │   ├── embeddings.py     Gemini embeddings (batched, rate-limit aware)
│   │   └── chunking.py       loads pages/PDFs, splits into ~900-character chunks
│   └── core/                 3. infrastructure shared by everything
│       ├── config.py         every setting, read from .env / environment
│       ├── db.py             SQLite: question log, users, sessions, conversations
│       ├── security.py       rate limiter, security headers, cross-site check, client IP
│       └── mailer.py         sends reset emails over SMTP
├── static/                   public web UI (HTML, CSS, JS, fonts, images; KSBL theme)
├── admin_ui/                 admin dashboard page: served only to signed-in admins (404 for everyone else)
├── scripts/                  offline tools: crawl.py, fetch_pdfs.py, ingest.py, evaluate.py, check_gemini.py,
│                             reset_owner_password.py (last-resort owner reset, run on the server)
├── data/
│   ├── pages/, pdf_text/     the crawled source text (knowledge base)
│   └── index/                the search index: chunks.jsonl, embeddings.npy
├── eval/                     evaluation questions and results
├── tests/                    pytest suite (offline, LLM faked)
├── docs/                     HOW_IT_WORKS.md (plain-words guide), REPORT.md (project report)
├── pyproject.toml            project metadata and pytest settings
├── requirements*.txt         pinned dependencies (app / dev)
└── render.yaml, Procfile, Dockerfile   deployment
```

Refresh the knowledge base: `python scripts/crawl.py && python scripts/fetch_pdfs.py && python scripts/ingest.py`.

*Student project, not an official KSBL service. Always confirm fees, dates and policies with the KSBL Admissions office.*
