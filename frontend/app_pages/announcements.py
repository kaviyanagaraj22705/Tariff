import streamlit as st

from components import api
from components.ui import df, inr, need_reviewer, reviewer, result

SOURCE_LABEL = {"FEDERAL_REGISTER": ":blue[Federal Register (official)]", "CBP_CSMS": ":blue[CBP CSMS (official)]",
                "SAMPLE_FIXTURE": ":orange[SYNTHETIC SAMPLE - not an official source]"}
STATUS_LABEL = {"NEW": "New", "RELEVANT": "Relevant", "NEEDS_INFO": "Needs info", "DISMISSED": "Dismissed"}

st.info("Monitors **official US government sources only** (Federal Register, CBP CSMS). A match means a supplier or purchase "
        "**may be in scope** and a person should look. It does **not** mean a refund was received or that the company is eligible.",
        icon=":material/policy:")

with st.expander("Refresh from official sources", icon=":material/sync:", expanded=False):
    c1, c2 = st.columns([2, 1])
    urls_txt = c1.text_area("Official announcement URLs (one per line, optional)",
                            placeholder="https://content.govdelivery.com/accounts/USDHSCBP/bulletins/...", height=80,
                            help="CBP CSMS has no open listing feed. Paste the official URL of a CSMS message to ingest it. "
                                 "Only federalregister.gov, cbp.gov and the CBP GovDelivery account are accepted.")
    live = c2.toggle("Query Federal Register (live)", value=True)
    sample = c2.toggle("Include synthetic sample (offline demo)", value=False,
                       help="Clearly labelled test data. It is never shown as an official announcement.")
    if st.button("Refresh", icon=":material/sync:", type="primary"):
        urls = [u.strip() for u in urls_txt.splitlines() if u.strip()]
        with st.spinner("Fetching, extracting and matching against SAP records (can take a minute with a free LLM)..."):
            ok, p = api.post("/announcements/refresh", json=dict(live=live, sample=sample, urls=urls))
        if ok:
            st.success(f"Fetched {p['fetched']} · new {p['new']} · updated {p['updated']} · already seen (skipped) {p['duplicate']} "
                       f"· new alerts {p['alerts_created']}", icon=":material/check:")
            for e in p["errors"]:
                st.warning(e, icon=":material/warning:")
        else:
            st.error(p)

alerts = api.get("/announcements/alerts")
anns = api.get("/announcements", refund_only=False)
if not anns:
    st.info("Nothing loaded yet. Open **Refresh from official sources** above and press Refresh.", icon=":material/info:")
    st.stop()

with st.container(horizontal=True):
    st.metric("Announcements read", len(anns), border=True)
    st.metric("Refund-related", sum(1 for a in anns if a["is_refund_related"]), border=True)
    st.metric("Alerts to review", sum(1 for a in alerts if a["status"] == "NEW"), border=True)
    st.metric("Reviewed", sum(1 for a in alerts if a["status"] != "NEW"), border=True)

show = st.pills("Show", list(STATUS_LABEL), default=["NEW", "NEEDS_INFO"], selection_mode="multi", format_func=STATUS_LABEL.get)
shown = [a for a in alerts if a["status"] in (show or [])]
if not shown:
    st.success("No alerts in the selected statuses.", icon=":material/check_circle:")

for a in shown:
    an, pr, mr = a["announcement"], a["programme"], a["matched_records"]
    with st.container(border=True):
        st.markdown(f"**{a['supplier_name']}** &nbsp; :{'red' if a['strength'] == 'STRONG' else 'orange'}[{a['strength']} match] "
                    f"&nbsp; · &nbsp; {STATUS_LABEL[a['status']]}")
        st.markdown(f"{SOURCE_LABEL.get(an['source'], an['source'])} · {an['published_date'] or 'date n/a'} · "
                    f"[{an['title']}]({an['url']})" if an["url"].startswith("http") else
                    f"{SOURCE_LABEL.get(an['source'], an['source'])} · {an['published_date'] or 'date n/a'} · {an['title']}")
        st.caption("Why matched: " + " · ".join(a["match_basis"]))
        if pr.get("quote"):
            st.markdown(f"> {pr['quote']}")
        with st.container(horizontal=True):
            st.metric("Effective date", pr.get("effective_date") or "not stated")
            st.metric("Deadline", pr.get("deadline") or "not stated")
            st.metric("Invoices in scope", mr["invoice_count"], help=mr["date_note"])
            st.metric("Invoice value in scope", inr(mr["invoice_total"]))
        if pr.get("conditions"):
            with st.expander(f"Conditions stated in the announcement ({len(pr['conditions'])})"):
                for c in pr["conditions"]:
                    st.markdown(f"- {c}")
        with st.expander("Matching SAP records"):
            st.caption(f"{mr['material_count']} material(s), {mr['po_count']} PO(s), {mr['invoice_count']} invoice(s). {mr['date_note']}")
            if mr["materials"]:
                st.dataframe(df(mr["materials"]), hide_index=True, width="stretch")
            if mr["invoices"]:
                st.dataframe(df(mr["invoices"]), hide_index=True, width="stretch")
        st.caption(f"Read by: {an['extraction_method']} · Announcement {an['external_id']}"
                   + (f" · reviewed by {a['reviewer']}" if a["reviewer"] else ""))
        note = st.text_input("Reviewer note", value=a["review_note"] or "", key=f"note{a['alert_id']}")
        with st.container(horizontal=True):
            for label, status, icon in (("Relevant", "RELEVANT", ":material/check:"), ("Needs info", "NEEDS_INFO", ":material/help:"),
                                        ("Dismiss", "DISMISSED", ":material/close:")):
                if st.button(label, key=f"{status}{a['alert_id']}", icon=icon, disabled=a["status"] == status):
                    if need_reviewer():
                        ok, p = api.post(f"/announcements/alerts/{a['alert_id']}/review",
                                         json=dict(status=status, reviewer=reviewer(), note=note or None))
                        result(ok, p, f"Marked {label.lower()}")
                        if ok:
                            st.rerun()

with st.expander(f"All announcements read ({len(anns)})", icon=":material/article:"):
    st.dataframe(df([{**x, "source": x["source"].replace("_", " ")} for x in anns],
                    ["published_date", "source", "external_id", "title", "is_refund_related", "alert_count", "extraction_method"]),
                 hide_index=True, width="stretch")
st.caption("Alerts are de-duplicated per announcement, programme and supplier. Re-running a refresh never creates a duplicate "
           "and never resets a decision you made.")
