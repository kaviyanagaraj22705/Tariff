# Tariff Recovery Intelligence – AI-Powered Supplier Tariff Refund Recovery Agent

Procurement/Finance application that turns a supplier's customs-duty refund notice into an evidence-backed recovery
claim: **notice → tariff detection → contract analysis → PO/invoice matching → deterministic calculation → claim →
human approval → follow-up → credit received.**

**Synthetic data only.** No SAP, no real email, no outbound communication. SAP access is behind an adapter interface
(`backend/app/adapters/sap/base.py`); `MockSAPAdapter` reads CSV/JSON from `data/`.

## Status

| Phase | Scope | State |
|---|---|---|
| 0 | Project setup, sample data (PDF/CSV/JSON/EML), DB schema | **done** |
| 1 | Extraction, tariff detection, contract analysis, matching, calculation, claims + PDF, REST API, tests, evaluation | **done** |
| 2 | Streamlit UI (10 pages), backend approval gate, recovery ledger, simulated follow-up, protected reprocessing | **done** |
| 3 | Feedback loop (learned rules), held-out dataset, before/after evaluation, Learning UI | **done** |
| 4 | Final docs, schema, installation, test results, demo walkthrough | **done** |

## Quick start (Windows, PowerShell)

```powershell
cd tariff-refund-recovery-agent
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env                                   # AI_MODE=mock needs no API key
.\.venv\Scripts\python.exe scripts\generate_sample_data.py   # (re)create data/ – deterministic
.\.venv\Scripts\python.exe scripts\run_pipeline.py           # run everything, print claim table
.\.venv\Scripts\python.exe -m pytest                         # 89 tests (needs PostgreSQL running)
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --reload   # API docs at http://localhost:8000/docs
```

**Database:** `docker compose up -d` starts PostgreSQL (matches `DATABASE_URL` in `.env.example`). If the configured
database is unreachable the app stops with a clear error: **PostgreSQL is the only supported database** (no SQLite fallback).
The test suite also runs on PostgreSQL, using throw-away scratch databases it creates and drops itself.

**AI modes:** `AI_MODE=mock` (default) uses deterministic rules everywhere. `AI_MODE=claude` + `ANTHROPIC_API_KEY`
+ `CLAUDE_MODEL` enables Claude for notice extraction, clause analysis and claim explanations. Claude output is
accepted only after grounding checks (quotes must appear verbatim in the source; percentages are parsed from the
quote by code; numbers in explanations must come from the calculation); otherwise the rule-based result is used.
The Claude path is implemented but has **not** been run against the live API (no key in this environment).

## Run the application (Phase 2)

```powershell
.\scripts\run_app.ps1      # API on :8000 + Streamlit UI on http://localhost:8501
```
Demo: sidebar → enter a reviewer name → *Claim review* → `CLM-SZB-001-1` (INR 1,400) → Approve → *Claim review ▸ Supplier draft*
→ Mark as sent (simulated) → *Recovery ledger* → record response → reconcile credit `CN-DEMO-1` 1,000 (Partially Credited, 400 outstanding)
→ reconcile 400 (Fully Credited) → Close.

**Approval gate (backend):** moving a claim to Approved / Ready to Send / Sent / any post-send state requires an `APPROVE`
row in `human_reviews`; the email draft is only generated on approval; sending is a simulated status change (nothing is
transmitted). Credit-note numbers reconcile once; a note already deducted as "previous credit" is refused.
**Reprocess** (`POST /api/pipeline/reprocess`, Settings page) keeps reviewed claims, reviews, feedback, ledger and audit
history; **Reset** wipes everything. Claim IDs are stable (`CLM-<notice>-<item>`).

## Sample dataset (`data/`)

5 suppliers · 15 materials · 50 POs · 90 PO items · 50 invoices / 110 lines (+50 invoice PDFs) · 90 goods receipts ·
6 contract PDFs (incl. 1 amendment) · 7 refund notices (.eml/.txt) · 7 credit-note rows (6 unique; 1 deliberate duplicate).
`data/evaluation/ground_truth.json` records what the generator injected, for evaluation.

| Supplier | Scenario |
|---|---|
| SUP-1001 Shenzhen Brightway | explicit "Import Tariff Surcharge" lines; contract cl. 9.3 explicit **80%** share; **final demo** (PO 4500001004 / INV-SZB-2025-0004: tariff 2,500, refund 2,000, prior credit 200 → **1,400**) |
| SUP-1002 Rhein-Mach | hidden "Special surcharge"/"Price adjustment" lines; price-adjustment clause (no %); ambiguous period-only refund notice |
| SUP-1003 Pacific Rim Polymers | DDP pricing + price jump; contract has no refund-sharing clause |
| SUP-1004 Nordic Steelworks | unexplained +12% price rise; 40% clause superseded by amendment (50%, conditional: invoice paid; spare parts excluded); partial refund + prior partial credit + duplicate credit row |
| SUP-1005 Lakshmi Textile Imports | explicit duty lines; ambiguous "appropriate share" clause; vague refund notice with a different name form |

## Pipeline results on the sample data

`scripts/run_pipeline.py` → 9 claims: 3 calculated (`Pending Review`), 6 blocked as `Draft` with reasons
(no clause, price-adjustment only, unmatched/ambiguous, invoice unpaid, spare-part exclusion).

Measured on the synthetic dataset (`generated/reports/evaluation_report.md`, also `GET /api/evaluation`):
explicit-tariff recall 9/9, hidden-surcharge recall 6/6, clause extraction 6/6, matching 9/9 items, calculation checks
9/9, claims with complete source links 9/9, false positives 0. **These are results on data produced by the same
author as the rules; they show the pipeline is internally consistent, not production accuracy.** The
"unapproved communications sent = 0" metric is trivially 0 until the approval gate/ledger exist (Phase 2).

## Non-negotiable rules as implemented

* Only `recovery_calculation/engine.py` computes money (`Decimal`, no LLM import). Unknown entitlement ⇒ no number.
* Percentages are parsed from the verbatim quote only; a missing clause is `NO_REFUND_SHARING_FOUND`, never an entitlement.
* Only EXACT/STRONG matches are auto-accepted; ambiguous/possible/no-match block calculation.
* Only explicit invoice charges are "confirmed" tariffs; hidden surcharge / DDP / price rise are indicators (`AI_DETECTED`).
* Each credit-note number counts once; non-tariff credits (quality, rebate) are ignored.

## Documentation
[architecture](docs/architecture.md) · [workflow](docs/workflow.md) · [database schema](docs/database_schema.md) ·
[installation](docs/installation.md) · [test results](docs/test_results.md) · [demo walkthrough](docs/demo_walkthrough.md)

**Not verified:** Claude API path (no key), live SAP (mock adapter only).

## Learning loop (Phase 3)

Reviewer corrections are consolidated into **stored, inspectable rules** (`learned_rules` table; Feedback page, *Learning loop* tab):
charge-phrase rules (explicit / hidden / not-a-tariff) and supplier-name aliases. A phrase needs corrections on >= 2 distinct
invoice lines; contradictions make a rule `CONFLICT` (not applied); any rule can be disabled. No model is retrained and
the recovery calculation is never affected. Claude few-shot prompting from corrections is not implemented.

Evidence of improvement is produced only by `POST /api/learning/evaluate` (button *Evaluate on held-out data*): it runs the **whole
pipeline** on a separate hold-out dataset (different seed, documents and some wording/supplier names never seen in training) in
an isolated temp database, once with no rules and once with the active rules. Output: `generated/reports/learning_evaluation.{md,json}`.
*Simulate a training run* generates mistakes on a TRAIN dataset and stores corrections from a clearly labelled `simulated-oracle`
reviewer (it uses generator labels). Measured with 8 rules learned from that run: explicit recall 33% -> 78%, hidden recall 17% -> 83%,
hidden false positives 3 -> 1, matching accuracy 0% -> 67%, notice extraction 0% -> 67%. Unseen wording (Safeguard duty, Regulatory cost
recovery, Handling surcharge) and an unseen supplier name stay wrong by design. These are synthetic, same-author data: they show the mechanism
works, not production accuracy. The real reviewer acceptance rate (approvals / decisions) is shown on the same tab once humans decide claims.
Alias rules take effect at the next document ingestion (Reset and run pipeline); phrase rules apply on Reprocess.

## US government announcement monitoring

Page **Government announcements** (`backend/app/services/announcements/`, `backend/app/api/announcements.py`). Official sources only:
Federal Register (public API) and CBP CSMS (ingested by official URL; CBP has no open listing feed). Hosts are allow-listed in code.
An LLM (existing provider, with the same verbatim grounding checks as contract analysis; rules fallback) extracts refund programmes,
HTS codes, countries, conditions, effective dates and deadlines. Each programme is compared with suppliers, materials, POs and invoices
already in the database. Result = **potential relevance only** (STRONG: country plus HTS/category; POSSIBLE: one basis). It never
marks anything eligible or received. Alerts are de-duplicated per announcement/programme/supplier, keep reviewer decisions across
refreshes, and also appear on the main Alerts page. `POST /api/announcements/refresh` (`force: true` re-extracts stored items).
`data/announcements/sample_announcements.json` holds three **synthetic**, clearly labelled test notices for offline demos.
Known limits: the Federal Register full-text endpoint blocks automated clients, so only title/abstract/action/dates are read; many
real notices name no country or HTS code and therefore match nothing.

## Layout

`backend/app/{adapters,api,core,database,models,schemas,services,utils}` · `backend/tests` · `frontend/` (Phase 2) ·
`data/` · `generated/{claims,reports}` · `scripts/` · `docs/`.
See `docs/architecture.md` and `docs/workflow.md`.
