import pandas as pd
import streamlit as st

from components import api, charts
from components.ui import inr

d = api.get("/dashboard")
if d["invoices_analysed"] == 0:
    st.info("No data loaded yet. Go to Settings and run the pipeline on the sample dataset.", icon=":material/info:")
    st.stop()

al = api.get("/alerts")["counts"]
if al["high"] or al["medium"]:
    st.warning(f"**{al['high']} high** and **{al['medium']} medium** priority items need attention. "
               "Open **Alerts** in the sidebar.", icon=":material/notifications_active:")

with st.container(horizontal=True):
    st.metric("Suppliers", d["suppliers"], border=True)
    st.metric("Purchase orders", d["purchase_orders"], border=True)
    st.metric("Invoices analysed", d["invoices_analysed"], border=True)
    st.metric("Tariff opportunities detected", d["tariff_opportunities"], border=True,
              help="Distinct invoice lines with explicit, hidden, DDP or price-anomaly evidence. Indicators, not confirmed tariffs.")
with st.container(horizontal=True):
    st.metric("Potential recovery", inr(d["potential_recovery"]), border=True, help="Calculated, awaiting or past review; excludes rejected claims.")
    st.metric("Approved claim amount", inr(d["approved_amount"]), border=True)
    st.metric("Actual credit received", inr(d["credited"]), border=True)
    st.metric("Outstanding recovery", inr(d["outstanding"]), border=True, help="Approved amount not yet credited.")

with st.container(border=True):
    st.subheader("Recovery funnel")
    funnel = pd.DataFrame({"INR": [d["potential_recovery"], d["approved_amount"], d["credited"], d["outstanding"]]},
                          index=["Potential (calculated)", "Approved by a human", "Credit received", "Still outstanding"])
    charts.bar(funnel, horizontal=True, height=220,
               description="How much of the calculated recovery has been approved, actually credited, and is still outstanding.")
    if d["potential_recovery"]:
        st.caption(f"Recovered so far: **{d['credited'] / d['potential_recovery']:.0%}** of the potential recovery.")

c1, c2 = st.columns(2)
with c1:
    with st.container(border=True):
        st.subheader("Recovery by supplier")
        sup = pd.DataFrame(d["by_supplier"])
        if not sup.empty:
            sup = sup.set_index("supplier")[["estimated", "approved", "credited"]]
            charts.bar(sup, description="Estimated, approved and credited recovery amounts per supplier; SUP-1001 holds most of the calculated recovery.")
with c2:
    with st.container(border=True):
        st.subheader("Tariff detection by category")
        det = pd.DataFrame(list(d["detections_by_status"].items()), columns=["category", "lines"]).set_index("category")
        charts.bar(det, horizontal=True, description="Number of invoice lines per tariff detection category; most lines show no tariff evidence.")
c3, c4 = st.columns(2)
with c3:
    with st.container(border=True):
        st.subheader("Claim status distribution")
        cs = pd.DataFrame(list(d["claims_by_status"].items()), columns=["status", "claims"]).set_index("status")
        charts.bar(cs, description="Number of claims in each workflow status.")
with c4:
    with st.container(border=True):
        st.subheader("Estimated versus actual recovery")
        ev = pd.DataFrame(d["estimated_vs_actual"])
        if ev.empty:
            st.caption("No calculated claims yet.")
        else:
            charts.bar(ev.set_index("claim")[["estimated", "credited"]],
                         description="Estimated recovery versus credit actually received for each claim.")
st.caption("All values are aggregated from database records. Synthetic sample data only.")
