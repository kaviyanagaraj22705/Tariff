import pandas as pd
import streamlit as st

from components import api, charts
from components.ui import df, need_reviewer, result, reviewer

fb = api.get("/feedback")
rv = api.get("/reviews/summary")
ev = api.get("/evaluation")

tab_fb, tab_learn = st.tabs(["Corrections and evaluation", "Learning loop"])
with tab_fb:
    st.subheader("Reviewer corrections", anchor=False)
    total_dec = sum(rv.values())
    with st.container(horizontal=True):
        st.metric("Corrections recorded", len(fb), border=True)
        st.metric("Approvals", rv.get("APPROVE", 0), border=True)
        st.metric("Edits", rv.get("EDIT", 0), border=True)
        st.metric("Rejections", rv.get("REJECT", 0), border=True)
        st.metric("Reviewer acceptance rate", f"{rv.get('APPROVE', 0) / total_dec:.0%}" if total_dec else "n/a", border=True,
                  help="Approvals divided by all review decisions.")
    if fb:
        cats = pd.Series([f["category"] for f in fb]).value_counts().rename("corrections")
        charts.bar(cats.to_frame(), horizontal=True, description="Number of reviewer corrections by error category")
        st.dataframe(df(fb, ["created_at", "category", "claim_id", "reviewer", "reason", "original_value", "corrected_value"]),
                     hide_index=True, width="stretch", alt="Stored reviewer corrections with original and corrected values")
    else:
        st.caption("No corrections yet. Edit or reject a claim on the Claim review page to create feedback.")

    st.subheader("Pipeline evaluation on the synthetic dataset", anchor=False)
    st.caption("Measured against labels generated with the data. This shows internal consistency, not production accuracy. "
               "Improvement from learning is shown only in the Learning loop tab, on a held-out dataset.")
    rows = [dict(metric=k, target=v.get("target", "-"), actual=(f"{v['value']:.1%}" if isinstance(v["value"], float) else str(v["value"])),
                 met=("yes" if v.get("met") else "no") if "met" in v else "-", detail=v["detail"]) for k, v in ev.items()]
    st.dataframe(df(rows), hide_index=True, width="stretch", alt="Evaluation metrics: target versus measured value on the synthetic dataset")

with tab_learn:
    st.write("Reviewer corrections are turned into **stored, inspectable rules**: charge phrases the detector should treat as "
             "explicit, hidden or non-tariff, and supplier name aliases. No model is retrained and the recovery calculation is never affected. "
             "A phrase needs corrections on at least 2 distinct invoice lines; contradicting corrections make a rule CONFLICT and it is not applied.")
    rules = api.get("/learning/rules")
    b1, b2, b3 = st.columns(3)
    if b1.button("Consolidate corrections into rules", icon=":material/merge:"):
        ok, p = api.post("/learning/consolidate")
        result(ok, p, f"Rules updated: {p}" if ok else "")
        if ok:
            st.rerun()
    if b2.button("Simulate a training run", icon=":material/science:",
                 help="Runs the pipeline on a separate TRAIN dataset, lets a labelled simulated reviewer correct its mistakes "
                      "using generator labels, and stores that feedback here. Use it to demonstrate the loop without real reviewers."):
        with st.spinner("Running the training pipeline..."):
            ok, p = api.post("/learning/simulate-training")
        result(ok, p, f"{p['simulated_corrections']} simulated corrections stored" if ok else "")
        if ok:
            st.rerun()
    if b3.button("Evaluate on held-out data", type="primary", icon=":material/fact_check:",
                 help="Runs the whole pipeline on a different HOLD-OUT dataset twice: without and with the active rules."):
        with st.spinner("Running before/after pipelines on the hold-out dataset..."):
            ok, p = api.post("/learning/evaluate")
        result(ok, p, "Evaluation finished" if ok else "")
        if ok:
            st.rerun()
    if rules:
        st.dataframe(df(rules, ["rule_id", "kind", "value", "supplier_id", "support", "status"]), hide_index=True, width="stretch",
                     alt="Learned rules with kind, phrase or alias, supporting corrections and status")
        c1, c2, c3 = st.columns([1, 1, 1])
        rid = c1.selectbox("Rule", [r["rule_id"] for r in rules],
                           format_func=lambda i: next(f"#{r['rule_id']} {r['kind']} · {r['value']}" for r in rules if r["rule_id"] == i))
        cur = next(r for r in rules if r["rule_id"] == rid)
        target = "DISABLED" if cur["status"] == "ACTIVE" else "ACTIVE"
        c2.write("")
        if c2.button(f"Set {target.lower()}", key="rulestatus") and need_reviewer():
            ok, p = api.post(f"/learning/rules/{rid}/status", json=dict(status=target, actor=reviewer()))
            result(ok, p, f"Rule {target.lower()}")
            if ok:
                st.rerun()
    else:
        st.caption("No rules yet. Correct detections on the Tariff detection page, then consolidate; or run the simulated training.")

    res = api.get("/learning/result")
    st.subheader("Before and after on the held-out dataset", anchor=False)
    if not res:
        st.caption("Not evaluated yet.")
    else:
        st.caption(f"Run {res['generated_at']} · {res['rules_applied']} active rules applied · "
                   f"{res['corrections']['total']} corrections stored ({res['corrections']['simulated']} simulated)")
        fmt = lambda m, v: (f"{v:.0%}" if not m.endswith("false_positives") else str(int(v)))  # noqa: E731
        rows = [dict(metric=m["metric"], before=fmt(m["metric"], m["before"]), after=fmt(m["metric"], m["after"]),
                     change=m["change"], detail=f"{m['before_detail']} -> {m['after_detail']}") for m in res["metrics"]]
        st.dataframe(df(rows), hide_index=True, width="stretch", alt="Held-out metrics before and after applying learned rules")
        acc = res["reviewer_acceptance"]
        st.write("Real reviewer acceptance rate (approvals / decisions): " +
                 (f"**{acc['acceptance_rate']:.0%}** over {sum(acc['decisions'].values())} decisions" if acc["acceptance_rate"] is not None
                  else "n/a - no claim decisions yet"))
        st.write("Corrections by category: " + ", ".join(f"{k} {v}" for k, v in res["corrections"]["by_category"].items()))
        for c in res["caveats"]:
            st.caption(c)
