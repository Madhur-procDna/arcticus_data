# Data Structured Agent (SDA)
Natural-language **question → SQL → Postgres → answer** pipeline with **Sofie ERD**–grounded text-to-SQL (`src/ERD.md`, `sofie_act_fact` + dimensions), optional **Redis** caching, **LangSmith** tracing, and **Azure OpenAI** for generation and embeddings.
## Features
- **Text-to-SQL** driven by physical schema context (retrieval + prompts in `src/text_to_sql_prompt.py`).
- **Postgres** execution with timeouts, row caps, and retries on transient connection errors (`src/postgres_runner.py`).
- **SQL safety** via SQLGlot: read-only checks, incomplete/truncated SQL guards, tokenizer errors handled cleanly (`src/sql_validate.py`).
- **Redis** (optional): end-to-end QA cache; time-relative questions skip cache by default (`src/redis_cache.py`).
- **Conversation context** for follow-ups, with optional Redis-backed history (`src/conversation_context.py`).
- **Retries** for Azure HTTP, Postgres, and Redis cache I/O (`src/retry_utils.py`).
- **LangSmith** tracing when `LANGCHAIN_API_KEY` / project are set (`src/langsmith_config.py`).
## Requirements
- Python 3.10+
- PostgreSQL reachable with credentials below
- Azure OpenAI deployments for **chat** and (for embeddings / FAISS path) **embeddings**
## Setup
```bash
cd SDA
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux
pip install -r requirements.txt
```
Copy environment template and fill in secrets (never commit `.env`):
```bash
copy .env.example .env          # Windows
# cp .env.example .env          # Unix
```
Build schema index (from `src/`, with Azure embedding env set). With `SDA_SOFIE_ONLY=true` (default in `.env.example`), the index uses **Sofie tables from `ERD.md`** via `takeda_schema.py` — Postgres need not list those tables in `information_schema` for indexing. Rebuild after ERD changes:

```bash
cd src
python -c "from schema_retrieval import build_schema_index; build_schema_index(force=True)"
```

After editing `data/schema_index.json` by hand, embeddings update automatically the next time the pipeline runs retrieval: if the index file is **newer** than `schema_embeddings.json`, or doc count ≠ embedding count, vectors are recomputed (requires Azure embeddings). To disable that (e.g. offline), set `SCHEMA_EMBEDDINGS_AUTO=false`.

Manual refresh only:

```bash
# from DSA/src (default ./data) or pass --data-dir
python schema_retrieval.py --rebuild-embeddings-only
python schema_retrieval.py --rebuild-embeddings-only --data-dir ../data
```

Set `SDA_SOFIE_ONLY=false` to index live DB tables and **merge** Sofie ERD docs on top.

Sofie tables in a non-`public` schema (e.g. `new_schema`): set `PGSCHEMA=new_schema` or `SDA_takeda_schema=new_schema` in `.env` so prompts, retrieval docs, and generated SQL use `new_schema.sofie_*`. Rebuild the schema index after changing this.
## Environment variables
| Area | Variables |
|------|-----------|
| **Azure OpenAI** | `AZURE_OPENAI_KEY`, `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_CHAT_DEPLOYMENT`; optional `AZURE_OPENAI_EMBEDDINGS_DEPLOYMENT`, `AZURE_OPENAI_API_VERSION` |
| **Postgres** | `PGHOST`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`; optional `PGPORT`, `PGSCHEMA` |
| **Schema files** | `SCHEMA_DATA_DIR` — folder with `schema_index.json` / `schema_embeddings.json` / `schema_faiss*.index`; relative paths are under **`DSA/`** (default **`DSA/data`**) |
| **Redis** (optional) | `REDIS_HOST`, optional `REDIS_PORT`, `REDIS_DB`, `REDIS_PASSWORD`, `REDIS_ENABLED`, `REDIS_TTL_SECONDS` |
| **LangSmith** (optional) | `LANGCHAIN_API_KEY`, `LANGCHAIN_PROJECT` |
| **SQL generation** | `TEXT_TO_SQL_MAX_TOKENS` (default `2048` for long CTE queries) |
| **Retries** | `RETRY_MAX_ATTEMPTS`, `RETRY_BACKOFF_BASE`, `RETRY_MAX_WAIT` |
Lowercase aliases (e.g. `azure_openai_key`) are supported in `.env` on Windows.
## Run
From the **`src`** directory. Schema retrieval files live under **`DSA/data`** by default (paths are anchored to the **`DSA/`** project root, not cwd). Override with `SCHEMA_DATA_DIR` if needed (relative to **`DSA/`**, or an absolute path).

```bash
cd src
python qa_pipeline.py
```
Enter questions at the prompt; an **empty line** exits. Multi-turn follow-ups use in-session (and optionally Redis) context.
## Project layout
```
SDA/
├── .env.example          # Template only — copy to .env
├── .gitignore
├── requirements.txt
├── questions.txt         # Example prompts (not loaded by the app)
├── data/                 # Schema index, embeddings, FAISS (retrieval)
└── src/
    ├── qa_pipeline.py    # Entry point
    ├── text_to_sql_prompt.py
    ├── sql_validate.py
    ├── postgres_runner.py
    ├── redis_cache.py
    ├── retry_utils.py
    ├── conversation_context.py
    ├── schema_retrieval.py
    ├── schema_introspect.py
    ├── embedding_utils.py
    ├── env_loader.py
    └── langsmith_config.py
```
## Security
- Do **not** commit `.env` or real credentials.
- Rotate keys if they may have been exposed.

