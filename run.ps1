# One-command setup + start on Windows (PowerShell):   .\run.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python -m pip install -q -r requirements.txt
if (-not (Test-Path .env)) {
    Copy-Item .env.example .env
    Write-Host "Created .env - paste your free Gemini key (https://aistudio.google.com/apikey) and Groq key (https://console.groq.com/keys), then run again."
    exit
}
if (-not (Test-Path data\index\embeddings.npy)) { .\.venv\Scripts\python scripts\ingest.py }
Write-Host "Open http://localhost:8000"
.\.venv\Scripts\python -m uvicorn app.main:app --port 8000
