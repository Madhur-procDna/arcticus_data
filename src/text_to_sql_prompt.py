# """
# Takeda Text-to-SQL Prompt Builder (v3.2)
# Target  : PostgreSQL (takeda_new_db)
# Tables  : public.rep_activity   — call actuals, HCP engagement, territory hierarchy
#           public.hcp_call_plan  — call-planning targets (multiple rows per HCP)
# """

# from __future__ import annotations

# import os
# import re
# import unicodedata
# from dataclasses import dataclass
# from typing import List, Optional

# # --- Production Schema Helper ---
# try:
#     from takeda_schema import takeda_qualified_table
# except ImportError:
#     def takeda_qualified_table(table_name: str) -> str:
#         """Fallback: prepends public schema if the helper is not found."""
#         return f"public.{table_name}"

# # --- System Constraints ---
# MAX_QUERY_CHARS  = int(os.getenv("TEXT2SQL_MAX_QUERY_CHARS",  "8000"))
# MAX_SCHEMA_CHARS = int(os.getenv("TEXT2SQL_MAX_SCHEMA_CHARS", "120000"))
# MAX_CONV_CHARS   = int(os.getenv("TEXT2SQL_MAX_CONV_CHARS",   "24000"))

# _ROLE_INJECTION_RE = re.compile(
#     r"(?im)^\s*(system|assistant|user)\s*:\s*|\[\s*INST\s*\]|<\|im_start\|>",
# )


# @dataclass(frozen=True)
# class PromptParts:
#     system: str
#     user: str


# # ---------------------------------------------------------------------------
# # Utility & Sanitisation
# # ---------------------------------------------------------------------------

# def _sanitise_user_query(query: str) -> str:
#     """Removes control characters, role-injection patterns, and excess whitespace."""
#     if not isinstance(query, str):
#         raise ValueError("User query must be a string.")

#     cleaned = "".join(
#         ch for ch in query
#         if ch in ("\n", "\t") or (unicodedata.category(ch) not in ("Cc", "Cs"))
#     )
#     if _ROLE_INJECTION_RE.search(cleaned):
#         raise ValueError("Disallowed role-injection pattern detected in query.")

#     cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
#     cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
#     cleaned = cleaned.strip()

#     if not cleaned:
#         raise ValueError("Sanitised query is empty.")
#     if len(cleaned) > MAX_QUERY_CHARS:
#         raise ValueError(f"Query exceeds max length of {MAX_QUERY_CHARS} chars.")

#     return cleaned


# def _cap(text: Optional[str], max_chars: int, label: str) -> Optional[str]:
#     """Truncates context strings if they exceed prompt window limits."""
#     if text is None:
#         return None
#     if len(text) > max_chars:
#         import sys
#         print(f"[PromptBuilder] WARNING: {label} truncated.", file=sys.stderr)
#         return text[:max_chars] + "\n... [truncated for context window]"
#     return text


# # ---------------------------------------------------------------------------
# # Takeda Text-to-SQL Prompt Logic
# # ---------------------------------------------------------------------------

# def _build_takeda_prompt(
#     user_query: str,
#     *,
#     db_dialect: str,
#     output_format: str,
#     max_rows: Optional[int],
#     physical_schema_context: Optional[str],
#     conversation_context: Optional[str],
#     known_period_types: Optional[List[str]],
# ) -> PromptParts:
#     """Assembles the system and user instructions with production-grade constraints."""

#     r_table = takeda_qualified_table("rep_activity")
#     h_table = takeda_qualified_table("hcp_call_plan")

#     # Optional: inject known period types into system prompt if provided
#     period_hint = ""
#     if known_period_types:
#         period_hint = (
#             f"\n- **period_type** known values in this dataset: "
#             f"{', '.join(known_period_types)}. Filter with `IN (...)` not `LIKE`."
#         )

#     # Optional: inject row cap hint
#     row_cap_hint = ""
#     if max_rows is not None:
#         row_cap_hint = f"\n- Add `LIMIT {max_rows}` to all list/ranked outputs unless the user asks for all rows."

#     system_prompt = f"""You are a Senior Data Analyst and SQL Expert for Takeda.
# Your task is to generate production-ready PostgreSQL queries for takeda_new_db.
# Accuracy is your highest priority.

# DATABASE: takeda_new_db
# TABLES  : {r_table} (actuals, HCP engagement, territory hierarchy)
#           {h_table} (call-planning targets — multiple rows per HCP/territory slice)

# ### 1. RATIO & PARETO ANALYSIS (CRITICAL)
# - **Percentage of Total:** Use window functions: `SUM(metric) / NULLIF(SUM(SUM(metric)) OVER(), 0)`.
# - **Preserve Denominators:** NEVER use a `WHERE` clause to filter the numerator for ratio questions. Use `CASE WHEN` inside the aggregate.
# - **Zero-Safety:** Wrap all divisions in `NULLIF(denominator, 0)`.

# ### 2. DATA INTEGRITY & JOINS
# - **CTE Aggregation Pattern:** Aggregate `{r_table}` and `{h_table}` into CTEs by HCP ID *before* joining to prevent fan-out.
# - **HCP Identity:** Use `{r_table}` as the primary source for HCP names, specialties, and total population counts.
# - **Plan Scope:** Only query `{h_table}` if the user mentions "call plan", "targets", "planned calls", or "priority".
# - **HCP headcount:** Always use `COUNT(DISTINCT tak_cust_id)` on `{h_table}` — `COUNT(*)` counts plan rows, not HCPs.
# - **Total calls:** `SUM(no_of_calls_tot)` or `SUM(no_of_calls) + SUM(no_of_anc_calls)` — never `COUNT(*)` on `{r_table}`.
# - **Do NOT reference** sofie_*, warehouse.*, or raw.* tables — they do not exist in takeda_new_db.

# ### 3. NULL HANDLING & DETERMINISM
# - **Visible Gaps:** Never use `COALESCE` in a `GROUP BY`. NULL values must appear as distinct rows to signal data quality gaps.
# - **Top N Tie-Breaking:** For any "Top" or "Best" query, always add `takeda_customer_id` as the final `ORDER BY` column for determinism.
# - **Singular vs Plural:** "The top HCP" → `LIMIT 1`. "Top HCPs" → `DENSE_RANK()`.
# - **tier / planned_calls** in `{h_table}` may be NULL — use `COALESCE` or `IS NOT NULL` where needed.{period_hint}

# ### 4. TIME SEMANTICS
# - **Date columns on `{r_table}`:** `period_start_date`, `period_end_date`, `last_called_date`.
# - **NO sofie_calendar or warehouse date tables** — use only the columns above.
# - **Filtering:** Use `COALESCE(period_end_date, period_start_date)` for time-window filters.
# - **Relative phrases** (last year, YTD, recent): anchor to `MAX(COALESCE(period_end_date, period_start_date))` from `{r_table}` — NOT `CURRENT_DATE`.
# - **Trend / time-series:** aggregate at the correct granularity with `DATE_TRUNC`; ORDER BY time, not by metric.
# - **Consecutive decline:** use multiple LAGs: `value < LAG(value,1) OVER(...) AND LAG(value,1) OVER(...) < LAG(value,2) OVER(...)`.

# ### 5. AGGREGATION ORDER
# 1. Compute metrics at the lowest grain (e.g., HCP × month).
# 2. Then compute trends or window functions.
# 3. Then aggregate to higher levels (territory, district, region).
# NEVER aggregate before computing trends.

# ### 6. OUTPUT{row_cap_hint}
# - Return ONLY the raw PostgreSQL query — no explanation, no markdown fences.
# - Qualify all columns with table or CTE aliases.
# """

#     # Build schema context block
#     ctx = physical_schema_context.strip() if physical_schema_context else "(No schema context available)"

#     # Build conversation context block (injected only when present)
#     conv_block = ""
#     if conversation_context and conversation_context.strip():
#         conv_block = (
#             f"\nCONVERSATION HISTORY (use for follow-up resolution only):\n"
#             f"{conversation_context.strip()}\n"
#         )

#     user_instructions = f"""{conv_block}SCHEMA_CONTEXT:
# {ctx}

# USER QUESTION: {user_query}

# ### MANDATORY STEPS:
# 1. Aggregate `{r_table}` by `takeda_customer_id` in a CTE (always — even for simple queries).
# 2. Aggregate `{h_table}` by `tak_cust_id` in a CTE (only if plan fields are needed).
# 3. If calculating a percentage of a plan total, LEFT JOIN the Plan CTE to the Activity CTE.
# 4. Use `SUM(...) OVER()` for total-market-share calculations.
# 5. Add `ORDER BY` to all list/ranked outputs.

# SQL:"""

#     return PromptParts(system=system_prompt, user=user_instructions)


# # ---------------------------------------------------------------------------
# # Public Entry Point
# # ---------------------------------------------------------------------------

# def build_text_to_sql_prompt(
#     user_query: str,
#     *,
#     db_dialect: str = "PostgreSQL",
#     output_format: str = "SQL_ONLY",
#     max_rows: Optional[int] = 200,
#     physical_schema_context: Optional[str] = None,
#     known_period_types: Optional[List[str]] = None,
#     conversation_context: Optional[str] = None,
# ) -> PromptParts:
#     """
#     Public API to build the Text-to-SQL prompt pair.

#     Usage:
#         parts = build_text_to_sql_prompt("What % of plan HCPs have zero calls?")
#         response = llm.generate(parts.system, parts.user)
#     """
#     try:
#         sanitised_query = _sanitise_user_query(user_query)

#         schema_ctx = _cap(physical_schema_context, MAX_SCHEMA_CHARS, "schema context")
#         conv_ctx   = _cap(conversation_context, MAX_CONV_CHARS, "conversation context")

#         return _build_takeda_prompt(
#             sanitised_query,
#             db_dialect=db_dialect,
#             output_format=output_format,
#             max_rows=max_rows,
#             physical_schema_context=schema_ctx,
#             conversation_context=conv_ctx,
#             known_period_types=known_period_types,
#         )
#     except Exception as e:
#         print(f"[PromptBuilder Error] {str(e)}")
#         raise


# # ---------------------------------------------------------------------------
# # Internal validation test
# # ---------------------------------------------------------------------------

# if __name__ == "__main__":
#     test_q = "Percentage of HCPs in plan that never received any calls"
#     prompt = build_text_to_sql_prompt(test_q)
#     print("--- GENERATED SYSTEM PROMPT ---")
#     print(prompt.system)
#     print("\n--- GENERATED USER PROMPT ---")
#     print(prompt.user)

"""
text_to_sql_prompt.py  —  Takeda SDA pipeline  (final)
=======================================================
Builds the system + user prompt pair for converting natural-language
questions into PostgreSQL queries against takeda_dsa_db.

Key design decisions
--------------------
* Two sanitisation layers work together:
    1. Pipeline-level  : sanitize_input.py   (call BEFORE this module)
    2. Prompt-level    : _sanitise_user_query() inside this module
       (strips control chars, role-injection patterns, length cap)
* ERD loading (from v1) is preserved as a fallback when
  physical_schema_context is not supplied.
* All SQL correctness rules from both v1 and v3.2 are present.
* Three new rules added from the audit:
    - CANNOT_ANSWER structured marker
    - Anti-MAX() for "more than average" comparisons
    - Team/territory mandatory GROUP BY
* output_format is now actually used in the system prompt.
* CLI (__main__) kept from v1 for interactive testing.

Public API
----------
    from text_to_sql_prompt import build_text_to_sql_prompt, PromptParts

    parts = build_text_to_sql_prompt(
        user_query            = "Top 5 reps by ENTYVIO calls in Q1",
        conversation_context  = conv_buffer.to_string(),
        physical_schema_context = schema_retrieval.get_context(user_query),
        known_period_types    = ["Monthly", "Quarterly"],
    )
    llm_response = azure_llm.generate(parts.system, parts.user)
"""

from __future__ import annotations

import os
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

# ---------------------------------------------------------------------------
# Optional production schema helper
# ---------------------------------------------------------------------------
try:
    from takeda_schema import takeda_qualified_table
except ImportError:
    def takeda_qualified_table(table_name: str) -> str:
        """Fallback: prepends public. schema when helper is not installed."""
        return f"public.{table_name}"

# ---------------------------------------------------------------------------
# Config — override via environment variables in production
# ---------------------------------------------------------------------------
MAX_QUERY_CHARS  = int(os.getenv("TEXT2SQL_MAX_QUERY_CHARS",  "8000"))
MAX_SCHEMA_CHARS = int(os.getenv("TEXT2SQL_MAX_SCHEMA_CHARS", "120000"))
MAX_CONV_CHARS   = int(os.getenv("TEXT2SQL_MAX_CONV_CHARS",   "24000"))

ERD_PATH_DEFAULT = Path("docs/ERD.md")

# Regex to detect role-injection attempts inside the user query
_ROLE_INJECTION_RE = re.compile(
    r"(?im)^\s*(system|assistant|user)\s*:\s*"
    r"|\[\s*INST\s*\]"
    r"|<\|im_start\|>",
)


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PromptParts:
    """Immutable container for the two prompt halves sent to the LLM."""
    system: str
    user: str


# ---------------------------------------------------------------------------
# Utility helpers
# ---------------------------------------------------------------------------
def _load_erd(erd_path: Path) -> str:
    """Loads ERD markdown from disk. Used as fallback when no physical schema."""
    if not erd_path.exists():
        raise FileNotFoundError(f"ERD not found at {erd_path}")
    return erd_path.read_text(encoding="utf-8")


def _sanitise_user_query(query: str) -> str:
    """
    Prompt-level sanitisation — second line of defence after sanitize_input.py.
    Removes:
      - Unicode control / surrogate characters (keeps \\n, \\t)
      - Role-injection patterns (system:, [INST], <|im_start|>)
      - Excessive whitespace
    Raises ValueError on empty result or query exceeding MAX_QUERY_CHARS.
    """
    if not isinstance(query, str):
        raise ValueError("user_query must be a string.")

    # Strip control/surrogate chars, preserve newline and tab
    cleaned = "".join(
        ch for ch in query
        if ch in ("\n", "\t") or unicodedata.category(ch) not in ("Cc", "Cs")
    )

    if _ROLE_INJECTION_RE.search(cleaned):
        raise ValueError("Disallowed role-injection pattern detected in query.")

    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    cleaned = cleaned.strip()

    if not cleaned:
        raise ValueError("Sanitised query is empty.")
    if len(cleaned) > MAX_QUERY_CHARS:
        raise ValueError(
            f"Query exceeds max length of {MAX_QUERY_CHARS} chars "
            f"(got {len(cleaned)})."
        )

    return cleaned


def _cap(text: Optional[str], max_chars: int, label: str) -> Optional[str]:
    """
    Truncates long context strings to fit within the LLM context window.
    Prints a warning to stderr so truncation is always visible in logs.
    """
    if text is None:
        return None
    if len(text) > max_chars:
        print(
            f"[PromptBuilder] WARNING: {label} truncated "
            f"({len(text)} → {max_chars} chars).",
            file=sys.stderr,
        )
        return text[:max_chars] + "\n... [truncated for context window]"
    return text


# ---------------------------------------------------------------------------
# Core prompt builder  (internal)
# ---------------------------------------------------------------------------
def _build_prompt(
    user_query: str,
    *,
    db_dialect: str,
    output_format: str,
    max_rows: Optional[int],
    physical_schema_context: Optional[str],
    erd_text: str,
    conversation_context: Optional[str],
    known_period_types: Optional[List[str]],
) -> PromptParts:
    """
    Assembles system + user instructions.
    Called only from build_text_to_sql_prompt() after sanitisation and capping.
    """

    r_table = takeda_qualified_table("rep_activity")
    h_table = takeda_qualified_table("hcp_call_plan")

    # ── Optional hint blocks ─────────────────────────────────────────────────
    period_hint = ""
    if known_period_types:
        period_hint = (
            f"\n- **period_type** known values: "
            f"{', '.join(known_period_types)}. "
            f"Filter with `IN (...)`, NOT `LIKE`."
        )

    row_cap_hint = ""
    if max_rows is not None:
        row_cap_hint = (
            f"\n- Add `LIMIT {max_rows}` to all list/ranked outputs "
            f"unless the user explicitly asks for all rows."
        )

    output_hint = ""
    if output_format == "SQL_WITH_EXPLANATION":
        output_hint = (
            "\n- After the SQL, add a brief plain-English explanation "
            "of what the query does (2–4 sentences, starting with 'Explanation:')."
        )

    # ── System prompt ────────────────────────────────────────────────────────
    system_prompt = f"""You are a Senior Data Analyst and SQL Expert for Takeda.
Generate production-ready {db_dialect} queries for takeda_dsa_db.
Accuracy is your highest priority.

DATABASE : takeda_dsa_db
TABLES   : {r_table}  — call actuals, HCP engagement, territory hierarchy
           {h_table}  — call-planning targets (multiple rows per HCP/territory)

=============================================================================
### 1. RATIO & PARETO ANALYSIS
=============================================================================
- **Percentage of total:** Use window functions:
    `SUM(metric) / NULLIF(SUM(SUM(metric)) OVER(), 0)`
- **Preserve denominators:** NEVER use WHERE to filter the numerator for
  ratio questions. Use `CASE WHEN` inside the aggregate.
- **Zero-safety:** Wrap ALL divisions in `NULLIF(denominator, 0)`.

=============================================================================
### 2. DATA INTEGRITY & JOINS
=============================================================================
- **CTE-first pattern:** Aggregate `{r_table}` and `{h_table}` into CTEs
  by HCP/territory ID *before* joining — never join raw tables then aggregate.
  This is MANDATORY even for simple single-table queries.
- **Join key:** `{h_table}.tak_cust_id = {r_table}.takeda_customer_id`.
  NEVER use `cust_npi_id` as a join key.
- **HCP identity:** Use `{r_table}` as the primary source for HCP names,
  specialties, and total population counts.
- **Plan scope gate:** Only query `{h_table}` if the user mentions
  "call plan", "targets", "planned calls", or "priority".
- **HCP headcount:** Always `COUNT(DISTINCT tak_cust_id)` on `{h_table}`.
  `COUNT(*)` counts plan rows, not HCPs.
- **Call counts:**
  - Total activity  → `SUM(no_of_calls_tot)`  or
                       `SUM(no_of_calls) + SUM(no_of_anc_calls)`
  - Excl. ancillary → `SUM(no_of_calls)`
  - NEVER `COUNT(*)` on `{r_table}` for call counts.
- **Planned vs actual:**
  - Planned = `{h_table}.planned_calls`  (or `{r_table}.total_planned_calls`)
  - Actual  = `{r_table}.no_of_calls_tot`
- **Forbidden tables:** Do NOT reference sofie_*, warehouse.*, or raw.*
  tables — they do not exist in takeda_dsa_db.
- **Quoting:** Postgres is case-sensitive for quoted identifiers.
  Double-quote uppercase/mixed-case names exactly as shown in the schema.
  All-lowercase names must NOT be quoted.

=============================================================================
### 3. NULL HANDLING & DETERMINISM
=============================================================================
- **Aggregations (SUM, AVG):** Use `COALESCE(column, 0)` — unless the metric
  is non-additive (e.g. a ratio or rank).
- **COALESCE in GROUP BY is FORBIDDEN.** NULL must appear as a distinct row
  to surface data-quality gaps visibly.
- **Ranking metric NULLs:** For top/bottom queries, exclude rows where the
  ranking metric IS NULL (`WHERE metric IS NOT NULL`).
- **Entity name NULLs:** For HCP/territory/rep rankings, exclude rows where
  the entity name or ID is NULL.
- **Text/category filters:** Exclude NULLs unless the user explicitly asks
  to include them.
- **Tie-breaking (Top N):**
  - "The top HCP" (singular) → `ORDER BY metric DESC LIMIT 1`
  - "Top HCPs" (plural)      → `DENSE_RANK() OVER (ORDER BY metric DESC)`
  - Always add `takeda_customer_id` as the FINAL ORDER BY column for
    determinism when ties are possible.
- **Comparison ("more than others / above average"):**
  NEVER use `MAX()` for "which rep/HCP has more than others" queries.
  - **Type-Safe COALESCE:** Fallback values MUST match the column data type.
  - For numeric columns (tier, planned_calls, etc.), use 0: `COALESCE(tier, 0)`.
  - For text columns, use 'N/A'.
  - NEVER use a string like 'Unknown' for an integer column; it causes a DataError.
  Use `AVG()` in a subquery or `AVG() OVER()` as a window function.
  Example: `WHERE no_of_calls_tot > (SELECT AVG(no_of_calls_tot) FROM {r_table})`{period_hint}
  

=============================================================================
### 4. TIME SEMANTICS
=============================================================================
- **Date columns on `{r_table}`:**
  `period_start_date`, `period_end_date`, `last_called_date`
- **Time-window filtering:** Use `COALESCE(period_end_date, period_start_date)`.
- **Relative phrases** (last year, YTD, last 30/90 days, recent):
  Anchor to `MAX(COALESCE(period_end_date, period_start_date))` from `{r_table}`.
  NEVER use `CURRENT_DATE`.
- **Activity recency:** Prefer `last_called_date`; if NULL fall back to
  `period_end_date`.
- **Trend / time-series:** Aggregate with `DATE_TRUNC`; ORDER BY time
  column, NOT by metric.
- **Consecutive decline:** Use multiple LAGs:
  `value < LAG(value,1) OVER(...) AND LAG(value,1) OVER(...) < LAG(value,2) OVER(...)`
- **Period-based questions:** Use `period_start_date` AND `period_end_date`
  together — not individually.

=============================================================================
### 5. AGGREGATION ORDER  (strict sequence — never reverse)
=============================================================================
1. Compute metrics at the LOWEST grain (e.g., HCP × month).
2. Compute trends or window functions on that grain output.
3. THEN aggregate upward (territory → district → region).
NEVER aggregate before computing trends.

=============================================================================
### 6. TEAM / TERRITORY AGGREGATION
=============================================================================
- Any question about a team, territory, district, or region MUST include the
  correct GROUP BY column (e.g., `territory_name`, `district_name`,
  `region_name`).
- Missing GROUP BY on group-level questions is a critical error.

=============================================================================
### 7. CANNOT-ANSWER PROTOCOL
=============================================================================
If the question cannot be answered from the available schema, return EXACTLY:
    CANNOT_ANSWER: <one-sentence reason>
Do NOT generate partial SQL. Do NOT apologise. Do NOT explain further.

=============================================================================
### 8. OUTPUT{row_cap_hint}{output_hint}
=============================================================================
- Return ONLY the raw {db_dialect} query (or the CANNOT_ANSWER marker).
- No markdown fences, no preamble, no trailing explanation
  (unless output_format is SQL_WITH_EXPLANATION).
- Qualify ALL columns with their table alias or CTE name.
- Prefer explicit column lists — never SELECT *.
"""

    # ── Schema / ERD block ───────────────────────────────────────────────────
    if physical_schema_context and physical_schema_context.strip():
        schema_block = (
            f"SCHEMA_CONTEXT (use these table/column names exactly, "
            f"including quotes and schema prefix):\n"
            f"{physical_schema_context.strip()}"
        )
    elif erd_text:
        schema_block = f"ERD (use as the sole source of truth for tables and columns):\n{erd_text}"
    else:
        schema_block = "SCHEMA_CONTEXT: (none provided — infer from table names in rules above)"

    # ── Conversation context block ───────────────────────────────────────────
    conv_block = ""
    if conversation_context and conversation_context.strip():
        conv_block = (
            "CONVERSATION HISTORY "
            "(use only for resolving pronouns / follow-up references — "
            "do NOT re-execute previous queries):\n"
            f"{conversation_context.strip()}\n\n"
        )

    # ── User prompt ──────────────────────────────────────────────────────────
    user_prompt = f"""{conv_block}{schema_block}

USER QUESTION: {user_query}

MANDATORY STEPS (follow in order):
1. Aggregate `{r_table}` by `takeda_customer_id` in a CTE
   (always — even for simple single-table queries).
2. Aggregate `{h_table}` by `tak_cust_id` in a CTE
   (only if call-plan fields are needed).
3. For percentage-of-plan calculations, LEFT JOIN the Plan CTE to the
   Activity CTE — never the reverse.
4. Use `SUM(...) OVER()` for total-market-share denominators.
5. Add `ORDER BY` to all list / ranked outputs.
6. If the question cannot be answered, emit ONLY the CANNOT_ANSWER marker.

SQL:"""

    return PromptParts(system=system_prompt, user=user_prompt)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------
def build_text_to_sql_prompt(
    user_query: str,
    *,
    erd_path: Optional[Path] = ERD_PATH_DEFAULT,
    db_dialect: str = "PostgreSQL",
    output_format: str = "SQL_ONLY",
    max_rows: Optional[int] = 200,
    physical_schema_context: Optional[str] = None,
    known_period_types: Optional[List[str]] = None,
    conversation_context: Optional[str] = None,
) -> PromptParts:
    """
    Build the system + user prompt pair for Text-to-SQL conversion.

    Parameters
    ----------
    user_query : str
        Natural-language question. Should already be sanitized by
        sanitize_input.py at the pipeline level before being passed here.
    erd_path : Path, optional
        Path to ERD.md. Used as schema fallback when physical_schema_context
        is not provided. Set to None to skip ERD loading entirely.
    db_dialect : str
        SQL dialect label injected into the prompt (default "PostgreSQL").
    output_format : str
        "SQL_ONLY" (default) or "SQL_WITH_EXPLANATION".
    max_rows : int, optional
        If set, a LIMIT clause hint is injected into the prompt.
    physical_schema_context : str, optional
        Physical schema string from schema_retrieval.py (FAISS output).
        When present, takes precedence over ERD.
    known_period_types : list[str], optional
        Known values of the period_type column. Injected as a filter hint.
    conversation_context : str, optional
        Prior conversation turns from ConversationBuffer / Redis.
        Injected for follow-up question resolution.

    Returns
    -------
    PromptParts
        Frozen dataclass with `.system` and `.user` string attributes.

    Raises
    ------
    ValueError
        If user_query is empty, contains role-injection patterns, or
        exceeds MAX_QUERY_CHARS.
    FileNotFoundError
        If erd_path is set and the ERD file does not exist.
    """
    # 1. Prompt-level sanitisation
    sanitised_query = _sanitise_user_query(user_query)

    # 2. Cap context strings to fit LLM context window
    schema_ctx = _cap(physical_schema_context, MAX_SCHEMA_CHARS, "physical_schema_context")
    conv_ctx   = _cap(conversation_context,    MAX_CONV_CHARS,   "conversation_context")

    # 3. Load ERD only if no physical schema is supplied
    erd_text = ""
    if not schema_ctx and erd_path is not None:
        erd_text = _load_erd(erd_path)

    # 4. Build and return prompt
    return _build_prompt(
        sanitised_query,
        db_dialect=db_dialect,
        output_format=output_format,
        max_rows=max_rows,
        physical_schema_context=schema_ctx,
        erd_text=erd_text,
        conversation_context=conv_ctx,
        known_period_types=known_period_types,
    )


# ---------------------------------------------------------------------------
# CLI  —  kept from v1 for interactive testing
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Build and print Text-to-SQL prompts for the Takeda SDA pipeline."
    )
    parser.add_argument(
        "--erd",
        default=str(ERD_PATH_DEFAULT),
        help="Path to ERD markdown (default: docs/ERD.md)",
    )
    parser.add_argument(
        "--dialect",
        default="PostgreSQL",
        help="SQL dialect label (default: PostgreSQL)",
    )
    parser.add_argument(
        "--format",
        default="SQL_ONLY",
        choices=["SQL_ONLY", "SQL_WITH_EXPLANATION"],
        help="Output format (default: SQL_ONLY)",
    )
    parser.add_argument(
        "--max-rows",
        type=int,
        default=200,
        help="Row limit hint injected into prompt (default: 200)",
    )
    parser.add_argument(
        "--conv",
        default="",
        help="Conversation context string (optional)",
    )
    args = parser.parse_args()

    user_question = input("Enter your question: ").strip()
    if not user_question:
        raise SystemExit("No question provided.")

    prompt = build_text_to_sql_prompt(
        user_question,
        erd_path=Path(args.erd),
        db_dialect=args.dialect,
        output_format=args.format,
        max_rows=args.max_rows,
        conversation_context=args.conv or None,
    )

    print("\n=== SYSTEM PROMPT ===\n")
    print(prompt.system)
    print("\n=== USER PROMPT ===\n")
    print(prompt.user)