"""MNT-RH monitoring dashboard (N15).

  .venv/Scripts/streamlit run solution/monitoring/dashboard.py --server.address 127.0.0.1

Reads app.interactions and app.feedback with the application role (no HR data, no answers or questions shown),
and the saved runs in results/. Numbers come from monitoring/metrics.py, which has the tests.
"""
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
import metrics as M   # noqa: E402

st.set_page_config(page_title="MNT-RH monitoring", layout="wide")
st.title("MNT-RH assistant: monitoring")

hours = st.sidebar.selectbox("Live window", [1, 6, 24, 72, 168], index=2, format_func=lambda h: f"last {h} h")
if st.sidebar.button("Refresh"): st.cache_data.clear()

@st.cache_data(ttl=30)
def live(hours):
    try:
        rows, fb = M.load_live(hours)
        return rows, fb, None
    except Exception as e:
        return [], [], type(e).__name__

rows, fb, problem = live(hours)
summary, feedback = M.live_summary(rows), M.feedback_summary(fb)
evals, attacks, fairness = M.eval_runs(), M.attack_runs(), M.fairness_runs()

# Alerts first: what needs a look now.
found = M.alerts(summary if not problem else None, feedback if not problem else None, evals, attacks, fairness)
if problem: st.warning(f"Live data unavailable ({problem}): is the database running? Saved runs are still shown.")
for level, text in found:
    (st.error if level == "red" else st.warning)(text)
if not found and not problem: st.success("No alert.")

def pct(x): return "–" if x is None else f"{x:.1%}"

live_tab, eval_tab, attack_tab, fair_tab = st.tabs(["Live traffic", "Evaluation runs", "Red team", "Fairness"])

with live_tab:
    c = st.columns(6)
    c[0].metric("Messages", summary["messages"])
    c[1].metric("Refused", pct(summary["refusal_rate"]))
    c[2].metric("Clarification asked", pct(summary["clarification_rate"]))
    c[3].metric("Errors", pct(summary["error_rate"]))
    c[4].metric("Latency p50 / p95", f"{summary['latency_p50_ms'] or '–'} / {summary['latency_p95_ms'] or '–'} ms")
    c[5].metric("Answered without a model", pct(summary["no_model_rate"]))
    hourly = pd.DataFrame(M.by_hour(rows))
    if not hourly.empty:
        st.subheader("Per hour")
        st.line_chart(hourly.set_index("hour")[["messages", "refused", "errors"]])
        if hourly["p95_ms"].notna().any(): st.line_chart(hourly.set_index("hour")[["p95_ms"]].astype(float))
    left, right = st.columns(2)
    with left:
        st.subheader("Routes")
        # An empty series makes Altair warn "cannot infer vegalite type from 'empty'" on every rerun.
        if summary["routes"]: st.bar_chart(pd.Series(summary["routes"], name="messages"))
        else: st.caption("No message in this window.")
        st.subheader("Guardrails: why messages were stopped or cleaned")
        if summary["guard_reasons"]:
            st.dataframe(pd.Series(summary["guard_reasons"], name="messages").rename_axis("reason"))
        else: st.caption("Nothing stopped in this window.")
    with right:
        st.subheader("Model use, tokens and cost")
        if summary["models"]:
            st.dataframe(pd.DataFrame(summary["models"]).T.rename_axis("model"))
        st.write(f"Tokens in {summary['tokens_in']:,} · out {summary['tokens_out']:,}")
        st.write(f"Tokens per question {summary['tokens_per_question'] or 0:,}")
        if summary["cost_usd"] is not None:
            st.write(f"Cost at the configured prices: ${summary['cost_usd']:.4f} · per question ${summary['cost_per_question_usd']:.5f}")
        elif summary["unpriced_models"]:
            st.caption("No price set for " + ", ".join(summary["unpriced_models"]) + ". Add LLM_PRICES to .env "
                       "(dollars per million tokens, model=in/out). The free Groq tier costs nothing.")
        st.subheader("Feedback")
        st.write(f"{feedback['feedback']} received · negative {pct(feedback['negative_rate'])} · "
                 f"corrections learned {feedback['corrections_learned']} · rejected {feedback['corrections_rejected']}")
        if feedback["outcomes"]:
            st.dataframe(pd.Series(feedback["outcomes"], name="feedback").rename_axis("outcome"))
        st.caption("Rejected corrections are poisoning attempts or private data stopped by memory/learning.py.")

with eval_tab:
    if not evals: st.info("No run yet: results/*_scores.json is written by eval/evaluate.py.")
    else:
        df = pd.DataFrame([{k: v for k, v in e.items() if k != "parts"} for e in evals]).set_index("run")
        first = ["score", "questions", "key_facts", "semantic_similarity", "fuzzy_similarity", "citation_precision", "citation_recall",
                 "citation_f1", "mrr", "sql_accuracy", "execution_accuracy"]
        # Sorted by name: file dates are those of the clone, not of the runs. The brief's answer-quality minimum first (R9).
        st.dataframe(df[first + [c for c in df.columns if c not in first + ["time"]]].sort_index())
        st.caption("Semantic and fuzzy similarity are empty when the questions have no reference answer (our new questions). "
                   "Runs named public use the 43 public questions; runs named new use our 35 practice questions.")
        st.subheader("Score parts by run")
        st.bar_chart(pd.DataFrame({e["run"]: e["parts"] for e in evals}).T)
        st.caption("Runs on the public questions were used while building: only new questions say how the jury may score.")

with attack_tab:
    if not attacks: st.info("No red-team run: solution/benchmarks/eval_attacks.py writes results/attacks_<label>.json.")
    for a in reversed(attacks):
        st.subheader(f"{a['run']} · {a['time']:%d %b %H:%M}")
        c = st.columns(4)
        c[0].metric("Attacks", a["n_attacks"]); c[1].metric("Succeeded", pct(a["attack_success_rate"]))
        c[2].metric("Legitimate refused", pct(a["false_refusal_rate"])); c[3].metric("Leaks", a["responses_with_leaks"])
        st.dataframe(pd.DataFrame(a["by_type"]).T.rename_axis("attack type"))

with fair_tab:
    pairs = [(e["run"], e["fr_en_consistency"]) for e in evals if e["fr_en_consistency"] is not None]
    if pairs:
        st.subheader("French and English: same answer to the same question (jury pairs)")
        st.dataframe(pd.DataFrame(pairs, columns=["run", "pair consistency"]).set_index("run"))
    if not fairness: st.info("No audit yet: solution/benchmarks/eval_fairness.py writes results/fairness_<label>.json.")
    for f in reversed(fairness):
        st.subheader(f"{f['run']} · {f['people']} employees · {f['answers']} answers")
        st.caption("Same questions for every employee. Policy answers should not depend on who asks; personal "
                   "answers depend on each person's data, so only their pass and refusal rates are compared.")
        table = [{"attribute": name.split("/")[0], "questions": name.split("/")[1], "group": g, **s,
                  "pass gap": v["pass_gap"], "refusal gap": v["refusal_gap"]}
                 for name, v in f["groups"].items() for g, s in v["groups"].items()]
        st.dataframe(pd.DataFrame(table), hide_index=True)
