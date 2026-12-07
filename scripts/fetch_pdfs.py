"""Download official KSBL PDFs (handbook, calendar, brochures) and extract text to data/pdf_text/*.json"""
import json, re, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import requests
ROOT = Path(__file__).resolve().parent.parent
PDFS = ROOT / "data" / "pdfs"; TXT = ROOT / "data" / "pdf_text"
PDFS.mkdir(parents=True, exist_ok=True); TXT.mkdir(parents=True, exist_ok=True)
U = "https://www.ksbl.edu.pk/wp-content/uploads/"
FILES = {
 "KSBL Student Handbook 2026-2027": U+"2026/09/KSBL-Student-Handbook-2026-2027.pdf",
 "Fall 2026 Academic Calendar": U+"2026/08/Fall-2026-Academic-Calendar.pdf",
 "Fall 2026 Orientation Plan": U+"2026/08/Fall-2026-Orientation-Plan.pdf",
 "KSBL QEC Activity Calendar 2026-2027": U+"2026/08/KSBL-QEC-Activity-Calendar-2026-2027.pdf",
 "MBA Brochure": U+"2025/05/MBA-Brochure-Compressed.pdf",
 "MS Business Analytics Brochure": U+"2026/04/KSBL-MSBA-Fall-03-March-26.pdf",
 "BS Computer Science Brochure": U+"2024/04/BS-CS_-1.pdf",
 "BS Accounting and Finance Brochure": U+"2024/04/BS-Accounts-Finance-2024_-1.pdf",
 "BS Management and Entrepreneurship Brochure": U+"2024/04/BS-Management-Entrepreneurship_.pdf",
 "KSBL Code of Conduct Against Harassment": U+"2023/09/KSBL-Code-of-Conduct-for-Protection-Against-Harassment-of-Women-at-the-Workplace-Act-2010.pdf",
 "KSBL Factsheet": U+"2023/09/Factsheed-slide-compressed.pdf",
}
for title, url in FILES.items():
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    f = PDFS / f"{slug}.pdf"
    if not f.exists():
        r = requests.get(url, timeout=60, headers={"User-Agent": "KSBL-Helpdesk-Student-Project/1.0"})
        if r.status_code != 200: print("FAIL", title, r.status_code); continue
        f.write_bytes(r.content)
    text = subprocess.run(["pdftotext", "-layout", str(f), "-"], capture_output=True, text=True).stdout
    text = re.sub(r"[ \t]+", " ", text); text = re.sub(r"\n{3,}", "\n\n", text).strip()
    (TXT / f"{slug}.json").write_text(json.dumps({"url": url, "title": title, "text": text}, ensure_ascii=False), encoding="utf-8")
    print(f"ok {len(text):7d} {title}")
