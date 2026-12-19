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
    monkeypatch.setattr(llm, "_blocked_until", {})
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
