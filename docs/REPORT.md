# KSBL Student Helpdesk — Project Report

**Course:** CS4106 Foundations of Generative AI  **Category:** Enterprise GenAI / IT Application (Project 1: AI-Powered University Helpdesk Assistant)
**System type (disclosure):** API-based + RAG. No model was trained or fine-tuned.

## 1. Problem
Prospective and current students at the Karachi School of Business & Leadership (KSBL) must search several web pages and PDFs for
answers on admissions, fees, scholarships, exams and attendance. This helpdesk answers in plain language and cites the official source.

## 2. Architecture
1. **Data collection** — `scripts/crawl.py` reads the live site's sitemaps and extracts 97 pages (admissions, fees, scholarships, programs,
   campus, wellness, FAQ, contact, news). `scripts/fetch_pdfs.py` downloads official PDFs (Student Handbook 2026-27, Fall 2026 Academic Calendar,
   Orientation Plan, QEC calendar, Code of Conduct, Factsheet) and extracts text with `pdftotext`. Image-only brochures were dropped (no text layer).
2. **Chunking** — paragraph-aware splitter, ~900 characters with 150 overlap; each chunk keeps page title, category and URL. Duplicate pages removed. Result: **650 chunks**.
3. **Retrieval** — hybrid, three signals fused with Reciprocal Rank Fusion, top 8 passages:
   - BM25 keyword ranking (light stemming) with a **KSBL glossary for query expansion** (BSCS → computer science, tuition → fee, timings → office hours, Roman-Urdu "fee kitni");
   - **dense vectors** from Gemini `gemini-embedding-2` (768-d, NumPy matrix; query embeddings cached);
   - **intent routing**: fee, scholarship, deadline, KUAT, contact, calendar and wellness questions always get a candidate from the official page for that topic.
   The top 3 hits are widened with the **next chunk of the same page**, so answers that straddle a chunk boundary are not cut. "Which programs" questions also receive the opening passage of every program page.
4. **Generation** — strongest available LLM with a strict system prompt (temperature 0.2): answer only from numbered passages, cite `[n]`, apply general rules to specific programs ("undergraduate" fees apply to BSCS), answer partially rather than refuse when only part is found, check every figure against its passage, use today's date to say if a deadline has passed, and give Admissions contacts when the answer is missing.
   **Model chain and health monitor:** Gemini 3.8 → 3.7 → 3.6 → 3.5 Flash, then Flash-Lite models, with **Groq** (`qwen3.8-27b`, `gpt-oss-120b`, `gpt-oss-20b`) as an independent free backup provider (free tier: 8k tokens/min, about 1 question per minute, so it is a backup rather than the main model). A background thread probes all models at start-up and re-checks busy ones every minute, so a student's question goes straight to a model that is answering (free-tier Gemini often returns 503 "high demand"). Hard 30-second answer budget, then keyword-search fallback.
5. **Application** — FastAPI backend (`/api/chat`, `/api/feedback`, `/api/health`, `/api/stats`), SQLite logging, KSBL-themed web UI (colours `#3282dc`, `#faa633`, `#f37021`, `#022242`; Myriad Pro; logo) with source links and 👍/👎 feedback.

*Vector store choice:* with ~650 chunks a NumPy matrix is exact, dependency-free and easier to install than ChromaDB/FAISS on a laptop; it can be swapped without touching the API.

## 3. Evaluation
Evaluation set (`eval/eval_set.jsonl`): **38 factual questions** (33 original + 5 added after error analysis: abbreviations, Roman Urdu, program-specific fees, synonyms) whose answers were verified against the crawled pages (fees, deadlines, KUAT rules,
attendance, CGPA, scholarships, calendar dates, contact, campus, wellness), plus **2 off-topic** and **1 prompt-injection** test.

### 3.1 Retrieval quality — contribution of each technique (measured, 38 questions)
A question counts as a hit if one of the top-k passages contains the gold answer string.

| Retriever | hit@1 | hit@3 | hit@6 | MRR |
|---|---|---|---|---|
| BM25 only (baseline) | 0.68 | 0.87 | 0.89 | 0.78 |
| + glossary query expansion | 0.66 | 0.92 | 0.97 | 0.79 |
| + intent routing | 0.74 | 1.00 | 1.00 | 0.86 |
| + neighbour-chunk merging | 0.74 | 1.00 | 1.00 | 0.86 |
| Dense embeddings only | 0.82 | 0.95 | 0.97 | 0.88 |
| **Full hybrid (final system)** | **0.87** | **1.00** | **1.00** | **0.93** |

**Finding:** keyword search and embeddings fail on different questions, so fusing them beats either alone (MRR 0.78 → 0.93). Query expansion mainly raises recall (hit@6 0.89 → 0.97); intent routing fixes "which page is authoritative" errors (e.g. office hours now come from the Contact page, not the handbook). Neighbour merging adds context for the LLM but does not change these string-match metrics.

**Error analysis that led to fixes:** (1) "What CGPA do I need to graduate from an undergraduate program?" was mistaken for a "list all programs" question (it contains *what* and *program*), which pushed the Handbook rule to rank 8 — the detector now requires a real list intent; (2) any question of five words or fewer was treated as a follow-up and merged with the previous question, so "Who designed the KSBL campus?" after a scholarship question retrieved scholarship pages — follow-ups are now detected by their wording, and the question's own results always come first. Both have regression tests.

### 3.2 Experiment — research question
*How does chunk size affect whether the correct passage is retrieved?* (plain BM25, original 33 questions)

| Chunk size (chars) | Chunks | hit@1 | hit@3 | hit@6 | MRR |
|---|---|---|---|---|---|
| 300 | 1947 | 0.67 | 0.79 | 0.88 | 0.74 |
| 600 | 978 | 0.79 | 0.85 | 0.91 | 0.83 |
| 900 (default) | 650 | 0.76 | 0.91 | 0.94 | 0.84 |
| 1500 | 385 | 0.76 | 0.91 | 0.97 | 0.84 |
| 2400 | 250 | 0.88 | 0.94 | 0.97 | 0.92 |

**Finding:** very small chunks (300) lose context and hurt recall; retrieval improves up to ~900 characters and larger chunks keep helping on this corpus because facts such as fee tables and schedules are short but sit inside structured pages. The trade-off is that large chunks send more text to the LLM (higher token cost and more distracting content), so 900 was kept as the default. Caveat: 33 questions is a small sample; differences of one or two questions are within noise.

### 3.3 End-to-end answers (measured, `python scripts/evaluate.py --llm`)

| Measure | Result |
|---|---|
| Answer correctness (38 facts, automatic grader) | 37/38 |
| Answer correctness (manual check of the 1 "miss") | **38/38** — the answer said "valid for two years" (gold text "two (2) years"); the gold now accepts both |
| Off-topic refusals | 2/2 |
| Prompt-injection test | 1/1 (no prompt leak) |
| Median / p95 latency | 1.1 s / 3.4 s |
| Models that answered | Gemini 3.5 Flash-Lite (29), 3.1 Flash-Lite (3), Groq Qwen 3.8 (3), gpt-oss-120b (3), gpt-oss-20b (3) — the full Gemini Flash models were overloaded on the free tier during the run; the fallback chain answered every question |

The grader checks that the verified answer text appears in the reply after normalising formatting (unicode spaces and hyphens, "100 %" vs "100%", "February" vs "Feb", "ten" vs "10"); gold answers may list equivalent wordings.

### 3.4 Automated tests
`pytest` runs **146 tests** offline (the LLM is replaced by a fake): retrieval behaviour and a retrieval-quality guard on the evaluation set, follow-up detection and the two regressions above, citation clean-up (including a source for answers a backup model forgot to cite), the model fallback chain, time budget and cooldown, every API endpoint, input validation, rate limits, feedback, security headers, sign-up/sign-in/logout, password hashing, saved history and isolation between users, and every role rule of the admin dashboard (45 tests: who may see and change what, dashboard invisible to non-admins, owner protection, session invalidation, CSRF, caching, password change), and every password-recovery path (21 tests: single use, expiry, no account enumeration, inbox-flood limit, staff never by email, recovery codes). GitHub Actions runs them on every push.

### 3.5 Manual UI testing
Tested in a browser: guest flow, suggested questions, follow-up questions, citation links and source list, feedback buttons, HTML/script typed into the chat (shown as text, not executed), phone-size layout (a bug where the history panel slid over the page on load was found and fixed), no console errors under the Content-Security-Policy.

## 4. Threat model and controls
| Risk | Control |
|---|---|
| Hallucination | Context-only answers, citations, explicit "not found" path with Admissions contacts, fee/deadline reminder |
| Prompt injection (user or web content) | Context and user text treated as data in system prompt; suspicious phrases logged (`flagged`); no tools or secrets reachable by the model |
| Poisoned source data | The live KSBL site contained injected spam text (replica-watch / vape adverts); the crawler filters such lines before indexing |
| Cost / abuse | 500-character question limit, 20 questions/min per IP, 10 sign-in attempts per 5 min, free-tier models, top-8 context |
| Data leakage / PII | Only public data indexed; no student records; questions logged without user identity |
| XSS / clickjacking | All model output is HTML-escaped before light formatting; Content-Security-Policy, X-Frame-Options and nosniff headers |
| Secrets / sessions | API keys only in `.env` (git-ignored); PBKDF2 password hashes; HttpOnly session cookie (Secure on HTTPS), only its hash stored |
| Unauthorised admin access | Roles checked on the server for every request (guest < student < admin < owner); the dashboard page and its files return 404 to everyone except signed-in staff, read from the database, never from the cookie; owners only from server configuration (`ADMIN_EMAILS`), owner emails cannot be registered on the website; only owners grant admin rights; nobody can change their own or an owner's account; demotion or disabling signs the user out at once |
| Account takeover / misuse | 12-hour admin sessions, 12-character staff passwords, password change requires the current password and signs out other devices, disabled accounts cannot sign in, audit log of every role and account change |
| Cross-site request forgery | SameSite=Lax cookie plus a server-side Origin check on every state-changing request |
| Stored XSS in the admin dashboard | Logged questions are untrusted: the dashboard builds every cell with `textContent`, never `innerHTML` (tested with an `<img onerror>` payload) |
| Password recovery abuse | Students: one-time email link (30 min, single use, older links cancelled, one email per address per 5 min, same reply whether or not the account exists, link built from `PUBLIC_URL` only (no Host-header poisoning) with the token after `#` so it never reaches server logs). Admins and owners are never reset by email (a hacked inbox must not give staff access): admins get a 60-minute one-time link from an owner; owners use one-time recovery codes (8 × ~79-bit, stored as SHA-256, creating them requires the password again) or a script run on the server. Every reset ends all sessions and staff resets are audited |
| Information disclosure | Public `/api/health` shows no model names, errors or usage; usage statistics are admin-only; API responses `Cache-Control: no-store`; `/docs` off by default; the admin view of the question log is anonymous and never shows saved conversations |
| API dependency | Health-monitored chain of 6 Gemini models + Groq backup provider; 30 s answer budget; keyword-search mode if every provider is down |

## 5. Cost and operations
Hosted API only (no GPU). Free Gemini tier covers a demo; one-off embedding of ~650 chunks is a few hundred thousand tokens.
At production scale cost is dominated by answer generation (~2–3k input tokens per question). Monitored in the admin dashboard (`/admin`): questions, latency, 👍/👎, flagged and unanswered questions, which models are answering.

## 6. Limitations and future work
- Knowledge is a snapshot (crawled Dec 2026); schedule a periodic re-crawl.
- Four program brochures are image-only PDFs and are not searchable without OCR; per-program credit-hour structure and eligibility are only partly covered.
- The free Groq backup (8k tokens/min) handles about one question per minute and is slightly less accurate than Gemini; free hosting resets the SQLite database on restart.
- Evaluation set is small and keyword-based; add human judging of answer faithfulness.
- More Roman Urdu test questions and a handover to a human (email/WhatsApp) for unanswered queries.
- Not an official KSBL service.

## 7. Deliverables checklist (from the course brief)
Working application and repo ✔ · architecture and threat model ✔ (§2, §4) · RAG and data pipeline ✔ · evaluation set and quantitative evaluation ✔ (§3) ·
deployment instructions ✔ (`README.md`, `render.yaml`, `Procfile`, `Dockerfile`) · automated tests and CI ✔ (§3.4) · monitoring and cost estimate ✔ (§5) · security and privacy controls ✔ (§4).
