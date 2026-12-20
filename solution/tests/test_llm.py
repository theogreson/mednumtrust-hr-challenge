"""No real API call: these tests must not use the daily quota."""
import sys
from pathlib import Path
import httpx, pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from api import llm

MSG = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
GOOD = {"choices": [{"message": {"content": "<think>x</think>ok"}}], "usage": {"prompt_tokens": 3, "completion_tokens": 2}}

@pytest.fixture
def api(monkeypatch):
    for k, v in {"LLM_API_KEY": "k", "LLM_PROVIDER": "openai", "LLM_BASE_URL": "http://llm", "LLM_MODEL": "a, b", "LLM_CACHE_DIR": ""}.items():
        monkeypatch.setenv(k, v)
    for name in ("_blocked_until", "_refused", "_status"): monkeypatch.setattr(llm, name, {})
    calls = []
    def install(handler):
        def handle(request):
            import json
            calls.append((request, json.loads(request.content))); return handler(calls[-1][1])
        monkeypatch.setattr(llm, "_client", httpx.Client(transport=httpx.MockTransport(handle)))
        return calls
    return install

def test_no_key_means_none(api, monkeypatch):
    calls = api(lambda b: httpx.Response(200, json=GOOD)); monkeypatch.setenv("LLM_API_KEY", "")
    assert llm.complete(MSG) is None and not calls

def test_answer_and_json_mode(api):
    calls = api(lambda b: httpx.Response(200, json=GOOD))
    assert llm.complete(MSG, json=True) == {"text": "ok", "tokens_in": 3, "tokens_out": 2, "model": "a", "cached": False}
    assert calls[0][1]["response_format"] == {"type": "json_object"}

def test_rate_limit_switches_model_and_is_remembered(api):
    calls = api(lambda b: httpx.Response(429, headers={"retry-after": "60"}) if b["model"] == "a" else httpx.Response(200, json=GOOD))
    assert llm.complete(MSG)["model"] == "b" and llm.complete(MSG)["model"] == "b"
    assert [c[1]["model"] for c in calls] == ["a", "b", "b"]

@pytest.mark.parametrize("bad", [lambda: httpx.Response(401), lambda: httpx.Response(500), lambda: httpx.Response(200, text="oops"),
                                 lambda: httpx.Response(200, json={"choices": []})])
def test_failures_never_crash(api, bad):
    api(lambda b: bad()); assert llm.complete(MSG) is None

def test_no_internet(api):
    def down(b): raise httpx.ConnectError("offline")
    api(down); assert llm.complete(MSG) is None

def test_cache_saves_calls(api, monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_CACHE_DIR", str(tmp_path)); calls = api(lambda b: httpx.Response(200, json=GOOD))
    assert not llm.complete(MSG)["cached"] and llm.complete(MSG)["cached"] and len(calls) == 1

def test_anthropic_format(api, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    calls = api(lambda b: httpx.Response(200, json={"content": [{"type": "text", "text": "ok"}], "usage": {"input_tokens": 1, "output_tokens": 1}}))
    assert llm.complete(MSG)["text"] == "ok"
    request, body = calls[0]
    assert request.url.path == "/messages" and body["system"] == "s" and [m["role"] for m in body["messages"]] == ["user"]
    # Current Claude models answer HTTP 400 to a temperature, and their thinking is paid out of max_tokens.
    assert "temperature" not in body and body["max_tokens"] > 4000 and body["output_config"] == {"effort": "low"}

# ---------- strict review R11, R12: the jury's own key, whatever the provider ----------
def refuses(*names):
    """A provider that answers HTTP 400 as long as one of these options is sent."""
    def handler(body):
        bad = [n for n in names if n in body]
        return httpx.Response(400, json={"error": {"message": f"Unsupported parameter: '{bad[0]}'"}}) if bad else httpx.Response(200, json=GOOD)
    return handler

def test_a_refused_option_is_dropped_and_remembered(api):
    calls = api(refuses("temperature", "response_format"))
    assert llm.complete(MSG, json=True)["text"] == "ok" and len(calls) == 3
    assert llm.complete(MSG, json=True)["text"] == "ok" and len(calls) == 4            # no second refusal
    assert "max_completion_tokens" in calls[-1][1]

def test_older_apis_get_max_tokens(api):
    calls = api(refuses("max_completion_tokens")); assert llm.complete(MSG, max_tokens=77)["text"] == "ok"
    assert calls[-1][1]["max_tokens"] == 77 and "max_completion_tokens" not in calls[-1][1]

def test_unnamed_refusal_tries_once_without_options(api):
    calls = api(lambda b: httpx.Response(400, text="bad request") if "temperature" in b else httpx.Response(200, json=GOOD))
    assert llm.complete(MSG)["model"] == "a" and len(calls) == 2

def test_a_request_that_always_fails_stops(api):
    calls = api(lambda b: httpx.Response(400, text="bad request")); assert llm.complete(MSG, json=True) is None and len(calls) <= 4
    assert llm.status() == {"a": "HTTP 400", "b": "HTTP 400"} and not llm._refused

def test_thinking_models_of_openai(api, monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "gpt-5-mini"); calls = api(lambda b: httpx.Response(200, json=GOOD)); llm.complete(MSG, max_tokens=300)
    body = calls[0][1]; assert "temperature" not in body and body["max_completion_tokens"] > 4000 and body["reasoning_effort"] == "low"

@pytest.mark.parametrize("text", ['{"a": 1}', '```json\n{"a": 1}\n```', '```\n{"a": 1}```', 'Here is the result:\n{"a": 1}\nDone.'])
def test_json_is_read_in_every_form(text): assert llm.read_json(text) == {"a": 1}

@pytest.mark.parametrize("text", ["", None, "no", "[1]", "{broken", "}{"])
def test_unreadable_json_is_none(text): assert llm.read_json(text) is None

def test_start_up_check_says_what_is_wrong(api, caplog):
    api(lambda b: httpx.Response(404)); llm.check_model()
    assert "model or address unknown" in llm.status()["a"] and "NO LANGUAGE MODEL ANSWERS" in caplog.text and "k" != llm.status()
    api(lambda b: httpx.Response(200, json=GOOD)); llm.check_model(); assert llm.status()["a"] == "ok"

def test_one_time_budget_for_all_calls_of_a_question(api):
    import time
    calls = api(lambda b: (time.sleep(0.4), httpx.Response(200, json=GOOD))[1])
    with llm.time_budget(1.2): results = [llm.complete(MSG) for _ in range(6)]
    assert results[0] and results[-1] is None and len(calls) <= 3
    with llm.time_budget(1.0):
        time.sleep(1.2); assert llm.complete(MSG)                                     # our own search time does not count
    assert llm.complete(MSG)                                                          # the next question starts with a full budget

def test_the_whole_pipeline_shares_the_budget(api, monkeypatch):
    from api import pipeline
    seen = []
    monkeypatch.setattr(llm, "complete", lambda *a, **k: seen.append(llm._budget.get()))
    pipeline.respond("Combien de salariés ont suivi une formation sur la planète Mars ?", {"employee_id": 43, "role": "employee"})
    assert seen and None not in seen and len({id(b) for b in seen}) == 1

# ---------- strict review R13: what the database says ----------
def test_database_values_never_reach_the_model():
    import psycopg
    from nl2sql.answer import _problem
    from nl2sql.validator import Rejected
    value = psycopg.errors.InvalidTextRepresentation('invalid input syntax for type integer: "Claire Fournier"')
    assert "Claire" not in _problem(value) and "22P02" in _problem(value)
    assert "salry" in _problem(psycopg.errors.UndefinedColumn('column "salry" does not exist')) and _problem(Rejected("why")) == "why"
