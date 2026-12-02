from __future__ import annotations

import pandas as pd
import streamlit as st

STATUS_ICON = {
    "Draft": ":gray[:material/edit_note: Draft]", "Pending Review": ":orange[:material/hourglass_top: Pending Review]",
    "Approved": ":green[:material/check_circle: Approved]", "Rejected": ":red[:material/cancel: Rejected]",
    "Ready to Send": ":blue[:material/outgoing_mail: Ready to Send]",
    "Sent (Simulated)": ":blue[:material/send: Sent (Simulated)]",
    "Supplier Responded": ":violet[:material/reply: Supplier Responded]",
    "Partially Credited": ":orange[:material/payments: Partially Credited]",
    "Fully Credited": ":green[:material/paid: Fully Credited]", "Disputed": ":red[:material/gavel: Disputed]",
    "Closed": ":gray[:material/lock: Closed]",
}


def inr(x) -> str:
    return "n/a" if x is None else f"INR {float(x):,.2f}"


def status(s: str) -> str:
    return STATUS_ICON.get(s, s)


def df(rows: list[dict], cols: list[str] | None = None) -> pd.DataFrame:
    d = pd.DataFrame(rows)
    return d[[c for c in cols if c in d.columns]] if cols and not d.empty else d


def reviewer() -> str:
    return st.session_state.get("reviewer", "").strip()


def need_reviewer() -> bool:
    if not reviewer():
        st.warning("Enter your reviewer name in the sidebar first; every decision is recorded against it.", icon=":material/badge:")
        return False
    return True


def result(ok: bool, payload, success: str) -> None:
    """Show backend outcome. Rule violations from the backend gate are surfaced verbatim."""
    if ok:
        st.toast(success)
        st.success(success, icon=":material/check:")
    else:
        st.error(str(payload), title="Rejected by the backend", icon=":material/block:")
