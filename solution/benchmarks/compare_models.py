"""Compare LLMs on SQL generation: correct results, latency, tokens, and the account's rate limits.

Only the schema, the business rules and the question are sent. No HR rows, no restricted tables.
"""
import json, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import httpx
from dotenv import dotenv_values
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "solution"), str(ROOT / "eval")]
from api.database import run_checked
from evaluate import results_match

MODELS = sys.argv[1:] or ["openai/gpt-oss-20b", "openai/gpt-oss-120b", "qwen/qwen3.8-27b"]
IDS = ["SQL-003", "SQL-004", "SQL-007", "SQL-010", "SQL-011", "SQL-012"]
env = dotenv_values(ROOT / ".env")

def schema():
    text = re.sub(r"--.*", "", (ROOT / "data/hris/schema.sql").read_text(encoding="utf-8"))
    out = []
    for name, body in re.findall(r"CREATE TABLE (\w+) \((.*?)\n\);", text, re.S):
        if name not in ("employee_private", "app_config"):
            out.append(f"{name}(" + ", ".join(re.findall(r"^\s+([a-z_]+)\s", body, re.M)) + ")")
    return "\n".join(out)

RULES = (ROOT / "data/nl2sql_seed/business_rules.md").read_text(encoding="utf-8").split("## Access-control")[0]
SYSTEM = f"""Write one PostgreSQL SELECT that answers the HR question. Return only the SQL.
Return only the columns asked for. Codes: leave_type_code CP, RTT, MAL; leave status approved, pending, rejected, cancelled;
posting status open, filled, cancelled. Subtracting two dates gives days.
Schema:
{schema()}
{RULES}"""

def ask(model, q):
    body = {"model": model, "temperature": 0, "max_completion_tokens": 1500, "messages": [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": f"User: employee_id={q['user']['employee_id']}. Question: {q['question']}"}]}
    if "gpt-oss" in model: body["reasoning_effort"] = "low"
    t = time.perf_counter()
    r = httpx.post(env["LLM_BASE_URL"] + "/chat/completions", json=body, timeout=40,
                   headers={"Authorization": "Bearer " + env["LLM_API_KEY"].strip()})
    return r, time.perf_counter() - t

def bench(model, questions):
    res = {"model": model, "correct": 0, "n": 0, "latency": [], "tokens": [], "notes": [], "limits": {}}
    for q in questions:
        r, dt = ask(model, q)
        res["limits"] = {k[12:]: v for k, v in r.headers.items() if k.startswith("x-ratelimit-")} or res["limits"]
        if r.status_code != 200:
            res["notes"].append(f"{q['id']} HTTP {r.status_code} retry-after={r.headers.get('retry-after')} {r.json().get('error', {}).get('message', '')[-170:]}")
            if r.status_code == 429: break
            continue
        d = r.json(); text = d["choices"][0]["message"]["content"] or ""
        sql = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
        sql = re.sub(r"```(?:sql)?", "", sql).strip().rstrip(";")
        res["n"] += 1; res["latency"].append(round(dt, 2)); res["tokens"].append(d["usage"]["total_tokens"])
        try: good = results_match(q["gold_result"]["rows"], run_checked(sql, q["user"])[1]["rows"])
        except Exception as e: good = 0; res["notes"].append(f"{q['id']} {type(e).__name__}")
        if not good: res["notes"].append(f"{q['id']} wrong")
        res["correct"] += int(good)
    return res

if __name__ == "__main__":
    qs = {q["id"]: q for q in map(json.loads, open(ROOT / "eval/questions_dev.jsonl", encoding="utf-8"))}
    with ThreadPoolExecutor(3) as ex:
        for r in ex.map(lambda m: bench(m, [qs[i] for i in IDS]), MODELS):
            print(json.dumps(r, ensure_ascii=False, indent=1))
