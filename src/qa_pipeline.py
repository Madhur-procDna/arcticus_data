

"""End-to-end pipeline: question -> SQL -> Postgres -> NL answer.

Takeda ERP (ERD.md): public (or PGSCHEMA) — rep_activity + hcp_call_plan.
Database: takeda_new_db

Merged from:
  • old qa_pipeline.py  — sqlglot validation, follow-up memory, LangGraph agent,
                          chunked summarization, multi-question splitting,
                          undefined-column auto-regen
  • new qa_pipeline.py  — Takeda ERD fast-paths, ambiguity checks, Redis cache,
                          LangSmith tracing, ConversationBuffer, live coverage
                          advisories, azure_retry, env_loader
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import urllib.request
import urllib.error
from contextvars import ContextVar
from typing import Any, Dict, List, TypedDict

# ---------------------------------------------------------------------------
# env_loader — load .env before any other project imports
# ---------------------------------------------------------------------------
from env_loader import force_apply_azure_openai_from_dotenv, load_application_dotenv

load_application_dotenv()

# ---------------------------------------------------------------------------
# Project imports
# ---------------------------------------------------------------------------
from conversation_context import ConversationBuffer
from langsmith_config import flush_langsmith_traces, init_langsmith_tracing
from text_to_sql_prompt import build_text_to_sql_prompt
from postgres_runner import run_query
from redis_cache import get_cached_pipeline, is_time_volatile_question, set_cached_pipeline
from schema_introspect import (
    build_schema_context,
    build_schema_context_from_metadata,
    database_has_physical_table,
    database_has_takeda_tables,
    filter_relationships_to_allowed_tables,
    format_relationship_lines_for_prompt,
    get_fk_relationships,
    get_schema_metadata,
    get_takeda_dsa_db_metadata,
    postgres_connection_table_diagnostic,
    quote_ident,
)
from schema_retrieval import retrieve_schema_context
from takeda_schema import (
    erd_markdown_path,
    read_erd_markdown,
    takeda_qualified_table,
    takeda_docs_and_relationships,
)
from sql_validate import SQLValidationError, validate_read_only_sql
from retry_utils import azure_retry

# ---------------------------------------------------------------------------
# Optional: LangGraph (used by LangGraph agent path)
# ---------------------------------------------------------------------------
try:
    from langgraph.graph import StateGraph, END as LANGGRAPH_END  # type: ignore
    _LANGGRAPH_AVAILABLE = True
except ImportError:
    _LANGGRAPH_AVAILABLE = False

# ---------------------------------------------------------------------------
# Optional: sqlglot (used by _validate_sql / _extract_query_structure)
# ---------------------------------------------------------------------------
try:
    import sqlglot  # type: ignore
    from sqlglot import exp  # type: ignore
    from sqlglot.errors import ParseError  # type: ignore
    _SQLGLOT_AVAILABLE = True
except ImportError:
    sqlglot = None   # type: ignore
    exp = None       # type: ignore
    ParseError = Exception  # type: ignore
    _SQLGLOT_AVAILABLE = False

# ---------------------------------------------------------------------------
# Optional: LangSmith
# ---------------------------------------------------------------------------
try:
    from langsmith import traceable as _langsmith_traceable
except ImportError:
    def _langsmith_traceable(*d_args, **d_kwargs):
        def _decorator(func):
            return func
        return _decorator

# ---------------------------------------------------------------------------
# Module-level logger + constants
# ---------------------------------------------------------------------------
logger = logging.getLogger(__name__)

DEFAULT_AZURE_API_VERSION = "2024-08-01-preview"

# Path for persisting the last query context to disk (follow-up support)
_LAST_CONTEXT: Dict[str, Any] | None = None
_CONTEXT_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "logs", "last_context.json")
)


# ===========================================================================
# FILE LOGGER
# ===========================================================================

def _get_logger() -> logging.Logger:
    lg = logging.getLogger("qa_pipeline")
    if lg.handlers:
        return lg
    lg.setLevel(logging.INFO)
    log_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "logs"))
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "qa_pipeline.log")
    handler = logging.FileHandler(log_path, encoding="utf-8")
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )
    handler.setFormatter(formatter)
    lg.addHandler(handler)
    return lg


# ===========================================================================
# LAST-CONTEXT PERSISTENCE (follow-up query memory)
# ===========================================================================

def _load_last_context() -> None:
    global _LAST_CONTEXT
    try:
        if os.path.exists(_CONTEXT_PATH):
            with open(_CONTEXT_PATH, "r", encoding="utf-8") as f:
                _LAST_CONTEXT = json.load(f)
    except (OSError, json.JSONDecodeError):
        _LAST_CONTEXT = None


def _save_last_context() -> None:
    if _LAST_CONTEXT is None:
        return
    try:
        os.makedirs(os.path.dirname(_CONTEXT_PATH), exist_ok=True)
        with open(_CONTEXT_PATH, "w", encoding="utf-8") as f:
            json.dump(_LAST_CONTEXT, f, ensure_ascii=True, indent=2)
    except OSError:
        return


def _format_context_for_prompt(ctx: Dict[str, Any]) -> str:
    prev_question  = ctx.get("question") or ""
    prev_sql       = ctx.get("sql") or ""
    prev_row_count = ctx.get("row_count")
    structure      = ctx.get("structure") or {}

    def _fmt_list(values: List[str]) -> str:
        return ", ".join(values) if values else "None"

    return (
        "Structured Query Memory (use only if the new question is a follow-up):\n"
        f"- Previous question: {prev_question}\n"
        f"- Previous SQL: {prev_sql}\n"
        f"- Previous row count: {prev_row_count}\n"
        f"- Tables: {_fmt_list(structure.get('tables', []))}\n"
        f"- Select: {_fmt_list(structure.get('select', []))}\n"
        f"- Joins: {_fmt_list(structure.get('joins', []))}\n"
        f"- Filters: {structure.get('where') or 'None'}\n"
        f"- Group By: {_fmt_list(structure.get('group_by', []))}\n"
        f"- Order By: {_fmt_list(structure.get('order_by', []))}\n"
        f"- Limit: {structure.get('limit') or 'None'}\n"
        "If the new question depends on the previous one (e.g., 'same as above', "
        "'only bottom 5', 'now by region'), reuse relevant filters, tables, and logic. "
        "If it is unrelated, ignore this context."
    )


def _extract_query_structure(sql: str) -> Dict[str, Any]:
    if not sql:
        return {}
    if not _SQLGLOT_AVAILABLE:
        return {"raw_sql": sql}
    try:
        expression = sqlglot.parse_one(sql, read="postgres")
    except Exception:
        return {"raw_sql": sql}

    tables: List[str] = []
    for t in expression.find_all(exp.Table):
        name = t.sql(dialect="postgres")
        if name not in tables:
            tables.append(name)

    select_exprs = [s.sql(dialect="postgres") for s in expression.selects]

    joins: List[str] = []
    for j in expression.find_all(exp.Join):
        js = j.sql(dialect="postgres")
        if js not in joins:
            joins.append(js)

    where_expr = None
    if expression.args.get("where") is not None:
        where_expr = expression.args["where"].sql(dialect="postgres")

    group_by_exprs: List[str] = []
    if expression.args.get("group") is not None:
        group_by_exprs = [
            g.sql(dialect="postgres") for g in expression.args["group"].expressions
        ]

    order_by_exprs: List[str] = []
    if expression.args.get("order") is not None:
        order_by_exprs = [
            o.sql(dialect="postgres") for o in expression.args["order"].expressions
        ]

    limit_expr = None
    if (
        expression.args.get("limit") is not None
        and expression.args["limit"].expression is not None
    ):
        limit_expr = expression.args["limit"].expression.sql(dialect="postgres")

    return {
        "tables":   tables,
        "select":   select_exprs,
        "joins":    joins,
        "where":    where_expr,
        "group_by": group_by_exprs,
        "order_by": order_by_exprs,
        "limit":    limit_expr,
    }


def _set_last_context(question: str, sql: str, rows: List[Dict[str, Any]]) -> None:
    global _LAST_CONTEXT
    _LAST_CONTEXT = {
        "question":  question,
        "sql":       sql,
        "row_count": len(rows),
        "structure": _extract_query_structure(sql),
    }
    _save_last_context()


# ===========================================================================
# FOLLOW-UP DETECTION
# ===========================================================================

def _is_followup_question(question: str) -> bool:
    q = question.strip().lower()
    if not q:
        return False
    explicit_refs = (
        "same as", "as above", "as before", "above", "previous",
        "prior", "earlier", "again", "now", "instead",
        "change to", "switch to", "keep",
    )
    if any(ref in q for ref in explicit_refs):
        return True
    tokens = q.split()
    if len(tokens) <= 5:
        ranking_markers = ("top", "bottom", "highest", "lowest", "next", "last")
        if any(m in q for m in ranking_markers):
            return True
    return False


# ===========================================================================
# CLARIFICATION / AMBIGUITY (Takeda)
# ===========================================================================

class ClarificationNeeded(Exception):
    """Raised when the question is too ambiguous to generate SQL safely."""
    pass


_AMBIG_PERF_TRIGGER = re.compile(
    r"\b(top|best|worst|performing|performance|highest|lowest|leading|outperform|standout)\b",
    re.I,
)


def _skip_ambiguity_check() -> bool:
    return (os.getenv("SDA_SKIP_AMBIGUITY_CHECK") or "").strip().lower() in (
        "1", "true", "yes", "on",
    )


def _hcp_lookup_fastpath_disabled() -> bool:
    return (os.getenv("SDA_DISABLE_HCP_LOOKUP_FASTPATH") or "").strip().lower() in (
        "1", "true", "yes", "on",
    )


_LOOKUP_ESCALATION_RE = re.compile(
    r"\b(rep_activity|rep\s+activity|join|actual|actuals|compare|versus|vs\.?|"
    r"no_of_calls|call\s+volume|calls?\s+with|with\s+calls|sum\(|aggregate|"
    r"rank|dense_rank|ntile|top\s+\d|bottom\s+\d|planned\s+vs|performance|"
    r"attainment|territory\s+rollup|by\s+rep|each\s+rep|hcp\s+with)\b",
    re.I,
)


def _hcp_call_plan_lookup_only_sql(question: str) -> str | None:
    """Return trivial read-only SQL for hcp_call_plan-only lookups; bypasses LLM."""
    raw = (question or "").strip()
    if not raw or len(raw) > 160:
        return None
    if _LOOKUP_ESCALATION_RE.search(raw):
        return None
    h = takeda_qualified_table("hcp_call_plan")
    s = raw.strip()

    if re.match(
        r"^\s*(show|list|display|get|find)(\s+me)?\s+priority\s+hcps?\s*[\?\.]?\s*$", s, re.I,
    ):
        return f"SELECT * FROM {h} WHERE priority = 'Y'"

    if re.match(
        r"^\s*(show|list|display|get)(\s+me)?\s+hcp\s+names?\s*[\?\.]?\s*$", s, re.I,
    ):
        return f"SELECT hcp_name FROM {h} WHERE hcp_name IS NOT NULL"

    if re.match(
        r"^\s*(show|list|display|get)(\s+me)?\s+territor(ies|y)(\s+names?|\s+codes?)?\s*[\?\.]?\s*$",
        s, re.I,
    ):
        return f"SELECT DISTINCT territory_cd, territory_name FROM {h}"

    if re.match(
        r"^\s*(show|list|display|get)(\s+me)?\s+planned\s+calls?\s*[\?\.]?\s*$", s, re.I,
    ):
        return f"SELECT planned_calls FROM {h}"

    return None


def _hcp_duplicate_names_sql(question: str) -> str | None:
    """Rich duplicate-name query: total rows vs distinct tak_cust_id per hcp_name."""
    raw = (question or "").strip()
    if not raw or len(raw) > 200:
        return None
    if _LOOKUP_ESCALATION_RE.search(raw):
        return None
    s = raw.strip()
    if not re.search(
        r"\b(duplicate|duplicates|duplicated|non-unique|non\s+unique|repeated|more\s+than\s+once|"
        r"multiple\s+records|appear(s)?\s+(twice|multiple|more\s+than\s+once)|same\s+name)\b",
        s, re.I,
    ):
        return None
    if re.search(r"\b(rows?|records?)\b", s, re.I) and not re.search(
        r"\bnames?\b|\bhcp_name\b|\bdoctor\b|\bphysician\b|\bhcp\b", s, re.I,
    ):
        return None
    if not re.search(
        r"\b(hcp|doctor|physician)\s+names?\b|"
        r"\bduplicate\s+names?\b|"
        r"\bnames?\s+(that|which)\s+.*\b(duplicate|duplicat|appear|repeat|once|twice|multiple)\b|"
        r"\bhcp_call_plan\b|\bcall\s+plan\b",
        s, re.I,
    ):
        return None
    h = takeda_qualified_table("hcp_call_plan")
    return (
        f"SELECT hcp_name, "
        f"COUNT(*)::bigint AS total_records, "
        f"COUNT(DISTINCT tak_cust_id)::bigint AS unique_ids "
        f"FROM {h} "
        f"WHERE hcp_name IS NOT NULL AND TRIM(hcp_name) <> '' "
        f"GROUP BY hcp_name "
        f"HAVING COUNT(*) > 1 "
        f"ORDER BY total_records DESC"
    )


def _question_specifies_performance_metric(question_lower: str) -> bool:
    patterns = (
        r"\b(total\s+)?calls?\b", r"\bnumber\s+of\s+calls?\b", r"call\s+volume",
        r"\bmost\s+calls\b", r"\battainment\b", r"call_attainment", r"\breach\b",
        r"hcp_reach", r"\btarget_hcps\b", r"\bfrequency\b", r"samples_distributed",
        r"\bemail_(sent|open|clicked)\b", r"planned\s+vs\s+actual", r"\bno_of_calls\b",
        r"\bno_of_calls_tot\b", r"\bcoverage\b", r"\bavg\s*\(?\s*call_attainment",
        r"\bsum\s*\(?\s*no_of_calls",
    )
    return any(re.search(p, question_lower, re.I) for p in patterns)


def _question_targets_rankable_entity(question_lower: str) -> bool:
    if "rep" in question_lower or re.search(
        r"\b(representative|sales\s+rep|msl|kam)\b", question_lower, re.I
    ):
        return True
    if re.search(r"\bterritor(y|ies)\b", question_lower, re.I):
        return True
    if re.search(r"\b(district|region)s?\b", question_lower, re.I):
        return True
    return False


def _ambiguous_performance_metric_message(question: str) -> str | None:
    q = (question or "").strip()
    if not q:
        return None
    ql = q.lower()
    if not _AMBIG_PERF_TRIGGER.search(ql):
        return None
    if _question_specifies_performance_metric(ql):
        return None
    if not _question_targets_rankable_entity(ql):
        return None
    return (
        "Your question uses vague **top / best / performing / performance** wording without saying "
        "**which metric** defines \"best\" — the system must not guess.\n\n"
        "**For reps:** clarify one of:\n"
        "  • **Total calls** — SUM(no_of_calls) or SUM(no_of_calls_tot)\n"
        "  • **Call attainment** — call_attainment, or actual vs total_planned_calls\n"
        "  • **Reach / targets** — reach, hcp_reach, target_hcps\n\n"
        "**For territories / districts / regions:** same metrics, aggregated by "
        "**takeda_territory_id** / **takeda_territory_name** (or district/region columns on rep_activity).\n"
        "Example: \"Top 10 territories by total calls (all data)\" or "
        "\"Best districts by average call attainment in 2024\".\n\n"
        "**Rules:** one primary KPI per ranking — do not mix calls + coverage + attainment unless you say so.\n"
        "**Time:** say **all data** or an explicit window (e.g. \"in 2024\"); never assume a year.\n"
    )


# ===========================================================================
# CONVERSATION CONTEXTVAR
# ===========================================================================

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


# ===========================================================================
# ENVIRONMENT HELPERS
# ===========================================================================

def _get_env_var(*keys):
    for key in keys:
        value = os.getenv(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def _text_to_sql_max_tokens() -> int:
    raw = (
        os.getenv("TEXT_TO_SQL_MAX_TOKENS") or os.getenv("text_to_sql_max_tokens") or "2048"
    ).strip()
    try:
        v = int(raw)
    except ValueError:
        v = 2048
    return max(400, min(v, 16384))


def _takeda_schema() -> str:
    """Postgres schema for takeda_dsa_db tables (default: public)."""
    for key in ("SDA_TAKEDA_SCHEMA", "PGSCHEMA", "pg_schema"):
        v = (os.getenv(key) or "").strip()
        if v:
            return v
    return "public"


def _rep_activity_table_fqn() -> str:
    return f"{quote_ident(_takeda_schema())}.{quote_ident('rep_activity')}"


def _hcp_call_plan_table_fqn() -> str:
    return f"{quote_ident(_takeda_schema())}.{quote_ident('hcp_call_plan')}"


def _validate_env_or_exit() -> None:
    required_any = [
        ("AZURE_OPENAI_KEY", "azure_openai_key"),
        ("AZURE_OPENAI_ENDPOINT", "azure_openai_endpoint"),
        ("AZURE_OPENAI_CHAT_DEPLOYMENT", "chat_deployment"),
    ]
    required_single = ["PGHOST", "PGDATABASE", "PGUSER", "PGPASSWORD"]
    missing = []
    for primary, fallback in required_any:
        if not (os.getenv(primary) or os.getenv(fallback)):
            missing.append(primary)
    for key in required_single:
        if not os.getenv(key):
            missing.append(key)
    if missing:
        raise RuntimeError(
            "Missing required environment variables: " + ", ".join(missing)
        )


# ===========================================================================
# AZURE OPENAI HTTP LAYER
# ===========================================================================

@azure_retry
def _azure_openai_chat_completions_raw(
    messages: List[Dict[str, str]],
    temperature: float = 0,
    max_tokens: int = 600,
) -> Dict[str, Any]:
    load_application_dotenv()
    force_apply_azure_openai_from_dotenv()
    api_key    = _get_env_var("AZURE_OPENAI_KEY", "azure_openai_key")
    endpoint   = _get_env_var("AZURE_OPENAI_ENDPOINT", "azure_openai_endpoint")
    deployment = _get_env_var("AZURE_OPENAI_CHAT_DEPLOYMENT", "chat_deployment")
    api_version = (
        _get_env_var("AZURE_OPENAI_API_VERSION", "api_version") or DEFAULT_AZURE_API_VERSION
    )

    if not api_key or not endpoint or not deployment:
        raise RuntimeError(
            "Azure OpenAI config missing. Set in .env: "
            "AZURE_OPENAI_KEY, AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_CHAT_DEPLOYMENT."
        )

    endpoint = endpoint.rstrip("/")
    url = (
        f"{endpoint}/openai/deployments/{deployment}"
        f"/chat/completions?api-version={api_version}"
    )
    payload = {"messages": messages, "temperature": temperature, "max_tokens": max_tokens}
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data,
        headers={"api-key": api_key, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body)
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8")
        except Exception:
            detail = None
        if detail:
            _get_logger().error("Azure OpenAI HTTP error body: %s", detail)
            print("\nAzure OpenAI HTTP error body:\n" + detail)
        raise RuntimeError(f"Azure OpenAI HTTP error: {e.code}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(f"Azure OpenAI URL error: {e.reason}") from e


def _call_azure_openai_chat(
    messages: List[Dict[str, str]],
    temperature: float = 0.1,
    max_tokens: int = 600,
) -> Dict[str, Any]:
    """Generic wrapper — used by split_questions and chunked summarisation."""
    return _azure_openai_chat_completions_raw(messages, temperature, max_tokens)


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


# ===========================================================================
# SQL HELPERS
# ===========================================================================

def _extract_sql(text: str) -> str:
    fenced = re.search(r"```(?:sql)?\s*(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        return fenced.group(1).strip()
    return text.strip()


def _validate_sql(sql: str) -> None:
    """
    sqlglot-based read-only guard (from old pipeline).
    Falls back to simple keyword check when sqlglot is unavailable.
    Raises RuntimeError on failure.
    """
    if not _SQLGLOT_AVAILABLE:
        sl = sql.strip().lower()
        if not sl.startswith(("select", "with")):
            raise RuntimeError("Only read-only SELECT queries are allowed.")
        return

    try:
        statements = sqlglot.parse(sql, read="postgres")
    except ParseError as e:
        _get_logger().warning("SQL parse error: %s | SQL=%s", e, sql)
        raise RuntimeError(f"SQL_PARSE_ERROR: {e}") from e

    if not statements:
        _get_logger().warning("SQL parse error: no statement parsed | SQL=%s", sql)
        raise RuntimeError("Invalid SQL: no statement parsed.")
    if len(statements) != 1:
        _get_logger().warning("Multiple SQL statements blocked | SQL=%s", sql)
        raise RuntimeError("Only a single SQL statement is allowed.")

    statement = statements[0]
    banned = (
        exp.Insert, exp.Update, exp.Delete, exp.Create,
        exp.Drop, exp.Alter, exp.Command, exp.Transaction,
        getattr(exp, "Truncate", exp.Command),
    )
    if isinstance(statement, banned):
        _get_logger().warning("Non-read-only statement blocked | SQL=%s", sql)
        raise RuntimeError("Only read-only SELECT queries are allowed.")
    for node in statement.find_all(banned):
        _get_logger().warning("Non-read-only statement blocked | SQL=%s", sql)
        raise RuntimeError("Only read-only SELECT queries are allowed.")


def _is_retryable_sql_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return (
        "undefinedcolumn" in msg or 
        "does not exist" in msg or 
        "invalid input syntax" in msg or  #
        "datatype mismatch" in msg or    
        "operator does not exist" in msg)

# 🛠️ Update the helper to catch more error types
def _is_retryable_sql_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return (
        "undefinedcolumn" in msg or 
        "does not exist" in msg or 
        "invalid input syntax" in msg or  # 👈 Catches the "Unknown" Tier error
        "datatype mismatch" in msg or     # 👈 Catches mixed type math
        "operator does not exist" in msg  # 👈 Catches bad comparisons
    )

# 🛠️ Update the LangGraph node to use the new helper
def _node_run_query(state: _AgentState) -> _AgentState:
    try:
        rows = run_query(state["sql"])
        return {**state, "rows": rows}
    except Exception as e:
        if _is_retryable_sql_error(e): # 👈 Changed from _is_undefined_column_error
            _get_logger().warning(f"Retryable SQL error: {e}. Regenerating...")
            sql = generate_sql_from_question(
                state["question"],
                force_physical_schema_only=True,
                runtime_error=str(e), # 👈 Pass the exact error back as a hint
                prior_sql=state["sql"],
            )
            rows = run_query(sql)
            return {**state, "sql": sql, "rows": rows}
        raise

        


# ===========================================================================
# PAYLOAD / TABLE HELPERS
# ===========================================================================

def _safe_rows_payload(rows: List[Dict[str, Any]]) -> str:
    raw_cap = os.getenv("PIPELINE_MAX_ROWS_PAYLOAD_CHARS", "50000").strip()
    try:
        cap = int(raw_cap) if raw_cap else 50000
    except ValueError:
        cap = 50000

    full = json.dumps(rows, ensure_ascii=True, default=str)
    if cap <= 0 or len(full) <= cap:
        return full

    kept: List[Dict[str, Any]] = []
    running = 2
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


def _format_table(rows: List[Dict[str, Any]], max_rows: int | None = 10) -> str:
    if not rows:
        return ""
    cols    = list(rows[0].keys())
    limited = rows if max_rows is None else rows[:max_rows]

    def _cell(v: Any) -> str:
        return "" if v is None else str(v)

    header = "| " + " | ".join(cols) + " |"
    sep    = "| " + " | ".join(["---"] * len(cols)) + " |"
    lines  = [header, sep]
    for r in limited:
        lines.append("| " + " | ".join(_cell(r.get(c)) for c in cols) + " |")
    return "\n".join(lines)


# ===========================================================================
# REDIS CACHE HELPERS
# ===========================================================================

def _get_cached(question: str, schema: str | None) -> dict | None:
    try:
        return get_cached_pipeline(question, schema)
    except Exception as exc:
        logger.warning("[pipeline] Redis get failed — continuing without cache. Error: %s", exc)
        return None


def _set_cached(
    question: str,
    schema: str | None,
    sql: str,
    answer: str,
    row_count: int,
) -> None:
    try:
        set_cached_pipeline(question, schema=schema, sql=sql, answer=answer, row_count=row_count)
    except Exception as exc:
        logger.warning("[pipeline] Redis set failed — result not cached. Error: %s", exc)


def _cache_allowed_for_question(question: str) -> bool:
    flag = (os.getenv("REDIS_SKIP_VOLATILE_QUESTIONS") or "true").lower()
    if flag in ("0", "false", "no", "off"):
        return True
    return not is_time_volatile_question(question)


# ===========================================================================
# LIVE COVERAGE HELPERS
# ===========================================================================

def _fetch_rep_activity_date_bounds() -> Dict[str, Any] | None:
    tbl = _rep_activity_table_fqn()
    try:
        rows = run_query(
            f"SELECT COUNT(*)::bigint AS n, "
            f"MIN(period_start_date) AS min_psd, MAX(period_start_date) AS max_psd, "
            f"MIN(period_end_date)   AS min_ped, MAX(period_end_date)   AS max_ped, "
            f"MIN(last_called_date)  AS min_lcd, MAX(last_called_date)  AS max_lcd "
            f"FROM {tbl}"
        )
    except Exception:
        return None
    if not rows:
        return None
    out = dict(rows[0])
    out["_rep_fqn"] = tbl
    return out


def _fetch_hcp_call_plan_bounds() -> Dict[str, Any] | None:
    tbl = _hcp_call_plan_table_fqn()
    try:
        rows = run_query(
            f"SELECT COUNT(*)::bigint AS n, "
            f"COUNT(DISTINCT tak_cust_id)::bigint AS distinct_hcps "
            f"FROM {tbl}"
        )
    except Exception:
        return None
    if not rows:
        return None
    out = dict(rows[0])
    out["_hcp_fqn"] = tbl
    return out


def _quoted_fqn_from_metadata_key(table_key: str) -> str:
    if "." not in table_key:
        return quote_ident(table_key)
    sch, tbl = table_key.split(".", 1)
    return f"{quote_ident(sch)}.{quote_ident(tbl)}"


def _fetch_takeda_erp_live_coverage_from_meta(db_meta: Dict[str, Any]) -> Dict[str, Any] | None:
    rep_keys = [k for k in db_meta if k.split(".", 1)[-1].lower() == "rep_activity"]
    if not rep_keys:
        return None
    fq = _quoted_fqn_from_metadata_key(rep_keys[0])
    try:
        rows = run_query(
            f"SELECT COUNT(*)::bigint AS n, "
            f"MIN(period_start_date) AS min_psd, MAX(period_start_date) AS max_psd, "
            f"MIN(period_end_date)   AS min_ped, MAX(period_end_date)   AS max_ped, "
            f"MIN(last_called_date)  AS min_lcd, MAX(last_called_date)  AS max_lcd "
            f"FROM {fq}"
        )
    except Exception:
        return None
    if not rows:
        return None
    out = dict(rows[0])
    out["_rep_fqn"] = fq
    return out


def _normalize_pg_date_bound(d: Any) -> Any:
    from datetime import datetime
    if d is None:
        return None
    if isinstance(d, datetime):
        return d.date()
    return d


def _calendar_year_vs_span(y: int, lo: Any, hi: Any) -> str:
    from datetime import date
    lo_d = _normalize_pg_date_bound(lo)
    hi_d = _normalize_pg_date_bound(hi)
    if not isinstance(lo_d, date) or not isinstance(hi_d, date):
        return "unknown"
    ys, ye = date(y, 1, 1), date(y, 12, 31)
    if ye < lo_d or ys > hi_d:
        return "none"
    if ys >= lo_d and ye <= hi_d:
        return "full"
    return "partial"


def _years_mentioned_in_question(question: str) -> set[int]:
    return {int(m) for m in re.findall(r"\b(20\d{2})\b", question)}


def _print_takeda_erp_time_coverage_advisory(question: str) -> None:
    years = _years_mentioned_in_question(question)
    if not years:
        return
    r = _fetch_rep_activity_date_bounds()
    if r is None or (r.get("min_psd") is None and r.get("min_lcd") is None):
        return
    tbl = r.get("_rep_fqn", _rep_activity_table_fqn())
    print(
        "\n[coverage] Live DB bounds (rep_activity — period_start_date / period_end_date / last_called_date):\n"
        f"  period_start_date: min={r.get('min_psd')}  max={r.get('max_psd')}\n"
        f"  period_end_date:   min={r.get('min_ped')}  max={r.get('max_ped')}\n"
        f"  last_called_date:  min={r.get('min_lcd')}  max={r.get('max_lcd')}\n"
        f"  (table: {tbl}, rows: {r.get('n')})"
    )
    for y in sorted(years):
        how = _calendar_year_vs_span(y, r.get("min_psd"), r.get("max_ped") or r.get("max_psd"))
        if how == "none":
            print(
                f"  Year {y}: **no overlap** with rep_activity period span — "
                "SQL filtered on that year will likely return 0 rows."
            )
        elif how == "partial":
            print(f"  Year {y}: **partial overlap** — results cover only the intersecting dates.")
        else:
            print(f"  Year {y}: **overlaps** rep_activity period span — valid for time-filtered questions.")
    print()


# ===========================================================================
# MULTI-QUESTION SPLITTING
# ===========================================================================

def _parse_json_object(text: str) -> Dict[str, Any] | None:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    return None


def _split_questions_with_llm(user_input: str) -> List[str]:
    system = (
        "You extract distinct questions from user input. "
        "Return ONLY valid JSON with a single key 'questions' mapping to a list of strings. "
        "Preserve the original intent and order. Do not invent questions. "
        "If the input is a single question, return a one-element list."
    )
    user = f"User input:\n{user_input}\n\nReturn JSON only."
    try:
        response = _call_azure_openai_chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=0.0,
            max_tokens=400,
        )
        content = response["choices"][0]["message"]["content"].strip()
    except Exception:
        return [user_input]

    parsed = _parse_json_object(content)
    if not parsed:
        return [user_input]
    questions = parsed.get("questions")
    if not isinstance(questions, list):
        return [user_input]
    cleaned = [q.strip() for q in questions if isinstance(q, str) and q.strip()]
    return cleaned or [user_input]


# ===========================================================================
# EMPTY-RESULT DIAGNOSTICS
# ===========================================================================

def _rep_activity_coverage_hint() -> str:
    r0  = _fetch_rep_activity_date_bounds()
    tbl = _rep_activity_table_fqn()
    if r0 is None:
        return f"\n[diagnostic] Could not read {tbl}.\n"
    n = r0.get("n")
    if n == 0:
        return f"\n[diagnostic] {tbl} has **0 rows**.\n"
    return (
        f"\n[diagnostic] {tbl}: row_count={n}; "
        f"period_start_date min={r0.get('min_psd')} max={r0.get('max_psd')}; "
        f"period_end_date min={r0.get('min_ped')} max={r0.get('max_ped')}; "
        f"last_called_date min={r0.get('min_lcd')} max={r0.get('max_lcd')}\n"
        "[diagnostic] If your filter year does not overlap this range, widen dates or "
        "use overlap predicates.\n"
    )


def _year_comparison_like_context(
    question: str, sql: str, rows: List[Dict[str, Any]],
) -> bool:
    ql = question.lower()
    sl = sql.lower()
    if re.search(
        r"\b(compare|comparison|vs\.?|versus|between|yoy|year over year|which year|"
        r"more calls|less calls|difference|higher|lower)\b", ql,
    ):
        return True
    if len(set(re.findall(r"\b(20\d{2})\b", question))) >= 2:
        return True
    if "group by" in sl and (
        ("extract" in sl and "year" in sl)
        or ("date_part" in sl and "year" in sl)
        or re.search(r"date_trunc\s*\(\s*'year'", sl)
    ):
        return True
    if rows and len(rows) >= 2:
        keys_joined = " ".join(k.lower() for k in rows[0].keys())
        if "year" in keys_joined:
            return True
    return False


def _empty_result_interpretation_advisory(sql: str) -> str:
    sl = re.sub(r"\s+", " ", (sql or "").lower())
    if not sl:
        return ""
    lines: List[str] = []
    hcp_only = "hcp_call_plan" in sl and "rep_activity" not in sl
    if hcp_only:
        lines.append(
            "This SQL touches **hcp_call_plan** only (no **rep_activity**). **Do not** explain the empty result using "
            "**rep_activity** reporting span, **period_start_date**, **period_end_date**, call volume, or activity "
            "date filters — those are **irrelevant** and would be misleading."
        )
        lines.append(
            "**Empty result = no rows matched the query logic** (WHERE / HAVING / NOT EXISTS / etc.). "
            "Treat that as a **valid analytic outcome**: describe what condition found **zero** matches."
        )
    if hcp_only and "having" in sl \
            and re.search(r"count\s*\(\s*distinct\s+tier\s*\)", sl) \
            and re.search(r"(>\s*1|>=\s*2)\b", sl):
        lines.append(
            "**Tier check:** 0 rows → no HCP has more than one distinct tier in hcp_call_plan. "
            "Each tak_cust_id maps to at most one tier value in this dataset."
        )
    if hcp_only and "having" in sl \
            and re.search(r"count\s*\(\s*distinct\s+(territory_cd|territory_name)\s*\)", sl) \
            and re.search(r"(>\s*1|>=\s*2)\b", sl):
        lines.append(
            "**Territory check:** 0 rows → no HCP spans more than one territory in hcp_call_plan. "
            "Consistent HCP ↔ territory mapping for this predicate."
        )
    return "\n".join(lines) if lines else ""


def _comparison_coverage_advisory(
    question: str, sql: str, rows: List[Dict[str, Any]],
) -> str:
    if not rows or not _year_comparison_like_context(question, sql, rows):
        return ""
    sl    = sql.lower()
    lines: List[str] = []
    if "rep_activity" in sl:
        try:
            r = _fetch_rep_activity_date_bounds()
            if r and r.get("min_psd") is not None:
                tbl = r.get("_rep_fqn", _rep_activity_table_fqn())
                lines.extend([
                    f"`{tbl}` `period_start_date` spans **{r.get('min_psd')}** through **{r.get('max_psd')}**; "
                    f"`period_end_date` spans **{r.get('min_ped')}** through **{r.get('max_ped')}** (live query).",
                    "When comparing calendar years, verify each year is **fully represented** in period_start/end_date; "
                    "otherwise prefer identical date ranges across years.",
                ])
        except Exception:
            pass
    return "\n".join(lines) if lines else ""


# ===========================================================================
# SQL GENERATION
# ===========================================================================

@_langsmith_traceable(name="SDA | generate SQL (retrieval + LLM)", run_type="chain")
def generate_sql_from_question(
    question: str,
    *,
    conversation: ConversationBuffer | None = None,
    force_physical_schema_only: bool = False,
    runtime_error: str | None = None,
    prior_sql: str | None = None,
) -> str:
    """
    Generate SQL from a natural-language question.

    Combines:
    - Takeda ERD fast-paths + ambiguity checks         (new pipeline)
    - Live coverage blocks injected into schema context (new pipeline)
    - Follow-up memory injection                        (old pipeline)
    - sqlglot parse-error soft regen                    (old pipeline)
    - Undefined-column force_physical_schema_only flag  (old pipeline)
    """
    lg            = _get_logger()
    schema_filter = _takeda_schema()

    # ── Ambiguity check ────────────────────────────────────────────────────
    if not _skip_ambiguity_check():
        _clar = _ambiguous_performance_metric_message(question)
        if _clar:
            raise ClarificationNeeded(_clar)

    # ── hcp_call_plan fast-path (skip when forcing physical-schema-only) ───
    if not _hcp_lookup_fastpath_disabled() and not force_physical_schema_only:
        _fast_sql = (
            _hcp_call_plan_lookup_only_sql(question)
            or _hcp_duplicate_names_sql(question)
        )
        if _fast_sql:
            try:
                _validated = validate_read_only_sql(_fast_sql)
            except SQLValidationError as e:
                lg.warning("[pipeline] hcp_call_plan fast-path failed validation: %s", e)
            else:
                lg.info("[pipeline] hcp_call_plan fast-path used (no LLM for SQL)")
                return _validated

    # ── Schema metadata ────────────────────────────────────────────────────
    _db_meta = get_takeda_dsa_db_metadata()
    lg.info(
        "[pipeline] Takeda ERD mode: rep_activity + hcp_call_plan. Schema: %s",
        os.getenv("SDA_TAKEDA_DSA_SCHEMAS") or "public",
    )

    conv_block = (
        conversation.format_for_prompt() if conversation and len(conversation) > 0 else None
    )
    embed_q = (
        conversation.embedding_augmentation(question)
        if conversation and len(conversation) > 0
        else None
    )

    # ── FAISS schema retrieval ─────────────────────────────────────────────
    _retrieval_schema = (os.getenv("SDA_SCHEMA_INDEX_SCHEMA") or "").strip() or None
    schema_context, confidence, selected_tables = retrieve_schema_context(
        question,
        schema=_retrieval_schema,
        top_k=6,
        min_score=0.2,
        embedding_query=embed_q,
    )
    lg.info(
        "Schema retrieval | confidence=%.3f | tables=%s",
        confidence,
        ",".join(selected_tables) if selected_tables else "",
    )
    if confidence < 0.2 or not schema_context:
        full_schema = build_schema_context(schema_filter)
        schema_context = (
            f"{schema_context}\n\n{full_schema}" if schema_context else full_schema
        )

    # ── ERD.md appendix (skip when forcing physical-schema-only) ──────────
    if not force_physical_schema_only:
        erd_block = read_erd_markdown(24_000)
        if erd_block.strip():
            _erd_p = erd_markdown_path()
            schema_context = (
                f"{schema_context}\n\n--- ERD ({_erd_p.name}, authoritative) ---\n{erd_block}"
            )

    live_ctx = build_schema_context_from_metadata(_db_meta)

    # ── Live coverage block for rep_activity ──────────────────────────────
    _takeda_date_cov = ""
    _tb = _fetch_takeda_erp_live_coverage_from_meta(_db_meta)
    if _tb is not None and (_tb.get("n") is not None):
        _takeda_date_cov = (
            "\n\n--- LIVE DATA COVERAGE (rep_activity — executed on DB) ---\n"
            "Per ERD, time filters use **period_start_date**, **period_end_date**, and optionally "
            "**last_called_date** — there is NO sofie_calendar or warehouse fact in this model.\n"
            f"  Table: {_tb.get('_rep_fqn')}\n"
            f"  Row count: {_tb.get('n')}\n"
            f"  period_start_date: min={_tb.get('min_psd')} max={_tb.get('max_psd')}\n"
            f"  period_end_date:   min={_tb.get('min_ped')} max={_tb.get('max_ped')}\n"
            f"  last_called_date:  min={_tb.get('min_lcd')} max={_tb.get('max_lcd')}\n"
            "Relative phrases (last year, YTD): anchor to MAX(COALESCE(period_end_date, period_start_date)) "
            "from this table — not CURRENT_DATE.\n"
        )

    # ── hcp_call_plan coverage note ───────────────────────────────────────
    _hcp_cov = ""
    _hb = _fetch_hcp_call_plan_bounds()
    if _hb is not None:
        _hcp_cov = (
            f"\n--- LIVE DATA COVERAGE (hcp_call_plan) ---\n"
            f"  Table: {_hb.get('_hcp_fqn')}\n"
            f"  Row count: {_hb.get('n')}  Distinct tak_cust_id: {_hb.get('distinct_hcps')}\n"
            "  Multiple rows per tak_cust_id are expected (territory slices). "
            "  Use COUNT(DISTINCT tak_cust_id) for HCP headcount.\n"
        )

    # ── Empty rep_activity guard ───────────────────────────────────────────
    _cov_note = ""
    _has_rep = database_has_physical_table(schema_filter, "rep_activity")
    if _has_rep:
        _st = _fetch_rep_activity_date_bounds()
        if _st is not None:
            _n = _st.get("n") or 0
            if _n == 0:
                _cov_note = (
                    "\n--- REP_ACTIVITY DATA COVERAGE (live) ---\n"
                    f"Table {_rep_activity_table_fqn()} has **0 rows**.\n"
                )
            else:
                _cov_note = (
                    "\n--- REP_ACTIVITY DATA COVERAGE (live) ---\n"
                    f"Row count: {_n}. period_start_date: "
                    f"min={_st.get('min_psd')} max={_st.get('max_psd')}; "
                    f"period_end_date: min={_st.get('min_ped')} max={_st.get('max_ped')}.\n"
                )

    # ── Execution rules ───────────────────────────────────────────────────
    r = _rep_activity_table_fqn()
    h = _hcp_call_plan_table_fqn()
    _exec_rule = (
        "EXECUTION RULE (Takeda ERD — rep_activity + hcp_call_plan):\n"
        f"  • **Lookup** (show/list, no sum/count/top/compare) → **one table**, "
        "`SELECT … WHERE` — no JOIN, no GROUP BY, no ORDER BY unless the user asked for a sort.\n"
        f"  • **Show priority HCPs** → `SELECT * FROM {h} WHERE priority = 'Y'` only.\n"
        f"  • **hcp_call_plan** has **multiple rows per HCP/name** (territory slices); "
        "**hcp_name** is NOT unique.\n"
        "  • **Count HCPs / doctors** → **`COUNT(DISTINCT tak_cust_id)`**; "
        "`COUNT(*)` = plan rows only.\n"
        "  • **planned_calls** and **tier** may be NULL — use **COALESCE** or **IS NOT NULL** as needed.\n"
        "  • **Duplicate HCP names** → `GROUP BY hcp_name HAVING COUNT(*) > 1` with "
        "`COUNT(*) AS total_records`, `COUNT(DISTINCT tak_cust_id) AS unique_ids`, "
        "`ORDER BY total_records DESC`.\n"
        "  • **Doctor ≠ priority = 'Y'** unless the user equates them.\n"
        f"  • **Calls / actuals / planned-vs-actual** → use **{r}**; "
        f"join {h} on `tak_cust_id = takeda_customer_id` only when plan fields are needed.\n"
        f"  • **Aggregate {r} per HCP (CTE) before joining {h}**; "
        f"never SUM(no_of_calls) on a raw {r} ⋈ {h} join.\n"
        "  • **Total calls** = SUM(no_of_calls_tot) or SUM(no_of_calls) + SUM(no_of_anc_calls); "
        "no_of_calls_tot = no_of_calls + no_of_anc_calls per ERD.\n"
        f"  • **Territory hierarchy** is on {r} "
        "(takeda_territory_id → takeda_district_id → takeda_region_id).\n"
        "  • Do NOT reference sofie_*, warehouse.*, or raw.* tables.\n"
    )

    schema_context = (
        f"{schema_context}\n\n"
        "--- LIVE_POSTGRES_SCHEMA (runnable tables only) ---\n"
        f"{live_ctx}"
        f"{_takeda_date_cov}"
        f"{_hcp_cov}\n\n"
        f"{_exec_rule}"
        f"{_cov_note}"
    )

    # ── Build prompt ───────────────────────────────────────────────────────
    prompt = build_text_to_sql_prompt(
        question,
        physical_schema_context=schema_context,
        conversation_context=conv_block,
    )

    # ── Follow-up memory injection (old pipeline) ──────────────────────────
    user_content = prompt.user
    if _LAST_CONTEXT and _is_followup_question(question):
        user_content = f"{user_content}\n\n{_format_context_for_prompt(_LAST_CONTEXT)}"
        user_content += (
            "\n\nFOLLOW-UP MODE:\n"
            "- Treat the new question as a follow-up to the previous one.\n"
            "- Reuse the previous SQL's SELECT list, FROM/JOINs, WHERE filters, "
            "GROUP BY, and metric definitions from the Structured Query Memory.\n"
            "- Only change what the user explicitly asked to change (e.g., top -> bottom, "
            "change limit, change ordering, add/remove a simple filter).\n"
            "- Preserve the entity being ranked and the metric used.\n"
            "- Do NOT switch to unrelated columns or entities.\n"
        )

    # ── Runtime error note (undefined-column auto-regen) ──────────────────
    if runtime_error:
        error_note = (
            "\n\nThe previous SQL failed at runtime with this error:\n"
            f"{runtime_error}\n\n"
            "Regenerate SQL using ONLY columns present in PHYSICAL_SCHEMA. "
            "Do not use any columns not shown there."
        )
        if prior_sql:
            error_note += f"\n\nPrevious SQL:\n{prior_sql}"
        user_content = user_content + error_note

    messages = [
        {"role": "system", "content": prompt.system},
        {"role": "user",   "content": user_content},
    ]
    response = _call_azure_openai_chat_text_to_sql(messages)
    try:
        content = response["choices"][0]["message"]["content"].strip()
    except Exception as e:
        raise RuntimeError(f"Unexpected LLM response: {response}") from e
    lg.info("LLM SQL response received")

    sql = _extract_sql(content)
    if not sql:
        raise RuntimeError("LLM returned empty SQL.")

    # ── sqlglot validation with soft parse-error regen (old pipeline) ─────
    try:
        _validate_sql(sql)
    except RuntimeError as e:
        if str(e).startswith("SQL_PARSE_ERROR:"):
            regen_system = (
                prompt.system
                + "\nThe previous SQL failed to parse. Regenerate a valid Postgres SQL query."
            )
            regen_user = (
                f"{prompt.user}\n\nPrevious SQL:\n{sql}\n\n"
                f"Parse error:\n{str(e)}\n\n"
                "Return ONLY the corrected SQL."
            )
            regen_response = _call_azure_openai_chat_text_to_sql(
                [{"role": "system", "content": regen_system},
                 {"role": "user",   "content": regen_user}]
            )
            try:
                regen_content = regen_response["choices"][0]["message"]["content"].strip()
            except Exception as ex:
                raise RuntimeError(f"Unexpected LLM response: {regen_response}") from ex
            sql = _extract_sql(regen_content)
            if not sql:
                raise RuntimeError("LLM returned empty SQL.")
            _validate_sql(sql)
            lg.info("SQL regenerated after parse error")
        else:
            raise

    # ── Guard: natural-language fallback ──────────────────────────────────
    sql_lower = sql.strip().lower()
    if not sql_lower.startswith(("select", "with")):
        raise RuntimeError(sql.strip())

    # ── Post-generation guard: block sofie_* tables ────────────────────────
    if re.search(r"\bsofie_\w+", sql, re.I):
        raise RuntimeError(
            "Generated SQL references sofie_* tables, which are not part of the Takeda ERD. "
            "Only rep_activity and hcp_call_plan are allowed. Rephrase the question."
        )

    # ── Final read-only validation ─────────────────────────────────────────
    try:
        sql = validate_read_only_sql(sql)
    except SQLValidationError as e:
        raise RuntimeError(f"SQL validation failed: {e}") from e

    lg.info("SQL validated successfully")
    return sql


# ===========================================================================
# RESULT SUMMARISATION
# ===========================================================================

@_langsmith_traceable(name="SDA | summarize results (NL answer)", run_type="chain")
def summarize_results(
    question: str,
    sql: str,
    rows: List[Dict[str, Any]],
    *,
    conversation_block: str | None = None,
    interpretation_advisory: str | None = None,
) -> str:
    """
    Summarise query results in natural language.

    Combines:
    - Takeda-specific system prompts + interpretation advisories (new pipeline)
    - Chunked summarisation for large result sets, >500 rows  (old pipeline)
    - Pharma-domain executive-summary format                  (old pipeline)
    """
    table_md = _format_table(rows, max_rows=None)

    # ── Empty result ───────────────────────────────────────────────────────
    if not rows:
        _adv_parts: List[str] = []
        if interpretation_advisory and interpretation_advisory.strip():
            _adv_parts.append(interpretation_advisory.strip())
        _empty_sql_adv = _empty_result_interpretation_advisory(sql)
        if _empty_sql_adv:
            _adv_parts.append(_empty_sql_adv)
        elif "rep_activity" in (sql or "").lower():
            try:
                br = _fetch_rep_activity_date_bounds()
                if br and br.get("min_psd") is not None:
                    tbl = br.get("_rep_fqn", _rep_activity_table_fqn())
                    _adv_parts.append(
                        f"**Filter hint (SQL uses rep_activity):** live period span on `{tbl}` is "
                        f"**{br.get('min_psd')}** to **{br.get('max_ped')}**. Mention only if the "
                        "user's SQL filters on those dates or territories and a tighter window may explain zero rows."
                    )
            except Exception:
                pass

        merged_advisory = "\n\n".join(_adv_parts) if _adv_parts else ""
        adv_block = (
            "\nINTERPRETATION CONTEXT (mandatory — follow closely):\n"
            f"{merged_advisory}\n"
        ) if merged_advisory else ""

        system_empty = (
            "You are a pharma data analyst. The query returned **zero rows**. "
            "Explain what that means **for this specific SQL and question** — do not use unrelated tables. "
            "If INTERPRETATION CONTEXT says **hcp_call_plan** only, **never** discuss **rep_activity** dates or spans. "
            "For **HAVING** / **COUNT(DISTINCT …)** predicates, empty often means **no entity satisfied the condition** "
            "(a real finding), not 'run a different query'. "
            "Provide one short opening line stating the empty result, then a paragraph + 3–5 bullets with business meaning."
        )
        user_empty = (
            f"Question: {question}\n\n"
            f"SQL: {sql}\n\n"
            "Rows returned: 0 (empty result set).\n\n"
            "Rows (JSON): []\n"
            f"{adv_block}\n"
            "**Response Summary** — interpret THIS query only; lead with the substantive meaning of **no matching rows**."
        )
        if conversation_block and conversation_block.strip():
            user_empty = (
                f"{conversation_block.strip()}\n\n---\n\n"
                "The user's latest question and SQL (empty result):\n\n"
                f"{user_empty}"
            )
        response = _call_azure_openai_chat_summarize(
            [{"role": "system", "content": system_empty},
             {"role": "user",   "content": user_empty}],
            temperature=0.2,
            max_tokens=500,
        )
        try:
            summary = response["choices"][0]["message"]["content"].strip()
        except Exception as e:
            raise RuntimeError(f"Unexpected LLM response: {response}") from e
        return f"**Result:** No rows returned.\n\n**Response Summary**\n{summary}"

    # ── Large result set: chunked summarisation (old pipeline) ────────────
    max_summary_rows = 500
    if len(rows) > max_summary_rows:
        chunk_size    = 1000
        total_chunks  = (len(rows) + chunk_size - 1) // chunk_size
        chunk_summaries: List[str] = []
        for idx in range(total_chunks):
            chunk_rows    = rows[idx * chunk_size: (idx + 1) * chunk_size]
            chunk_payload = json.dumps(chunk_rows, ensure_ascii=True, default=str)
            chunk_system  = (
                "You are a data analyst summarizing a chunk of rows for a Takeda pharma database. "
                "Do not invent data. Do not list every row. Be concise."
            )
            chunk_user = (
                f"Question: {question}\n\n"
                f"SQL: {sql}\n\n"
                f"Chunk {idx + 1} of {total_chunks} Rows (JSON): {chunk_payload}\n\n"
                "Return 3-7 bullet points capturing patterns, distributions, outliers, and ranges."
            )
            try:
                chunk_resp = _call_azure_openai_chat_summarize(
                    [{"role": "system", "content": chunk_system},
                     {"role": "user",   "content": chunk_user}],
                    temperature=0.2,
                    max_tokens=400,
                )
                chunk_text = chunk_resp["choices"][0]["message"]["content"].strip()
            except Exception:
                chunk_text = f"- Chunk {idx + 1}: summary unavailable due to an error."
            chunk_summaries.append(f"Chunk {idx + 1}:\n{chunk_text}")

        adv_block = (
            "\nINTERPRETATION CONTEXT (mandatory — reflect prominently):\n"
            f"{interpretation_advisory.strip()}\n"
        ) if interpretation_advisory and interpretation_advisory.strip() else ""

        system = (
            "You are a pharma domain expert for Takeda. Answer the user's question using ONLY the provided chunk summaries. "
            "Do not invent data. Be concise and manage your response within token limits. "
            "Do NOT attempt to enumerate every row."
        )
        user = (
            f"Question: {question}\n\n"
            f"SQL: {sql}\n\n"
            f"Total rows: {len(rows)}\n\n"
            f"{adv_block}"
            "Chunk summaries:\n"
            + "\n\n".join(chunk_summaries)
            + "\n\nResponse format requirements:\n"
            "1) Executive Summary (1-3 sentences, direct answer).\n"
            "2) Detailed Findings (crisp): summarize patterns, key segments, outliers, and ranges. "
            "Do NOT list all rows.\n"
            "3) Business Interpretation: pharma-relevant implications.\n"
            "Do NOT include an Overall Summary section for large result sets.\n"
        )
        if conversation_block and conversation_block.strip():
            user = (
                f"{conversation_block.strip()}\n\n---\n\n"
                "The user's latest question (possibly a follow-up):\n\n"
                f"{user}"
            )
        response = _call_azure_openai_chat_summarize(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=0.3,
            max_tokens=5000,
        )
        try:
            summary = response["choices"][0]["message"]["content"].strip()
        except Exception as e:
            raise RuntimeError(f"Unexpected LLM response: {response}") from e

        prefix = ""
        if interpretation_advisory and interpretation_advisory.strip():
            prefix = (
                "**Coverage / comparison note**\n"
                + interpretation_advisory.strip()
                + "\n\n"
            )
        if table_md:
            return f"{prefix}{table_md}\n\n**Response Summary**\n{summary}"
        return f"{prefix}{summary}" if prefix else summary

    # ── Normal (≤500 rows) result path ─────────────────────────────────────
    id_like = (
        "name", "id", "outlet", "rep", "district",
        "region", "territory", "month", "calendar", "year",
    )

    def has_identifiers(row: Dict[str, Any]) -> bool:
        for k, v in row.items():
            if any(token in k.lower() for token in id_like):
                if v is not None and str(v).strip() != "":
                    return True
        return False

    filtered_rows = [row for row in rows if has_identifiers(row)]
    display_rows  = filtered_rows if filtered_rows else rows
    rows_payload  = _safe_rows_payload(display_rows)

    adv_block = (
        "\nINTERPRETATION CONTEXT (mandatory — reflect prominently):\n"
        f"{interpretation_advisory.strip()}\n"
    ) if interpretation_advisory and interpretation_advisory.strip() else ""

    system = (
        "You are a pharma domain expert for the **Takeda engagement database** "
        "(ERD: **rep_activity** + **hcp_call_plan**).\n"
        "• **rep_activity** is the source of truth for HCP engagement, call actuals, attainment, reach, and territory hierarchy.\n"
        "• **hcp_call_plan** holds call-planning targets; it has **multiple rows per HCP** (territory slices) — "
        "duplicate names and multiple tak_cust_id per name are possible.\n"
        "• no_of_calls_tot = no_of_calls + no_of_anc_calls.\n"
        "Answer the user's question in depth using ONLY the provided rows. "
        "Do not invent data. Do not omit any rows. Do not repeat phrases or sentences.\n"
        "If the SQL uses GROUP BY, results may be truncated by LIMIT.\n"
        "If many rows show **zero or NULL** in important metrics (reach, planned_calls, tier), note **data quality** briefly.\n"
        "If the user asked for counts of HCPs but the SQL used **COUNT(*)** on hcp_call_plan, "
        "warn that this counts **rows**, not **distinct HCPs**.\n"
        "If result columns include **total_records** and **unique_ids** (duplicate-name analysis), "
        "interpret both dimensions: total_records > unique_ids → multiple plan rows for the same tak_cust_id; "
        "unique_ids > 1 → same display name maps to multiple IDs.\n"
        "Reflect any INTERPRETATION CONTEXT about date coverage prominently."
    )
    user = (
        f"Question: {question}\n\n"
        f"SQL: {sql}\n\n"
        f"Rows returned: {len(display_rows)} (may be capped by LIMIT).\n\n"
        f"Rows (JSON): {rows_payload}\n"
        f"{adv_block}\n"
        "Response format requirements:\n"
        "1) Executive Summary (1-3 sentences, direct answer).\n"
        "2) Detailed Findings: explain ALL rows with bullet points (no omission).\n"
        "3) Business Interpretation: pharma-relevant implications.\n"
        "4) Overall Summary: exactly 2 lines at the end.\n"
    )
    if conversation_block and conversation_block.strip():
        user = (
            f"{conversation_block.strip()}\n\n---\n\n"
            "The user's latest question (possibly a follow-up) and the new SQL/results:\n\n"
            f"{user}"
        )

    response = _call_azure_openai_chat_summarize(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        temperature=0.3,
        max_tokens=5000,
    )
    try:
        summary = response["choices"][0]["message"]["content"].strip()
    except Exception as e:
        raise RuntimeError(f"Unexpected LLM response: {response}") from e

    prefix = ""
    if interpretation_advisory and interpretation_advisory.strip():
        prefix = (
            "**Coverage / comparison note**\n"
            + interpretation_advisory.strip()
            + "\n\n"
        )
    if table_md:
        return f"{prefix}{table_md}\n\n**Response Summary**\n{summary}"
    return f"{prefix}{summary}" if prefix else summary


# ===========================================================================
# PIPELINE TRACE OUTPUT
# ===========================================================================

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
    max_n  = int(max_ch) if max_ch and max_ch.strip().isdigit() else None
    ans    = answer
    if ans is not None and max_n is not None and max_n > 0 and len(ans) > max_n:
        ans = ans[:max_n] + "\n… [truncated; adjust PIPELINE_TRACE_MAX_ANSWER_CHARS]"
    return {
        "question":  question,
        "cache_hit": cache_hit,
        "sql":       sql,
        "row_count": row_count,
        "answer":    ans,
        "error":     error,
    }


# ===========================================================================
# LANGGRAPH AGENT
# ===========================================================================

class _AgentState(TypedDict):
    question: str
    sql:      str
    rows:     List[Dict[str, Any]]
    answer:   str


def build_text_to_sql_agent():
    """Build a LangGraph agent wrapping the full pipeline (SQL gen → run → summarise)."""
    if not _LANGGRAPH_AVAILABLE:
        raise RuntimeError(
            "langgraph is not installed. Install it with: pip install langgraph"
        )

    def _node_generate_sql(state: _AgentState) -> _AgentState:
        sql = generate_sql_from_question(state["question"])
        return {**state, "sql": sql}

    def _node_run_query(state: _AgentState) -> _AgentState:
        try:
            rows = run_query(state["sql"])
            return {**state, "rows": rows}
        except Exception as e:
            if _is_undefined_column_error(e):
                _get_logger().warning(
                    "Undefined column error detected. Regenerating SQL with physical schema only."
                )
                sql = generate_sql_from_question(
                    state["question"],
                    force_physical_schema_only=True,
                    runtime_error=str(e),
                    prior_sql=state["sql"],
                )
                rows = run_query(sql)
                return {**state, "sql": sql, "rows": rows}
            raise

    def _node_summarize(state: _AgentState) -> _AgentState:
        answer = summarize_results(state["question"], state["sql"], state["rows"])
        return {**state, "answer": answer}

    graph = StateGraph(_AgentState)
    graph.add_node("generate_sql", _node_generate_sql)
    graph.add_node("run_query",    _node_run_query)
    graph.add_node("summarize",    _node_summarize)
    graph.set_entry_point("generate_sql")
    graph.add_edge("generate_sql", "run_query")
    graph.add_edge("run_query",    "summarize")
    graph.add_edge("summarize",    LANGGRAPH_END)
    return graph.compile()


def run_text_to_sql_agent(question: str) -> Dict[str, Any]:
    """Run the LangGraph agent for a single question and persist context."""
    agent  = build_text_to_sql_agent()
    result = agent.invoke({"question": question, "sql": "", "rows": [], "answer": ""})
    try:
        _set_last_context(question, result.get("sql", ""), result.get("rows", []))
    except Exception:
        pass
    return result


# ===========================================================================
# CHAINED PIPELINE (LangSmith traced)
# ===========================================================================

@_langsmith_traceable(name="SDA | QA pipeline turn", run_type="chain")
def _run_question_pipeline_chained(
    question: str,
    *,
    use_cache: bool,
    conversation_context_for_trace: str | None,
    conversation_turn_count: int,
) -> dict[str, Any]:
    conversation  = _pipeline_conversation_var.get()
    schema_filter = _takeda_schema()

    cache_on = use_cache and _cache_allowed_for_question(question)
    if use_cache and not cache_on:
        print("\n(cache skipped: time-relative question — fresh DB + LLM)\n")

    # ── Cache read ─────────────────────────────────────────────────────────
    if cache_on:
        cached = _get_cached(question, schema_filter)
        if cached is not None:
            try:
                validated_sql = validate_read_only_sql(cached["sql"])
            except SQLValidationError as e:
                print(f"\n(cache entry failed SQL validation — regenerating)\n{e}\n")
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

    # ── SQL generation ─────────────────────────────────────────────────────
    try:
        sql = generate_sql_from_question(question, conversation=conversation)
    except ClarificationNeeded as e:
        msg = str(e)
        print("\n--- Clarification needed ---\n")
        print(msg)
        if conversation is not None:
            conversation.append(question, "(clarification — no SQL run yet)", msg)
        return _pipeline_turn_trace_output(
            question=question, sql=None, row_count=0, answer=msg, error=None,
        )
    except RuntimeError as e:
        print("\n" + str(e))
        return _pipeline_turn_trace_output(
            question=question, sql=None, row_count=0, answer=None, error=str(e),
        )

    print("\nGenerated SQL:\n")
    print(sql)

    # ── Coverage advisory ──────────────────────────────────────────────────
    _print_takeda_erp_time_coverage_advisory(question)

    # ── Postgres execution ─────────────────────────────────────────────────
    try:
        rows = _postgres_run_query_traced(sql)
    except RuntimeError as e:
        err = str(e)
        print("\nDB error:", err)
        # Undefined-column auto-regen
        if _is_undefined_column_error(e):
            _get_logger().warning(
                "Undefined column error in pipeline. Regenerating SQL with physical schema only."
            )
            try:
                sql = generate_sql_from_question(
                    question,
                    conversation=conversation,
                    force_physical_schema_only=True,
                    runtime_error=err,
                    prior_sql=sql,
                )
                rows = _postgres_run_query_traced(sql)
                print("\n(SQL regenerated after undefined-column error)")
                print("\nGenerated SQL (regenerated):\n")
                print(sql)
            except Exception as regen_exc:
                err2 = str(regen_exc)
                print("\nDB error after regen:", err2)
                return _pipeline_turn_trace_output(
                    question=question, sql=sql, row_count=0, answer=None, error=err2,
                )
        else:
            low = err.lower()
            if "does not exist" in low and any(
                x in low for x in ("rep_activity", "hcp_call_plan")
            ):
                print(
                    "\nHint: Takeda ERD tables missing. Check:\n"
                    "  1. SDA_TAKEDA_DSA_SCHEMAS (default public) lists the schema.\n"
                    "  2. PGSCHEMA / SDA_TAKEDA_SCHEMA matches where the tables live.\n"
                    "  3. The DB user has SELECT on those tables.\n"
                    "  4. Run postgres_connection_table_diagnostic() for details.\n"
                )
            return _pipeline_turn_trace_output(
                question=question, sql=sql, row_count=0, answer=None, error=err,
            )

    print("\nRows returned:", len(rows))

    # ── Coverage hint for empty rep_activity results ───────────────────────
    coverage_hint = ""
    if len(rows) == 0 and "rep_activity" in sql.lower():
        coverage_hint = _rep_activity_coverage_hint()
        if coverage_hint:
            print(coverage_hint.rstrip())

    # ── Summarisation ──────────────────────────────────────────────────────
    interpretation_advisory = (
        _comparison_coverage_advisory(question, sql, rows) if rows else ""
    )
    answer = summarize_results(
        question, sql, rows,
        conversation_block=conv_block,
        interpretation_advisory=interpretation_advisory or None,
    )
    if coverage_hint:
        answer = coverage_hint.rstrip() + "\n\n" + answer

    print("\nAnswer:\n")
    print(answer)

    if conversation is not None:
        conversation.append(question, sql, answer)

    # ── Persist follow-up context ──────────────────────────────────────────
    try:
        _set_last_context(question, sql, rows)
    except Exception:
        pass

    # ── Cache write ────────────────────────────────────────────────────────
    if cache_on:
        _set_cached(question, schema=schema_filter, sql=sql, answer=answer, row_count=len(rows))

    return _pipeline_turn_trace_output(
        question=question, sql=sql, row_count=len(rows), answer=answer,
    )


# ===========================================================================
# PUBLIC ENTRY POINTS
# ===========================================================================

def run_question_pipeline(
    question: str,
    *,
    use_cache: bool = True,
    conversation: ConversationBuffer | None = None,
) -> None:
    """
    Primary entry point: question -> SQL -> DB -> NL summary.
    Uses Redis cache when configured. Supports ConversationBuffer for multi-turn context.
    """
    load_application_dotenv()
    init_langsmith_tracing()
    conv_trace = _conversation_context_for_trace(conversation)
    turns  = len(conversation) if conversation is not None else 0
    token  = _pipeline_conversation_var.set(conversation)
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


# ===========================================================================
# CLI / MAIN
# ===========================================================================

def main() -> None:
    """
    Interactive CLI.
    - Multi-question splitting via LLM           (old pipeline)
    - ConversationBuffer multi-turn memory        (new pipeline)
    - Follow-up context persistence to disk       (old pipeline)
    - Env validation on startup                   (old pipeline)
    """
    lg = _get_logger()
    load_application_dotenv()
    init_langsmith_tracing()
    _load_last_context()
    _validate_env_or_exit()

    buffer = ConversationBuffer()

    while True:
        try:
            raw_input = input("Enter your question (empty line to quit): ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not raw_input:
            break

        lg.info("Question received: %s", raw_input)

        sub_questions = _split_questions_with_llm(raw_input)
        total         = len(sub_questions)

        for idx, sub_q in enumerate(sub_questions, start=1):
            if total > 1:
                print(f"\n--- Question {idx} of {total} ---\n{sub_q}\n")
            try:
                run_question_pipeline(sub_q, conversation=buffer)
            except RuntimeError as e:
                lg.error("Pipeline error: %s", e)
                print("\n" + str(e))
                continue

        print()


if __name__ == "__main__":
    main()