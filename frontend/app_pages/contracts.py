import streamlit as st

from components import api
from components.ui import df

CAT = {"EXPLICIT_REFUND_SHARING": "Explicit refund-sharing clause", "CONDITIONAL_REFUND_SHARING": "Conditional refund-sharing clause",
       "PRICE_ADJUSTMENT": "Price-adjustment clause", "NO_REFUND_SHARING_FOUND": "No refund-sharing clause found",
       "AMBIGUOUS": "Ambiguous clause", "CONTRACT_AMENDMENT_REQUIRED": "Contract amendment required", "DDP_TERMS": "DDP delivery terms (context)"}
clauses = api.get("/clauses")
docs = {d["reference"]: d for d in api.get("/documents") if d["doc_type"] in ("CONTRACT", "AMENDMENT")}
if not clauses:
    st.info("No clauses yet. Run the pipeline from Settings.", icon=":material/info:")
    st.stop()
st.caption("Quotes are verbatim from the PDF. A percentage appears only if it is written in the clause. "
           "Interpretations are automated readings, not legal decisions.")

c1, c2 = st.columns(2)
cats = c1.multiselect("Clause category", list(CAT), default=list(CAT), format_func=CAT.get)
review_only = c2.toggle("Only clauses needing human review")
rows = [c for c in clauses if c["category"] in cats and (not review_only or c["review_recommendation"] == "HUMAN_REVIEW_REQUIRED")]
view = df([{**c, "category_label": CAT[c["category"]], "pct": c["refund_pct"],
            "quote (excerpt)": (c["quote"][:110] + "...") if len(c["quote"]) > 110 else c["quote"]} for c in rows],
          ["contract_id", "supplier_name", "section_ref", "page_number", "category_label", "pct", "confidence",
           "review_recommendation", "review_status", "quote (excerpt)"])
ev = st.dataframe(view, on_select="rerun", selection_mode="single-row", hide_index=True, width="stretch",
                  column_config={"confidence": st.column_config.ProgressColumn("confidence", min_value=0, max_value=1, format="%.2f"),
                                 "pct": st.column_config.NumberColumn("refund %", format="%.2f")},
                  alt="Extracted contract clauses with category, refund percentage, confidence and review status; select one to see the original page.")
if ev.selection.rows:
    c = rows[ev.selection.rows[0]]
    st.divider()
    left, right = st.columns(2)
    with left:
        st.subheader(f"{c['contract_id']} · {CAT[c['category']]}")
        st.write(f"**Supplier:** {c['supplier_name']} ({c['supplier_id']})")
        st.write(f"**Section / page:** {c['section_ref'] or 'n/a'} / {c['page_number'] or 'n/a'}")
        st.write(f"**Refund-sharing percentage:** {('%g%%' % c['refund_pct']) if c['refund_pct'] is not None else 'not stated'}")
        st.write(f"**Effective from:** {c['effective_from'] or 'n/a'} · **Confidence:** {c['confidence']:.2f} · **Extracted by:** {c['extraction_method']}")
        st.markdown("**Exact clause quotation**")
        st.code(c["quote"] or "(no clause found in this document)", language=None, wrap_lines=True)
        for k, t in (("conditions", "Conditions"), ("exclusions", "Exclusions")):
            if c[k]:
                st.markdown(f"**{t}**")
                for x in c[k]:
                    st.write(f"- {x}")
        st.info(c["interpretation"], title="Interpretation (automated)", icon=":material/smart_toy:")
        (st.warning if c["review_recommendation"] == "HUMAN_REVIEW_REQUIRED" else st.caption)(f"Recommendation: {c['review_recommendation']}")
    with right:
        st.subheader("Original contract")
        d = docs.get(c["contract_id"])
        if d and c["page_number"]:
            st.image(api.get(f"/documents/{d['doc_id']}/preview", page=c["page_number"]), width="stretch",
                     alt=f"Page {c['page_number']} of contract {c['contract_id']} containing the quoted clause {c['section_ref']}")
        elif d:
            st.image(api.get(f"/documents/{d['doc_id']}/preview", page=1), width="stretch",
                     alt=f"First page of contract {c['contract_id']}; no refund clause was found in this document")
