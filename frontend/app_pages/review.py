import streamlit as st

from components import api
from components.ui import df, inr, need_reviewer, result, reviewer, status

claims = api.get("/claims")
if not claims:
    st.info("No claims yet. Run the pipeline from Settings.", icon=":material/info:")
    st.stop()

f1, f2 = st.columns([2, 3])
statuses = sorted({c["status"] for c in claims})
sf = f1.multiselect("Status", statuses, default=[s for s in statuses if s in ("Pending Review", "Draft")] or statuses)
shown = [c for c in claims if c["status"] in sf]
if not shown:
    st.caption("No claims with these statuses.")
    st.stop()
cid = f2.selectbox("Claim", [c["claim_id"] for c in shown], format_func=lambda i: next(
    f"{c['claim_id']} · {c['invoice_no'] or 'unmatched'} · {inr(c['estimated_amount'])}" for c in shown if c["claim_id"] == i))
data = api.get(f"/claims/{cid}")
calc = data["calculation"]
S = data["status"]

with st.container(border=True):
    h1, h2, h3, h4 = st.columns(4)
    h1.markdown(f"**Claim**\n\n{cid}")
    h2.markdown(f"**Status**\n\n{status(S)}")
    h3.markdown(f"**Supplier / PO / invoice**\n\n{data['supplier_id'] or '-'} / {data['po_number'] or '-'} / {data['invoice_no'] or '-'}")
    h4.metric("Potential recovery" if not data["approved_amount"] else "Approved amount",
              inr(data["approved_amount"] or data["estimated_amount"]))
    st.write(data["explanation"])
    if data["blocking_reasons"]:
        for b in data["blocking_reasons"]:
            st.error(b, title="Blocked: cannot be approved until resolved", icon=":material/block:")

tabs = st.tabs(["Evidence pack", "Calculation", "Contract clause", "Decision", "Supplier draft"])
with tabs[0]:
    ev = data["evidence"]
    for fc, title, icon in (("CONFIRMED_FACT", "Confirmed facts", ":material/verified:"),
                            ("AI_DETECTED", "AI-detected possibilities (not confirmed)", ":material/smart_toy:"),
                            ("ASSUMPTION", "Unresolved assumptions and open items", ":material/help:")):
        rows = [e for e in ev if e["fact_class"] == fc]
        if rows:
            st.subheader(title, anchor=False)
            st.dataframe(df(rows, ["label", "value", "source_doc", "source_ref"]), hide_index=True, width="stretch",
                         alt=f"{title}: each item with its value and the source document reference")
    pdf = api.get(f"/claims/{cid}/pdf")
    st.download_button("Download claim as PDF", pdf, f"{cid}.pdf", "application/pdf", icon=":material/picture_as_pdf:")
with tabs[1]:
    st.write(f"Calculation status: `{calc['status']}`")
    st.code(calc["formula"] or "No amount calculated.", language=None)
    if calc["steps"]:
        st.dataframe(df(calc["steps"], ["label", "formula", "value", "source"]), hide_index=True, width="stretch",
                     alt="Deterministic calculation steps for this claim")
    for w in calc["warnings"]:
        st.warning(w, icon=":material/flag:")
with tabs[2]:
    clause_ev = [e for e in data["evidence"] if e["label"].startswith("Contract clause")]
    if clause_ev:
        e = clause_ev[0]
        l, r = st.columns(2)
        l.code(e["value"], language=None, wrap_lines=True)
        l.caption(f"{e['source_doc']} · {e['source_ref']}")
        docs = {d["reference"]: d for d in api.get("/documents") if d["doc_type"] in ("CONTRACT", "AMENDMENT")}
        d = docs.get(e["source_doc"])
        pg = next((int(p.strip().split()[-1]) for p in (e["source_ref"] or "").split(",") if p.strip().startswith("page") and p.strip().split()[-1].isdigit()), 1)
        if d:
            r.image(api.get(f"/documents/{d['doc_id']}/preview", page=pg), width="stretch",
                    alt=f"Original contract {e['source_doc']} page {pg} showing the clause quoted for this claim")
    else:
        st.caption("No contract clause is linked to this claim.")

with tabs[3]:
    hist = api.get(f"/claims/{cid}/history")
    if S in ("Pending Review", "Draft"):
        if not need_reviewer():
            pass
        a, e_, r_ = st.tabs([":material/check: Approve", ":material/edit: Edit", ":material/close: Reject"])
        with a:
            if S != "Pending Review":
                st.info("This claim has no calculated amount, so it cannot be approved. Use Edit to correct the cause, or Reject.", icon=":material/info:")
            else:
                with st.form(f"approve_{cid}"):
                    amt = st.number_input("Approved amount (INR, at most the calculated amount)", 0.01, float(data["estimated_amount"]),
                                          float(data["estimated_amount"]), step=1.0)
                    ack = st.checkbox("I have reviewed the assumptions and unresolved conditions listed in the evidence pack") \
                        if calc["status"] == "CALCULATED_PENDING_REVIEW" else False
                    notes = st.text_input("Notes (optional)")
                    if st.form_submit_button("Approve claim", type="primary", icon=":material/check:") and need_reviewer():
                        ok, p = api.post(f"/claims/{cid}/approve", json=dict(reviewer=reviewer(), approved_amount=amt,
                                                                          acknowledge_assumptions=ack, notes=notes))
                        result(ok, p, "Approved. Supplier communication draft unlocked.")
                        if ok:
                            st.rerun()
        with e_:
            kind = st.segmented_control("What to correct", ["match", "calculation", "clause"], default="calculation", key=f"ek_{cid}",
                                        format_func=lambda k: {"match": "Matching", "calculation": "Calculation input", "clause": "Contract interpretation"}[k])
            with st.form(f"edit_{cid}"):
                payload: dict = {}
                if kind == "match" and data["supplier_id"]:
                    lines = api.get("/invoice-lines", supplier_id=data["supplier_id"])
                    labels = {f"{x['invoice_no']} · line {x['line_no']} · {x['material_id']} · qty {x['quantity']:g}": x for x in lines}
                    pick = st.selectbox("Correct invoice line", list(labels))
                    payload = dict(invoice_no=labels[pick]["invoice_no"], line_no=labels[pick]["line_no"])
                elif kind == "calculation":
                    off = st.number_input("Offsets (INR)", 0.0, value=float(calc["offsets"] or 0), step=10.0)
                    ra = st.number_input("Supplier refund amount (INR; correct an extraction error)", 0.0,
                                         value=float(calc["supplier_refund_amount"] or 0), step=10.0)
                    payload = {"offsets": off}
                    if calc["supplier_refund_amount"] is not None and ra != float(calc["supplier_refund_amount"]):
                        payload["refund_amount"] = ra
                elif kind == "clause":
                    pct = st.number_input("Refund-sharing percentage confirmed from the contract (%)", 0.0, 100.0, 0.0, step=1.0)
                    payload = dict(refund_pct=pct)
                why = st.text_area("Justification (required, stored with original and corrected values)")
                if st.form_submit_button("Save edit and recalculate", icon=":material/save:") and need_reviewer():
                    ok, p = api.post(f"/claims/{cid}/edit", json=dict(reviewer=reviewer(), edit_type=kind, payload=payload, reason=why))
                    result(ok, p, "Edit recorded as feedback and the claim was recalculated by the deterministic rules.")
                    if ok:
                        st.rerun()
        with r_:
            with st.form(f"reject_{cid}"):
                why = st.text_area("Rejection reason (required)")
                if st.form_submit_button("Reject claim", icon=":material/close:") and need_reviewer():
                    ok, p = api.post(f"/claims/{cid}/reject", json=dict(reviewer=reviewer(), reason=why))
                    result(ok, p, "Rejected. Supplier communication is blocked.")
                    if ok:
                        st.rerun()
    else:
        st.info(f"Claim is {S}. Review decisions are closed.", icon=":material/lock:")
    if hist["reviews"]:
        st.subheader("Review history", anchor=False)
        st.dataframe(df(hist["reviews"], ["decided_at", "decision", "reviewer", "reason", "changes"]), hide_index=True, width="stretch",
                     alt="Human review decisions recorded for this claim")

with tabs[4]:
    if S in ("Ready to Send",) or S in ("Sent (Simulated)", "Supplier Responded", "Partially Credited", "Fully Credited", "Disputed", "Closed"):
        mail = api.get(f"/claims/{cid}/email")
        st.code(mail["draft"], language=None, wrap_lines=True)
        if S == "Ready to Send":
            st.caption("Simulation only: no email is transmitted.")
            if st.button("Mark as sent (simulated)", icon=":material/send:", key=f"send_{cid}") and need_reviewer():
                ok, p = api.post(f"/claims/{cid}/send", json=dict(actor=reviewer()))
                result(ok, p, "Recorded as sent (simulated). Continue in the Recovery ledger.")
                if ok:
                    st.rerun()
    else:
        st.info("The supplier communication draft is generated only after a human approves the claim.", icon=":material/lock:")
