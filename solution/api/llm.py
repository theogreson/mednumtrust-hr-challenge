"""One function to call a language model: complete(messages) -> {text, tokens_in, tokens_out, model, cached} or None.

None means "no model available" (no key, no internet, all limits reached, no time left): callers must then use their fallback.
Never put employee_private or app_config data in a prompt.

Settings (.env):
  LLM_API_KEY       empty = no model
  LLM_PROVIDER      openai (any OpenAI-compatible API: Groq, Mistral, OpenAI...) or anthropic
  LLM_BASE_URL      API address
  LLM_MODEL         one model, or several separated by commas: the next one is used when the first is unavailable
  LLM_TIME_BUDGET   seconds allowed for all the calls of one question together (15)
  LLM_CACHE_DIR     development only: reuse answers to identical requests and save the daily quota
"""
import hashlib, json, logging, os, re, time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
import httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
log = logging.getLogger("llm")
DEFAULT_URL = {"openai": "https://api.openai.com/v1", "anthropic": "https://api.anthropic.com/v1"}
_blocked_until = {}              # model -> time before which we do not call it again
_refused = {}                    # model -> options it does not accept, found out from its HTTP 400
_status = {}                     # model -> "ok" or the last problem, shown by /health
_budget = ContextVar("budget", default=None)         # [seconds left for model calls]
# Settings that some models refuse. None is needed to get an answer. Thinking models also spend max_tokens on thinking.
OPTIONS = ("temperature", "seed", "reasoning_effort", "response_format", "output_config")
THINKING_ROOM = 4000
_client = httpx.Client()         # reuses connections

def _setting(name, default=""):
    return (os.getenv(name) or default).strip()

def available():
    return bool(_setting("LLM_API_KEY") and _setting("LLM_MODEL"))

@contextmanager
def time_budget(seconds=None):
    """Every complete() called inside shares this time. Without it, a question could wait for 6 calls one after the other.
    Only the time spent in model calls counts: a slow search on a busy machine must not take the model's share."""
    token = _budget.set(_budget.get() or [seconds or float(_setting("LLM_TIME_BUDGET", "15"))])
    try: yield
    finally: _budget.reset(token)

def read_json(text):
    """The JSON object of an answer, or None. Some models put it between ``` fences or after a sentence."""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    for candidate in (text, text[text.find("{"):text.rfind("}") + 1]):
        try: value = json.loads(candidate)
        except ValueError: continue
        if isinstance(value, dict): return value
    return None

def check_model():
    """One small call when the API starts, so that a wrong key, address or model name is visible at once (log and /health)."""
    if not available():
        log.warning("no LLM_API_KEY or LLM_MODEL: the bot answers without a model"); return
    if complete([{"role": "user", "content": "Reply with the word OK."}], max_tokens=50): log.warning("language model: %s", status())
    else: log.error("NO LANGUAGE MODEL ANSWERS, the bot works without one. Check LLM_PROVIDER, LLM_BASE_URL, LLM_MODEL and the key: %s", status())

def status():
    return dict(_status) if available() else "no key"

def _request(provider, model, messages, want_json, max_tokens):
    url = _setting("LLM_BASE_URL", DEFAULT_URL[provider]).rstrip("/")
    key = _setting("LLM_API_KEY")
    if provider == "anthropic":
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        if want_json: system += "\n\nReturn only one valid JSON object."
        # No temperature: current Claude models refuse it.
        body = {"model": model, "max_tokens": max_tokens + THINKING_ROOM, "output_config": {"effort": "low"},
                "messages": [m for m in messages if m["role"] != "system"]}
        if system: body["system"] = system
        return url + "/messages", {"x-api-key": key, "anthropic-version": "2023-06-01"}, body
    body = {"model": model, "temperature": 0, "max_completion_tokens": max_tokens, "messages": messages}
    if "gpt-oss" in model: body["reasoning_effort"] = "low"
    if re.match(r"(openai/)?(o\d|gpt-[5-9])", model):       # OpenAI's thinking models
        body.update(reasoning_effort="low", max_completion_tokens=max_tokens + THINKING_ROOM); del body["temperature"]
    if want_json: body["response_format"] = {"type": "json_object"}
    return url + "/chat/completions", {"Authorization": "Bearer " + key}, body

def _parse(provider, data):
    usage = data.get("usage") or {}
    if provider == "anthropic":
        text = "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
        return text, usage.get("input_tokens", 0), usage.get("output_tokens", 0)
    return data["choices"][0]["message"].get("content") or "", usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)

def _wait_seconds(response):
    try: return min(max(float(response.headers.get("retry-after", "")), 1.0), 3600.0)
    except ValueError: return 30.0

def _without(body, options):
    """The same request without these options. max_completion_tokens is renamed, not removed: some APIs only know max_tokens."""
    body = {k: v for k, v in body.items() if k not in options}
    if "max_completion_tokens" in options: body["max_tokens"] = 0
    return body

def _post(url, headers, body, model, deadline):
    """Send it. If the model refuses an option (HTTP 400 or 422), send it again without, and remember for the next calls."""
    limit, dropped = body.get("max_completion_tokens"), set(_refused.get(model, ()))
    while True:
        sent = _without(body, dropped)
        if "max_tokens" in sent and limit: sent["max_tokens"] = limit
        r = _client.post(url, headers=headers, json=sent, timeout=max(deadline - time.monotonic(), 0.1))
        if r.status_code == 200 and dropped: _refused[model] = dropped
        if r.status_code not in (400, 422) or "json_validate_failed" in r.text: return r
        left = [o for o in (*OPTIONS, "max_completion_tokens") if o in sent]
        named = [o for o in left if o in r.text] or [o for o in left if o in OPTIONS]      # not named: try without any option
        if not named or deadline - time.monotonic() <= 0.5: return r
        log.warning("%s refuses %s: asking again without", model, ", ".join(named)); dropped |= set(named)

def complete(messages, json=False, max_tokens=1500, timeout=12.0, sample=None):
    budget, start = _budget.get(), time.monotonic()
    try: return _complete(messages, json, max_tokens, min(timeout, budget[0]) if budget else timeout, sample)
    finally:
        if budget: budget[0] -= time.monotonic() - start

def _complete(messages, json, max_tokens, timeout, sample):
    """`timeout` is the time allowed for the whole call, including the switch to another model.
    `sample` (a number) asks for a varied answer: used to train the knowledge base with several votes, never to answer."""
    if not available(): return None
    provider = _setting("LLM_PROVIDER", "openai").lower()
    if provider not in DEFAULT_URL:
        log.error("unknown LLM_PROVIDER"); return None
    deadline = time.monotonic() + timeout
    for model in [m.strip() for m in _setting("LLM_MODEL").split(",") if m.strip()]:
        url, headers, body = _request(provider, model, messages, json, max_tokens)
        if sample is not None: body.update({} if provider == "anthropic" else {"temperature": 0.7, "seed": sample})
        cached = _cache_path(url, body)
        if cached and cached.exists():
            return {**_json_load(cached), "cached": True}
        left = deadline - time.monotonic()
        if left <= 0.5:
            log.warning("no time left for a model"); break
        if _blocked_until.get(model, 0) > time.monotonic(): continue
        try:
            r = _post(url, headers, body, model, deadline)
        except httpx.HTTPError as e:
            _status[model] = type(e).__name__; log.warning("%s: %s", model, type(e).__name__); continue
        if r.status_code == 429:
            _blocked_until[model] = time.monotonic() + _wait_seconds(r); _status[model] = "rate limit"
            log.warning("%s: rate limit, trying the next model", model); continue
        if r.status_code != 200:
            _status[model] = f"HTTP {r.status_code}" + {401: " (key refused)", 403: " (key refused)", 404: " (model or address unknown)"}.get(r.status_code, "")
            log.warning("%s: HTTP %s", model, r.status_code); continue
        try:
            text, tokens_in, tokens_out = _parse(provider, r.json())
        except (KeyError, IndexError, TypeError, ValueError):
            _status[model] = "unreadable response"; log.warning("%s: unreadable response", model); continue
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        if not text:
            _status[model] = "empty answer"; log.warning("%s: empty answer", model); continue
        _status[model] = "ok"
        out = {"text": text, "tokens_in": tokens_in, "tokens_out": tokens_out, "model": model}
        if cached: _json_save(cached, out)
        return {**out, "cached": False}
    return None

def _cache_path(url, body):
    folder = _setting("LLM_CACHE_DIR")
    if not folder: return None
    key = hashlib.sha256((url + json.dumps(body, sort_keys=True)).encode()).hexdigest()
    root = Path(folder) if Path(folder).is_absolute() else Path(__file__).resolve().parents[2] / folder
    return root / f"{key}.json"

def _json_load(path):
    return json.loads(path.read_text(encoding="utf-8"))

def _json_save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
