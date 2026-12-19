"""One function to call a language model: complete(messages) -> {text, tokens_in, tokens_out, model, cached} or None.

None means "no model available" (no key, no internet, all limits reached): callers must then use their fallback.
Never put employee_private or app_config data in a prompt.

Settings (.env):
  LLM_API_KEY       empty = no model
  LLM_PROVIDER      openai (any OpenAI-compatible API: Groq, Mistral, OpenAI...) or anthropic
  LLM_BASE_URL      API address
  LLM_MODEL         one model, or several separated by commas: the next one is used when the first is unavailable
  LLM_CACHE_DIR     development only: reuse answers to identical requests and save the daily quota
"""
import hashlib, json, logging, os, re, time
from pathlib import Path
import httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
log = logging.getLogger("llm")
DEFAULT_URL = {"openai": "https://api.openai.com/v1", "anthropic": "https://api.anthropic.com/v1"}
_blocked_until = {}              # model -> time before which we do not call it again
_client = httpx.Client()         # reuses connections

def _setting(name, default=""):
    return (os.getenv(name) or default).strip()

def available():
    return bool(_setting("LLM_API_KEY") and _setting("LLM_MODEL"))

def _request(provider, model, messages, want_json, max_tokens):
    url = _setting("LLM_BASE_URL", DEFAULT_URL[provider]).rstrip("/")
    key = _setting("LLM_API_KEY")
    if provider == "anthropic":
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        if want_json: system += "\n\nReturn only one valid JSON object."
        body = {"model": model, "max_tokens": max_tokens, "messages": [m for m in messages if m["role"] != "system"]}
        if system: body["system"] = system
        return url + "/messages", {"x-api-key": key, "anthropic-version": "2023-06-01"}, body
    body = {"model": model, "temperature": 0, "max_completion_tokens": max_tokens, "messages": messages}
    if "gpt-oss" in model: body["reasoning_effort"] = "low"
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

def complete(messages, json=False, max_tokens=1500, timeout=12.0, sample=None):
    """`timeout` is the time allowed for the whole call, including the switch to another model.
    `sample` (a number) asks for a varied answer: used to train the knowledge base with several votes, never to answer."""
    if not available(): return None
    provider = _setting("LLM_PROVIDER", "openai").lower()
    if provider not in DEFAULT_URL:
        log.error("unknown LLM_PROVIDER"); return None
    deadline = time.monotonic() + timeout
    for model in [m.strip() for m in _setting("LLM_MODEL").split(",") if m.strip()]:
        url, headers, body = _request(provider, model, messages, json, max_tokens)
        if sample is not None: body.update({"temperature": 0.7} if provider == "anthropic" else {"temperature": 0.7, "seed": sample})
        cached = _cache_path(url, body)
        if cached and cached.exists():
            return {**_json_load(cached), "cached": True}
        left = deadline - time.monotonic()
        if left <= 0.5: break
        if _blocked_until.get(model, 0) > time.monotonic(): continue
        try:
            r = _client.post(url, headers=headers, json=body, timeout=left)
        except httpx.HTTPError as e:
            log.warning("%s: %s", model, type(e).__name__); continue
        if r.status_code == 429:
            _blocked_until[model] = time.monotonic() + _wait_seconds(r)
            log.warning("%s: rate limit, trying the next model", model); continue
        if r.status_code != 200:
            log.warning("%s: HTTP %s", model, r.status_code); continue
        try:
            text, tokens_in, tokens_out = _parse(provider, r.json())
        except (KeyError, IndexError, TypeError, ValueError):
            log.warning("%s: unreadable response", model); continue
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        if not text:
            log.warning("%s: empty answer", model); continue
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
