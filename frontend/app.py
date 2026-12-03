"""Tariff Recovery Intelligence - Streamlit front end (talks to the FastAPI backend over HTTP)."""
import streamlit as st

from components import api

st.set_page_config(page_title="Tariff Recovery Intelligence", page_icon=":material/request_quote:", layout="wide")

if "reviewer" not in st.session_state:
    st.session_state.reviewer = ""

PAGES = [
    ("app_pages/dashboard.py", "Executive dashboard", ":material/dashboard:",
     "Portfolio KPIs and charts computed live from database records."),
    ("app_pages/alerts.py", "Alerts", ":material/notifications_active:",
     "What needs attention now: approvals, unsent claims, silent suppliers, closing windows, new price indicators."),
    ("app_pages/announcements.py", "Government announcements", ":material/account_balance:",
     "Official US CBP / Federal Register tariff-refund announcements matched to our suppliers, materials and invoices."),
    ("app_pages/documents.py", "Document management", ":material/folder_open:",
     "View sample and uploaded documents, inspect extraction results and errors, upload and reprocess."),
    ("app_pages/tariff.py", "Tariff detection", ":material/search_insights:",
     "Explicit, hidden, DDP and price-anomaly tariff indicators with evidence and confidence."),
    ("app_pages/contracts.py", "Contract intelligence", ":material/gavel:",
     "Extracted clauses with exact quotations, page references and the original contract page alongside."),
    ("app_pages/matching.py", "Refund matching", ":material/join_inner:",
     "Refund notices matched to PO and invoice lines, with scores and manual correction."),
    ("app_pages/calculator.py", "Recovery calculator", ":material/calculate:",
     "Deterministic calculation breakdown with every input, formula step and source."),
    ("app_pages/review.py", "Claim review", ":material/rate_review:",
     "Evidence pack with Approve, Edit and Reject actions; supplier draft unlocks only after approval."),
    ("app_pages/ledger.py", "Recovery ledger", ":material/account_balance:",
     "Claim lifecycle, simulated supplier follow-up and credit-note reconciliation."),
    ("app_pages/feedback.py", "Feedback and evaluation", ":material/school:",
     "Reviewer corrections, decision statistics and measured pipeline evaluation."),
    ("app_pages/settings.py", "Settings", ":material/settings:",
     "AI mode, database health, sample-data reset and reprocessing."),
]
page = st.navigation([st.Page(p, title=t, icon=i, help=h) for p, t, i, h in PAGES], position="sidebar")

with st.sidebar:
    st.text_input("Reviewer name", key="reviewer", placeholder="e.g. A. Sharma",
                  help="Recorded on every approve, edit and reject decision.")
    h = api.get("/health")
    st.caption(f"AI mode: **{h['ai_mode']}** · DB: **{h['backend']}** · Synthetic data only")
    with st.expander("How to use this app", icon=":material/help:"):
        st.markdown(
            "**What it does:** suppliers sometimes refund import duties. This app finds those refunds and works out "
            "how much of it **your company** can claim back.\n\n"
            "**Steps**\n"
            "1. Type your **name** above (needed to approve or reject).\n"
            "2. **Dashboard**: see the recovery funnel (potential, approved, credited, outstanding).\n"
            "3. **Alerts**: what needs attention now (approvals, unsent claims, silent suppliers, closing windows, "
            "new price indicators, government announcements). Alerts only tell you where to look.\n"
            "4. **Government announcements**: press **Refresh** to read official US sources (Federal Register; paste a "
            "CBP CSMS URL to add one). Each alert shows the source, the conditions and the matching suppliers, "
            "materials and invoices. Mark it **Relevant**, **Needs info** or **Dismiss**. A match means "
            "*maybe in scope*, never *eligible* or *refund received*.\n"
            "5. **Tariff detection** and **Contract intelligence**: see where duties were charged and what the "
            "contract says. Hidden or suspected items are only hints.\n"
            "6. **Refund matching**: see which invoice each supplier refund belongs to.\n"
            "7. **Claim review**: open a claim, read the evidence, then **Approve**, **Edit** or **Reject**. "
            "Nothing goes to a supplier without your approval.\n"
            "8. **Recovery ledger**: after approval, mark as sent (simulated), record the supplier reply and "
            "the credit note received.\n"
            "9. **Feedback**: your corrections teach the app. **Settings**: AI provider, reprocess or reset, and the "
            "**SAP connection** tab (simulated feed).\n\n"
            "**Good to know:** amounts are calculated by fixed rules, never by AI. Government announcements come "
            "from official sources only; the *synthetic sample* switch adds clearly labelled test notices. Data here is "
            "sample data, SAP is simulated, and no real emails are sent.")

st.title(page.title, icon=page.icon)
page.run()
