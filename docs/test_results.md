# Test and evaluation results

## Automated tests: 89 passing (`pytest`, on PostgreSQL scratch databases)
| File | Covers |
|---|---|
| test_detection.py | explicit / hidden / DDP / price anomaly, freight not flagged |
| test_calculation.py | gates, clause precedence, caps, prior credits, de-duplication, Decimal rounding |
| test_matching.py | exact, strong, ambiguous, no-match; ambiguous never auto-accepted |
| test_contract_and_pipeline.py | clause quotes, amendment, end-to-end demo = 1,400.00, scanned PDF without OCR |
| test_guardrails_and_reruns.py | LLM grounding (tokens, roles, verbatim quote), stage reruns, idempotence |
| test_workflow.py | backend approval gate, edit/reject, simulated send, credit reconciliation once, protected reprocess |
| test_learning.py | rule consolidation (min support, conflict, disable), learned detection, rules survive reprocess, held-out before/after, learning API |

## Pipeline evaluation (synthetic ground truth, `generated/reports/evaluation_report.md`)
Explicit recall 9/9, hidden recall 6/6, clause accuracy 6/6, matching 9/9, calculation checks 9/9, source links 9/9,
unapproved sends 0. Also reproduced on PostgreSQL. These labels come from the same generator as the data (the rules were
developed against them), so 100% shows internal consistency, **not** production accuracy.

## Learning loop (held-out dataset, `generated/reports/learning_evaluation.md`)
| Metric | Before | After |
|---|---|---|
| Explicit tariff recall | 33% (3/9) | 78% (7/9) |
| Hidden tariff recall | 17% (1/6) | 83% (5/6) |
| Hidden false positives | 3 | 1 |
| Refund matching accuracy | 0% (0/6) | 67% (4/6) |
| Notice extraction accuracy | 0% (0/6) | 67% (4/6) |

Rules came from a simulated, clearly labelled reviewer (`simulated-oracle`). Unseen wordings and one unseen supplier name
remain wrong by design. Real reviewer acceptance rate is n/a until humans decide claims.

## Not verified
Claude API path (no key) · SAP (mock only).
