r"""Records a narrated-by-captions CUSTOMER JOURNEY: a buyer's AP analyst uses the whole app to recover a supplier's tariff refund.

Runs against an ISOLATED stack so it never touches real data (it approves, sends and reconciles credits, then closes the claim):
    API  on :8100  (own scratch database, AI_MODE=mock)      UI on :8600 (API_BASE_URL=http://127.0.0.1:8100)
The script resets that scratch database first, so it can be re-run.
Output: demo/output/customer_journey.webm and demo/output/journey_shots/*.png
"""
import re
import sys
from pathlib import Path

import requests
from playwright.sync_api import sync_playwright

API = "http://127.0.0.1:8100/api"
UI = "http://localhost:8600"
OUT = Path(__file__).parent / "output"
SHOTS = OUT / "journey_shots"
SHOTS.mkdir(parents=True, exist_ok=True)
CLAIM = "CLM-SZB-001-1"
W, H = 1440, 810

CAPTION_JS = """(t) => {
  let el = document.getElementById('demo-caption');
  if (!t) { if (el) el.remove(); return; }
  if (!el) { el = document.createElement('div'); el.id = 'demo-caption';
    el.style.cssText = 'position:fixed;left:300px;right:0;bottom:0;z-index:99999;padding:14px 28px;background:rgba(20,30,50,.94);color:#fff;font:600 19px Segoe UI,Arial,sans-serif;text-align:center;line-height:1.35';
    document.body.appendChild(el); }
  el.textContent = t; }"""


def card(page, title, lines, secs=6):
    html = (f"<body style='margin:0;background:#16213a;color:#fff;font-family:Segoe UI,Arial,sans-serif;display:flex;"
            f"align-items:center;justify-content:center;height:100vh'><div style='max-width:1000px;padding:40px'>"
            f"<h1 style='font-size:44px;margin:0 0 24px'>{title}</h1>"
            + "".join(f"<p style='font-size:24px;line-height:1.5;margin:10px 0;color:#cfd8ee'>{ln}</p>" for ln in lines)
            + "</div></body>")
    page.set_content(html)
    page.wait_for_timeout(secs * 1000)


def main() -> None:
    # fresh, deterministic state in the scratch stack
    requests.post(f"{API}/pipeline/run", timeout=300).raise_for_status()
    requests.post(f"{API}/announcements/refresh", json={"live": False, "sample": True}, timeout=60).raise_for_status()
    ledger_ids = [r["claim_id"] for r in requests.get(f"{API}/ledger", timeout=30).json()]
    row_idx = ledger_ids.index(CLAIM)

    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": W, "height": H}, record_video_dir=str(OUT), record_video_size={"width": W, "height": H})
        page = ctx.new_page()
        n = [0]

        def say(text, secs=5, shot=None):
            page.evaluate(CAPTION_JS, text)
            if shot:
                n[0] += 1
                page.screenshot(path=str(SHOTS / f"{n[0]:02d}_{shot}.png"))
            page.wait_for_timeout(int(secs * 1000))

        def settle(ms=2500):
            page.wait_for_timeout(ms)
            page.wait_for_selector("[data-testid='stMain']", timeout=20000)

        def nav(name):
            page.locator("a[data-testid='stSidebarNavLink']").filter(has_text=name).first.click()
            settle(3500)

        def pick_row():
            grid = page.locator("[data-testid='stDataFrame']").first
            grid.scroll_into_view_if_needed()
            page.wait_for_timeout(600)
            box = grid.bounding_box()
            page.mouse.click(box["x"] + 14, box["y"] + 35 + 35 * row_idx + 17)
            settle(2200)

        def tab(name):
            page.get_by_role("tab", name=re.compile(name)).first.click()
            page.wait_for_timeout(1500)

        card(page, "A customer's day with the Tariff Recovery app",
             ["Priya is an accounts-payable analyst at a manufacturer that imports electronics components.",
              "Her supplier, Shenzhen Brightway Electronics, charged import tariffs on her invoices.",
              "The supplier has now told her it received a customs refund. Priya wants her company's share back.",
              "Prototype on synthetic data. SAP and email are simulated."], 9)

        page.goto(UI, wait_until="domcontentloaded")
        settle(4000)
        # Priya signs in with her name (recorded on every decision)
        page.get_by_placeholder("e.g. A. Sharma").click()
        page.keyboard.type("Priya Sharma", delay=90)
        page.keyboard.press("Enter")
        page.wait_for_timeout(1500)
        say("Monday morning. Priya types her name, so every decision she makes is recorded against her.", 5, "signin")

        say("The dashboard shows the whole picture: potential recovery, what is approved, and what has actually come back.", 7, "dashboard")
        page.mouse.wheel(0, 500)
        say("Nothing has been recovered yet: the recovery funnel is still empty.", 4)
        page.mouse.wheel(0, -800)

        nav("Alerts")
        say("Alerts tell her what needs attention: claims waiting for approval, price indicators and government announcements.", 8, "alerts")

        nav("Government announcements")
        say("The app also watches official US government refund notices and checks them against Priya's own suppliers and invoices.", 8, "announcements")
        page.mouse.wheel(0, 380)
        say("A notice about China-origin electronics matches Shenzhen Brightway. It is only 'possibly affected', never 'eligible'.", 8, "announcement_match")
        rel = page.get_by_role("button", name=re.compile("Relevant")).first
        rel.click()
        page.wait_for_timeout(2500)
        say("Priya marks it Relevant. The decision is saved with her name and will not be reset by later refreshes.", 6, "announcement_reviewed")

        nav("Tariff detection")
        say("Tariff detection: explicit 'Import Tariff Surcharge' lines on Brightway's invoices are confirmed evidence.", 8, "tariff")

        nav("Contract intelligence")
        say("Contract intelligence: clause 9.3 says Brightway shares 80% of any tariff refund. The exact wording is quoted.", 9, "contract")

        nav("Refund matching")
        say("Refund matching: the supplier's refund notice is tied to the exact PO and invoice line, with a match score.", 8, "matching")

        nav("Recovery calculator")
        say("Recovery calculator: plain rules, not AI, do the maths. Refund 2,000 x 80% = 1,600, minus 200 already credited = 1,400.", 10, "calculator")

        nav("Claim review")
        page.locator("[data-testid='stSelectbox']").first.click()
        page.get_by_role("option", name=re.compile(CLAIM)).first.click()
        settle(2500)
        say("Claim review: claim CLM-SZB-001-1 for INR 1,400 with an evidence pack. Every figure links to its source document.", 8, "claim_evidence")
        tab("Calculation")
        say("Priya checks the calculation steps and the contract clause before deciding.", 6, "claim_calc")
        tab("Contract clause")
        say("The original contract page sits next to the quoted clause.", 6, "claim_clause")
        tab("Decision")
        page.get_by_role("tab", name=re.compile("Approve")).first.click()
        page.wait_for_timeout(1500)
        say("Decision: nothing can go to the supplier without a human approval. Priya approves.", 5, "claim_decision")
        ack = page.get_by_text("I have reviewed the assumptions")
        if ack.count():
            ack.first.click()
        page.get_by_role("button", name=re.compile("Approve claim")).first.click()
        settle(3500)
        say("Approved. The supplier message is now unlocked. It was not available before approval.", 5, "approved")

        # the approved claim leaves the 'Pending Review' filter: show Ready to Send claims
        page.locator("[data-testid='stMultiSelect']").first.click()
        page.get_by_role("option", name=re.compile("Ready to Send")).first.click()
        page.keyboard.press("Escape")
        page.wait_for_timeout(1500)
        page.locator("[data-testid='stSelectbox']").first.click()
        page.get_by_role("option", name=re.compile(CLAIM)).first.click()
        settle(2000)
        tab("Supplier draft")
        say("The draft message to the supplier is ready. Priya reviews it, then marks it as sent (simulated, no real email).", 8, "draft")
        page.get_by_role("button", name=re.compile("Mark as sent")).first.click()
        settle(3000)
        say("Sent. Now the app tracks the claim until the money actually arrives.", 5, "sent")

        nav("Recovery ledger")
        say("Recovery ledger: every claim with estimated, approved, credited and outstanding amounts.", 6, "ledger")
        pick_row()
        say("Priya selects the claim. A few days later the supplier replies: they accept.", 6, "ledger_selected")
        page.get_by_role("tab", name=re.compile("Record supplier response")).first.click()
        page.get_by_label("Response type").click()
        page.get_by_role("option", name="ACCEPTED").click()
        page.get_by_label("Supplier message (simulated)").fill("Accepted. Credit note will follow within 10 days.")
        page.get_by_label("Supplier message (simulated)").press("Tab")
        page.get_by_role("button", name="Record response").click()
        settle(3000)
        say("She records the supplier's reply. Status: Supplier Responded.", 5, "response")

        pick_row()
        page.get_by_role("tab", name=re.compile("Reconcile credit note")).first.click()
        page.get_by_label("Credit note number").fill("CN-DEMO-1")
        page.get_by_label("Credit amount (INR)").fill("1000")
        page.get_by_label("Credit amount (INR)").press("Tab")
        say("The supplier sends a first credit note, CN-DEMO-1, for 1,000.", 5, "credit1_form")
        page.get_by_role("button", name="Reconcile credit").click()
        settle(3000)
        say("Reconciled: Partially Credited. The app shows 400 still outstanding.", 6, "credit1")

        pick_row()
        page.get_by_role("tab", name=re.compile("Reconcile credit note")).first.click()
        page.get_by_label("Credit note number").fill("CN-DEMO-2")
        page.get_by_label("Credit amount (INR)").fill("400")
        page.get_by_label("Credit amount (INR)").press("Tab")
        page.get_by_role("button", name="Reconcile credit").click()
        settle(3000)
        say("The remaining 400 arrives as credit note CN-DEMO-2. Fully Credited: the whole 1,400 is back.", 7, "credit2")

        pick_row()
        close = page.get_by_role("button", name=re.compile("Close claim"))
        if close.count():
            close.first.click()
            settle(2500)
        say("Priya closes the claim. The full history is kept in the audit trail.", 5, "closed")

        nav("Executive dashboard")
        say("Back on the dashboard, the money is now counted as recovered. Her manager can see it at a glance.", 8, "final_dashboard")
        page.mouse.wheel(0, 450)
        say("Recovery funnel: approved, credited and nothing left outstanding for this claim.", 6, "final_funnel")

        page.evaluate(CAPTION_JS, "")
        card(page, "Result",
             ["Found the supplier's tariff share, calculated it by fixed rules, got a human approval,",
              "and tracked the supplier until all INR 1,400 came back.",
              "AI reads. Code calculates. A person approves. Every number is traceable."], 8)
        vid = page.video.path()
        ctx.close()
        b.close()
    final = OUT / "customer_journey.webm"
    Path(vid).replace(final)
    print("saved", final)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        print("FAILED:", repr(exc)[:400], file=sys.stderr)
        raise
