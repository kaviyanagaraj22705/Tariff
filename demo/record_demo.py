r"""Records a silent, captioned screen video of the running app (read-only: it never clicks Approve/Reject/Reset).
Usage: start the API + UI first (scripts\run_app.ps1), then:  .venv\Scripts\python.exe demo\record_demo.py
Output: demo/output/tariff_demo.webm (+ demo/output/shots/*.png)"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(__file__).parent / "output"
SHOTS = OUT / "shots"
SHOTS.mkdir(parents=True, exist_ok=True)
BASE = "http://localhost:8501"

# (url path, caption, seconds on screen)
STEPS = [
    ("", "1. Executive dashboard: what is identified, approved, recovered and still outstanding", 9),
    ("alerts", "2. Alerts: what needs attention now - approvals, unsent claims, closing windows, new price indicators", 10),
    ("announcements", "3. Government announcements: official US CBP / Federal Register refund notices matched to our suppliers, materials and invoices", 12),
    ("tariff", "4. Tariff detection: explicit duties AND hidden surcharges / price rises, shown as indicators with evidence", 10),
    ("contracts", "5. Contract intelligence: the refund-sharing clause, quoted word for word", 10),
    ("matching", "6. Refund matching: each supplier refund tied to a PO and invoice line, with a score", 9),
    ("calculator", "7. Recovery calculator: plain code does the maths, every step shown (never the AI)", 10),
    ("review", "8. Claim review: evidence pack - a human must approve before anything can be sent", 10),
    ("ledger", "9. Recovery ledger: supplier reply, credit notes, outstanding amount", 9),
    ("settings", "10. Settings: AI provider, and the SAP adapter (simulated today, live later)", 9),
]

CAPTION_JS = """(t) => {
  let el = document.getElementById('demo-caption');
  if (!el) { el = document.createElement('div'); el.id = 'demo-caption';
    el.style.cssText = 'position:fixed;left:300px;right:0;bottom:0;z-index:99999;padding:14px 24px;background:rgba(20,30,50,.92);color:#fff;font:600 20px Segoe UI,Arial,sans-serif;text-align:center';
    document.body.appendChild(el); }
  el.textContent = t; }"""

with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1440, "height": 810}, record_video_dir=str(OUT), record_video_size={"width": 1440, "height": 810})
    page = ctx.new_page()
    # reviewer name so any page that wants one is satisfied (never used to approve)
    for i, (path, caption, secs) in enumerate(STEPS, 1):
        page.goto(f"{BASE}/{path}", wait_until="domcontentloaded")
        try:
            page.wait_for_selector("[data-testid='stMain']", timeout=20000)
        except Exception:
            print("warning: main area not found for", path, file=sys.stderr)
        page.wait_for_timeout(3500)  # let Streamlit + charts render
        page.evaluate(CAPTION_JS, caption)
        page.screenshot(path=str(SHOTS / f"{i:02d}_{path or 'dashboard'}.png"))
        # gentle scroll so the viewer sees below the fold
        page.mouse.wheel(0, 450)
        page.wait_for_timeout(int(secs * 1000) - 3500)
        page.evaluate(CAPTION_JS, caption)
    vid = page.video.path()
    ctx.close()
    b.close()

final = OUT / "tariff_demo.webm"
Path(vid).replace(final)
print("saved", final)
