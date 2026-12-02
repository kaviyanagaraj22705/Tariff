"""Run the full pipeline on the sample data and print a readable report.  python scripts/run_pipeline.py [--regen]"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select  # noqa: E402

from backend.app.database.session import session_scope  # noqa: E402
from backend.app.models import Claim, RecoveryCalculation, RefundMatch  # noqa: E402
from backend.app.services.pipeline import run_full_pipeline  # noqa: E402

if __name__ == "__main__":
    with session_scope() as db:
        print(json.dumps(run_full_pipeline(db, regenerate_data="--regen" in sys.argv), indent=2, default=str))
        print("\n%-14s %-12s %-9s %-34s %-12s %s" % ("CLAIM", "MATCH", "SCORE", "CALC STATUS", "POTENTIAL", "INVOICE"))
        for cl in db.scalars(select(Claim).order_by(Claim.claim_id)):
            m, c = db.get(RefundMatch, cl.match_id), db.get(RecoveryCalculation, cl.calc_id)
            print("%-14s %-12s %-9s %-34s %-12s %s" % (cl.claim_id, m.status, m.score, c.status, c.potential_recovery, cl.invoice_no))
