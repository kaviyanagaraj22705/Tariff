# Database schema

Generated from the SQLAlchemy models (`backend/app/models/entities.py`) by `scripts/build_schema_doc.py`; `source_documents` links extracted facts back to a file. JSON columns hold structured extraction output.

Groups: **SAP-like data** (suppliers, materials, purchase orders, invoices, goods receipts, credit notes) · **document extraction** (source_documents, supplier_contracts, contract_clauses, refund_notifications) · **analysis** (tariff_detections, refund_matches, recovery_calculations) · **claims and workflow** (claims, claim_evidence, human_reviews, recovery_ledger, supplier_responses) · **learning and audit** (reviewer_feedback, learned_rules, audit_logs).

## `audit_logs`

| Column | Type | Key / constraint |
|---|---|---|
| audit_id | INTEGER | PK |
| ts | DATETIME | not null |
| actor | VARCHAR(80) | not null |
| action | VARCHAR(60) | not null |
| entity_type | VARCHAR(40) | not null |
| entity_id | VARCHAR(60) | not null |
| details | JSON |  |

## `learned_rules`

| Column | Type | Key / constraint |
|---|---|---|
| rule_id | INTEGER | PK |
| kind | VARCHAR(20) | not null |
| value | VARCHAR(200) | not null |
| supplier_id | VARCHAR(20) |  |
| support | INTEGER | not null |
| status | VARCHAR(12) | not null |
| source_feedback_ids | JSON |  |
| created_at | DATETIME | not null |

## `reviewer_feedback`

| Column | Type | Key / constraint |
|---|---|---|
| feedback_id | INTEGER | PK |
| claim_id | VARCHAR(30) |  |
| category | VARCHAR(40) | not null |
| original_value | JSON |  |
| corrected_value | JSON |  |
| decision | VARCHAR(10) |  |
| reason | TEXT |  |
| related_document | VARCHAR(300) |  |
| reviewer | VARCHAR(80) |  |
| created_at | DATETIME | not null |

## `source_documents`

| Column | Type | Key / constraint |
|---|---|---|
| doc_id | INTEGER | PK |
| doc_type | VARCHAR(30) | not null |
| path | VARCHAR(400) | unique, not null |
| supplier_id | VARCHAR(20) |  |
| reference | VARCHAR(60) |  |
| page_count | INTEGER | not null |
| extraction_status | VARCHAR(20) | not null |
| extraction_method | VARCHAR(30) |  |
| extracted | JSON |  |
| issues | JSON |  |
| created_at | DATETIME | not null |
| updated_at | DATETIME | not null |

## `suppliers`

| Column | Type | Key / constraint |
|---|---|---|
| supplier_id | VARCHAR(20) | PK |
| name | VARCHAR(200) | not null |
| country | VARCHAR(60) | not null |
| aliases | JSON | not null |
| payment_terms | VARCHAR(60) |  |
| created_at | DATETIME | not null |
| updated_at | DATETIME | not null |

## `credit_notes`

| Column | Type | Key / constraint |
|---|---|---|
| credit_note_no | VARCHAR(30) | PK |
| supplier_id | VARCHAR(20) | FK → suppliers.supplier_id, not null |
| invoice_no | VARCHAR(30) |  |
| po_number | VARCHAR(20) |  |
| amount | NUMERIC(16, 2) | not null |
| currency | VARCHAR(3) | not null |
| credit_date | DATE | not null |
| reason_code | VARCHAR(30) | not null |
| reason_text | VARCHAR(300) |  |
| reconciled_claim_id | VARCHAR(30) |  |

## `materials`

| Column | Type | Key / constraint |
|---|---|---|
| material_id | VARCHAR(20) | PK |
| supplier_id | VARCHAR(20) | FK → suppliers.supplier_id, not null |
| description | VARCHAR(200) | not null |
| category | VARCHAR(40) | not null |
| hs_code | VARCHAR(20) |  |
| uom | VARCHAR(10) | not null |
| created_at | DATETIME | not null |
| updated_at | DATETIME | not null |

## `purchase_orders`

| Column | Type | Key / constraint |
|---|---|---|
| po_number | VARCHAR(20) | PK |
| supplier_id | VARCHAR(20) | FK → suppliers.supplier_id, not null |
| po_date | DATE | not null |
| incoterm | VARCHAR(10) |  |
| currency | VARCHAR(3) | not null |
| created_at | DATETIME | not null |
| updated_at | DATETIME | not null |

## `refund_notifications`

| Column | Type | Key / constraint |
|---|---|---|
| notice_id | VARCHAR(30) | PK |
| supplier_id | VARCHAR(20) |  |
| supplier_name_raw | VARCHAR(200) |  |
| refund_reference | VARCHAR(60) |  |
| notice_date | DATE |  |
| currency | VARCHAR(3) |  |
| total_refund_amount | NUMERIC(16, 2) |  |
| contract_ref | VARCHAR(30) |  |
| period_start | DATE |  |
| period_end | DATE |  |
| items | JSON | not null |
| missing_fields | JSON | not null |
| ambiguity_notes | JSON | not null |
| doc_id | INTEGER | FK → source_documents.doc_id |
| created_at | DATETIME | not null |
| updated_at | DATETIME | not null |

## `supplier_contracts`

| Column | Type | Key / constraint |
|---|---|---|
| contract_id | VARCHAR(30) | PK |
| supplier_id | VARCHAR(20) | FK → suppliers.supplier_id, not null |
| parent_contract_id | VARCHAR(30) |  |
| is_amendment | BOOLEAN | not null |
| title | VARCHAR(200) | not null |
| effective_date | DATE |  |
| doc_id | INTEGER | FK → source_documents.doc_id |
| created_at | DATETIME | not null |
| updated_at | DATETIME | not null |

## `contract_clauses`

| Column | Type | Key / constraint |
|---|---|---|
| clause_pk | INTEGER | PK |
| contract_id | VARCHAR(30) | FK → supplier_contracts.contract_id, not null |
| supplier_id | VARCHAR(20) | not null |
| supplier_name | VARCHAR(200) | not null |
| section_ref | VARCHAR(30) |  |
| page_number | INTEGER |  |
| quote | TEXT | not null |
| category | VARCHAR(40) | not null |
| refund_pct | NUMERIC(6, 3) |  |
| conditions | JSON | not null |
| exclusions | JSON | not null |
| effective_from | DATE |  |
| confidence | NUMERIC(4, 3) | not null |
| interpretation | TEXT | not null |
| review_recommendation | VARCHAR(60) | not null |
| review_status | VARCHAR(20) | not null |
| extraction_method | VARCHAR(20) | not null |
| created_at | DATETIME | not null |
| updated_at | DATETIME | not null |

## `goods_receipts`

| Column | Type | Key / constraint |
|---|---|---|
| gr_number | VARCHAR(20) | PK |
| po_number | VARCHAR(20) | FK → purchase_orders.po_number, not null |
| item_no | INTEGER | not null |
| material_id | VARCHAR(20) | not null |
| gr_date | DATE | not null |
| quantity | NUMERIC(14, 3) | not null |

## `invoices`

| Column | Type | Key / constraint |
|---|---|---|
| invoice_no | VARCHAR(30) | PK |
| supplier_id | VARCHAR(20) | FK → suppliers.supplier_id, not null |
| po_number | VARCHAR(20) | FK → purchase_orders.po_number, not null |
| invoice_date | DATE | not null |
| currency | VARCHAR(3) | not null |
| incoterm | VARCHAR(10) |  |
| payment_status | VARCHAR(10) | not null |
| total_amount | NUMERIC(16, 2) | not null |
| pdf_path | VARCHAR(300) |  |
| created_at | DATETIME | not null |
| updated_at | DATETIME | not null |

## `purchase_order_items`

| Column | Type | Key / constraint |
|---|---|---|
| id | INTEGER | PK |
| po_number | VARCHAR(20) | FK → purchase_orders.po_number, not null |
| item_no | INTEGER | not null |
| material_id | VARCHAR(20) | FK → materials.material_id, not null |
| quantity | NUMERIC(14, 3) | not null |
| unit_price | NUMERIC(16, 2) | not null |

## `refund_matches`

| Column | Type | Key / constraint |
|---|---|---|
| match_id | INTEGER | PK |
| notice_id | VARCHAR(30) | FK → refund_notifications.notice_id, not null |
| item_index | INTEGER | not null |
| supplier_id | VARCHAR(20) |  |
| po_number | VARCHAR(20) |  |
| invoice_no | VARCHAR(30) |  |
| line_no | INTEGER |  |
| material_id | VARCHAR(20) |  |
| contract_id | VARCHAR(30) |  |
| score | NUMERIC(5, 2) | not null |
| status | VARCHAR(20) | not null |
| rationale | JSON | not null |
| alternatives | JSON | not null |
| refund_amount | NUMERIC(16, 2) |  |
| refund_qty | NUMERIC(14, 3) |  |
| reviewer_corrected | BOOLEAN | not null |
| accepted | BOOLEAN | not null |
| created_at | DATETIME | not null |
| updated_at | DATETIME | not null |

## `invoice_items`

| Column | Type | Key / constraint |
|---|---|---|
| id | INTEGER | PK |
| invoice_no | VARCHAR(30) | FK → invoices.invoice_no, not null |
| line_no | INTEGER | not null |
| line_type | VARCHAR(10) | not null |
| material_id | VARCHAR(20) |  |
| description | VARCHAR(300) | not null |
| quantity | NUMERIC(14, 3) | not null |
| unit_price | NUMERIC(16, 2) | not null |
| line_amount | NUMERIC(16, 2) | not null |
| ref_line_no | INTEGER |  |

## `recovery_calculations`

| Column | Type | Key / constraint |
|---|---|---|
| calc_id | INTEGER | PK |
| match_id | INTEGER | FK → refund_matches.match_id, not null |
| status | VARCHAR(40) | not null |
| original_tariff_amount | NUMERIC(16, 2) |  |
| supplier_refund_amount | NUMERIC(16, 2) |  |
| eligible_qty | NUMERIC(14, 3) |  |
| refund_base | NUMERIC(16, 2) |  |
| eligible_pct | NUMERIC(6, 3) |  |
| entitlement_amount | NUMERIC(16, 2) |  |
| previous_credit | NUMERIC(16, 2) | not null |
| offsets | NUMERIC(16, 2) | not null |
| potential_recovery | NUMERIC(16, 2) |  |
| formula | TEXT |  |
| steps | JSON | not null |
| inputs | JSON | not null |
| warnings | JSON | not null |
| source_refs | JSON | not null |
| clause_pk | INTEGER | FK → contract_clauses.clause_pk |
| credit_note_nos | JSON | not null |
| created_at | DATETIME | not null |
| updated_at | DATETIME | not null |

## `tariff_detections`

| Column | Type | Key / constraint |
|---|---|---|
| detection_id | INTEGER | PK |
| invoice_no | VARCHAR(30) | FK → invoices.invoice_no, not null |
| line_no | INTEGER | not null |
| supplier_id | VARCHAR(20) | not null |
| material_id | VARCHAR(20) |  |
| related_line_no | INTEGER |  |
| status | VARCHAR(40) | not null |
| method | VARCHAR(60) | not null |
| identified_amount | NUMERIC(16, 2) |  |
| indicator_amount | NUMERIC(16, 2) |  |
| confidence | NUMERIC(4, 3) | not null |
| evidence_source | VARCHAR(200) | not null |
| reason | TEXT | not null |
| details | JSON |  |
| confirmed | BOOLEAN | not null |
| created_at | DATETIME | not null |
| updated_at | DATETIME | not null |

## `claims`

| Column | Type | Key / constraint |
|---|---|---|
| claim_id | VARCHAR(30) | PK |
| calc_id | INTEGER | FK → recovery_calculations.calc_id, unique, not null |
| match_id | INTEGER | FK → refund_matches.match_id, not null |
| supplier_id | VARCHAR(20) |  |
| po_number | VARCHAR(20) |  |
| invoice_no | VARCHAR(30) |  |
| status | VARCHAR(30) | not null |
| estimated_amount | NUMERIC(16, 2) |  |
| approved_amount | NUMERIC(16, 2) |  |
| summary | TEXT |  |
| explanation | TEXT |  |
| blocking_reasons | JSON | not null |
| pdf_path | VARCHAR(300) |  |
| supplier_email_draft | TEXT |  |
| created_at | DATETIME | not null |
| updated_at | DATETIME | not null |

## `claim_evidence`

| Column | Type | Key / constraint |
|---|---|---|
| evidence_id | INTEGER | PK |
| claim_id | VARCHAR(30) | FK → claims.claim_id, not null |
| fact_class | VARCHAR(20) | not null |
| label | VARCHAR(120) | not null |
| value | TEXT | not null |
| source_doc | VARCHAR(300) |  |
| source_ref | VARCHAR(120) |  |

## `human_reviews`

| Column | Type | Key / constraint |
|---|---|---|
| review_id | INTEGER | PK |
| claim_id | VARCHAR(30) | FK → claims.claim_id, not null |
| decision | VARCHAR(10) | not null |
| reviewer | VARCHAR(80) | not null |
| reason | TEXT |  |
| changes | JSON |  |
| decided_at | DATETIME | not null |

## `recovery_ledger`

| Column | Type | Key / constraint |
|---|---|---|
| claim_id | VARCHAR(30) | PK, FK → claims.claim_id |
| supplier_id | VARCHAR(20) |  |
| po_number | VARCHAR(20) |  |
| invoice_no | VARCHAR(30) |  |
| estimated_amount | NUMERIC(16, 2) | not null |
| approved_amount | NUMERIC(16, 2) | not null |
| amount_credited | NUMERIC(16, 2) | not null |
| outstanding_amount | NUMERIC(16, 2) | not null |
| status | VARCHAR(30) | not null |
| supplier_response | TEXT |  |
| created_at | DATETIME | not null |
| updated_at | DATETIME | not null |

## `supplier_responses`

| Column | Type | Key / constraint |
|---|---|---|
| response_id | INTEGER | PK |
| claim_id | VARCHAR(30) | FK → claims.claim_id, not null |
| received_at | DATETIME | not null |
| response_type | VARCHAR(30) | not null |
| message | TEXT |  |
| credit_note_no | VARCHAR(30) |  |
