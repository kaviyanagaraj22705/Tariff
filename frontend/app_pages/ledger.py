import streamlit as st

from components import api
from components.ui import df, inr, need_reviewer, result, reviewer, status

led = api.get("/ledger")
if not led:
    st.info("The ledger is empty. Run the pipeline from Settings.", icon=":material/info:")
    st.stop()
sups = sorted({r["supplier_id"] for r in led if r["supplier_id"]})
statuses = sorted({r["status"] for r in led})
c1, c2 = st.columns(2)
ss = c1.multiselect("Supplier", sups, default=sups)
st_sel = c2.multiselect("Status", statuses, default=statuses)
rows = [r for r in led if (r["supplier_id"] in ss or not r["supplier_id"]) and r["status"] in st_sel]
with st.container(horizontal=True):
    st.metric("Estimated", inr(sum(r["estimated_amount"] for r in rows)), border=True)
    st.metric("Approved", inr(sum(r["approved_amount"] for r in rows)), border=True)
    st.metric("Credited", inr(sum(r["amount_credited"] for r in rows)), border=True)
    st.metric("Outstanding", inr(sum(r["outstanding_amount"] for r in rows if r["approved_amount"] > 0)), border=True)
view = df(rows, ["claim_id", "supplier_id", "po_number", "invoice_no", "estimated_amount", "approved_amount", "amount_credited",
                 "outstanding_amount", "status", "supplier_response", "reviewer_corrections", "updated_at"])
ev = st.dataframe(view, on_select="rerun", selection_mode="single-row", hide_index=True, width="stretch",
                  alt="Recovery ledger: every claim with estimated, approved, credited and outstanding amounts and its status.")

if ev.selection.rows:
    r = rows[ev.selection.rows[0]]
    cid, S = r["claim_id"], r["status"]
    st.divider()
    st.subheader(f"{cid} · {status(S)}", anchor=False)
    POST = ("Sent (Simulated)", "Supplier Responded", "Partially Credited", "Disputed")
    if S in POST:
        a, b, c = st.tabs(["Record supplier response", "Reconcile credit note", "Dispute"])
        with a:
            with st.form(f"resp_{cid}"):
                t = st.selectbox("Response type", ["ACKNOWLEDGED", "ACCEPTED", "INFO_REQUESTED", "DISPUTED"])
                m = st.text_area("Supplier message (simulated)")
                if st.form_submit_button("Record response") and need_reviewer():
                    ok, p = api.post(f"/claims/{cid}/response", json=dict(actor=reviewer(), response_type=t, message=m))
                    result(ok, p, "Response recorded")
                    if ok:
                        st.rerun()
        with b:
            st.caption(f"Outstanding: {inr(r['outstanding_amount'])}. A credit-note number can be reconciled only once.")
            with st.form(f"cr_{cid}"):
                no = st.text_input("Credit note number")
                amt = st.number_input("Credit amount (INR)", 0.0, step=10.0)
                if st.form_submit_button("Reconcile credit", type="primary") and need_reviewer():
                    ok, p = api.post(f"/claims/{cid}/credit", json=dict(actor=reviewer(), credit_note_no=no, amount=amt or None))
                    result(ok, p, "Credit reconciled")
                    if ok:
                        st.rerun()
        with c:
            with st.form(f"dp_{cid}"):
                why = st.text_input("Dispute reason")
                if st.form_submit_button("Mark disputed") and need_reviewer():
                    ok, p = api.post(f"/claims/{cid}/dispute", json=dict(actor=reviewer(), reason=why))
                    result(ok, p, "Marked as disputed")
                    if ok:
                        st.rerun()
    elif S in ("Fully Credited", "Rejected", "Disputed"):
        if st.button("Close claim", key=f"close_{cid}", icon=":material/lock:") and need_reviewer():
            ok, p = api.post(f"/claims/{cid}/close", json=dict(actor=reviewer()))
            result(ok, p, "Closed")
            if ok:
                st.rerun()
    else:
        st.caption("Follow-up actions unlock once the claim is approved and sent (simulated) from the Claim review page.")
    hist = api.get(f"/claims/{cid}/history")
    t1, t2 = st.tabs(["Audit trail", "Supplier responses and credits"])
    t1.dataframe(df(hist["audit"], ["ts", "actor", "action", "details"]), hide_index=True, width="stretch", alt="Audit trail of changes to this claim")
    t2.dataframe(df(hist["responses"], ["received_at", "response_type", "message", "credit_note_no"]), hide_index=True, width="stretch",
                 alt="Simulated supplier responses and reconciled credit notes for this claim")
