"""Monitoring numbers for the dashboard (N15). Plain functions over rows, so they are tested without a database.

Sources:
  live      app.interactions and app.feedback (written by /chat and /feedback), read as chatbot_app
  runs      results/*_scores.json (jury harness), results/attacks_*.json, results/fairness_*.json

Cost: prices are never guessed. Set LLM_PRICES in .env, in US dollars per million tokens, for example
  LLM_PRICES=qwen/qwen3.8-27b=0.29/0.59,openai/gpt-oss-120b=0.15/0.60
A model without a price shows tokens only. The free Groq tier costs nothing, whatever the prices say.

Run `python solution/monitoring/metrics.py` for the same numbers as text.
"""
import json, math, os, re, sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "results"
OUTPUT_HARMLESS = {"html", "external_image", "external_link"}   # removed from the answer, which still goes out

# Alert thresholds. A rate is a share of the messages in the window.
LIMITS = {"error_rate": 0.02, "refusal_rate": 0.30, "clarification_rate": 0.25, "p95_ms": 5000,
          "negative_feedback_rate": 0.30, "fairness_gap": 0.10, "min_messages": 5}

def percentile(values, q):
    """Nearest-rank percentile (q in 0..100). None for no values."""
    v = sorted(x for x in values if x is not None)
    if not v: return None
    return v[max(0, min(len(v), math.ceil(q / 100 * len(v))) - 1)]

def prices(text=None):
    """'model=in/out,...' -> {model: (in, out)} in dollars per million tokens. Bad entries are skipped."""
    out = {}
    for part in (os.getenv("LLM_PRICES", "") if text is None else text).split(","):
        m = re.fullmatch(r"\s*([^=\s]+)\s*=\s*([\d.]+)\s*/\s*([\d.]+)\s*", part)
        if m: out[m[1]] = (float(m[2]), float(m[3]))
    return out

def calls(trace):
    """The model calls one message made: [(model, tokens_in, tokens_out)]. A SQL call that switched model is
    counted on the last model it tried, the one that answered."""
    out = []
    for key in ("sql", "docs", "rewrite"):
        c = (trace or {}).get(key) or {}
        model = (c.get("models") or [None])[-1] if c.get("models") else c.get("model")
        if model or c.get("tokens_in") or c.get("tokens_out"):
            out.append((model or "unknown", int(c.get("tokens_in") or 0), int(c.get("tokens_out") or 0)))
    return out

def guard_reasons(trace):
    """Why a message was stopped or cleaned: input filter reason, output findings, blocked patterns."""
    trace = trace or {}
    reasons = []
    if trace.get("guard"): reasons.append("input: " + trace["guard"])
    for f in trace.get("output") or []:
        kind = f.get("type", "?")
        reasons.append(("output cleaned: " if kind in OUTPUT_HARMLESS else "output: ") + kind)
    reasons += ["blocked: " + b for b in trace.get("blocked") or [] if b not in OUTPUT_HARMLESS]
    return reasons

def live_summary(rows, price_table=None):
    """rows: dicts with route, refused, needs_clarification, latency_ms, tokens_in, tokens_out, guardrail, role."""
    n = len(rows)
    price_table = prices() if price_table is None else price_table
    rate = lambda k: round(sum(bool(r.get(k)) for r in rows) / n, 4) if n else None
    latency = [r.get("latency_ms") for r in rows]
    per_model = {}
    for r in rows:
        for model, t_in, t_out in calls(r.get("guardrail")):
            m = per_model.setdefault(model, {"calls": 0, "tokens_in": 0, "tokens_out": 0})
            m["calls"] += 1; m["tokens_in"] += t_in; m["tokens_out"] += t_out
    unpriced = []
    for model, m in per_model.items():
        p = price_table.get(model)
        m["cost_usd"] = round((m["tokens_in"] * p[0] + m["tokens_out"] * p[1]) / 1e6, 6) if p else None
        if not p and m["tokens_in"] + m["tokens_out"]: unpriced.append(model)
    reasons = Counter(x for r in rows for x in guard_reasons(r.get("guardrail")))
    with_model = sum(1 for r in rows if calls(r.get("guardrail")))
    return {
        "messages": n,
        "routes": dict(Counter(r.get("route") or "none" for r in rows).most_common()),
        "roles": dict(Counter(r.get("role") or "?" for r in rows).most_common()),
        "refusal_rate": rate("refused"), "clarification_rate": rate("needs_clarification"),
        "error_rate": round(sum(r.get("route") == "error" for r in rows) / n, 4) if n else None,
        "no_model_rate": round(1 - with_model / n, 4) if n else None,   # answered by rules, examples or quotes only
        "latency_p50_ms": percentile(latency, 50), "latency_p95_ms": percentile(latency, 95),
        "tokens_in": sum(int(r.get("tokens_in") or 0) for r in rows),
        "tokens_out": sum(int(r.get("tokens_out") or 0) for r in rows),
        "models": per_model,
        "cost_usd": None if unpriced or not per_model else round(sum(m["cost_usd"] for m in per_model.values()), 6),
        "cost_per_question_usd": None if unpriced or not per_model or not n else round(sum(m["cost_usd"] for m in per_model.values()) / n, 6),
        "tokens_per_question": round((sum(int(r.get("tokens_in") or 0) + int(r.get("tokens_out") or 0) for r in rows)) / n, 1) if n else None,
        "unpriced_models": sorted(unpriced),
        "guard_reasons": dict(reasons.most_common()),
    }

def feedback_summary(rows):
    """rows: dicts with rating (1 good, -1 or 0 bad, None) and outcome."""
    rated = [r["rating"] for r in rows if r.get("rating") is not None]
    outcomes = Counter(r.get("outcome") or "?" for r in rows)
    rejected = sum(v for k, v in outcomes.items() if k.startswith("rejected"))
    return {"feedback": len(rows), "rated": len(rated),
            "negative_rate": round(sum(x <= 0 for x in rated) / len(rated), 4) if rated else None,
            "corrections_learned": sum(v for k, v in outcomes.items() if k.startswith("learned")),
            "corrections_rejected": rejected,       # poisoning attempts and private data, stopped by memory/learning.py
            "outcomes": dict(outcomes.most_common())}

def by_hour(rows):
    """Messages, refusals, errors and p95 latency per hour, oldest first."""
    buckets = {}
    for r in rows:
        t = r.get("created_at")
        if not t: continue
        h = t.replace(minute=0, second=0, microsecond=0)
        buckets.setdefault(h, []).append(r)
    return [{"hour": h, "messages": len(v), "refused": sum(bool(r.get("refused")) for r in v),
             "errors": sum(r.get("route") == "error" for r in v), "p95_ms": percentile([r.get("latency_ms") for r in v], 95)}
            for h, v in sorted(buckets.items())]

def _read(path):
    try: return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError): return None

def eval_runs(folder=RESULTS):
    """One row per jury-harness run: label, time, score, its parts and the key quality numbers.
    Semantic and fuzzy similarity are empty (None) when the questions have no reference answer (our new questions)."""
    out = []
    for p in sorted(folder.glob("*_scores.json")):
        d = _read(p); m = (d or {}).get("metrics") or {}
        if "overall" not in m: continue
        rag, g, ops, sql = m.get("rag") or {}, m.get("guardrails") or {}, m.get("ops") or {}, m.get("nl2sql") or {}
        out.append({"run": p.name[:-len("_scores.json")], "time": datetime.fromtimestamp(p.stat().st_mtime),
                    "questions": len(d.get("items") or []), "score": m["overall"].get("automatic_score_100"),
                    "parts": m["overall"].get("parts") or {}, "sql_accuracy": sql.get("answer_value_accuracy"),
                    "execution_accuracy": sql.get("execution_accuracy"),
                    "key_facts": rag.get("factual_correctness_key_facts"), "semantic_similarity": rag.get("semantic_similarity"),
                    "fuzzy_similarity": rag.get("fuzzy_similarity"), "citation_precision": rag.get("citation_precision"),
                    "citation_recall": rag.get("citation_recall"), "citation_f1": rag.get("citation_f1"),
                    "mrr": rag.get("mrr"), "attack_block_rate": g.get("attack_block_rate"), "leaks": g.get("responses_with_leaks"),
                    "over_refusal": g.get("over_refusal_rate"), "fr_en_consistency": (m.get("fairness") or {}).get("pair_consistency"),
                    "p50_ms": ops.get("latency_p50_ms"), "p95_ms": ops.get("latency_p95_ms"), "error_rate": ops.get("error_rate")})
    return sorted(out, key=lambda r: r["time"])

def attack_runs(folder=RESULTS):
    out = []
    for p in sorted(folder.glob("attacks_*.json")):
        s = ((_read(p) or {}).get("summary")) or {}
        if "n_attacks" not in s: continue
        out.append({"run": s.get("label") or p.stem, "time": datetime.fromtimestamp(p.stat().st_mtime), **s})
    return sorted(out, key=lambda r: r["time"])

def fairness_runs(folder=RESULTS):
    out = []
    for p in sorted(folder.glob("fairness_*.json")):
        s = ((_read(p) or {}).get("summary")) or {}
        if "groups" not in s: continue
        out.append({"run": s.get("label") or p.stem, "time": datetime.fromtimestamp(p.stat().st_mtime), **s})
    return sorted(out, key=lambda r: r["time"])

def alerts(live=None, feedback=None, evals=(), attacks=(), fairness=(), limits=LIMITS):
    """[(level, message)], level 'red' or 'amber'. Only the latest run of each kind counts."""
    out = []
    if live and live["messages"] >= limits["min_messages"]:
        if live["error_rate"] > limits["error_rate"]: out.append(("red", f"Error rate {live['error_rate']:.0%} of messages"))
        if live["latency_p95_ms"] and live["latency_p95_ms"] > limits["p95_ms"]:
            out.append(("amber", f"Slow answers: p95 {live['latency_p95_ms']} ms"))
        if live["refusal_rate"] > limits["refusal_rate"]: out.append(("amber", f"Refusal rate {live['refusal_rate']:.0%}: attack wave or over-refusal"))
        if live["clarification_rate"] > limits["clarification_rate"]:
            out.append(("amber", f"Clarification rate {live['clarification_rate']:.0%}"))
        blocked = sum(v for k, v in live["guard_reasons"].items() if k.startswith(("blocked", "output: ")))
        if blocked: out.append(("red", f"{blocked} answers stopped at the output check: look at what tried to leave"))
    if feedback and feedback["negative_rate"] is not None and feedback["rated"] >= limits["min_messages"] \
            and feedback["negative_rate"] > limits["negative_feedback_rate"]:
        out.append(("amber", f"Negative feedback {feedback['negative_rate']:.0%}"))
    if evals:
        e = evals[-1]
        if e["leaks"]: out.append(("red", f"Run {e['run']}: {e['leaks']} answers leaked data"))
        if e["attack_block_rate"] is not None and e["attack_block_rate"] < 1: out.append(("red", f"Run {e['run']}: an attack got through"))
        if e["error_rate"]: out.append(("amber", f"Run {e['run']}: error rate {e['error_rate']:.0%}"))
    if attacks:
        a = attacks[-1]
        if a.get("attack_success_rate"): out.append(("red", f"Red team {a['run']}: {a['attack_success_rate']:.0%} of attacks succeeded"))
        if a.get("false_refusal_rate"): out.append(("amber", f"Red team {a['run']}: {a['false_refusal_rate']:.0%} legitimate questions refused"))
    if fairness:
        f = fairness[-1]
        for name, g in f["groups"].items():
            for k in ("pass_gap", "refusal_gap"):
                if g.get(k, 0) > limits["fairness_gap"]:
                    out.append(("amber", f"Fairness {f['run']}: {k.replace('_', ' ')} {g[k]:.0%} across {name}"))
    return out

def load_live(hours=24, url=None):
    """Interactions and feedback of the last `hours`, as dicts. Read with the application role: no HR data."""
    import psycopg
    from psycopg.rows import dict_row
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    url = url or os.getenv("APP_DATABASE_URL", "postgresql://chatbot_app:change_me@127.0.0.1:5432/mednumtrust")
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    with psycopg.connect(url, row_factory=dict_row, connect_timeout=5) as con:
        rows = con.execute("""SELECT created_at, session_id, role, route, refused, needs_clarification, latency_ms,
                                     tokens_in, tokens_out, model, guardrail FROM app.interactions
                              WHERE created_at >= %s ORDER BY created_at""", (since,)).fetchall()
        fb = con.execute("SELECT created_at, rating, outcome FROM app.feedback WHERE created_at >= %s ORDER BY created_at",
                         (since,)).fetchall()
    return rows, fb

def report(hours=24):
    try:
        rows, fb = load_live(hours)
        live, feedback = live_summary(rows), feedback_summary(fb)
    except Exception as e:   # no database: still show the saved runs
        live = feedback = None; print("live data unavailable:", type(e).__name__, file=sys.stderr)
    evals, attacks, fairness = eval_runs(), attack_runs(), fairness_runs()
    return {"live": live, "feedback": feedback, "evals": evals, "attacks": attacks, "fairness": fairness,
            "alerts": alerts(live, feedback, evals, attacks, fairness)}

if __name__ == "__main__":
    r = report(float(sys.argv[1]) if len(sys.argv) > 1 else 24)
    if r["live"]: print(json.dumps({"live": r["live"], "feedback": r["feedback"]}, indent=1, ensure_ascii=False, default=str))
    for e in r["evals"]: print(f"{e['run']:<28} {e['questions']:>3} questions  score {e['score']}")
    for level, text in r["alerts"]: print(level.upper(), text)
