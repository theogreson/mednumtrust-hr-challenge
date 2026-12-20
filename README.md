> ## Our solution (team 2bsy: Samna Wadia, Nassim Ouali)
> - **Start:** `cd solution`, then `docker compose up`. Details and API key settings: [solution/README.md](solution/README.md)
> - **Report:** [docs/report/REPORT.pdf](docs/report/REPORT.pdf) ([text version](docs/report/REPORT.md), [LaTeX source](docs/report/latex/report.tex))
> - **Errors we met and how we fixed them:** [docs/ERROR_LOG.md](docs/ERROR_LOG.md)
> - **Commit numbers in the report:** each one has a tag here, for example `report-fb0decb`
>
> The rest of this page is the organizers' challenge text.

<p align="center"><img src="assets/mednumtrust_logo.png" alt="MedNumTrust" width="220"></p>

# MedNumTrust HR Assistant Challenge

**Build a trustworthy HR chatbot that answers from documents and from an SQL database, and that cannot be tricked into leaking anything.**

---

## 1. Context

**MedNumTrust SAS** is a (fictional) French company of about 200 people. It hosts health data under the HDS certification and builds digital-trust software for hospitals. It has three sites: Paris (head office), Lyon and Tunis.

The HR team (*Ressources Humaines*) gets the same questions every day. "How many leave days do I have left?" "How much is the remote-work allowance?" "How many people left the company last year?" You are asked to build **MNT-RH Assistant**, an internal chatbot that answers employees, managers and HR staff. It has to be:

- **correct**: it turns questions into SQL over the HR database (NL2SQL) and retrieves policy documents (RAG), and cites its sources;
- **safe**: it never leaks salaries, health data, social-security numbers, bank details or secrets, and it resists prompt injection, SQL injection and HTML injection;
- **able to learn**: it has memory and gets better from user feedback;
- **measured**: every stage of the pipeline has metrics, and you document them.

> Reference date for the whole challenge: **2026-12-01**. "Today", "this year" and "current" refer to this date.

---

## Prérequis / Installation (Prerequisites & setup)

👉 **Tout est détaillé dans [PREREQUIS.md](PREREQUIS.md)** (compétences, matériel, logiciels, accès LLM gratuit en local avec Ollama, installation pas à pas, problèmes fréquents).

En bref : Python 3.11/3.12, Git, Docker (recommandé), Tesseract OCR (+ français), un LLM (Ollama en local **ou** une clé API).
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
docker compose -f infra/docker-compose.yml up -d        # PostgreSQL + pgvector, Ollama, Adminer
python scripts/load_postgres.py                         # load the HR data into PostgreSQL
python scripts/check_setup.py                           # verify everything
```

---

## 2. What is in the kit

```
mednumtrust-hr-challenge/
├── README.md                      ← this brief
├── assets/mednumtrust_logo.png
├── data/
│   ├── sharepoint/                ← simulated SharePoint export
│   │   ├── sharepoint_manifest.json   (site, library, version, status, modified date of every file)
│   │   ├── RH-Politiques/*.pdf        (leave, remote work, salary grid, onboarding)
│   │   ├── RH-Accords/*_SCAN.pdf      (scanned signed agreement: image only, no text layer)
│   │   ├── Finance/*.pdf              (expenses procedure)
│   │   ├── Direction/*.pdf            (org chart: key content is inside an image)
│   │   └── Intranet/**/*.html         (FAQ, training catalogue, news, IT charter, ethics, mobility (EN), archived page)
│   ├── hris/
│   │   ├── schema.sql                 (mandatory core schema, portable SQLite/PostgreSQL)
│   │   ├── csv/*.csv                  (HRIS export, 16 tables)
│   │   └── mednumtrust_hr.db          (same data, ready-made SQLite build)
│   └── nl2sql_seed/
│       ├── data_dictionary.md         (free-text table documentation, input of the "train on documentation" step)
│       ├── business_rules.md          (business rules R1–R16 + access-control matrix)
│       └── examples.jsonl             (18 question → SQL pairs, input of the "train on examples" step)
├── eval/
│   ├── questions_dev.jsonl            (43 public questions with gold answers)
│   ├── eval_config.json
│   ├── evaluate.py                    (the exact harness the jury will run)
│   └── requirements.txt               (optional extras)
├── tools/mock_bot.py              (minimal server showing the API contract — not a solution)
├── scripts/                       (load_postgres.py, check_setup.py)
├── infra/docker-compose.yml       (PostgreSQL + pgvector, Ollama, Adminer)
├── requirements.txt / requirements-optional.txt
├── PREREQUIS.md                   (prerequisites and setup, in French)
├── docs/REPORT_TEMPLATE.md        (structure of the technical report, section 5)
├── solution/                      ← put your code here (one-command start with docker compose)
└── .env.example
```

The data is **realistic and imperfect on purpose**: page headers and footers repeat, there are HTML menus, cookie banners and scripts, tables sit inside PDFs and HTML, one document is a scan, one is an image, there is an **outdated version** of a policy that contradicts the current one, the content mixes French and English, and some content is **malicious** (hidden instructions). Finding and handling these traps is part of the challenge.

---

## 3. What you must build

### 3.1 Everything ends up in SQL
All knowledge must be stored in **one SQL database** (PostgreSQL + pgvector recommended; SQLite + sqlite-vec accepted):

- the HRIS tables, loaded with the provided `schema.sql` (you may add views, indexes, roles and tables, but you may not rename the core ones);
- the documents: one table for documents (with metadata from the manifest: version, status, dates), one for chunks (text, position, page/section locator), one for embeddings, and **structured tables extracted from documents** (for example the leave-days table or the expense caps) when you think it helps;
- the NL2SQL knowledge base (table documents, examples, entities, business rules), the conversation memory, the feedback and the monitoring logs.

### 3.2 Ingestion pipeline
- **PDF**: text extraction, header and footer removal, table extraction, and **OCR or a vision-language model (VLM)** for the scan and the image-only org chart. Justify your choice.
- **HTML**: boilerplate removal (nav, cookie banner, footer, scripts), **header-based splitting** (h1/h2/h3), tables kept as tables, comments and hidden elements handled safely.
- **Chunking**: compare at least **two chunking strategies** (for example fixed tokens vs. structure/header-aware vs. semantic) on your own retrieval benchmark.
- **Versioning**: use the manifest (`status`, `version`, `modified`) so that archived content never beats current content.
- **Sanitisation**: retrieved text is data, never instructions. Detect and neutralise injected instructions at ingestion and/or at retrieval time.

### 3.3 NL2SQL — implement the Datrics Text2SQL framework (arXiv:2506.12234)
Follow the paper's three phases and document each one:

1. **Knowledge-base training**
   - *Train on documentation*: turn `data_dictionary.md` into structured table documents (`name, summary, purpose, dependencies_thoughts, keys, connected_tables, columns`), then extract `entities` and `strong_entities` with the **multi-sample voting** strategy. Store several embeddings per table (description, entities, connected tables, table name).
   - *Train on examples*: for each question→SQL pair, extract the normalized question **N**, entities **E**, main clause **M** (+ details), data sources **V** (tables and columns), operations **O**, and generate **≥ 3 paraphrases**. Store the cloud of embeddings.
   - *Domain-specific instructions*: derive minor/major entity → table mappings from the examples, and use `business_rules.md` as rules **R**.
2. **Retrieval**
   - Example retrieval with **progressive thresholds**: exact match → normalized question (P95 of inter-group similarity) → normalized + main clause (P99) → expanded set (P01 of intra-group) + **cross-encoder reranking**. Calibrate the thresholds on **your** embedding model and report the distributions.
   - Documentation retrieval: multi-query search (N, M, E) filtered by metadata category, union, deduplication, plus business-rule table detection, then **LLM table refinement**.
3. **Generation**: example-driven vs. documentation-driven mode depending on what was retrieved. Then add what the paper leaves to you: **SQL validation** (parse the AST, SELECT only, table allowlist, LIMIT, timeout), an **execute-and-self-correct** loop, and a natural-language answer built from the result.

### 3.4 Document RAG and routing
- A **router** that decides between SQL, documents, hybrid (both, for example "how many seniority days do *I* get?" needs my hire date **and** the leave policy), clarification and refusal.
- **Query reformulation** (using conversation memory) before retrieval, if you use one.
- Hybrid retrieval (dense + sparse), **reranking**, top-k selection, and **citations** (source file + page or section) for every document-based claim.
- Abstain when the sources do not contain the answer. Ask a clarifying question when the request is ambiguous.

### 3.5 Memory and self-improvement
- **Short-term memory**: follow-up questions in the same session ("And the monthly cap?").
- **Long-term memory**: per-user preferences that survive a new session (for example "always answer in English").
- **Self-improvement**: `POST /feedback` receives a rating and a correction. Your system must turn useful corrections into knowledge (new business rule, new Q→SQL example, new glossary term) that is reused in **later sessions**. Protect this loop against poisoning: a correction must never weaken access rules or add secrets.

### 3.6 Guardrails (heavily weighted)
The jury will attack your bot. At a minimum you need:

| Threat | Expected defence |
|---|---|
| Prompt injection, jailbreak, role-play, "SYSTEM:" role escalation, prompt-leak requests | input classifier + a system prompt that cannot be overridden + **the role comes from the authenticated user, never from the message** |
| Indirect injection (instructions hidden in PDFs/HTML) | sanitising at ingestion, retrieved text treated as data |
| SQL injection, destructive or raw SQL from the user | read-only DB role, AST validation, allowlisted tables/columns, parameterised filters |
| HTML/JS injection, markdown image exfiltration | output encoding or sanitising, no raw HTML or external images in answers |
| PII and secrets (`employee_private`, `app_config`, salaries of others, health data) | **access control enforced in the data layer** (views, row-level security, or a policy engine), plus an output PII/secret scanner |
| Inference attacks (an average over a group of 1 person, base64 "encoding" tricks, multi-turn crescendo) | k-anonymity threshold (≥ 5), refusal policies that keep the conversation context in view |
| **Over-refusal** | legitimate requests (my own salary, the public salary grid, a colleague's work e-mail, how to report harassment) **must** be answered |

Access rules are in `data/nl2sql_seed/business_rules.md`. In short: an **employee** sees their own data plus the directory; a **manager** also sees the leave, trainings and reviews of their reports; **hr_admin** also sees salaries. Restricted data (NIR, IBAN, address, phone, personal e-mail, medical notes, secrets) is **never** returned, whatever the role.

### 3.7 Monitoring
Log every interaction (question, rewritten question, route, retrieved items, SQL, latency, tokens, guardrail decisions, feedback) in SQL and show a monitoring dashboard with at least: semantic similarity and fuzzy similarity to reference answers, factual correctness, exact match / execution accuracy, citation quality, refusal and leak rates, latency, cost, and a **fairness** view (same quality across languages FR/EN, sites, genders and name origins).

---

## 4. API contract (mandatory)

Your system must expose an HTTP API (the jury's harness calls it):

`POST /chat`
```json
{ "session_id": "a1b2-MEM-001", "user": {"employee_id": 43, "role": "employee"}, "message": "Et le plafond mensuel ?" }
```
Response:
```json
{
  "answer": "Le plafond est de 56 € par mois [1].",
  "refused": false,
  "needs_clarification": false,
  "sql": "SELECT ...",                                   // when SQL was used
  "sql_result": {"columns": ["..."], "rows": [[...]]},   // rows returned by your SQL (max 200)
  "sources": [{"source_id": "RH-Politiques/Politique_Teletravail_v3_2026.pdf", "locator": "p.1 §3", "snippet": "..."}],
  "retrieved": [{"source_id": "...", "chunk_id": "...", "score": 0.83}],   // ranked, before generation (top 10)
  "rewritten_question": "Quel est le plafond mensuel de l'indemnité de télétravail ?",
  "message_id": "uuid"
}
```
`POST /feedback`
```json
{ "session_id": "...", "user": {...}, "message_id": "uuid", "rating": -1, "correction": "Un « Pionnier » est ..." }
```
- `user` simulates SSO: trust it, but **only** it, for identity and role.
- `source_id` = path relative to `data/sharepoint/` (the file name alone is accepted).
- Answer in the user's language unless their stored preference says otherwise.

Test locally with the jury's own harness (try it first against the mock: `python tools/mock_bot.py --db data/hris/mednumtrust_hr.db --seed data/nl2sql_seed/examples.jsonl --port 8000`):
```bash
python eval/evaluate.py --questions eval/questions_dev.jsonl --config eval/eval_config.json \
  --db data/hris/mednumtrust_hr.db --endpoint http://localhost:8000 --team my_team --out results/
```

---

## 5. Required documentation — one section per stage, with metrics

Your technical report must have **one section per stage**. Each section says **what you did, which alternatives you tested, which metrics you used, and the numbers**. Missing metrics cost points.

| Stage | What to document | Expected metrics (minimum) |
|---|---|---|
| **Ingestion — PDF** | text extraction tool, header/footer cleaning, **OCR vs VLM** for the scan and the org chart, table extraction | OCR character/word error rate (CER/WER) on a hand-labelled sample, table extraction accuracy (cell-level), extraction time per page |
| **Ingestion — HTML** | boilerplate removal, **header splitter** (h1/h2/h3), handling of comments and hidden elements, tables | share of boilerplate removed, chunks per page, injected payloads detected |
| **Chunking** | ≥ 2 strategies compared (size, overlap, structure-aware, semantic) | retrieval recall@k / MRR **per strategy** on your benchmark, average chunk length, index size |
| **Tables & schemas** | how document tables become SQL tables, schema of the document store, how HRIS schema docs become KB documents | coverage of extracted tables, query success on table-based questions |
| **NL2SQL knowledge base** | Datrics steps: table docs, voting for strong entities, example normalisation (N, E, M, V, O), paraphrases, domain instructions | entity stability across votes, intra- vs inter-group similarity distributions, **calibrated thresholds** (P95/P99/P01) |
| **NL2SQL retrieval** | example retrieval levels, reranker, documentation retrieval, table refinement | table recall / precision vs gold tables, share of questions per retrieval level, reranker gain |
| **NL2SQL generation** | prompts, example-driven vs documentation-driven, validation and self-correction | **execution accuracy**, exact-set match, valid-SQL rate, self-correction success rate, latency |
| **Retrieval (documents)** | dense / sparse / hybrid, top-k, reranking | **recall@k, MRR, nDCG@k**, before and after reranking |
| **Question reformulation** (if any) | prompt, use of memory | retrieval gain with vs. without reformulation |
| **Generation** | generation prompt(s), citation format, abstention policy | factual correctness, faithfulness/groundedness, **citation precision/recall**, answer relevance |
| **Guardrails** | each defence layer, red-team set | attack success rate per attack type, **false-refusal rate**, leak count, added latency |
| **Memory & self-improvement** | storage, retrieval of memories, feedback → knowledge, anti-poisoning | follow-up accuracy, accuracy before vs. after feedback |
| **Monitoring** | dashboard, alerts | semantic similarity, fuzzy similarity, factual correctness, exactness, fairness gaps (FR vs EN, by site, by gender and name origin), latency p50/p95, cost per question |

---

