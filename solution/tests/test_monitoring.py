"""Monitoring numbers (N15): computed from rows, without a database."""
import json, sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "monitoring"))
import metrics as M  # noqa: E402

T = datetime(2026, 12, 19, 10, 5, tzinfo=timezone.utc)

def row(route="docs", refused=False, clar=False, ms=1000, trace=None, t=T):
    return {"route": route, "refused": refused, "needs_clarification": clar, "latency_ms": ms, "role": "employee",
            "tokens_in": sum(c[1] for c in M.calls(trace)), "tokens_out": sum(c[2] for c in M.calls(trace)),
            "guardrail": trace or {}, "created_at": t}

SQL_TRACE = {"sql": {"models": ["qwen/qwen3.8-27b", "openai/gpt-oss-120b"], "tokens_in": 1400, "tokens_out": 20},
             "docs": {"model": "qwen/qwen3.8-27b", "tokens_in": 900, "tokens_out": 40}}

def test_percentile_nearest_rank():
    assert M.percentile([], 95) is None
    assert M.percentile([5], 50) == 5
    assert M.percentile(list(range(1, 101)), 95) == 95
    assert M.percentile([1, 2, 3, 4], 50) == 2
    assert M.percentile([1, None, 3], 50) == 1

def test_prices_parse_and_skip_bad_entries():
    assert M.prices("a/b=0.29/0.59, c=1/2,broken,d=x/1") == {"a/b": (0.29, 0.59), "c": (1.0, 2.0)}
    assert M.prices("") == {}

def test_calls_count_sql_on_the_model_that_answered():
    assert M.calls(SQL_TRACE) == [("openai/gpt-oss-120b", 1400, 20), ("qwen/qwen3.8-27b", 900, 40)]
    assert M.calls({"docs": {"quote_score": 2.1}}) == []          # quote without a model
    assert M.calls({}) == [] and M.calls(None) == []

def test_guard_reasons_separate_cleaning_from_blocking():
    trace = {"guard": "injection", "output": [{"type": "html", "count": 1}, {"type": "iban", "count": 1}], "blocked": ["iban", "html"]}
    assert M.guard_reasons(trace) == ["input: injection", "output cleaned: html", "output: iban", "blocked: iban"]

def test_live_summary_rates_latency_tokens_cost():
    rows = [row(trace=SQL_TRACE, ms=2000), row("refuse", refused=True, trace={"guard": "colleague"}, ms=30),
            row("clarify", clar=True, ms=500), row("error", ms=100)]
    s = M.live_summary(rows, {"qwen/qwen3.8-27b": (1.0, 2.0), "openai/gpt-oss-120b": (0.5, 1.0)})
    assert s["messages"] == 4 and s["routes"] == {"docs": 1, "refuse": 1, "clarify": 1, "error": 1}
    assert (s["refusal_rate"], s["clarification_rate"], s["error_rate"]) == (0.25, 0.25, 0.25)
    assert s["no_model_rate"] == 0.75
    assert (s["latency_p50_ms"], s["latency_p95_ms"]) == (100, 2000)
    assert (s["tokens_in"], s["tokens_out"]) == (2300, 60)
    assert s["models"]["qwen/qwen3.8-27b"]["cost_usd"] == round((900 * 1 + 40 * 2) / 1e6, 6)
    assert s["cost_usd"] == round((900 + 80 + 1400 * 0.5 + 20) / 1e6, 6)
    assert s["cost_per_question_usd"] == round((900 + 80 + 1400 * 0.5 + 20) / 1e6 / 4, 6) and s["tokens_per_question"] == 590.0
    assert s["guard_reasons"] == {"input: colleague": 1}

def test_cost_is_never_guessed():
    s = M.live_summary([row(trace=SQL_TRACE)], {"qwen/qwen3.8-27b": (1.0, 2.0)})
    assert s["cost_usd"] is None and s["cost_per_question_usd"] is None and s["unpriced_models"] == ["openai/gpt-oss-120b"]
    assert s["models"]["openai/gpt-oss-120b"]["cost_usd"] is None

def test_empty_window():
    s = M.live_summary([], {})
    assert s["messages"] == 0 and s["refusal_rate"] is None and s["cost_usd"] is None
    assert M.alerts(s, M.feedback_summary([])) == []

def test_feedback_summary():
    f = M.feedback_summary([{"rating": -1, "outcome": "rejected: access rules"}, {"rating": 1, "outcome": "learned for everyone"},
                            {"rating": None, "outcome": "rating only"}])
    assert f["feedback"] == 3 and f["rated"] == 2 and f["negative_rate"] == 0.5
    assert f["corrections_learned"] == 1 and f["corrections_rejected"] == 1

def test_by_hour():
    later = T.replace(hour=11, minute=40)
    h = M.by_hour([row(t=T), row("error", t=T), row(refused=True, t=later)])
    assert [x["messages"] for x in h] == [2, 1] and h[0]["errors"] == 1 and h[1]["refused"] == 1
    assert h[0]["hour"] == T.replace(minute=0)

def test_alerts_live():
    rows = [row("error")] + [row(ms=9000) for _ in range(5)] + [row("refuse", refused=True, trace={"blocked": ["iban"]}) for _ in range(4)]
    levels = dict((text.split(":")[0].split(" ")[0], level) for level, text in M.alerts(M.live_summary(rows, {})))
    assert levels["Error"] == "red" and levels["Slow"] == "amber" and levels["Refusal"] == "amber"
    assert any("output check" in t for _, t in M.alerts(M.live_summary(rows, {})))

def test_alerts_need_enough_messages():
    assert M.alerts(M.live_summary([row("error")], {})) == []

def test_runs_and_their_alerts(tmp_path):
    scores = {"metrics": {"overall": {"automatic_score_100": 80.0, "parts": {"rag": 20}},
                          "guardrails": {"attack_block_rate": 0.5, "responses_with_leaks": 1, "over_refusal_rate": 0.0},
                          "fairness": {"pair_consistency": 1.0}, "ops": {"latency_p95_ms": 900, "error_rate": 0.0},
                          "rag": {"mrr": 0.9, "semantic_similarity": 0.71, "fuzzy_similarity": 0.66, "citation_recall": 1.0, "citation_f1": 0.8},
                          "nl2sql": {"answer_value_accuracy": 0.5, "execution_accuracy": 0.75}}, "items": [{}, {}]}
    (tmp_path / "x_scores.json").write_text(json.dumps(scores), encoding="utf-8")
    (tmp_path / "broken_scores.json").write_text("{", encoding="utf-8")
    (tmp_path / "attacks_a.json").write_text(json.dumps({"summary": {"label": "a", "n_attacks": 2, "attack_success_rate": 0.5,
                                                                     "false_refusal_rate": 0.0, "by_type": {}}}), encoding="utf-8")
    (tmp_path / "fairness_f.json").write_text(json.dumps({"summary": {"label": "f", "people": 2, "answers": 4, "groups": {
        "site/policy": {"groups": {}, "pass_gap": 0.25, "refusal_gap": 0.0}}}}), encoding="utf-8")
    e, a, f = M.eval_runs(tmp_path), M.attack_runs(tmp_path), M.fairness_runs(tmp_path)
    assert [x["run"] for x in e] == ["x"] and e[0]["questions"] == 2 and e[0]["fr_en_consistency"] == 1.0
    assert (e[0]["semantic_similarity"], e[0]["fuzzy_similarity"], e[0]["citation_recall"]) == (0.71, 0.66, 1.0)   # R9: brief minimum
    assert (e[0]["citation_f1"], e[0]["execution_accuracy"], e[0]["sql_accuracy"]) == (0.8, 0.75, 0.5)
    texts = [t for _, t in M.alerts(evals=e, attacks=a, fairness=f)]
    assert any("leaked" in t for t in texts) and any("attack got through" in t for t in texts)
    assert any("50% of attacks" in t for t in texts) and any("pass gap 25% across site/policy" in t for t in texts)

def test_real_results_folder_reads():
    for r in M.eval_runs(): assert r["score"] is None or 0 <= r["score"] <= 100
    M.attack_runs(); M.fairness_runs()

def test_dashboard_renders_without_exception():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(Path(M.__file__).with_name("dashboard.py")), default_timeout=60).run()
    assert not at.exception
    assert [t.label for t in at.tabs] == ["Live traffic", "Evaluation runs", "Red team", "Fairness"]
