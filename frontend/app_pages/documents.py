import json

import streamlit as st

from components import api
from components.ui import df

docs = api.get("/documents")
if not docs:
    st.info("No documents. Run the pipeline from Settings.", icon=":material/info:")
    st.stop()

TYPE_LABEL = {"CONTRACT": "Contract", "AMENDMENT": "Amendment", "INVOICE_PDF": "Invoice PDF", "REFUND_NOTICE": "Refund notice"}
c1, c2, c3 = st.columns([2, 2, 3])
types = c1.multiselect("Document type", list(TYPE_LABEL), default=list(TYPE_LABEL), format_func=TYPE_LABEL.get)
only_issues = c2.toggle("Only documents needing review")
q = c3.text_input("Search reference or file name")
rows = [d for d in docs if d["doc_type"] in types and (not only_issues or d["extraction_status"] != "OK")
        and (not q or q.lower() in (d["path"] + str(d["reference"])).lower())]
st.caption(f"{len(rows)} of {len(docs)} documents")
table = df([{**d, "file": d["path"].replace("\\", "/").split("/")[-1], "issue_count": len(d.get("issues") or [])} for d in rows],
           ["doc_id", "doc_type", "file", "reference", "supplier_id", "extraction_status", "extraction_method", "issue_count"])
event = st.dataframe(table, on_select="rerun", selection_mode="single-row", hide_index=True, width="stretch",
                     alt="Source documents with extraction status; select a row to inspect it.")

sel = event.selection.rows
if sel:
    d = rows[sel[0]]
    st.divider()
    left, right = st.columns(2)
    with left:
        st.subheader(f"{d['reference'] or d['path'].replace(chr(92), '/').split('/')[-1]}")
        st.write(f"**Status:** {d['extraction_status']} · **Method:** {d['extraction_method']} · **Pages:** {d['page_count']}")
        if d.get("issues"):
            for i in d["issues"]:
                st.warning(i, icon=":material/flag:")
        else:
            st.success("No extraction issues", icon=":material/check:")
        st.markdown("**Extracted fields (structured)**")
        st.json(d.get("extracted") or {}, expanded=1)
        if st.button("Reprocess this document", icon=":material/refresh:", key=f"rp_{d['doc_id']}"):
            ok, p = api.post(f"/documents/{d['doc_id']}/reprocess")
            st.success("Re-extracted") if ok else st.error(p)
    with right:
        st.subheader("Original document")
        if d["path"].lower().endswith(".pdf"):
            pg = st.number_input("Page", 1, max(1, d["page_count"]), 1, key=f"pg_{d['doc_id']}")
            img = api.get(f"/documents/{d['doc_id']}/preview", page=int(pg))
            st.image(img, alt=f"Page {pg} of the original {TYPE_LABEL[d['doc_type']].lower()} PDF", width="stretch")
        else:
            st.code(api.get(f"/documents/{d['doc_id']}/preview").decode("utf-8"), language=None)

st.divider()
with st.expander("Upload an additional document"):
    sups = api.get("/summary")
    with st.form("upload"):
        t = st.selectbox("Document type", list(TYPE_LABEL), format_func=TYPE_LABEL.get)
        sid = st.text_input("Supplier ID (required for contracts and amendments)", placeholder="SUP-1001")
        f = st.file_uploader("File (.pdf, .eml, .txt)", type=["pdf", "eml", "txt"])
        if st.form_submit_button("Upload and extract", icon=":material/upload:") and f:
            ok, p = api.upload("/documents/upload", dict(doc_type=t, supplier_id=sid), f.name, f.getvalue())
            if ok:
                st.success(f"Extracted: status {p['extraction_status']}. Use Settings → Reprocess to match new notices.")
            else:
                st.error(p)
