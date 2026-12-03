import streamlit as st

from components import api

cfg = api.get("/config")
t1, t2, t3, t4 = st.tabs(["AI provider", "Data and processing", "Application", "SAP connection"])
with t1:
    st.write(f"Active mode: **{cfg['ai_active']}** (configured: {cfg['ai_mode']}) · API key configured: **{cfg['api_key_configured']}**")
    st.caption("Mock mode needs no key and makes no external calls. The key is held in the API process memory only; it is never stored or shown.")
    with st.form("ai"):
        mode = st.segmented_control("Mode", ["mock", "claude", "openrouter"], default=cfg["ai_mode"],
                                    format_func=lambda m: {"mock": "Mock (deterministic)", "claude": "Claude API", "openrouter": "OpenRouter"}[m])
        model = st.text_input("Claude model", cfg["claude_model"])
        key = st.text_input("Anthropic API key (optional, session only)", type="password")
        orm = st.text_input("OpenRouter model (free models end in :free)", cfg["openrouter_model"])
        ork = st.text_input(f"OpenRouter API key (optional, session only; configured: {cfg['openrouter_key_configured']})", type="password")
        if st.form_submit_button("Apply", icon=":material/save:"):
            ok, p = api.post("/config", json=dict(ai_mode=mode, claude_model=model, anthropic_api_key=key or None,
                                                  openrouter_model=orm, openrouter_api_key=ork or None))
            st.success("Applied") if ok else st.error(p)
            st.rerun() if ok else None
with t2:
    st.subheader("Reprocess", anchor=False)
    st.write("Rebuilds detection, matching, calculation and unreviewed claims from current data. Reviewed claims, decisions, feedback, ledger and audit history are kept.")
    if st.button("Reprocess (keep review history)", icon=":material/refresh:"):
        ok, p = api.post("/pipeline/reprocess")
        st.success(f"Done. Protected claims: {len(p['protected_claims'])}") if ok else st.error(p)
    st.divider()
    st.subheader("Reset or regenerate the sample dataset", anchor=False)
    st.warning("This wipes the database, including all review decisions, feedback, ledger and audit history, and reloads synthetic data.",
               icon=":material/warning:")
    regen = st.toggle("Also regenerate the sample files (data/)", value=True)
    sure = st.checkbox("I understand this deletes review history")
    if st.button("Reset and run pipeline", type="primary", disabled=not sure, icon=":material/restart_alt:"):
        with st.spinner("Generating data and running the pipeline..."):
            ok, p = api.post("/pipeline/run", regenerate_data=str(regen).lower())
        st.success(f"Loaded. Claims generated: {p['claims']['claims']}") if ok else st.error(p)
with t3:
    h = cfg["database"]
    (st.success if h["ok"] else st.error)(f"Database: {h['backend']} · {'healthy' if h['ok'] else h.get('error')}", icon=":material/database:")
    st.json({k: v for k, v in cfg.items() if k != "database"})
with t4:
    sap = api.get("/sap/status")
    st.info(f"Adapter: **{sap['adapter']}** · Live connection: **{'yes' if sap['live'] else 'no (demo)'}**", icon=":material/cable:")
    st.caption(sap["note"])
    with st.container(horizontal=True):
        for f in sap["feeds"]:
            st.metric(f["feed"], f["records"], border=True)
    st.caption("The pipeline reads SAP data only through this adapter interface, so swapping in a live S/4HANA adapter "
               "needs no change to detection, matching or calculation.")
