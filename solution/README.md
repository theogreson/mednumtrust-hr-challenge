# MNT-RH Assistant (team 2bsy)

## Start
You need Docker with Compose 2.24 or later.

```
cd solution
docker compose up
```

The bot is ready when `http://localhost:8000/health` answers. The first start needs internet to build the image and
download the two search models (about 800 MB in total). On a slow connection, `RERANKER=none docker compose up` skips the
larger one: search still works, but is a little less precise. After that, internet is only used to call the language model.

## Language model (recommended)
Before starting, copy `.env.example` (repository root) to `.env`, at the root or in this folder, and fill in:

| Setting | Example |
|---|---|
| `LLM_API_KEY` | your key |
| `LLM_PROVIDER` | `openai` (any OpenAI-compatible API) or `anthropic` |
| `LLM_BASE_URL` | `https://api.groq.com/openai/v1` |
| `LLM_MODEL` | `qwen/qwen3.8-27b,openai/gpt-oss-120b` |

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
| `benchmarks/`, `tests/` | our measurements and tests |
