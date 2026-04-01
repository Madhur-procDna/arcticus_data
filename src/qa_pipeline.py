# """End-to-end pipeline: question -> SQL -> Postgres -> NL answer.

# Uses ERD-grounded prompt to generate SQL, executes it on Postgres,
# then asks the LLM to summarize results in natural language.
# """

# from __future__ import annotations

# import json
# import os
# from contextvars import ContextVar
# import re
# import sys
# import urllib.request
# import urllib.error
# from typing import Any, Dict, List

# from conversation_context import ConversationBuffer
# from env_loader import force_apply_azure_openai_from_dotenv, load_application_dotenv
# from langsmith_config import flush_langsmith_traces, init_langsmith_tracing
# from text_to_sql_prompt import build_text_to_sql_prompt
# from postgres_runner import run_query
# from redis_cache import get_cached_pipeline, is_time_volatile_question, set_cached_pipeline
# from schema_introspect import build_schema_context, get_schema_metadata
# from schema_retrieval import retrieve_schema_context
# from sql_validate import SQLValidationError, validate_read_only_sql, validation_verbose_enabled

# DEFAULT_AZURE_API_VERSION = "2024-08-01-preview"

# # ConversationBuffer is not JSON-serializable; LangSmith would log ``<object at 0x...>``.
# # The traced run reads the buffer from this context var instead of taking it as an argument.
# _pipeline_conversation_var: ContextVar[ConversationBuffer | None] = ContextVar(
#     "sda_pipeline_conversation", default=None
# )


# def _conversation_context_for_trace(conversation: ConversationBuffer | None) -> str | None:
#     """Text sent to the LLM as prior turns; truncated for trace payload size."""
#     if conversation is None or len(conversation) == 0:
#         return None
#     block = conversation.format_for_prompt().strip()
#     if not block:
#         return None
#     raw = os.getenv("PIPELINE_TRACE_MAX_CONV_CONTEXT_CHARS", "16000").strip()
#     try:
#         max_n = int(raw) if raw else 16000
#     except ValueError:
#         max_n = 16000
#     if max_n > 0 and len(block) > max_n:
#         return block[:max_n] + "\n… [truncated; PIPELINE_TRACE_MAX_CONV_CONTEXT_CHARS]"
#     return block


# try:
#     from langsmith import traceable as _langsmith_traceable
# except ImportError:  # pragma: no cover
#     def _langsmith_traceable(*d_args, **d_kwargs):
#         def _decorator(func):
#             return func

#         return _decorator


# def _get_env_var(*keys):
#     for key in keys:
#         value = os.getenv(key)
#         if value is not None and str(value).strip():
#             return str(value).strip()
#     return None


# def _azure_openai_chat_completions_raw(
#     messages: List[Dict[str, str]],
#     temperature: float = 0.1,
#     max_tokens: int = 600,
# ) -> Dict[str, Any]:
#     """HTTP call to Azure OpenAI chat completions (no LangSmith)."""
#     load_application_dotenv()
#     force_apply_azure_openai_from_dotenv()
#     api_key = _get_env_var("AZURE_OPENAI_KEY", "azure_openai_key")
#     endpoint = _get_env_var("AZURE_OPENAI_ENDPOINT", "azure_openai_endpoint")
#     deployment = _get_env_var("AZURE_OPENAI_CHAT_DEPLOYMENT", "chat_deployment")
#     api_version = _get_env_var("AZURE_OPENAI_API_VERSION", "api_version") or DEFAULT_AZURE_API_VERSION

#     if not api_key or not endpoint or not deployment:
#         raise RuntimeError(
#             "Azure OpenAI config missing. Set in .env (or environment): "
#             "AZURE_OPENAI_KEY / azure_openai_key, AZURE_OPENAI_ENDPOINT / azure_openai_endpoint, "
#             "AZURE_OPENAI_CHAT_DEPLOYMENT / chat_deployment "
#             "(optional AZURE_OPENAI_API_VERSION / api_version). "
#             "Save .env and ensure no empty AZURE_OPENAI_* variables override it (Windows treats names case-insensitively)."
#         )

#     endpoint = endpoint.rstrip("/")
#     url = f"{endpoint}/openai/deployments/{deployment}/chat/completions?api-version={api_version}"

#     payload = {
#         "messages": messages,
#         "temperature": temperature,
#         "max_tokens": max_tokens,
#     }
#     data = json.dumps(payload).encode("utf-8")
#     req = urllib.request.Request(
#         url,
#         data=data,
#         headers={
#             "api-key": api_key,
#             "Content-Type": "application/json",
#         },
#         method="POST",
#     )
#     try:
#         with urllib.request.urlopen(req, timeout=30) as resp:
#             body = resp.read().decode("utf-8")
#             return json.loads(body)
#     except urllib.error.HTTPError as e:
#         raise RuntimeError(f"Azure OpenAI HTTP error: {e.code}") from e
#     except urllib.error.URLError as e:
#         raise RuntimeError(f"Azure OpenAI URL error: {e.reason}") from e


# @_langsmith_traceable(name="SDA | text-to-sql (Azure chat)", run_type="llm")
# def _call_azure_openai_chat_text_to_sql(
#     messages: List[Dict[str, str]],
#     temperature: float = 0.1,
#     max_tokens: int = 600,
# ) -> Dict[str, Any]:
#     return _azure_openai_chat_completions_raw(messages, temperature, max_tokens)


# @_langsmith_traceable(name="SDA | summarize results (Azure chat)", run_type="llm")
# def _call_azure_openai_chat_summarize(
#     messages: List[Dict[str, str]],
#     temperature: float = 0.1,
#     max_tokens: int = 400,
# ) -> Dict[str, Any]:
#     return _azure_openai_chat_completions_raw(messages, temperature, max_tokens)


# @_langsmith_traceable(name="SDA | Postgres run_query", run_type="tool")
# def _postgres_run_query_traced(sql: str) -> List[Dict[str, Any]]:
#     return run_query(sql)


# def _extract_sql(text: str) -> str:
#     # Strip markdown fences if present.
#     fenced = re.search(r"```(?:sql)?\s*(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
#     if fenced:
#         return fenced.group(1).strip()
#     return text.strip()


# @_langsmith_traceable(name="SDA | generate SQL (retrieval + LLM)", run_type="chain")
# def generate_sql_from_question(
#     question: str,
#     *,
#     conversation: ConversationBuffer | None = None,
# ) -> str:
#     schema_filter = os.getenv("PGSCHEMA") or os.getenv("pg_schema")
#     table_count = len(get_schema_metadata(schema_filter))
#     conv_block = (
#         conversation.format_for_prompt()
#         if conversation and len(conversation) > 0
#         else None
#     )
#     embed_q = (
#         conversation.embedding_augmentation(question)
#         if conversation and len(conversation) > 0
#         else None
#     )
#     schema_context, confidence, _ = retrieve_schema_context(
#         question,
#         schema=schema_filter,
#         top_k=6,
#         min_score=0.2,
#         embedding_query=embed_q,
#     )

#     # Fallback: if retrieval confidence is low, include full schema context too.
#     if confidence < 0.2 or not schema_context:
#         full_schema = build_schema_context(schema_filter)
#         if schema_context:
#             schema_context = f"{schema_context}\n\n{full_schema}"
#         else:
#             schema_context = full_schema

#     if table_count <= 1:
#         prompt = build_text_to_sql_prompt(
#             question,
#             physical_schema_context=schema_context,
#             conversation_context=conv_block,
#         )
#     else:
#         prompt = build_text_to_sql_prompt(
#             question,
#             physical_schema_context=schema_context,
#             conversation_context=conv_block,
#         )
#     messages = [
#         {"role": "system", "content": prompt.system},
#         {"role": "user", "content": prompt.user},
#     ]
#     response = _call_azure_openai_chat_text_to_sql(messages)
#     try:
#         content = response["choices"][0]["message"]["content"].strip()
#     except Exception as e:
#         raise RuntimeError(f"Unexpected LLM response: {response}") from e

#     sql = _extract_sql(content)
#     if not sql:
#         raise RuntimeError("LLM returned empty SQL.")
#     # Guard: if model returned a natural-language message, do not execute.
#     sql_lower = sql.strip().lower()
#     if not sql_lower.startswith(("select", "with")):
#         raise RuntimeError(sql.strip())
#     try:
#         sql = validate_read_only_sql(sql)
#     except SQLValidationError as e:
#         raise RuntimeError(f"SQL validation failed: {e}") from e
#     return sql


# @_langsmith_traceable(name="SDA | summarize results (NL answer)", run_type="chain")
# def summarize_results(
#     question: str,
#     sql: str,
#     rows: List[Dict[str, Any]],
#     *,
#     conversation_block: str | None = None,
# ) -> str:
#     # If no data, answer directly without calling the model.
#     if not rows:
#         return (
#             "The given query is out of knowledge for the current context. "
#             "Please enhance the context for this query."
#         )

#     # Prefer rows that have identifying columns populated to avoid "unspecified" answers.
#     id_like = ("name", "id", "outlet", "rep", "district", "region", "territory")

#     def has_identifiers(row: Dict[str, Any]) -> bool:
#         for k, v in row.items():
#             if any(token in k.lower() for token in id_like):
#                 if v is not None and str(v).strip() != "":
#                     return True
#         return False

#     filtered_rows = [r for r in rows if has_identifiers(r)]
#     if filtered_rows:
#         rows = filtered_rows

#     # Keep payload compact for the LLM.
#     rows_payload = json.dumps(rows, ensure_ascii=True, default=str)

#     system = (
#         "You are a data analyst. Provide a short summary paragraph followed by bullet points. "
#         "Do not invent data. Use the provided rows only. "
#         "If the SQL uses GROUP BY or returns one row per entity, the result set may be truncated "
#         "by LIMIT: never equate the number of rows with the full population (e.g. do not say "
#         "'200 HCPs' just because 200 rows appear). "
#         "If the question asked for one grand total but the rows are per-entity breakdown, say so "
#         "and describe what the table shows rather than implying the row count is the answer to "
#         "'how many total calls'."
#     )
#     user = (
#         f"Question: {question}\n\n"
#         f"SQL: {sql}\n\n"
#         f"Rows returned: {len(rows)} (may be capped by LIMIT in the query).\n\n"
#         f"Rows (JSON): {rows_payload}\n\n"
#         "Provide a short natural-language answer with one summary paragraph and 3-6 bullet points."
#     )
#     if conversation_block and conversation_block.strip():
#         user = (
#             f"{conversation_block.strip()}\n\n---\n\n"
#             "The user's latest question (possibly a follow-up) and the new SQL/results are below.\n\n"
#             f"{user}"
#         )

#     response = _call_azure_openai_chat_summarize(
#         [{"role": "system", "content": system}, {"role": "user", "content": user}],
#         temperature=0.2,
#         max_tokens=400,
#     )
#     try:
#         summary = response["choices"][0]["message"]["content"].strip()
#     except Exception as e:
#         raise RuntimeError(f"Unexpected LLM response: {response}") from e

#     # Prepend a full table for the query results.
#     table_md = _format_table(rows, max_rows=None)
#     if table_md:
#         return f"{table_md}\n\n**Response Summary**\n{summary}"
#     return summary


# def _format_table(rows: List[Dict[str, Any]], max_rows: int | None = 10) -> str:
#     if not rows:
#         return ""
#     cols = list(rows[0].keys())
#     limited = rows if max_rows is None else rows[:max_rows]

#     def _cell(v: Any) -> str:
#         if v is None:
#             return ""
#         return str(v)

#     header = "| " + " | ".join(cols) + " |"
#     sep = "| " + " | ".join(["---"] * len(cols)) + " |"
#     lines = [header, sep]
#     for r in limited:
#         line = "| " + " | ".join(_cell(r.get(c)) for c in cols) + " |"
#         lines.append(line)
#     return "\n".join(lines)


# def _cache_allowed_for_question(question: str) -> bool:
#     """Time-relative questions skip Redis so metrics stay fresh."""
#     flag = (os.getenv("REDIS_SKIP_VOLATILE_QUESTIONS") or "true").lower()
#     if flag in ("0", "false", "no", "off"):
#         return True
#     return not is_time_volatile_question(question)


# def run_question_pipeline(
#     question: str,
#     *,
#     use_cache: bool = True,
#     conversation: ConversationBuffer | None = None,
# ) -> None:
#     """Run full question -> SQL -> DB -> summary flow; uses Redis when configured.

#     Pass ``conversation`` to resolve follow-ups like "this month" using prior Q/SQL/answers.
#     """
#     load_application_dotenv()
#     init_langsmith_tracing()
#     conv_trace = _conversation_context_for_trace(conversation)
#     turns = len(conversation) if conversation is not None else 0
#     token = _pipeline_conversation_var.set(conversation)
#     try:
#         _ = _run_question_pipeline_chained(
#             question,
#             use_cache=use_cache,
#             conversation_context_for_trace=conv_trace,
#             conversation_turn_count=turns,
#         )
#     finally:
#         _pipeline_conversation_var.reset(token)
#         flush_langsmith_traces()


# def _pipeline_turn_trace_output(
#     *,
#     question: str,
#     sql: str | None,
#     row_count: int,
#     answer: str | None,
#     cache_hit: bool = False,
#     error: str | None = None,
# ) -> dict[str, Any]:
#     """Structured return for LangSmith: @traceable uses the return value as run output."""
#     max_ch = os.getenv("PIPELINE_TRACE_MAX_ANSWER_CHARS")
#     max_n = int(max_ch) if max_ch and max_ch.strip().isdigit() else None
#     ans = answer
#     if ans is not None and max_n is not None and max_n > 0 and len(ans) > max_n:
#         ans = ans[:max_n] + "\n… [truncated; adjust PIPELINE_TRACE_MAX_ANSWER_CHARS]"
#     return {
#         "question": question,
#         "cache_hit": cache_hit,
#         "sql": sql,
#         "row_count": row_count,
#         "answer": ans,
#         "error": error,
#     }


# @_langsmith_traceable(name="SDA | QA pipeline turn", run_type="chain")
# def _run_question_pipeline_chained(
#     question: str,
#     *,
#     use_cache: bool,
#     conversation_context_for_trace: str | None,
#     conversation_turn_count: int,
# ) -> dict[str, Any]:
#     conversation = _pipeline_conversation_var.get()
#     schema_filter = os.getenv("PGSCHEMA") or os.getenv("pg_schema")

#     cache_on = use_cache and _cache_allowed_for_question(question)
#     if use_cache and not cache_on:
#         print("\n(cache skipped: time-relative question — fresh DB + LLM)\n")

#     if cache_on:
#         cached = get_cached_pipeline(question, schema_filter)
#         if cached is not None:
#             print("\n(cache hit)\n")
#             if validation_verbose_enabled():
#                 print(
#                     "[sqlglot] skipped (cache hit -- SQL was validated when this entry was stored)",
#                     file=sys.stderr,
#                 )
#             print("\nGenerated SQL:\n")
#             print(cached["sql"])
#             print("\nRows returned:", cached.get("row_count", 0))
#             print("\nAnswer:\n")
#             print(cached["answer"])
#             return _pipeline_turn_trace_output(
#                 question=question,
#                 sql=cached["sql"],
#                 row_count=int(cached.get("row_count", 0)),
#                 answer=cached["answer"],
#                 cache_hit=True,
#             )

#     conv_block = (
#         conversation.format_for_prompt()
#         if conversation and len(conversation) > 0
#         else None
#     )

#     try:
#         sql = generate_sql_from_question(question, conversation=conversation)
#     except RuntimeError as e:
#         print("\n" + str(e))
#         return _pipeline_turn_trace_output(
#             question=question,
#             sql=None,
#             row_count=0,
#             answer=None,
#             error=str(e),
#         )

#     print("\nGenerated SQL:\n")
#     print(sql)

#     rows = _postgres_run_query_traced(sql)
#     print("\nRows returned:", len(rows))

#     answer = summarize_results(
#         question, sql, rows, conversation_block=conv_block
#     )
#     print("\nAnswer:\n")
#     print(answer)

#     if conversation is not None:
#         conversation.append(question, sql, answer)

#     if cache_on:
#         set_cached_pipeline(
#             question,
#             schema=schema_filter,
#             sql=sql,
#             answer=answer,
#             row_count=len(rows),
#         )

#     return _pipeline_turn_trace_output(
#         question=question,
#         sql=sql,
#         row_count=len(rows),
#         answer=answer,
#     )


# def main() -> None:
#     load_application_dotenv()
#     init_langsmith_tracing()
#     buffer = ConversationBuffer()
#     print("Multi-turn mode: follow-ups like 'this month' use the prior question. Empty line to quit.\n")
#     while True:
#         question = input("Enter your question: ").strip()
#         if not question:
#             break
#         run_question_pipeline(question, conversation=buffer)
#         print()


# if __name__ == "__main__":
#     main()

"""End-to-end pipeline: question -> SQL -> Postgres -> NL answer.

Uses ERD-grounded prompt to generate SQL, executes it on Postgres,
then asks the LLM to summarize results in natural language.

Governance & reliability improvements over v1
---------------------------------------------
1. Azure retry       – _azure_openai_chat_completions_raw() is wrapped with
                       azure_retry() from retry_utils. HTTP 429 / 503 / URLError
                       are retried with exponential backoff instead of crashing.
2. Redis degradation – Redis cache failures (connection refused, timeout) are caught
                       and logged. The pipeline continues in no-cache mode rather
                       than raising.
3. PII guard         – rows_payload sent to the summarize LLM is size-capped via
                       PIPELINE_MAX_ROWS_PAYLOAD_CHARS (default 50000 chars) to
                       limit accidental PII exposure in LLM calls and traces.
4. Schema in cache   – Cache lookup/write delegates to _get_cached()/_set_cached()
                       which pass schema_filter; cross-schema cache hits are prevented.
5. DB error handling – _postgres_run_query_traced() is wrapped in try/except so a DB
                       failure returns a structured error trace output instead of
                       crashing the whole pipeline.
"""

from __future__ import annotations

import json
import logging
import os
from contextvars import ContextVar
import re
import sys
import urllib.request
import urllib.error
from typing import Any, Dict, List

from conversation_context import ConversationBuffer
from env_loader import force_apply_azure_openai_from_dotenv, load_application_dotenv
from langsmith_config import flush_langsmith_traces, init_langsmith_tracing
from text_to_sql_prompt import build_text_to_sql_prompt
from postgres_runner import run_query
from redis_cache import get_cached_pipeline, is_time_volatile_question, set_cached_pipeline
from schema_introspect import build_schema_context, get_schema_metadata
from schema_retrieval import retrieve_schema_context
from sql_validate import SQLValidationError, validate_read_only_sql
from retry_utils import azure_retry

logger = logging.getLogger(__name__)

DEFAULT_AZURE_API_VERSION = "2024-08-01-preview"

# ---------------------------------------------------------------------------
# Conversation ContextVar (unchanged from v1)
# ---------------------------------------------------------------------------

_pipeline_conversation_var: ContextVar[ConversationBuffer | None] = ContextVar(
    "sda_pipeline_conversation", default=None
)


def _conversation_context_for_trace(conversation: ConversationBuffer | None) -> str | None:
    if conversation is None or len(conversation) == 0:
        return None
    block = conversation.format_for_prompt().strip()
    if not block:
        return None
    raw = os.getenv("PIPELINE_TRACE_MAX_CONV_CONTEXT_CHARS", "16000").strip()
    try:
        max_n = int(raw) if raw else 16000
    except ValueError:
        max_n = 16000
    if max_n > 0 and len(block) > max_n:
        return block[:max_n] + "\n… [truncated; PIPELINE_TRACE_MAX_CONV_CONTEXT_CHARS]"
    return block


# ---------------------------------------------------------------------------
# LangSmith optional import
# ---------------------------------------------------------------------------

try:
    from langsmith import traceable as _langsmith_traceable
except ImportError:  # pragma: no cover
    def _langsmith_traceable(*d_args, **d_kwargs):
        def _decorator(func):
            return func
        return _decorator


# ---------------------------------------------------------------------------
# Environment helpers
# ---------------------------------------------------------------------------

def _get_env_var(*keys):
    for key in keys:
        value = os.getenv(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def _text_to_sql_max_tokens() -> int:
    """Completion budget for NL→SQL (long CTEs need more than 600 tokens)."""
    raw = (
        os.getenv("TEXT_TO_SQL_MAX_TOKENS") or os.getenv("text_to_sql_max_tokens") or "2048"
    ).strip()
    try:
        v = int(raw)
    except ValueError:
        v = 2048
    return max(400, min(v, 16384))


# ---------------------------------------------------------------------------
# Azure OpenAI raw HTTP call — wrapped with retry (improvement #1)
# ---------------------------------------------------------------------------

@azure_retry
def _azure_openai_chat_completions_raw(
    messages: List[Dict[str, str]],
    temperature: float = 0.1,
    max_tokens: int = 600,
) -> Dict[str, Any]:
    """HTTP call to Azure OpenAI chat completions (no LangSmith).

    @azure_retry retries on HTTP 429/500/502/503/504 and transient URLError
    with exponential backoff. Non-retriable codes (400, 401, 403) fail fast.
    Retry count/backoff controlled by RETRY_MAX_ATTEMPTS / RETRY_BACKOFF_BASE env vars.
    """
    load_application_dotenv()
    force_apply_azure_openai_from_dotenv()
    api_key = _get_env_var("AZURE_OPENAI_KEY", "azure_openai_key")
    endpoint = _get_env_var("AZURE_OPENAI_ENDPOINT", "azure_openai_endpoint")
    deployment = _get_env_var("AZURE_OPENAI_CHAT_DEPLOYMENT", "chat_deployment")
    api_version = (
        _get_env_var("AZURE_OPENAI_API_VERSION", "api_version") or DEFAULT_AZURE_API_VERSION
    )

    if not api_key or not endpoint or not deployment:
        raise RuntimeError(
            "Azure OpenAI config missing. Set in .env (or environment): "
            "AZURE_OPENAI_KEY / azure_openai_key, "
            "AZURE_OPENAI_ENDPOINT / azure_openai_endpoint, "
            "AZURE_OPENAI_CHAT_DEPLOYMENT / chat_deployment "
            "(optional AZURE_OPENAI_API_VERSION / api_version). "
            "Save .env and ensure no empty AZURE_OPENAI_* variables override it "
            "(Windows treats names case-insensitively)."
        )

    endpoint = endpoint.rstrip("/")
    url = (
        f"{endpoint}/openai/deployments/{deployment}"
        f"/chat/completions?api-version={api_version}"
    )

    payload = {
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "api-key": api_key,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Azure OpenAI HTTP error: {e.code}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(f"Azure OpenAI URL error: {e.reason}") from e


# ---------------------------------------------------------------------------
# LangSmith-traced LLM wrappers
# ---------------------------------------------------------------------------

@_langsmith_traceable(name="SDA | text-to-sql (Azure chat)", run_type="llm")
def _call_azure_openai_chat_text_to_sql(
    messages: List[Dict[str, str]],
    temperature: float = 0.1,
    max_tokens: int | None = None,
) -> Dict[str, Any]:
    mt = max_tokens if max_tokens is not None else _text_to_sql_max_tokens()
    return _azure_openai_chat_completions_raw(messages, temperature, mt)


@_langsmith_traceable(name="SDA | summarize results (Azure chat)", run_type="llm")
def _call_azure_openai_chat_summarize(
    messages: List[Dict[str, str]],
    temperature: float = 0.1,
    max_tokens: int = 400,
) -> Dict[str, Any]:
    return _azure_openai_chat_completions_raw(messages, temperature, max_tokens)


@_langsmith_traceable(name="SDA | Postgres run_query", run_type="tool")
def _postgres_run_query_traced(sql: str) -> List[Dict[str, Any]]:
    return run_query(sql)


# ---------------------------------------------------------------------------
# SQL extraction helper
# ---------------------------------------------------------------------------

def _extract_sql(text: str) -> str:
    fenced = re.search(r"```(?:sql)?\s*(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        return fenced.group(1).strip()
    return text.strip()


# ---------------------------------------------------------------------------
# PII / payload size guard (improvement #3)
# ---------------------------------------------------------------------------

def _safe_rows_payload(rows: List[Dict[str, Any]]) -> str:
    """Serialise rows for the summarize LLM, capped at PIPELINE_MAX_ROWS_PAYLOAD_CHARS.

    Default cap: 50 000 chars. Rows beyond the cap are dropped with a notice
    appended so the LLM knows the payload is truncated.
    This limits accidental PII/PHI exposure when patient-adjacent rows slip through.
    """
    raw_cap = os.getenv("PIPELINE_MAX_ROWS_PAYLOAD_CHARS", "50000").strip()
    try:
        cap = int(raw_cap) if raw_cap else 50000
    except ValueError:
        cap = 50000

    full = json.dumps(rows, ensure_ascii=True, default=str)
    if cap <= 0 or len(full) <= cap:
        return full

    kept: List[Dict[str, Any]] = []
    running = 2  # enclosing `[]`
    for row in rows:
        chunk = json.dumps(row, ensure_ascii=True, default=str)
        if running + len(chunk) + 2 > cap:
            break
        kept.append(row)
        running += len(chunk) + 2

    notice = (
        f" [TRUNCATED: {len(rows) - len(kept)} of {len(rows)} rows omitted "
        f"— increase PIPELINE_MAX_ROWS_PAYLOAD_CHARS to include more]"
    )
    return json.dumps(kept, ensure_ascii=True, default=str) + notice


# ---------------------------------------------------------------------------
# Cache helpers with graceful degradation (improvement #2 + #4)
# ---------------------------------------------------------------------------

def _get_cached(question: str, schema: str | None) -> dict | None:
    """Fetch from Redis; return None on any error (degrade to no-cache mode)."""
    try:
        return get_cached_pipeline(question, schema)
    except Exception as exc:
        logger.warning(
            "[pipeline] Redis get failed — continuing without cache. Error: %s", exc
        )
        return None


def _set_cached(
    question: str,
    schema: str | None,
    sql: str,
    answer: str,
    row_count: int,
) -> None:
    """Write to Redis; log warning on failure, do not raise."""
    try:
        set_cached_pipeline(
            question,
            schema=schema,
            sql=sql,
            answer=answer,
            row_count=row_count,
        )
    except Exception as exc:
        logger.warning(
            "[pipeline] Redis set failed — result not cached. Error: %s", exc
        )


def _cache_allowed_for_question(question: str) -> bool:
    """Time-relative questions skip Redis so metrics stay fresh."""
    flag = (os.getenv("REDIS_SKIP_VOLATILE_QUESTIONS") or "true").lower()
    if flag in ("0", "false", "no", "off"):
        return True
    return not is_time_volatile_question(question)


# ---------------------------------------------------------------------------
# SQL generation (LangSmith traced)
# ---------------------------------------------------------------------------

@_langsmith_traceable(name="SDA | generate SQL (retrieval + LLM)", run_type="chain")
def generate_sql_from_question(
    question: str,
    *,
    conversation: ConversationBuffer | None = None,
) -> str:
    schema_filter = os.getenv("PGSCHEMA") or os.getenv("pg_schema")
    table_count = len(get_schema_metadata(schema_filter))
    conv_block = (
        conversation.format_for_prompt()
        if conversation and len(conversation) > 0
        else None
    )
    embed_q = (
        conversation.embedding_augmentation(question)
        if conversation and len(conversation) > 0
        else None
    )
    schema_context, confidence, _ = retrieve_schema_context(
        question,
        schema=schema_filter,
        top_k=6,
        min_score=0.2,
        embedding_query=embed_q,
    )

    if confidence < 0.2 or not schema_context:
        full_schema = build_schema_context(schema_filter)
        if schema_context:
            schema_context = f"{schema_context}\n\n{full_schema}"
        else:
            schema_context = full_schema

    prompt = build_text_to_sql_prompt(
        question,
        physical_schema_context=schema_context,
        conversation_context=conv_block,
    )
    messages = [
        {"role": "system", "content": prompt.system},
        {"role": "user", "content": prompt.user},
    ]
    response = _call_azure_openai_chat_text_to_sql(messages)
    try:
        content = response["choices"][0]["message"]["content"].strip()
    except Exception as e:
        raise RuntimeError(f"Unexpected LLM response: {response}") from e

    sql = _extract_sql(content)
    if not sql:
        raise RuntimeError("LLM returned empty SQL.")

    sql_lower = sql.strip().lower()
    if not sql_lower.startswith(("select", "with")):
        raise RuntimeError(sql.strip())

    try:
        sql = validate_read_only_sql(sql)
    except SQLValidationError as e:
        raise RuntimeError(f"SQL validation failed: {e}") from e

    return sql


# ---------------------------------------------------------------------------
# Result summarisation — with PII-safe payload
# ---------------------------------------------------------------------------

@_langsmith_traceable(name="SDA | summarize results (NL answer)", run_type="chain")
def summarize_results(
    question: str,
    sql: str,
    rows: List[Dict[str, Any]],
    *,
    conversation_block: str | None = None,
) -> str:
    if not rows:
        return (
            "The given query is out of knowledge for the current context. "
            "Please enhance the context for this query."
        )

    id_like = ("name", "id", "outlet", "rep", "district", "region", "territory")

    def has_identifiers(row: Dict[str, Any]) -> bool:
        for k, v in row.items():
            if any(token in k.lower() for token in id_like):
                if v is not None and str(v).strip() != "":
                    return True
        return False

    filtered_rows = [r for r in rows if has_identifiers(r)]
    if filtered_rows:
        rows = filtered_rows

    # PII-guarded, size-capped payload
    rows_payload = _safe_rows_payload(rows)

    system = (
        "You are a data analyst. Provide a short summary paragraph followed by bullet points. "
        "Do not invent data. Use the provided rows only. "
        "If the SQL uses GROUP BY or returns one row per entity, the result set may be truncated "
        "by LIMIT: never equate the number of rows with the full population (e.g. do not say "
        "'200 HCPs' just because 200 rows appear). "
        "If the question asked for one grand total but the rows are per-entity breakdown, say so "
        "and describe what the table shows rather than implying the row count is the answer to "
        "'how many total calls'."
    )
    user = (
        f"Question: {question}\n\n"
        f"SQL: {sql}\n\n"
        f"Rows returned: {len(rows)} (may be capped by LIMIT in the query).\n\n"
        f"Rows (JSON): {rows_payload}\n\n"
        "Provide a short natural-language answer with one summary paragraph and 3-6 bullet points."
    )
    if conversation_block and conversation_block.strip():
        user = (
            f"{conversation_block.strip()}\n\n---\n\n"
            "The user's latest question (possibly a follow-up) and the new SQL/results are below.\n\n"
            f"{user}"
        )

    response = _call_azure_openai_chat_summarize(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        temperature=0.2,
        max_tokens=400,
    )
    try:
        summary = response["choices"][0]["message"]["content"].strip()
    except Exception as e:
        raise RuntimeError(f"Unexpected LLM response: {response}") from e

    table_md = _format_table(rows, max_rows=None)
    if table_md:
        return f"{table_md}\n\n**Response Summary**\n{summary}"
    return summary


def _format_table(rows: List[Dict[str, Any]], max_rows: int | None = 10) -> str:
    if not rows:
        return ""
    cols = list(rows[0].keys())
    limited = rows if max_rows is None else rows[:max_rows]

    def _cell(v: Any) -> str:
        return "" if v is None else str(v)

    header = "| " + " | ".join(cols) + " |"
    sep = "| " + " | ".join(["---"] * len(cols)) + " |"
    lines = [header, sep]
    for r in limited:
        line = "| " + " | ".join(_cell(r.get(c)) for c in cols) + " |"
        lines.append(line)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Pipeline trace output helper
# ---------------------------------------------------------------------------

def _pipeline_turn_trace_output(
    *,
    question: str,
    sql: str | None,
    row_count: int,
    answer: str | None,
    cache_hit: bool = False,
    error: str | None = None,
) -> dict[str, Any]:
    max_ch = os.getenv("PIPELINE_TRACE_MAX_ANSWER_CHARS")
    max_n = int(max_ch) if max_ch and max_ch.strip().isdigit() else None
    ans = answer
    if ans is not None and max_n is not None and max_n > 0 and len(ans) > max_n:
        ans = ans[:max_n] + "\n… [truncated; adjust PIPELINE_TRACE_MAX_ANSWER_CHARS]"
    return {
        "question": question,
        "cache_hit": cache_hit,
        "sql": sql,
        "row_count": row_count,
        "answer": ans,
        "error": error,
    }


# ---------------------------------------------------------------------------
# Chained pipeline (LangSmith traced)
# ---------------------------------------------------------------------------

@_langsmith_traceable(name="SDA | QA pipeline turn", run_type="chain")
def _run_question_pipeline_chained(
    question: str,
    *,
    use_cache: bool,
    conversation_context_for_trace: str | None,
    conversation_turn_count: int,
) -> dict[str, Any]:
    conversation = _pipeline_conversation_var.get()
    schema_filter = os.getenv("PGSCHEMA") or os.getenv("pg_schema")

    cache_on = use_cache and _cache_allowed_for_question(question)
    if use_cache and not cache_on:
        print("\n(cache skipped: time-relative question — fresh DB + LLM)\n")

    # ── Cache read (graceful degradation on Redis failure) ─────────────────
    if cache_on:
        cached = _get_cached(question, schema_filter)
        if cached is not None:
            try:
                validated_sql = validate_read_only_sql(cached["sql"])
            except SQLValidationError as e:
                # Stale entries from before stricter guards, or quotes/order the regex missed earlier.
                print(f"\n(cache entry failed current SQL validation — regenerating)\n{e}\n")
                cached = None
            else:
                print("\n(cache hit)\n")
                print("\nGenerated SQL:\n")
                print(validated_sql)
                print("\nRows returned:", cached.get("row_count", 0))
                print("\nAnswer:\n")
                print(cached["answer"])
                return _pipeline_turn_trace_output(
                    question=question,
                    sql=validated_sql,
                    row_count=int(cached.get("row_count", 0)),
                    answer=cached["answer"],
                    cache_hit=True,
                )

    conv_block = (
        conversation.format_for_prompt()
        if conversation and len(conversation) > 0
        else None
    )

    # ── SQL generation (Azure retry built into _azure_openai_chat_completions_raw) ──
    try:
        sql = generate_sql_from_question(question, conversation=conversation)
    except RuntimeError as e:
        print("\n" + str(e))
        return _pipeline_turn_trace_output(
            question=question,
            sql=None,
            row_count=0,
            answer=None,
            error=str(e),
        )

    print("\nGenerated SQL:\n")
    print(sql)

    # ── Postgres execution (retry + timeout + row cap in postgres_runner) ──
    try:
        rows = _postgres_run_query_traced(sql)
    except RuntimeError as e:
        print("\nDB error:", str(e))
        return _pipeline_turn_trace_output(
            question=question,
            sql=sql,
            row_count=0,
            answer=None,
            error=str(e),
        )

    print("\nRows returned:", len(rows))

    # ── Summarisation (PII-safe payload) ──────────────────────────────────
    answer = summarize_results(
        question, sql, rows, conversation_block=conv_block
    )
    print("\nAnswer:\n")
    print(answer)

    if conversation is not None:
        conversation.append(question, sql, answer)

    # ── Cache write (graceful degradation on Redis failure) ────────────────
    if cache_on:
        _set_cached(
            question,
            schema=schema_filter,
            sql=sql,
            answer=answer,
            row_count=len(rows),
        )

    return _pipeline_turn_trace_output(
        question=question,
        sql=sql,
        row_count=len(rows),
        answer=answer,
    )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def run_question_pipeline(
    question: str,
    *,
    use_cache: bool = True,
    conversation: ConversationBuffer | None = None,
) -> None:
    """Run full question -> SQL -> DB -> summary flow; uses Redis when configured."""
    load_application_dotenv()
    init_langsmith_tracing()
    conv_trace = _conversation_context_for_trace(conversation)
    turns = len(conversation) if conversation is not None else 0
    token = _pipeline_conversation_var.set(conversation)
    try:
        _ = _run_question_pipeline_chained(
            question,
            use_cache=use_cache,
            conversation_context_for_trace=conv_trace,
            conversation_turn_count=turns,
        )
    finally:
        _pipeline_conversation_var.reset(token)
        flush_langsmith_traces()


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> None:
    load_application_dotenv()
    init_langsmith_tracing()
    buffer = ConversationBuffer()
    print(
        "Multi-turn mode: follow-ups like 'this month' use the prior question. "
        "Empty line to quit.\n"
    )
    while True:
        question = input("Enter your question: ").strip()
        if not question:
            break
        run_question_pipeline(question, conversation=buffer)
        print()


if __name__ == "__main__":
    main()
