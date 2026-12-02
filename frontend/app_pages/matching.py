import streamlit as st

from components import api
from components.ui import df, inr, need_reviewer, reviewer, result

LABEL = {"EXACT": "Exact match", "STRONG": "Strong match", "POSSIBLE": "Possible match", "AMBIGUOUS": "Ambiguous match", "NO_MATCH": "No match"}
matches = api.get("/matches")
if not matches:
    st.info("No matches yet. Run the pipeline from Settings.", icon=":material/info:")
    st.stop()
notices = {d["path"].replace("\\", "/").split("/")[-1].rsplit(".", 1)[0]: d for d in api.get("/documents") if d["doc_type"] == "REFUND_NOTICE"}
for m in matches:
    m["claim_id"] = f"CLM-{m['notice_id'].removeprefix('RN-')}-{m['item_index'] + 1}"
    m["refund_ref"] = (notices.get(m["notice_id"]) or {}).get("reference")
st.caption("Only exact and strong matches are accepted automatically. Possible, ambiguous and no-match results need a reviewer.")
status_sel = st.pills("Match status", list(LABEL), selection_mode="multi", default=list(LABEL), format_func=LABEL.get)
rows = [m for m in matches if m["status"] in (status_sel or [])]
view = df([{**m, "match": LABEL[m["status"]], "auto-accepted": "yes" if m["accepted"] else "no",
            "corrected": "yes" if m["reviewer_corrected"] else ""} for m in rows],
          ["notice_id", "refund_ref", "supplier_id", "po_number", "invoice_no", "line_no", "material_id", "refund_amount", "score",
           "match", "auto-accepted", "corrected"])
ev = st.dataframe(view, on_select="rerun", selection_mode="single-row", hide_index=True, width="stretch",
                  column_config={"score": st.column_config.ProgressColumn("score", min_value=0, max_value=100, format="%.0f")},
                  alt="Refund notice items matched to purchase orders and invoice lines with score and match status.")
if ev.selection.rows:
    m = rows[ev.selection.rows[0]]
    st.divider()
    l, r = st.columns(2)
    with l:
        st.subheader(f"{m['notice_id']} → {m['invoice_no'] or 'no invoice selected'}")
        st.write(f"**{LABEL[m['status']]}** · score {m['score']:.0f}/100 · claim {m['claim_id']}")
        st.markdown("**Why this match**")
        for w in m["rationale"]:
            st.write(f"- {w}")
        if m["alternatives"]:
            st.markdown("**Other candidates**")
            st.dataframe(df(m["alternatives"]), hide_index=True, width="stretch", alt="Alternative invoice lines considered with their scores")
    with r:
        n = notices.get(m["notice_id"])
        if n:
            st.markdown("**Refund notice**")
            st.code(api.get(f"/documents/{n['doc_id']}/preview").decode("utf-8"), language=None, wrap_lines=True)
    st.subheader("Manual correction")
    if not m["supplier_id"]:
        st.caption("Supplier could not be identified; correct the supplier on the document first.")
    else:
        lines = api.get("/invoice-lines", supplier_id=m["supplier_id"])
        labels = {f"{x['invoice_no']} · line {x['line_no']} · {x['material_id']} · qty {x['quantity']:g} · {x['invoice_date']}": x for x in lines}
        with st.form(f"fix_{m['match_id']}"):
            pick = st.selectbox("Correct invoice line", list(labels))
            why = st.text_input("Justification (required)")
            if st.form_submit_button("Save correction and recalculate", icon=":material/edit:") and need_reviewer():
                x = labels[pick]
                ok, p = api.post(f"/matches/{m['match_id']}/correct", claim_id=m["claim_id"], reviewer=reviewer(),
                                 invoice_no=x["invoice_no"], line_no=x["line_no"], reason=why)
                result(ok, p, "Correction stored as feedback; claim recalculated")
