import streamlit as st

from components import api
from components.ui import inr

SEV = {"high": ":red[:material/priority_high: High]", "medium": ":orange[:material/warning: Medium]",
       "low": ":gray[:material/info: Low]"}

with st.expander("Alert settings", icon=":material/tune:"):
    c1, c2 = st.columns(2)
    window = c1.number_input("Refund-filing window (days from notice date)", 7, 730, 90,
                             help="Assumption for the demo. The real window must come from the contract or customs rules.")
    silent = c2.number_input("Follow up if supplier is silent for (days)", 1, 90, 14)

data = api.get("/alerts", window_days=int(window), silent_days=int(silent))
alerts = data["alerts"]
if not alerts:
    st.success("Nothing needs attention right now.", icon=":material/check_circle:")
    st.stop()

with st.container(horizontal=True):
    st.metric("High priority", data["counts"]["high"], border=True)
    st.metric("Medium", data["counts"]["medium"], border=True)
    st.metric("Low", data["counts"]["low"], border=True)
    st.metric("Amount involved", inr(sum(a["amount"] or 0 for a in alerts if a["kind"] != "NEW_INDICATOR")), border=True,
              help="Sum of claim amounts attached to alerts. Price-anomaly indicators are excluded: they are not tariff amounts.")

sev = st.pills("Show", ["high", "medium", "low"], default=["high", "medium", "low"], selection_mode="multi",
               format_func=lambda s: s.capitalize())
for a in alerts:
    if a["severity"] not in (sev or []):
        continue
    with st.container(border=True):
        left, right = st.columns([5, 1])
        left.markdown(f"{SEV[a['severity']]} &nbsp; **{a['title']}**")
        left.caption(a["detail"])
        if a["amount"] is not None:
            right.markdown(f"**{inr(a['amount'])}**")
        if a["page"]:
            right.caption(f"Go to: {a['page']}")

st.caption(f"Computed live from database records as of {data['as_of']}. Read-only: alerts never change a claim. "
           "Filing-window alerts use the assumption set above, not a contract term.")
