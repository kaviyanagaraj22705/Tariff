# Workflow

Supplier refund notice → tariff detection → contract analysis → PO/invoice matching → deterministic calculation →
claim → human approval → simulated supplier follow-up → credit received. "Rules calculate, AI explains."

| # | Step | Module | Output / rule |
|---|---|---|---|
| 0 | Load SAP-like data | `adapters/mock_sap`, `pipeline.load_sap_data` | Suppliers, POs, invoices, GRs, credit notes. Repeated credit-note rows load once. Only the `SAPAdapter` interface is used, so a real SAP adapter can replace the mock. |
| 1 | Ingest documents | `services/document_extraction`, `contract_analysis` | Contracts/amendments → clauses (verbatim quote, section, page, % only if written). Invoice PDFs cross-checked with SAP. Notices (.eml/.txt) → normalised fields; missing/ambiguous fields listed. PDF text via PyMuPDF; scanned pages use Tesseract OCR (verified). |
| 2 | Detect tariffs | `tariff_detection/detector.py` | Explicit charge (confirmed) · hidden surcharge · DDP · price anomaly (indicators only). Learned phrase rules extend this (method suffix `+LEARNED_TERM`). |
| 3 | Match notice item → invoice line | `refund_matching/matcher.py` | Score 0-100 with rationale. Only EXACT/STRONG are auto-accepted; POSSIBLE/AMBIGUOUS/NO_MATCH block calculation. |
| 4 | Calculate | `recovery_calculation/engine.py` | `Decimal` only, no LLM. Gates (accepted match, clause with explicit %, conditions/exclusions, data validity) then: eligible qty → refund base → capped at confirmed tariff → × clause % → minus prior tariff credits and offsets. Missing clause ≠ entitlement. |
| 5 | Generate claim | `claim_generation` | Evidence pack: CONFIRMED_FACT / AI_DETECTED / ASSUMPTION, explanation, PDF. Calculated → `Pending Review`; blocked → `Draft` with reasons. Stable id `CLM-<notice>-<item>`. |
| 6 | Human review | `approval/service.py` | Approve / Edit (match, calculation input, clause %) / Reject. Edits are justified, stored as feedback and recalculated by the same rules. |
| 7 | Approval gate | `recovery_tracking/ledger.py` | Backend state machine: Approved, Ready to Send, Sent and later states require an `APPROVE` row in `human_reviews`. Email draft exists only after approval; sending is a simulated status change. |
| 8 | Follow-up and credit | `ledger.py` | Record supplier response → reconcile credit (each credit-note number once, never above outstanding) → Partially/Fully Credited → Close. Everything is audited. |
| 9 | Learning loop | `feedback/learned.py` | Corrections → rules (support ≥ 2 lines, conflicts not applied, any rule can be disabled) → measured on a held-out dataset. Does not touch the calculation. |

## Claim status machine
`Draft` (blocked) · `Pending Review` → `Approved` → `Ready to Send` → `Sent (Simulated)` → `Supplier Responded` → `Partially Credited` → `Fully Credited` → `Closed`;
`Rejected` and `Disputed` branches. Illegal transitions raise `WorkflowError` (HTTP 409).

## Reprocess vs reset
*Reprocess* rebuilds detections, matches, calculations and unreviewed claims; reviewed claims, reviews, feedback, learned rules, ledger and audit history are kept.
*Reset* wipes the database and reloads the sample data.

## API
Interactive docs at `http://localhost:8000/docs`. Groups: pipeline/summary/detections/clauses/matches/calculations/claims (`api/routes.py`);
approve/reject/edit/email/send/response/credit/dispute/close/ledger/feedback/documents/config (`api/workflow.py`);
detection and supplier feedback, learned rules, simulate-training, held-out evaluation (`api/learning.py`).
