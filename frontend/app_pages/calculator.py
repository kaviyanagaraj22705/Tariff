import streamlit as st

from components import api
from components.ui import df, inr, status

claims = api.get("/claims")
if not claims:
    st.info("No calculations yet. Run the pipeline from Settings.", icon=":material/info:")
    st.stop()
st.caption("Rules calculate, AI explains. Amounts below come from deterministic Python; no language model can change them.")
pick = st.selectbox("Claim", [c["claim_id"] for c in claims],
                    format_func=lambda i: next(f"{c['claim_id']} · {c['invoice_no'] or 'unmatched'} · {c['status']}" for c in claims if c["claim_id"] == i))
data = api.get(f"/claims/{pick}")
calc = data["calculation"]

st.write(f"**Calculation status:** `{calc['status']}`")
with st.container(horizontal=True):
    st.metric("Original tariff amount", inr(calc["original_tariff_amount"]), border=True, help="Explicit tariff charged on the invoice line, if any.")
    st.metric("Supplier refund amount", inr(calc["supplier_refund_amount"]), border=True)
    st.metric("Eligible percentage", "n/a" if calc["eligible_pct"] is None else f"{calc['eligible_pct']:g}%", border=True)
    st.metric("Previously credited", inr(calc["previous_credit"]), border=True)
with st.container(horizontal=True):
    st.metric("Refund base", inr(calc["refund_base"]), border=True)
    st.metric("Entitlement", inr(calc["entitlement_amount"]), border=True)
    st.metric("Offsets", inr(calc["offsets"]), border=True)
    st.metric("Final potential recovery", inr(calc["potential_recovery"]), border=True)

if calc["formula"]:
    st.code(calc["formula"], language=None)
st.subheader("Calculation steps")
if calc["steps"]:
    st.dataframe(df(calc["steps"], ["label", "formula", "value", "source"]), hide_index=True, width="stretch",
                 alt="Each step of the deterministic recovery calculation with its formula, value and source")
else:
    st.caption("No amount was calculated for this item.")
for w in calc["warnings"]:
    st.warning(w, icon=":material/flag:")
l, r = st.columns(2)
with l:
    st.subheader("Inputs")
    st.json(calc["inputs"], expanded=False)
with r:
    st.subheader("Source references")
    st.json(calc["source_refs"], expanded=False)
    if calc["credit_note_nos"]:
        st.write("Credit notes deducted: " + ", ".join(calc["credit_note_nos"]))
st.caption("To change an input, use Edit on the Claim review page. Every change is justified, logged and recalculated by the same rules.")
