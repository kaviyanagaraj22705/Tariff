import pandas as pd
import streamlit as st

from components import api
from components.ui import df, inr, need_reviewer, result

LABEL = {"EXPLICIT_TARIFF": "Explicit tariff detected", "POSSIBLE_HIDDEN_TARIFF": "Possible hidden tariff",
         "DDP_REVIEW_REQUIRED": "DDP tariff review required", "PRICE_ANOMALY": "Price anomaly detected",
         "NEEDS_HUMAN_REVIEW": "Needs human review", "NO_TARIFF_EVIDENCE": "No tariff evidence found"}
dets = api.get("/detections")
if not dets:
    st.info("No detections yet. Run the pipeline from Settings.", icon=":material/info:")
    st.stop()
st.caption("Only an explicit invoice charge is a confirmed tariff amount. Everything else is an indicator for human review.")

counts = pd.Series([d["status"] for d in dets]).value_counts()
with st.container(horizontal=True):
    for k in ("EXPLICIT_TARIFF", "POSSIBLE_HIDDEN_TARIFF", "DDP_REVIEW_REQUIRED", "PRICE_ANOMALY"):
        st.metric(LABEL[k], int(counts.get(k, 0)), border=True)

c1, c2, c3 = st.columns(3)
sel = c1.multiselect("Detection status", list(LABEL), default=[k for k in LABEL if k != "NO_TARIFF_EVIDENCE"],
                     format_func=LABEL.get)
sups = sorted({d["supplier_id"] for d in dets})
supsel = c2.multiselect("Supplier", sups, default=sups)
minc = c3.slider("Minimum confidence", 0.0, 1.0, 0.0, 0.05)
rows = [d for d in dets if d["status"] in sel and d["supplier_id"] in supsel and d["confidence"] >= minc]
st.caption(f"{len(rows)} detections")
view = df([{**d, "status_label": LABEL[d["status"]], "identified": d["identified_amount"], "indicator (not a tariff)": d["indicator_amount"],
            "confirmed": "yes" if d["confirmed"] else "no"} for d in rows],
          ["invoice_no", "line_no", "supplier_id", "material_id", "status_label", "method", "identified", "indicator (not a tariff)",
           "confidence", "confirmed", "evidence_source"])
ev = st.dataframe(view, on_select="rerun", selection_mode="single-row", hide_index=True, width="stretch",
                  column_config={"confidence": st.column_config.ProgressColumn("confidence", min_value=0, max_value=1, format="%.2f"),
                                 "identified": st.column_config.NumberColumn(format="%.2f"),
                                 "indicator (not a tariff)": st.column_config.NumberColumn(format="%.2f")},
                  alt="Tariff detections per invoice line with method, amount, confidence and evidence source.")
if ev.selection.rows:
    d = rows[ev.selection.rows[0]]
    with st.container(border=True):
        st.subheader(f"{LABEL[d['status']]} · {d['invoice_no']} line {d['line_no']}")
        st.write(f"**Reason:** {d['reason']}")
        st.write(f"**Evidence source:** {d['evidence_source']} · **Method:** {d['method']} · **Confidence:** {d['confidence']:.2f}")
        det = d.get("details") or {}
        if "previous_price" in det:
            a, b, c, e = st.columns(4)
            a.metric("Previous unit price", det["previous_price"])
            b.metric("Baseline (non-flagged median)", det["baseline_price"])
            c.metric("Price difference", det["diff"])
            e.metric("Increase vs baseline", f"{det['pct_vs_baseline']}%")
            st.caption("A price increase is only a potential tariff indicator, not proof.")
        if d["method"].split("+")[0] in ("EXPLICIT_TERM", "HIDDEN_SURCHARGE", "NONE") or d["status"] in ("EXPLICIT_TARIFF", "POSSIBLE_HIDDEN_TARIFF"):
            with st.form(f"detfb_{d['invoice_no']}_{d['line_no']}"):
                st.markdown("**Is this classification wrong?** (charge lines only)")
                right = st.selectbox("Correct classification", ["EXPLICIT_TARIFF", "POSSIBLE_HIDDEN_TARIFF", "NO_TARIFF_EVIDENCE"],
                                     format_func=LABEL.get)
                why = st.text_input("Reason")
                if st.form_submit_button("Record correction", icon=":material/school:") and need_reviewer():
                    from components.ui import reviewer
                    ok, p = api.post("/detections/feedback", json=dict(invoice_no=d["invoice_no"], line_no=d["line_no"],
                                                                       correct_status=right, reviewer=reviewer(), reason=why))
                    result(ok, p, "Correction stored. Consolidate it on the Feedback page to learn from it.")
st.download_button("Download filtered detections (CSV)", view.to_csv(index=False), "tariff_detections.csv", "text/csv",
                   icon=":material/download:")
