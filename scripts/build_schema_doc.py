"""Regenerate docs/database_schema.md from the SQLAlchemy models."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app.models import Base  # noqa: E402

out = ["# Database schema", "",
       "Generated from the SQLAlchemy models (`backend/app/models/entities.py`) by `scripts/build_schema_doc.py`; "
       "`source_documents` links extracted facts back to a file. JSON columns hold structured extraction output.", "",
       "Groups: **SAP-like data** (suppliers, materials, purchase orders, invoices, goods receipts, credit notes) · "
       "**document extraction** (source_documents, supplier_contracts, contract_clauses, refund_notifications) · "
       "**analysis** (tariff_detections, refund_matches, recovery_calculations) · "
       "**claims and workflow** (claims, claim_evidence, human_reviews, recovery_ledger, supplier_responses) · "
       "**learning and audit** (reviewer_feedback, learned_rules, audit_logs).", ""]
for t in Base.metadata.sorted_tables:
    out += [f"## `{t.name}`", "", "| Column | Type | Key / constraint |", "|---|---|---|"]
    for c in t.columns:
        k = []
        if c.primary_key:
            k.append("PK")
        k += [f"FK → {fk.target_fullname}" for fk in c.foreign_keys]
        if c.unique:
            k.append("unique")
        if not c.nullable and not c.primary_key:
            k.append("not null")
        out.append(f"| {c.name} | {c.type} | {', '.join(k)} |")
    out.append("")
(ROOT / "docs" / "database_schema.md").write_text("\n".join(out), encoding="utf-8")
print(len(Base.metadata.tables), "tables")
