# Demo script (about 6 minutes)

Two recordings can be regenerated (they are not stored in git, see `.gitignore`):
- `demo/record_demo.py`: silent page-by-page tour (`demo/output/tariff_demo.webm`).
- `demo/record_customer_journey.py`: a buyer's AP analyst recovers a supplier refund end to end (approve, send, credits, close).
  It runs on an ISOLATED stack (own scratch database + API on :8100 with `AI_MODE=mock`, UI on :8600 with
  `API_BASE_URL=http://127.0.0.1:8100`) so it never touches real data. Output: `demo/output/customer_journey.webm`.

The silent screen recording is `demo/output/tariff_demo.webm` (about 100 seconds, with on-screen captions). Use this script
for a live walkthrough or to record your own voice-over. Say "prototype on synthetic data" early.

**Before you start:** Docker running, `docker compose up -d`, `.\scripts\run_app.ps1`, open http://localhost:8501, type your
name in the sidebar. If the data looks empty: Settings, Reset and run pipeline; then Government announcements, Refresh with
"Include synthetic sample" on.

| # | Page | Say | Show |
|---|------|-----|------|
| 1 | (talk) | "When tariffs are refunded, suppliers receive the money, but we paid those tariffs in their prices. Finding our share is manual and slow." | |
| 2 | Executive dashboard | "One view of the money: calculated, approved, credited, outstanding." | Recovery funnel |
| 3 | Alerts | "The app tells us what needs action: approvals, unsent claims, silent suppliers, new price indicators." | One alert of each colour |
| 4 | Government announcements | "It also watches official US sources, the Federal Register and CBP messages, and checks them against our own suppliers, materials and invoices. It never says we are eligible; it says a person should look." | A STRONG match card: quote, deadline, matching invoices. Point at the "SYNTHETIC SAMPLE" label |
| 5 | Tariff detection | "Hidden surcharges and unexplained price rises that an analyst could miss. These are indicators, not confirmed tariffs." | Rhein-Mach, Nordic |
| 6 | Contract intelligence | "The refund-sharing clause, quoted word for word." | Clause with page |
| 7 | Refund matching | "Each refund line is tied to a PO and invoice line, with a score." | An EXACT match |
| 8 | Recovery calculator | "Plain code does the maths, not the AI. Refund 2,000 x 80% = 1,600, minus prior credit 200 = 1,400." | CLM-SZB-001-1 steps |
| 9 | Claim review | "A human approves. Nothing can be sent without that." | Approve (live demo only) |
| 10 | Recovery ledger | "Supplier reply, credit notes, what is still outstanding." | |
| 11 | Settings, SAP connection | "SAP is simulated today. A live adapter plugs into the same interface." | Feed counts |
| 12 | Close | "AI reads, code calculates, a human approves. Faster, always on, every number traceable." | |

**Be honest if asked**
- Data is synthetic; accuracy numbers are on data written by the same author as the rules.
- SAP and email are simulated. The announcement monitor reads real Federal Register data; CSMS messages are ingested by
  official URL (CBP has no open listing feed).
- Real announcements often name no country or HTS code, so they produce no supplier match. That is intended.
