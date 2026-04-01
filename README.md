# Data Structured Agent (SDA)
Natural-language **question → SQL → Postgres → answer** pipeline with schema-grounded text-to-SQL, optional **Redis** caching, **LangSmith** tracing, and **Azure OpenAI** for generation and embeddings.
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
Build schema index data (from `src/`, with DB and Azure embedding env set):
```bash
cd src
python -c "from schema_retrieval import build_schema_index; build_schema_index()"
```
## Environment variables
| Area | Variables |
|------|-----------|
| **Azure OpenAI** | `AZURE_OPENAI_KEY`, `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_CHAT_DEPLOYMENT`; optional `AZURE_OPENAI_EMBEDDINGS_DEPLOYMENT`, `AZURE_OPENAI_API_VERSION` |
| **Postgres** | `PGHOST`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`; optional `PGPORT`, `PGSCHEMA` |
| **Redis** (optional) | `REDIS_HOST`, optional `REDIS_PORT`, `REDIS_DB`, `REDIS_PASSWORD`, `REDIS_ENABLED`, `REDIS_TTL_SECONDS` |
| **LangSmith** (optional) | `LANGCHAIN_API_KEY`, `LANGCHAIN_PROJECT` |
| **SQL generation** | `TEXT_TO_SQL_MAX_TOKENS` (default `2048` for long CTE queries) |
| **Retries** | `RETRY_MAX_ATTEMPTS`, `RETRY_BACKOFF_BASE`, `RETRY_MAX_WAIT` |
Lowercase aliases (e.g. `azure_openai_key`) are supported in `.env` on Windows.
## Run
From the **`src`** directory (so `data/` paths resolve correctly):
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
├── data/                 # Schema index JSON (optional duplicate of src/data)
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
    ├── langsmith_config.py
    └── data/             # schema_index.json, schema_embeddings.json, optional FAISS index
```
## Security
- Do **not** commit `.env` or real credentials.
- Rotate keys if they may have been exposed.

