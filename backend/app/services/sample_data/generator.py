"""Deterministic synthetic dataset generator.

Everything is derived from one scenario definition (SUPPLIERS + rules below), so references between
suppliers, POs, invoices, materials, notices and credit notes are consistent by construction.
A ground-truth file (data/evaluation/ground_truth.json) records what was injected, for evaluation.
"""
from __future__ import annotations

import json
import random
import shutil
from datetime import date, datetime, time, timedelta, timezone
from email.utils import format_datetime
from decimal import ROUND_HALF_UP, Decimal
from email.message import EmailMessage
from pathlib import Path

import pandas as pd

from backend.app.core.config import settings
from backend.app.core.logging import get_logger
from backend.app.services.sample_data import pdf_factory

log = get_logger(__name__)
D = Decimal


def q2(x) -> Decimal:
    return D(str(x)).quantize(D("0.01"), rounding=ROUND_HALF_UP)


def canon_inv(s: str) -> str:
    return "".join(ch for ch in s.upper() if ch.isalnum())


# --------------------------------------------------------------------------- scenario definition
SUPPLIERS = [
    dict(id="SUP-1001", code="SZB", name="Shenzhen Brightway Electronics Co., Ltd", country="China",
         aliases=["Brightway Electronics", "Shenzhen Brightway Electronics Co Ltd", "SZ Brightway"],
         incoterm="FCA", terms="Net 60", contract="CT-SZB-2024", scenario="explicit_tariff",
         inv_fmt="INV-SZB-2025-{i:04d}",
         materials=[("MAT-1101", "LED Driver Module 24V", "ELECTRONICS", "8504.40", 500.00),
                    ("MAT-1102", "PCB Control Board Rev C", "ELECTRONICS", "8537.10", 320.00),
                    ("MAT-1103", "Aluminium Heat Sink HS-40", "COMPONENTS", "7616.99", 180.00)]),
    dict(id="SUP-1002", code="RHM", name="Rhein-Mach GmbH", country="Germany",
         aliases=["Rhein Mach", "RheinMach GmbH", "Rhein-Mach Maschinenbau"],
         incoterm="EXW", terms="Net 45", contract="CT-RHM-2023", scenario="hidden_surcharge",
         inv_fmt="RHM/RE/2025/{i:03d}",
         materials=[("MAT-2101", "Precision Gear Set M2", "MECHANICAL", "8483.40", 1200.00),
                    ("MAT-2102", "Hydraulic Valve Block", "MECHANICAL", "8481.20", 2400.00),
                    ("MAT-2103", "Bearing Kit 6204", "MECHANICAL", "8482.10", 150.00)]),
    dict(id="SUP-1003", code="PRP", name="Pacific Rim Polymers Pte Ltd", country="Singapore",
         aliases=["Pacific Rim Polymers", "PRP Pte Ltd"],
         incoterm="DDP", terms="Net 30", contract="CT-PRP-2024", scenario="ddp",
         inv_fmt="PRP-{i:05d}-25",
         materials=[("MAT-3101", "HDPE Granules 25kg", "POLYMERS", "3901.20", 85.00),
                    ("MAT-3102", "PVC Resin Bag 25kg", "POLYMERS", "3904.10", 92.00),
                    ("MAT-3103", "Polypropylene Film Roll", "POLYMERS", "3920.20", 140.00)]),
    dict(id="SUP-1004", code="NSW", name="Nordic Steelworks AB", country="Sweden",
         aliases=["Nordic Steel Works", "Nordic Steelworks Aktiebolag", "NSW AB"],
         incoterm="FCA", terms="Net 60", contract="CT-NSW-2023", scenario="price_anomaly",
         inv_fmt="NSW-INV-25-{i:04d}",
         materials=[("MAT-4101", "Stainless Steel Sheet 2mm", "STEEL", "7219.33", 210.00),
                    ("MAT-4102", "Carbon Steel Rod 12mm", "STEEL", "7214.20", 180.00),
                    ("MAT-4103", "Spare Part Kit - Roller Set", "SPARE_PARTS", "8431.39", 95.00)]),
    dict(id="SUP-1005", code="LTI", name="Lakshmi Textile Imports Pvt Ltd", country="Bangladesh",
         aliases=["LAKSHMI TEXTILE IMPORTS PVT LTD", "Lakshmi Textiles Imports", "Lakshmi Textile Imp."],
         incoterm="CIF", terms="Net 30", contract="CT-LTI-2024", scenario="ambiguous",
         inv_fmt="LTI{i:06d}",
         materials=[("MAT-5101", "Cotton Fabric Roll 60in", "TEXTILE", "5208.12", 340.00),
                    ("MAT-5102", "Polyester Yarn 150D", "TEXTILE", "5402.33", 120.00),
                    ("MAT-5103", "Denim Fabric 12oz", "TEXTILE", "5209.42", 290.00)]),
]
N_PO_PER_SUPPLIER = 10
TARIFF_START_I = 4  # PO #4 (April 2025) onwards is inside the tariff window
QTYS = [50, 100, 150, 200, 250]


def po_no(k: int, i: int) -> str:
    return f"{4500000000 + k * 1000 + i}"


# --------------------------------------------------------------------------- model build
SEEDS = {"main": 20250101, "train": 777, "holdout": 4242}
# Wording used by the non-main profiles. The base rules know "Import Tariff Surcharge", "Special surcharge",
# "Price adjustment" and "Customs duty recovery" only; the rest must be LEARNED from reviewer corrections.
EXPLICIT_TXT = {"IT": "Import Tariff Surcharge on item 10 (HS {hs}) - customs duty recovery",
                "AD": "Anti-dumping duty on item 10 (HS {hs})", "CV": "Countervailing duty on item 10 (HS {hs})",
                "SG": "Safeguard duty on item 10 (HS {hs})"}
HIDDEN_TXT = {"SS": "Special surcharge - market adjustment on item 10", "EL": "Energy levy on item 10",
              "TC": "Trade compliance fee on item 10", "PA": "Price adjustment per supply agreement on item 10",
              "RC": "Regulatory cost recovery on item 10"}
PROFILE_EXPLICIT = {"train": ["AD", "CV", "IT", "AD", "CV", "AD", "CV"],      # i = 4..10
                    "holdout": ["AD", "CV", "SG", "AD", "IT", "SG", "CV"]}     # SG never seen in training
PROFILE_HIDDEN = {"train": ["EL", "TC", "SS", "EL", "TC", "PA"],               # i = 4..9
                  "holdout": ["EL", "TC", "RC", "EL", "SS", "TC"]}             # RC never seen in training
PROFILE_DECOY_I3 = {"train": {0: "Customs documentation fee", 1: "Packaging surcharge on item 10",
                              2: "Packaging surcharge on item 10"},
                    "holdout": {0: "Customs documentation fee", 1: "Packaging surcharge on item 10",
                                2: "Packaging surcharge on item 10", 3: "Handling surcharge - pallets"}}
PROFILE_NOTICE_SPECS = {  # (supplier index, PO index) ; signature variants are NOT in the supplier master aliases
    "train": [(0, 5), (0, 6), (1, 5), (1, 7), (2, 8), (2, 9)],
    "holdout": [(0, 7), (0, 8), (1, 6), (2, 6), (3, 6), (3, 7)]}
SIGNATURE_VARIANT = {0: "Brightway Electronics (Shenzhen) Co", 1: "R-M Rhein-Mach Industrial Group",
                     2: "PRP Polymers (Singapore)", 3: "Nordic Steel AB Sverige"}  # supplier 3 only appears in holdout


def build_dataset(profile: str = "main") -> dict:
    rng = random.Random(SEEDS[profile])
    suppliers, materials, pos, po_items, invoices, grs, credit_notes = [], [], [], [], [], [], []
    truth = {"explicit_charge_lines": [], "hidden_charge_lines": [], "decoy_charge_lines": [],
             "ddp_invoices": [], "anomaly_lines": [], "no_evidence_lines": []}
    price_of: dict[str, float] = {}
    mat_cat: dict[str, str] = {}

    for k, s in enumerate(SUPPLIERS, start=1):
        suppliers.append(dict(supplier_id=s["id"], name=s["name"], country=s["country"],
                              aliases="|".join(s["aliases"]), payment_terms=s["terms"]))
        for mid, desc, cat, hs, price in s["materials"]:
            materials.append(dict(material_id=mid, supplier_id=s["id"], description=desc, category=cat,
                                  hs_code=hs, uom="EA"))
            price_of[mid] = price
            mat_cat[mid] = cat

        for i in range(1, N_PO_PER_SUPPLIER + 1):
            po_date = date(2025, i, 5 + (i * 3) % 15)
            inv_date = po_date + timedelta(days=25)
            gr_date = po_date + timedelta(days=18)
            pn = po_no(k, i)
            pos.append(dict(po_number=pn, supplier_id=s["id"], po_date=po_date.isoformat(),
                            incoterm=s["incoterm"], currency="INR"))
            n_items = 1 if i in (1, N_PO_PER_SUPPLIER) else 2
            mats = [s["materials"][(i - 1 + j) % 3] for j in range(n_items)]
            inv_no = s["inv_fmt"].format(i=i)
            inv_lines = []
            jump = 1.0
            if s["scenario"] == "ddp" and i >= TARIFF_START_I:
                jump = 1.08
            if s["scenario"] == "price_anomaly" and i >= 5:
                jump = 1.12
            for j, (mid, desc, cat, hs, base) in enumerate(mats):
                item_no = (j + 1) * 10
                qty = rng.choice(QTYS)
                drift = 1 + rng.uniform(-0.01, 0.01)
                price = q2(base * drift * jump)
                if s["id"] == "SUP-1001" and i == 4 and j == 0:  # final demo scenario anchor
                    qty, price = 100, q2(500)
                po_items.append(dict(po_number=pn, item_no=item_no, material_id=mid, quantity=qty,
                                     unit_price=str(price)))
                gr_qty = qty
                if s["id"] == "SUP-1002" and i == 9 and j == 1:
                    gr_qty = int(qty * 0.9)  # short delivery
                grs.append(dict(gr_number=f"GR-{pn[-5:]}-{item_no}", po_number=pn, item_no=item_no,
                                material_id=mid, gr_date=gr_date.isoformat(), quantity=gr_qty))
                inv_lines.append(dict(line_no=item_no, line_type="MATERIAL", material_id=mid,
                                      description=desc, quantity=gr_qty, unit_price=str(price),
                                      line_amount=str(q2(price * gr_qty)), ref_line_no=None))

            # ---- charge lines (explicit / hidden / decoy)
            first = inv_lines[0]
            base_amt = D(first["line_amount"])

            def add_charge(text: str, amount: Decimal, bucket: str) -> None:
                ln = 30
                inv_lines.append(dict(line_no=ln, line_type="CHARGE", material_id=first["material_id"],
                                      description=text, quantity=1, unit_price=str(amount),
                                      line_amount=str(amount), ref_line_no=first["line_no"]))
                truth[bucket].append([inv_no, ln])

            if i == 2:
                add_charge("Freight and insurance charges", q2(base_amt * D("0.015")), "decoy_charge_lines")
            if i == 3 and profile != "main" and (k - 1) in PROFILE_DECOY_I3[profile]:
                add_charge(PROFILE_DECOY_I3[profile][k - 1], q2(base_amt * D("0.01")), "decoy_charge_lines")
            sc = s["scenario"]
            if sc == "explicit_tariff" and i >= TARIFF_START_I:
                if profile == "main":
                    etxt = EXPLICIT_TXT["IT"]
                else:
                    etxt = EXPLICIT_TXT[PROFILE_EXPLICIT[profile][i - TARIFF_START_I]]
                add_charge(etxt.format(hs=mats[0][3]), q2(base_amt * D("0.05")), "explicit_charge_lines")
            if sc == "hidden_surcharge" and TARIFF_START_I <= i <= 9:
                if profile == "main":
                    htxt = HIDDEN_TXT["PA"] if i == 9 else HIDDEN_TXT["SS"]
                else:
                    htxt = HIDDEN_TXT[PROFILE_HIDDEN[profile][i - TARIFF_START_I]]
                add_charge(htxt.replace("Price adjustment per supply agreement on item 10",
                                        "Price adjustment per supply agreement on item 10"), q2(base_amt * D("0.04")),
                           "hidden_charge_lines")
            if sc == "ambiguous" and i in (6, 8):
                add_charge("Customs duty recovery on item 10", q2(base_amt * D("0.03")), "explicit_charge_lines")

            total = sum(D(l["line_amount"]) for l in inv_lines)
            pay_status = "OPEN" if (sc == "price_anomaly" and i == 7) else "PAID"
            invoices.append(dict(invoice_no=inv_no, supplier_id=s["id"], po_number=pn,
                                 invoice_date=inv_date.isoformat(), currency="INR", incoterm=s["incoterm"],
                                 payment_status=pay_status, total_amount=str(q2(total)),
                                 payment_terms=s["terms"], lines=inv_lines))
            # truth for DDP & anomaly & no-evidence (material lines only)
            if s["incoterm"] == "DDP":
                truth["ddp_invoices"].append(inv_no)
            for l in inv_lines:
                if l["line_type"] != "MATERIAL":
                    continue
                if (sc == "ddp" and i >= TARIFF_START_I) or (sc == "price_anomaly" and i >= 5):
                    truth["anomaly_lines"].append([inv_no, l["line_no"]])
                elif s["incoterm"] != "DDP":
                    truth["no_evidence_lines"].append([inv_no, l["line_no"]])

    inv_by_no = {iv["invoice_no"]: iv for iv in invoices}

    def line(inv_no, line_no):
        return next(l for l in inv_by_no[inv_no]["lines"] if l["line_no"] == line_no)

    def tariff_for(inv_no, line_no) -> Decimal:
        return sum((D(l["line_amount"]) for l in inv_by_no[inv_no]["lines"]
                    if l["line_type"] == "CHARGE" and l["ref_line_no"] == line_no), D("0"))

    # ------------------------------------------------------------ refund notices (what suppliers send)
    notices = []
    inv1 = SUPPLIERS[0]["inv_fmt"].format(i=4)
    demo_inv = inv1
    notices.append(dict(
        notice_id="RN-SZB-001", fmt="eml", supplier=SUPPLIERS[0], date="2026-03-12",
        ref="TR-2025-0417", contract="CT-SZB-2024", period=None,
        items=[dict(invoice=inv1.replace("-", " "), po=po_no(1, 4), material="MAT-1101", qty=100,
                    amount=q2(2000))],
        total=q2(2000), style="table",
        truth=dict(expect=[dict(invoice_no=inv1, line_no=10, status="EXACT")])))
    i6 = 6
    inv6 = SUPPLIERS[0]["inv_fmt"].format(i=i6)
    l6 = line(inv6, 10)
    t6 = tariff_for(inv6, 10)
    notices.append(dict(
        notice_id="RN-SZB-002", fmt="eml", supplier=SUPPLIERS[0], date="2026-04-02",
        ref="TR-2025-0533", contract=None, period=None,
        items=[dict(invoice=None, po=po_no(1, i6), material=l6["material_id"], qty=l6["quantity"], amount=t6)],
        total=t6, style="table",
        truth=dict(expect=[dict(invoice_no=inv6, line_no=10, status="STRONG")])))
    inv_r = SUPPLIERS[1]["inv_fmt"].format(i=6)
    lr = line(inv_r, 10)
    ra = q2(tariff_for(inv_r, 10) * D("0.6"))
    notices.append(dict(
        notice_id="RN-RHM-001", fmt="eml", supplier=SUPPLIERS[1], date="2026-03-20",
        ref="RHM-ZR-2026-114", contract="CT-RHM-2023", period=None,
        items=[dict(invoice=inv_r.replace("/", " / "), po=po_no(2, 6), material=lr["material_id"],
                    qty=lr["quantity"], amount=ra)],
        total=ra, style="table",
        truth=dict(expect=[dict(invoice_no=inv_r, line_no=10, status="EXACT")])))
    notices.append(dict(
        notice_id="RN-RHM-002", fmt="txt", supplier=SUPPLIERS[1], date="2026-05-08",
        ref="RHM-ZR-2026-201", contract=None, period=(date(2025, 4, 1), date(2025, 6, 30)),
        items=[dict(invoice=None, po=None, material="MAT-2102", qty=None, amount=q2(1800))],
        total=q2(1800), style="freetext",
        truth=dict(expect=[dict(invoice_no=None, line_no=None, status="AMBIGUOUS")])))
    inv_p = SUPPLIERS[2]["inv_fmt"].format(i=7)
    lp = line(inv_p, 10)
    notices.append(dict(
        notice_id="RN-PRP-001", fmt="txt", supplier=SUPPLIERS[2], date="2026-04-15",
        ref="PRP-CR-26-0042", contract=None, period=None,
        items=[dict(invoice=None, po=po_no(3, 7), material=lp["material_id"], qty=lp["quantity"],
                    amount=q2(1100))],
        total=q2(1100), style="table",
        truth=dict(expect=[dict(invoice_no=inv_p, line_no=10, status="STRONG")])))
    n_items, n_total, n_expect = [], D("0"), []
    for ii, jj in ((5, 10), (7, 10), (9, 10)):
        inv_n = SUPPLIERS[3]["inv_fmt"].format(i=ii)
        ln = line(inv_n, jj)
        amt = q2(D(ln["line_amount"]) * D("0.07"))
        n_items.append(dict(invoice=inv_n, po=po_no(4, ii), material=ln["material_id"], qty=ln["quantity"],
                            amount=amt))
        n_total += amt
        n_expect.append(dict(invoice_no=inv_n, line_no=jj, status="EXACT"))
    notices.append(dict(
        notice_id="RN-NSW-001", fmt="eml", supplier=SUPPLIERS[3], date="2026-05-20",
        ref="NSW-DUTY-2026-07", contract="CT-NSW-2023", period=None, items=n_items, total=q2(n_total),
        style="table", truth=dict(expect=n_expect)))
    notices.append(dict(
        notice_id="RN-LTI-001", fmt="txt", supplier=SUPPLIERS[4], date="2026-06-03",
        ref="DB-77/2026", contract=None, period=None, items=[], total=None, style="vague",
        name_variant="LAKSHMI TEXTILE IMPORTS PVT LTD",
        truth=dict(expect=[dict(invoice_no=None, line_no=None, status="NO_MATCH")])))

    if profile != "main":  # training / held-out notices: different documents, unseen signature variants
        notices = []
        for n_idx, (si, pi) in enumerate(PROFILE_NOTICE_SPECS[profile], start=1):
            sup = SUPPLIERS[si]
            inv_n = sup["inv_fmt"].format(i=pi)
            ln = line(inv_n, 10)
            tariff = tariff_for(inv_n, 10)
            amt = q2(tariff * D("0.5")) if tariff > 0 else q2(D(ln["line_amount"]) * D("0.05"))
            notices.append(dict(
                notice_id=f"RN-{sup['code']}-{n_idx:03d}", fmt="eml", supplier=sup, date="2026-04-01",
                ref=f"{profile[:2].upper()}-{sup['code']}-{n_idx:03d}", contract=None, period=None,
                items=[dict(invoice=inv_n, po=po_no(si + 1, pi), material=ln["material_id"], qty=ln["quantity"],
                            amount=amt)],
                total=amt, style="table", hide_supplier_id=True, name_variant=SIGNATURE_VARIANT[si],
                truth=dict(expect=[dict(invoice_no=inv_n, line_no=10, status="EXACT")])))

    # ------------------------------------------------------------ credit notes
    def cn(no, sup_i, inv_no, amount, d, reason, text):
        sup = SUPPLIERS[sup_i]
        credit_notes.append(dict(credit_note_no=no, supplier_id=sup["id"], invoice_no=inv_no,
                                 po_number=inv_by_no[inv_no]["po_number"], amount=str(q2(amount)),
                                 currency="INR", credit_date=d, reason_code=reason, reason_text=text))

    cn("CN-SZB-0007", 0, demo_inv, 200, "2026-01-30", "TARIFF_REFUND_SHARE",
       "Partial share of customs duty refund - interim credit")
    cn("CN-SZB-0003", 0, SUPPLIERS[0]["inv_fmt"].format(i=2), 150, "2025-04-10", "QUALITY",
       "Quality allowance - damaged packaging")
    cn("CN-RHM-0011", 1, SUPPLIERS[1]["inv_fmt"].format(i=3), 90, "2025-05-12", "QUALITY",
       "Damaged goods allowance")
    cn("CN-PRP-0004", 2, SUPPLIERS[2]["inv_fmt"].format(i=5), 120, "2025-09-01", "REBATE", "Volume rebate Q2")
    cn("CN-NSW-0021", 3, SUPPLIERS[3]["inv_fmt"].format(i=5), 300, "2026-02-14", "TARIFF_REFUND_SHARE",
       "Partial credit - duty refund share")
    cn("CN-LTI-0002", 4, SUPPLIERS[4]["inv_fmt"].format(i=3), 80, "2025-06-02", "QUALITY", "Short shipment allowance")
    # deliberate duplicate row (same credit note exported twice) -> must never be counted twice
    credit_notes.append(dict(credit_notes[4]))

    return dict(suppliers=suppliers, materials=materials, pos=pos, po_items=po_items, invoices=invoices,
                grs=grs, credit_notes=credit_notes, notices=notices, truth=truth, demo_invoice=demo_inv)


# --------------------------------------------------------------------------- notice rendering
def _fmt_money(a) -> str:
    return f"INR {D(a):,.2f}"


def render_notice(n: dict) -> tuple[str, str]:
    """Return (filename, content) for a notice. fmt eml -> full RFC822 message."""
    sup = n["supplier"]
    d = n["date"]
    name = n.get("name_variant", sup["name"])
    lines = ["Dear Valued Customer,", ""]
    if n["style"] == "table":
        lines += ["We are writing to inform you that the customs authority has processed a refund of import",
                  "duties previously paid on goods supplied to you.", ""]
        lines.append(f"Refund reference: {n['ref']}")
        if n.get("contract"):
            lines.append(f"Contract: {n['contract']}")
        if not n.get("hide_supplier_id"):
            lines.append(f"Supplier ID: {sup['id']}")
        lines += ["", "Items covered:"]
        for idx, it in enumerate(n["items"], 1):
            parts = []
            if it["invoice"]:
                parts.append(f"Invoice {it['invoice']}")
            if it["po"]:
                parts.append(f"PO {it['po']}")
            if it["material"]:
                parts.append(f"Material {it['material']}")
            if it["qty"]:
                parts.append(f"Qty {it['qty']}")
            parts.append(f"Refund {_fmt_money(it['amount'])}")
            lines.append(f"{idx}) " + " | ".join(parts))
        lines += ["", f"Total refund received: {_fmt_money(n['total'])}",
                  "", "Please let us know how you would like to proceed."]
    elif n["style"] == "freetext":
        ps, pe = n["period"]
        it = n["items"][0]
        lines += [f"Refund reference: {n['ref']}",
                  f"We have received a customs duty refund of {_fmt_money(it['amount'])} in respect of "
                  f"{it['material']} supplied to you during {ps.strftime('%d %B %Y')} to {pe.strftime('%d %B %Y')}.",
                  "We have not itemised the refund by invoice. Kindly review your records."]
    else:  # vague / ambiguous
        lines += [f"Reference: {n['ref']}",
                  "We have recently received a partial refund of duties on some of your recent orders.",
                  "A portion may be passed on to you in due course. Please contact our accounts team",
                  "to discuss."]
    lines += ["", "Regards,", "Accounts Receivable", name]
    body = "\n".join(lines) + "\n"
    if n["fmt"] == "txt":
        header = (f"From: accounts@{sup['code'].lower()}.example\nTo: ap@buyer.example\nDate: {d}\n"
                  f"Subject: Duty refund notification {n['ref']}\n\n")
        return f"{n['notice_id']}.txt", header + body
    msg = EmailMessage()
    msg["From"] = f"accounts@{sup['code'].lower()}.example"
    msg["To"] = "ap@buyer.example"
    msg["Date"] = format_datetime(datetime.combine(date.fromisoformat(d), time(10, 30), tzinfo=timezone.utc))
    msg["Subject"] = f"Customs duty refund notification - {n['ref']}"
    msg.set_content(body, charset="utf-8")
    return f"{n['notice_id']}.eml", msg.as_string()


# --------------------------------------------------------------------------- writer
def generate_all(data_dir: Path | None = None, with_pdfs: bool = True, profile: str = "main") -> dict:
    data_dir = Path(data_dir or settings.data_dir)
    for sub in ("suppliers", "purchase_orders", "invoices", "contracts", "refund_notifications",
                "goods_receipts", "credit_notes", "evaluation"):
        p = data_dir / sub
        if p.exists():
            shutil.rmtree(p)
        p.mkdir(parents=True)
    ds = build_dataset(profile)

    pd.DataFrame(ds["suppliers"]).to_csv(data_dir / "suppliers" / "suppliers.csv", index=False)
    pd.DataFrame(ds["materials"]).to_csv(data_dir / "suppliers" / "materials.csv", index=False)
    pd.DataFrame(ds["pos"]).to_csv(data_dir / "purchase_orders" / "purchase_orders.csv", index=False)
    pd.DataFrame(ds["po_items"]).to_csv(data_dir / "purchase_orders" / "purchase_order_items.csv", index=False)
    pd.DataFrame(ds["grs"]).to_csv(data_dir / "goods_receipts" / "goods_receipts.csv", index=False)
    pd.DataFrame(ds["credit_notes"]).to_csv(data_dir / "credit_notes" / "credit_notes.csv", index=False)

    inv_dir = data_dir / "invoices"
    (inv_dir / "pdf").mkdir()
    for iv in ds["invoices"]:
        fname = f"{canon_inv(iv['invoice_no'])}.pdf"
        iv["pdf_file"] = f"invoices/pdf/{fname}"
        if with_pdfs:
            sup = next(s for s in SUPPLIERS if s["id"] == iv["supplier_id"])
            pdf_factory.make_invoice_pdf(inv_dir / "pdf" / fname, iv, sup)
    (inv_dir / "invoices.json").write_text(json.dumps(ds["invoices"], indent=2), encoding="utf-8")

    contracts_index = []
    if with_pdfs:
        contracts_index = pdf_factory.make_contract_pdfs(data_dir / "contracts", SUPPLIERS)
    (data_dir / "contracts" / "contracts_index.json").write_text(json.dumps(contracts_index, indent=2),
                                                                 encoding="utf-8")

    for n in ds["notices"]:
        fname, content = render_notice(n)
        (data_dir / "refund_notifications" / fname).write_text(content, encoding="utf-8")
        n["file"] = f"refund_notifications/{fname}"

    truth = dict(ds["truth"])
    truth["notices"] = {n["notice_id"]: dict(file=n["file"], supplier_id=n["supplier"]["id"],
                                             ref=n["ref"], total=str(n["total"]) if n["total"] else None,
                                             **n["truth"]) for n in ds["notices"]}
    truth["clauses"] = pdf_factory.CLAUSE_TRUTH
    truth["demo"] = dict(supplier_id="SUP-1001", invoice_no=ds["demo_invoice"], po_number=po_no(1, 4),
                         tariff="2500.00", supplier_refund="2000.00", pct="80", prior_credit="200.00",
                         potential_recovery="1400.00", entitlement="1600.00")
    (data_dir / "evaluation" / "ground_truth.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")

    summary = dict(suppliers=len(ds["suppliers"]), materials=len(ds["materials"]), purchase_orders=len(ds["pos"]),
                   po_items=len(ds["po_items"]), invoices=len(ds["invoices"]),
                   invoice_lines=sum(len(i["lines"]) for i in ds["invoices"]), goods_receipts=len(ds["grs"]),
                   credit_notes=len(ds["credit_notes"]), refund_notices=len(ds["notices"]),
                   contract_documents=len(contracts_index))
    log.info("Sample data generated: %s", summary)
    return summary
