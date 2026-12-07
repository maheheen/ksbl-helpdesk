"""Run:  python scripts/check_gemini.py   - tells you exactly why the AI answer service is not connected."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.core.config import ROOT, GEMINI_API_KEY, GEMINI_MODEL, FALLBACK_MODELS

print("Project folder :", ROOT)
env = ROOT / ".env"
print(".env found     :", env.exists())
if not env.exists():
    others = [p.name for p in ROOT.glob(".env*")]
    print("  -> no file named exactly '.env'. Files starting with .env here:", others or "none")
    print("  -> fix: cp .env.example .env   then open it and paste the key after GEMINI_API_KEY=")
    sys.exit(1)
if not GEMINI_API_KEY:
    print("GEMINI_API_KEY : EMPTY")
    print("  -> open .env and make sure the line is exactly  GEMINI_API_KEY=AIza...   (no spaces, no quotes), then SAVE the file (Cmd+S).")
    sys.exit(1)
print(f"GEMINI_API_KEY : found ({len(GEMINI_API_KEY)} chars, starts {GEMINI_API_KEY[:4]}...)")
if not GEMINI_API_KEY.startswith("AIza"):
    print("  -> warning: Google API keys normally start with 'AIza'. Re-copy it from https://aistudio.google.com/apikey")

from google import genai
client = genai.Client(api_key=GEMINI_API_KEY)
HINTS = {"API_KEY_INVALID": "The key is wrong or was deleted. Create a new one at https://aistudio.google.com/apikey",
         "API key not valid": "The key is wrong or was deleted. Create a new one at https://aistudio.google.com/apikey",
         "429": "Free-tier quota used up (per minute or per day). Wait a minute, or until tomorrow, and try again.",
         "RESOURCE_EXHAUSTED": "Free-tier quota used up (per minute or per day). Wait a minute, or until tomorrow, and try again.",
         "404": "That model name is not available to your key. Set GEMINI_MODEL=gemini-3.5-flash-lite in .env",
         "PERMISSION_DENIED": "Key has no access (region or project restriction). Make a new key in a new AI Studio project.",
         "403": "Key has no access (region or project restriction). Make a new key in a new AI Studio project."}
def hint(e):
    s = str(e)
    for k, v in HINTS.items():
        if k in s: return v
    return "See the message above."
ok = False
for model in dict.fromkeys([GEMINI_MODEL, *FALLBACK_MODELS]):
    try:
        r = client.models.generate_content(model=model, contents="Reply with the single word: ready")
        print(f"generate  {model:24s} OK  -> {r.text.strip()[:30]!r}"); ok = True; break
    except Exception as e:
        print(f"generate  {model:24s} FAILED: {str(e)[:260]}\n   -> {hint(e)}")
try:
    from app.rag.embeddings import embed
    v = embed(["test"], batch=1, pause=0, retries=1)
    print("embedding gemini-embedding-001 OK", v.shape)
except Exception as e:
    print("embedding FAILED:", str(e)[:200])
print("\nRESULT:", "AI answers will work - restart uvicorn." if ok else "AI answers are NOT working - fix the first FAILED line above.")
