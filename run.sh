#!/usr/bin/env bash
# One-command setup + start.   ./run.sh
set -e
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
source .venv/bin/activate
pip install -q -r requirements.txt
[ -f .env ] || { cp .env.example .env; echo "Created .env - paste your free Gemini key into it (https://aistudio.google.com/apikey), then re-run."; }
[ -f data/index/embeddings.npy ] || python scripts/ingest.py
echo "Open http://localhost:8000"
uvicorn app.main:app --port 8000
