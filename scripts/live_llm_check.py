"""Live check of the LLM path (any provider configured in .env, e.g. an OpenRouter free model).

Compares LLM-assisted extraction with the rule-based extraction on the sample contracts and refund notices and checks that
the grounding guardrails hold. Does not touch the database. Usage:
    set AI_MODE=openrouter (and OPENROUTER_API_KEY) in .env, then run this script.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.core.config import settings  # noqa: E402
from backend.app.services.ai.llm_client import llm  # noqa: E402
from backend.app.services.contract_analysis import analyzer  # noqa: E402
from backend.app.services.document_extraction import notice_parser  # noqa: E402

orig_mode = settings.ai_mode
mode = llm.mode
print("live mode:", mode, settings.active_model)
if mode == "mock":
    sys.exit("No live provider configured (set AI_MODE=openrouter and a key in .env)")

data = ROOT / "data"
idx = json.loads((data / "contracts" / "contracts_index.json").read_text(encoding="utf-8"))
truth = json.loads((data / "evaluation" / "ground_truth.json").read_text(encoding="utf-8"))
suppliers = [dict(supplier_id=s["supplier_id"], name=s["name"], aliases=s.get("aliases", []))
             for s in json.loads((data / "suppliers" / "suppliers.json").read_text(encoding="utf-8"))] \
    if (data / "suppliers" / "suppliers.json").exists() else []

print("\n== contracts: rules vs live LLM ==")
ok = 0
for c in idx:
    path = data / c["file"]
    from backend.app.utils.normalize import parse_date
    args = (path, c["contract_id"], c["supplier_id"], "Supplier", parse_date(c["effective_date"]))
    settings.ai_mode = "mock"
    base = analyzer.analyze_contract(*args)
    settings.ai_mode = orig_mode
    live = analyzer.analyze_contract(*args)
    exp = truth["clauses"][c["contract_id"]]

    def primary(rs):
        r = [x for x in rs if x.category != "DDP_TERMS"]
        return r[0] if r else None
    p = primary(live)
    good = bool(p) and p.category == exp["category"] and ((p.refund_pct is None) == (exp["pct"] is None)) and \
        (exp["pct"] is None or str(p.refund_pct) in (exp["pct"], f"{exp['pct']}.00", f"{exp['pct']}.0")) and p.section_ref == exp["section"]
    ok += good
    llm_only = [x for x in live if x.extraction_method.endswith("grounding")]
    print(f"{c['contract_id']}: rules={len(base)} live={len(live)} (llm-added {len(llm_only)}) primary_correct={good}")
print(f"primary clause correct with live LLM: {ok}/{len(idx)}")

print("\n== refund notices: rules vs live LLM ==")
same = 0
files = sorted((data / "refund_notifications").iterdir())
for f in files:
    if f.suffix.lower() not in (".eml", ".txt"):
        continue
    settings.ai_mode = "mock"
    a = notice_parser.parse_notice(f, suppliers)
    settings.ai_mode = orig_mode
    b = notice_parser.parse_notice(f, suppliers)
    eq = (a.supplier_id, a.total_refund_amount, [(i.invoice_no_raw, i.refund_amount) for i in a.items]) == \
         (b.supplier_id, b.total_refund_amount, [(i.invoice_no_raw, i.refund_amount) for i in b.items])
    same += eq
    print(f"{f.name}: identical_to_rules={eq} method={b.method} notes={b.ambiguity_notes[:1]}")
print(f"notices unchanged by the live LLM: {same}/{len(files)}")
