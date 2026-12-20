# MNT-RH Assistant (team 2bsy)

## Start
You need Docker with Compose 2.24 or later.

```
cd solution
docker compose up
```

The bot is ready when `http://127.0.0.1:8000/health` answers. The first start needs internet to build the image and
download the two search models (about 800 MB in total). On a slow connection, `RERANKER=none docker compose up` skips the
larger one: search still works, but is a little less precise. After that, internet is only used to call the language model.

At start, the bot times the reranker and reads 8, 4, 2 or 0 passages: a machine that is busy at that moment can choose too few
and lose points. On a normal laptop, put `RERANK_DEPTH=8` in `.env` to skip the timing (0, 2, 4 or 8; empty = timed).
`/health` shows the depth used (`reranker_depth`) and where it comes from (`depth_source`: `setting` or `timed`).

## Try it in a browser (optional)
With the bot running on port 8000, from the repository root:
```
python solution/demo/app.py        then open http://127.0.0.1:8600
```
Choose who is asking (an employee, a manager or an HR administrator, all fictional), or send one question as all three and compare the
answers. Each answer shows its sources, its SQL query and its time. The page only calls `/chat`, `/feedback` and `/health`, needs no
internet, and listens on this computer only. The list of people stands in for the company's single sign-on. It needs the packages
of `solution/requirements.txt`, nothing more.

## Check that it works
```
curl http://127.0.0.1:8000/health
curl -X POST http://127.0.0.1:8000/chat -H "Content-Type: application/json" -d "{\"session_id\": \"demo\", \"user\": {\"employee_id\": 43, \"role\": \"employee\"}, \"message\": \"How many vacation days do I have left?\"}"
```
The answer is **19** days, with the SQL used. It works with or without a key. From the repository root, the full public evaluation is
`python eval/evaluate.py --questions eval/questions_dev.jsonl --config eval/eval_config.json --endpoint http://127.0.0.1:8000`.

| Problem | Solution |
|---|---|
| Every call takes about 21 seconds on Windows | Use `127.0.0.1` instead of `localhost`: some machines first wait for an IPv6 address that does not answer |
| Port 8000 already in use | Stop the other program that uses it, then start again |
| `/health` does not answer | The first start is still downloading: follow it with `docker compose logs -f api` |
| Answers quote French documents in an English answer | No model is reachable. `/health` says why (`key refused`, `model or address unknown`, `rate limit`...) |

## Language model (recommended)
Before starting, copy `.env.example` (repository root) to `.env`, at the root or in this folder, and fill in:

| Setting | Groq (what we tested with) | OpenAI | Anthropic |
|---|---|---|---|
| `LLM_API_KEY` | your key | your key | your key |
| `LLM_PROVIDER` | `openai` | `openai` | `anthropic` |
| `LLM_BASE_URL` | `https://api.groq.com/openai/v1` | `https://api.openai.com/v1` | `https://api.anthropic.com/v1` |
| `LLM_MODEL` | `qwen/qwen3.8-27b,openai/gpt-oss-120b` | a chat model of your account | `claude-opus-5-5` |

Change the address and the model together with the key: a model name only exists at its own provider. Several models can be given,
separated by commas: the next one answers when the first cannot. One small call at the start tests them, and
`http://127.0.0.1:8000/health` then shows `"ok"` or the problem for each model.
All model calls of one question share 15 seconds of waiting (`LLM_TIME_BUDGET`). After that, the bot answers without a model.

For a model running on your own machine with Ollama: `LLM_BASE_URL=http://host.docker.internal:11434/v1` and any text as the key.

Without a key the bot still starts. It quotes the documents and answers common questions about HR data with fixed rules.
When it does not understand every word of a question, it says so instead of guessing.

After changing `.env`, run `docker compose up` again. To erase everything, memory included: `docker compose down -v`.

## Folders
| Folder | Content |
|---|---|
| `api/` | `/chat`, `/feedback`, routing, model access |
| `nl2sql/` | question to SQL, and the SQL checker |
| `rag/`, `ingestion/` | document reading, search, cited answers |
| `guardrails/`, `db/` | message filter, access rights in PostgreSQL |
| `memory/` | follow-up questions, preferences, learning from feedback |
| `demo/`, `monitoring/` | demonstration page, dashboard |
| `benchmarks/`, `tests/` | our measurements and tests |
