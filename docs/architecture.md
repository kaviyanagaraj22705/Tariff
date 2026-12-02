# Architecture

```
data/ (CSV/JSON/PDF/EML)  ──►  SAPAdapter (MockSAPAdapter)  ─┐
                                                              ├─► services/pipeline.py ─► SQLAlchemy DB
documents (contracts, invoice PDFs, notices) ─► extraction ──┘            ▲
                                                                          │ read
                                  FastAPI (backend/app/api)  ◄────────────┘   Streamlit (Phase 2) ► HTTP API
```

* **Separation:** SAP access (`adapters/`) is isolated from AI/document processing (`services/`). A real S/4HANA adapter
  implements `SAPAdapter` (OData `API_PURCHASEORDER_PROCESS_SRV`, `API_SUPPLIERINVOICE_PROCESS_SRV`,
  `API_MATERIAL_DOCUMENT_SRV` or CDS extracts) and returns the same dict shapes.
* **Pure core:** `tariff_detection/detector.py`, `refund_matching/matcher.py`, `recovery_calculation/engine.py` are
  pure functions (no DB / no network), unit-tested in isolation. `pipeline.py` is the only place that reads/writes the DB.
* **AI boundary:** `services/ai/llm_client.py`. Mock mode makes no calls. In Claude mode, outputs pass grounding checks
  (verbatim quote present in source; pct parsed by code; explanation numbers ⊆ calculation numbers) or are discarded.
* **Database:** 21 business tables + `source_documents` (see `backend/app/models/entities.py`). Money is `NUMERIC(16,2)`.
  PostgreSQL only (Docker Compose); no fallback database.

## Key design decisions

| Decision | Reason |
|---|---|
| Match per notice **item** (one refund line → one invoice line) | Keeps calculations single-line and auditable; multi-item notices produce multiple matches/claims. |
| Amendment supersedes base clause **by effective date** | Deterministic; selected clause is recorded on each calculation. |
| Price baseline = median of earlier *non-flagged* purchases | An elevated price level must not become its own baseline. A permanent legitimate price change keeps being flagged (indicator only) until reviewed. |
| Unconfirmed tariff pass-through ⇒ calculation allowed but status `CALCULATED_PENDING_REVIEW` + ASSUMPTION evidence | The contract shares the *refund*, but the cap against tariff charged cannot be applied; reviewer must confirm. |
| Shipment-date condition approximated by goods-receipt date | No shipment date in the mock data; flagged in warnings. |
| Draft claims for blocked calculations | Everything that needs a human is visible in one list; approval gate (Phase 2) will refuse to approve a claim without a calculated amount. |
| Learning = rules derived from corrections, not model training | Deterministic, auditable, reversible (disable a rule). Min support 2 lines; conflicts are not applied. |
| Improvement measured only on a held-out dataset, full pipeline, before vs after | Training corrections never appear in the evaluation data; unseen items must remain wrong, which the test suite asserts. |
