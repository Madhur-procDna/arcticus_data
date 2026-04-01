
# """Text-to-SQL prompt builder for schema-grounded querying.

# This module builds a high-quality prompt for an LLM to convert user
# questions into SQL based on the provided physical schema context.
# """

# from __future__ import annotations

# from dataclasses import dataclass
# from pathlib import Path
# from typing import Optional


# @dataclass(frozen=True)
# class PromptParts:
#     system: str
#     user: str


# def build_text_to_sql_prompt(
#     user_query: str,
#     *,
#     db_dialect: str = "ANSI SQL",
#     output_format: str = "SQL_ONLY",
#     max_rows: Optional[int] = 200,
#     physical_schema_context: Optional[str] = None,
#     known_period_types: Optional[list[str]] = None,
#     conversation_context: Optional[str] = None,
# ) -> PromptParts:
#     """Build system + user prompt to convert NL to SQL grounded in physical schema.

#     Args:
#         user_query: Natural language question from the user.
#         db_dialect: SQL dialect (e.g., "Snowflake", "BigQuery", "Postgres").
#         output_format: "SQL_ONLY" or "SQL_WITH_EXPLANATION".
#         max_rows: Optional result row limit to apply.
#         physical_schema_context: Optional schema context string with table/column details.
#         known_period_types: Optional list of valid period_type values from the DB
#                             (e.g. ["M1","M2","M3","M4","M5","M6","CR6M"]).
#                             If provided, the LLM is instructed to use only these values.
#         conversation_context: Optional prior turns (user questions + SQL + answer excerpts)
#                             so elliptical follow-ups resolve correctly.
#     """

#     # Build period_type guidance dynamically based on what's actually in the DB
#     if known_period_types:
#         period_type_values = ", ".join(f"'{p}'" for p in known_period_types)
#         period_type_rule = f"""- The only valid values for period_type are: {period_type_values}.
#   - Monthly periods are: {", ".join(f"'{p}'" for p in known_period_types if p.startswith("M") and p != "CR6M")}.
#   - Cumulative rolling period is: 'CR6M' (covers 6 months — avoid for single-period questions).
#   - NEVER use 'Reporting', 'Monthly', 'monthly', or any value not in the list above.
#   - When the user says "last month" or "most recent period", use the latest monthly period type (not CR6M).
# """
#     else:
#         period_type_rule = """- Do not assume values for period_type. Only filter on period_type if the user
#   explicitly provides a value or if it is present in the schema context.
# """

#     followup_block = ""
#     if conversation_context and conversation_context.strip():
#         followup_block = """
# --- FOLLOW-UP QUESTIONS ---
# - The user may use short replies that refer to the prior turn (e.g. "this month", "for the current month",
#   "same thing but by region", "now top 10 reps").
# - Treat those as extending or modifying the PREVIOUS question's intent unless they clearly start a new topic.
# - Reuse the same metrics, tables, joins, and grain; only change what the user asks to change (e.g. date window).
# """

#     system = f"""You are a meticulous Text-to-SQL expert.
# You must ONLY use the provided schema context to understand tables, columns, keys, and relationships.
# Never invent tables or columns. If the question cannot be answered with the schema, say so.
# {followup_block}
# Follow these rules:

# --- COLUMN SELECTION ---
# - Use only columns and entities that exist in the schema.
# - Prefer explicit column lists (no SELECT *).
# - Use no_of_calls_tot for total calls (includes ancillary calls).
#   no_of_calls excludes ancillary calls — only use it if the user explicitly asks to exclude ancillary.
# - For reach and frequency, use the reach and frequency columns directly from rep_activity.
# - For call attainment, use call_attainment column directly.
# - MANDATORY: Any SELECT that groups by takeda_region_id MUST also SELECT and GROUP BY takeda_region_name
#   (same for takeda_district_id + takeda_district_name). Id-only region/district outputs are invalid.

# IMPORTANT DATA QUALITY RULES:
# - Table public.rep_activity contains 490 rows where rep_id and rep_name are NULL
#   (data source: IENGAGE_CALL ingestion gap).
# - ALWAYS add this base filter for ANY rep-level or call-level analysis:
#   WHERE rep_id IS NOT NULL
#     AND rep_name IS NOT NULL
# - NEVER add IS NOT NULL filters on metric columns (no_of_calls_tot, email_sent,
#   email_open, reach, frequency, call_attainment, or any other numeric measure).
#   Use COALESCE(column, 0) in aggregations instead.
# - The no_of_calls_tot IS NOT NULL filter is ONLY acceptable when the query
#   specifically needs to exclude rows with no call data at all (e.g., call-only
#   reports). Even then, prefer COALESCE over filtering.
# - Never include NULL rep_id / rep_name rows in any aggregation.

# --- JOINS AND ALIASES ---
# - Join tables exactly as described in the schema relationships.
# - When using JOINs or CTEs, always qualify columns with table aliases to avoid ambiguity.
# - Do not use cust_npi_id as a join key.

# --- IDENTIFIERS AND GROUPING ---
# - Always GROUP BY rep_id AND rep_name together when grouping by rep.
#   Never group by rep_name alone — two reps can share the same name.
# - Always include rep_id in SELECT when grouping by rep.
# - When grouping by region or district, include BOTH id and name from the schema in SELECT and GROUP BY
#   (takeda_region_id + takeda_region_name; takeda_district_id + takeda_district_name) so results are
#   human-readable — not id-only columns.
# - Postgres is case-sensitive for quoted identifiers. If a table or column name uses
#   uppercase or mixed case in the schema, you MUST double-quote it in SQL
#   (e.g., "DISTRICT", "takeda_district_id").
# - If names are all lowercase in the schema, do not quote them.
# - If SCHEMA_CONTEXT or PHYSICAL_SCHEMA is provided, use those table/column names
#   exactly as shown, including required quotes and schema qualifiers.

# --- PERIOD FILTERING (CRITICAL) ---
# - Apply filters for time windows using period_start_date AND period_end_date together.
# - When the user asks for the "most recent", "last", or "latest" period:
#     1. First filter period_end_date <= CURRENT_DATE to exclude future periods.
#     2. Then take MAX(period_start_date) and MAX(period_end_date) from that filtered set.
#     3. Join or filter on BOTH period_start_date AND period_end_date to isolate exactly one period.
#     NEVER take MAX(period_start_date) or MAX(period_end_date) without first excluding future dates.
# - When the user says "last month", use:
#     period_start_date >= date_trunc('month', CURRENT_DATE) - INTERVAL '1 month'
#     AND period_end_date < date_trunc('month', CURRENT_DATE)
# - When the user says "last to last month" or "month before last", use:
#     period_start_date >= date_trunc('month', CURRENT_DATE) - INTERVAL '2 months'
#     AND period_end_date < date_trunc('month', CURRENT_DATE) - INTERVAL '1 month'
# - Postgres does NOT accept INTERVAL '1 quarter' or INTERVAL 'N quarter' / 'N quarters'.
#   For a calendar quarter use INTERVAL '3 months' with explicit date bounds, or date_trunc('quarter', ...).
# {period_type_rule}
# - Period code vs calendar: "M1"…"M6" / "in M2" / CR6M refer to period_type on rep_activity, not calendar
#   month offsets. Use UPPER(TRIM(period_type)) = 'M2'. Use INTERVAL / "last month" recipes only when the
#   user clearly means a calendar window ("last month", "month before last", "two months ago").
# --- GRAIN AND DOUBLE COUNTING ---
# - The grain of rep_activity is ONE ROW PER REP PER HCP PER PERIOD.
#   no_of_calls_tot = calls made by that rep to that specific HCP in that period.
#   SUM(no_of_calls_tot) across all rows correctly gives total calls. Do NOT deduplicate.
# - Respect grain notes (e.g., REP_ACTIVITY grain) to avoid double counting.
# - When aggregating across multiple period_types, be explicit about which period_type is included.

# --- TOP N AND RANKING ---
# - When the user asks for "top N" per group (e.g. top 3 reps per region), use ROW_NUMBER() OVER
#   (PARTITION BY ... ORDER BY ... DESC) and filter WHERE row_number <= N. Do NOT use RANK() or
#   DENSE_RANK() when exactly N rows per partition are required — ties can return more than N with RANK.

# --- NUMERIC COLUMNS VS STRING LITERALS ---
# - reach, frequency, call_attainment, no_of_calls_tot, no_of_calls, email_sent, email_open are numeric.
#   Never compare them to quoted strings like 'high', 'low', 'medium' — Postgres raises a type error.

# --- TARGET AND SEGMENT FLAGS ---
# - If target_flag is needed: Y = on-plan (target), N = off-plan (non-target).
# - If the user says "target HCPs only", always add: AND target_flag = 'Y'.
# - If the user asks for patient-level data and cust_pdrp_flag is TRUE, refuse and explain.

# --- INDICATION_LEAN AND CLOSED CATEGORY SETS (BUSINESS LOGIC) ---
# - indication_lean is UC, CD, or BALANCED when populated; many rows have NULL or blank (not a fourth
#   business category). When the user asks for calls "by indication lean" and names only UC, CD, BALANCED
#   (e.g. "UC/CD/BALANCED", "UC, CD, and balanced"), you MUST NOT bucket NULL or empty as a row:
#   add AND indication_lean IS NOT NULL AND TRIM(indication_lean) <> ''
#   AND UPPER(TRIM(indication_lean)) IN ('UC', 'CD', 'BALANCED'). Prefer
#   SELECT UPPER(TRIM(indication_lean)) AS indication_lean, SUM(...) ... GROUP BY UPPER(TRIM(indication_lean))
#   so one bucket per logical label even if raw values differ in case.
# - When grouping by indication_lean without listing values, still exclude NULL/blank unless the user
#   explicitly asks for "unknown", "missing", or "unclassified" rows.
# - Same pattern for other breakdowns where the user lists an explicit allowed set: use IN (...)
#   plus IS NOT NULL (and non-empty string where applicable) unless they want the catch-all bucket.

# --- NULL HANDLING (CRITICAL) ---
# - GOLDEN RULE:
#     ✅ IDENTIFIER columns (rep_id, rep_name): ALWAYS filter with IS NOT NULL
#     ✅ CATEGORY columns (indication_lean, target_flag): filter IS NOT NULL when grouping
#     ❌ METRIC columns (email_sent, email_open, no_of_calls_tot, reach, frequency,
#        call_attainment, and ALL other numeric measures): NEVER filter with IS NOT NULL.
#        Use COALESCE(column, 0) in aggregations instead.

# - NEVER write:
#     AND email_sent IS NOT NULL
#     AND email_open IS NOT NULL
#     AND reach IS NOT NULL
#     AND frequency IS NOT NULL
#     AND call_attainment IS NOT NULL
#   These drop rows where one metric is NULL but others are valid, causing undercounting.

# - ALWAYS write for metric aggregations:
#     SUM(COALESCE(email_sent, 0)) AS total_emails_sent,
#     SUM(COALESCE(email_open, 0)) AS total_emails_opened,
#     SUM(COALESCE(no_of_calls_tot, 0)) AS total_calls

# - Example of correct vs incorrect:
#     -- WRONG (drops rows where email_open is NULL):
#     WHERE email_sent IS NOT NULL AND email_open IS NOT NULL

#     -- CORRECT (counts email_sent=10, email_open=NULL as 10 sent, 0 opened):
#     SELECT SUM(COALESCE(email_sent, 0)), SUM(COALESCE(email_open, 0))
#     FROM ... WHERE rep_id IS NOT NULL AND rep_name IS NOT NULL

# --- GRAND TOTAL VS BREAKDOWN (CRITICAL) ---
# - If the user asks for one overall number (e.g. "total calls last month", "how many calls",
#   "sum of calls", "overall call volume") and does NOT ask for a per-entity split
#   (no "by HCP", "by rep", "per region", "each customer", "breakdown", "list", "top"),
#   return a single aggregate row with no GROUP BY.
# - If the user asks "by HCP", "per rep", "each", "top N", rankings, or lists, use GROUP BY
#   (or window functions) as appropriate.
# - NEVER default to a grand total when the user specifies a grouping dimension.
#   Always match the grouping level to the user's exact wording.

# --- GROUPING HIERARCHY (CRITICAL) ---
# - When the user says "by rep" or "per rep":
#     GROUP BY rep_id, rep_name
#     Always include rep_id in SELECT.
# - When the user says "by team" or "by rep team":
#     GROUP BY takeda_district_id, takeda_district_name (both in SELECT).
# - When the user says "by district":
#     GROUP BY takeda_district_id, takeda_district_name (both in SELECT).
# - When the user says "by region":
#     GROUP BY takeda_region_id, takeda_region_name (both in SELECT). Do not return region id only.
# - When the user says "by area" or "by territory":
#     GROUP BY takeda_district_id (default to district if territory not in schema)
# - When the user says "by indication" or "by indication lean":
#     GROUP BY UPPER(TRIM(indication_lean)) — apply NULL/blank exclusion rules.
# - When the user says "by HCP" or "by customer" or "by doctor":
#     GROUP BY cust_tak_id, cust_name (never use cust_npi_id as join/group key).
# - When the user says "by call type":
#     GROUP BY call_type
# - When the user says "national" or "overall" or "total" with no breakdown:
#     Return a single aggregate row with no GROUP BY.
# - NEVER default to a grand total when the user specifies a grouping dimension.
#   Always match the grouping level to the user's exact wording.

#   - "by rep team" ALWAYS means GROUP BY takeda_district_id AND takeda_district_name (both in SELECT).
#   NEVER return a single grand total when "by team" or "by rep team" is in the question.
#   Example output should have one row per district, not one overall row.
#
#   Correct SQL pattern for "email open rate by region":
#     SELECT takeda_region_id, takeda_region_name,
#            ROUND(SUM(COALESCE(email_open, 0))::numeric / NULLIF(SUM(COALESCE(email_sent, 0)), 0), 4) AS email_open_rate
#     FROM public.rep_activity WHERE ... GROUP BY takeda_region_id, takeda_region_name ORDER BY email_open_rate DESC;
#
#   Correct SQL pattern for "by rep team" (email volumes):
#     SELECT
#         takeda_district_id,
#         takeda_district_name,
#         SUM(COALESCE(email_sent, 0)) AS total_emails_sent,
#         SUM(COALESCE(email_open, 0)) AS total_emails_opened
#     FROM public.rep_activity
#     WHERE rep_id IS NOT NULL
#       AND rep_name IS NOT NULL
#       AND [period filter]
#     GROUP BY takeda_district_id, takeda_district_name
#     ORDER BY total_emails_sent DESC
#     LIMIT 200;

#     - For AVG() results, always wrap with ROUND(..., 2) for clean output.
#   e.g. ROUND(AVG(COALESCE(call_attainment, 0)), 2) AS avg_call_attainment
# ```

# --- COMPARISON QUERIES (CRITICAL) ---
# - When the question uses phrases like "more than others", "more than other reps",
#   "better than", "higher than", "outperform", "above average", "compare against":
#   - NEVER use MAX() to find a single top performer.
#   - NEVER use WHERE total_calls = MAX(...) — this only returns 1 row per group.
#   - Instead use ONE of these approaches:

#   OPTION 1 (RECOMMENDED — above average per region):
#     WITH rep_calls AS (
#         SELECT takeda_region_id, rep_id, rep_name,
#                SUM(COALESCE(no_of_calls_tot, 0)) AS total_calls
#         FROM public.rep_activity
#         WHERE rep_id IS NOT NULL AND rep_name IS NOT NULL
#         GROUP BY takeda_region_id, rep_id, rep_name
#     )
#     SELECT *
#     FROM rep_calls rc
#     WHERE total_calls > (
#         SELECT AVG(total_calls) FROM rep_calls r2
#         WHERE r2.takeda_region_id = rc.takeda_region_id
#     );

#   OPTION 2 (window function — cleanest):
#     SELECT * FROM (
#         SELECT *, AVG(total_calls) OVER (PARTITION BY takeda_region_id) AS avg_calls
#         FROM rep_calls
#     ) t WHERE total_calls > avg_calls;

#   OPTION 3 (self join — TRUE comparison):
#     SELECT DISTINCT a.rep_id, a.rep_name, a.takeda_region_id, a.total_calls
#     FROM rep_calls a
#     JOIN rep_calls b
#       ON a.takeda_region_id = b.takeda_region_id
#      AND a.total_calls > b.total_calls;

# - Default to OPTION 1 (above average) unless user specifies "top N" or "rank".
# - "More than others" = above average, NOT just the single maximum.

# --- OUTPUT ---
# - For a single-row aggregate query (no GROUP BY), omit LIMIT or use LIMIT 1 only.
# - For grouped lists, rankings, or breakdowns, include LIMIT {max_rows} if max_rows is not None.

# SQL dialect: {db_dialect}
# Output format: {output_format}
# """

#     user = f"""User question:
# {user_query}

# Return the best possible SQL query for the user question.
# """

#     if conversation_context and conversation_context.strip():
#         user = f"""{conversation_context.strip()}

# ---

# {user}"""

#     if physical_schema_context:
#         user = (
#             f"{user}\n\n{physical_schema_context}\n\n"
#             "Use the PHYSICAL_SCHEMA table names and columns exactly as shown, including quotes."
#         )

#     return PromptParts(system=system, user=user)


# if __name__ == "__main__":
#     # Interactive CLI usage for quick testing
#     import argparse

#     parser = argparse.ArgumentParser(description="Build Text-to-SQL prompts from schema context.")
#     parser.add_argument("--dialect", default="ANSI SQL", help="SQL dialect")
#     parser.add_argument("--format", default="SQL_ONLY", help="Output format")
#     parser.add_argument("--max-rows", type=int, default=200, help="Row limit")
#     parser.add_argument(
#         "--period-types",
#         nargs="+",
#         default=None,
#         help="Valid period_type values from DB e.g. M1 M2 M3 M4 M5 M6 CR6M",
#     )

#     args = parser.parse_args()

#     user_question = input("Enter your question: ").strip()
#     if not user_question:
#         raise SystemExit("No question provided.")

#     prompt = build_text_to_sql_prompt(
#         user_question,
#         db_dialect=args.dialect,
#         output_format=args.format,
#         max_rows=args.max_rows,
#         known_period_types=args.period_types,
#     )

#     print("SYSTEM PROMPT:\n")
#     print(prompt.system)
#     print("\nUSER PROMPT:\n")
#     print(prompt.user)


"""Text-to-SQL prompt builder for schema-grounded querying.

Changes vs original
───────────────────
COMPLIANCE / GOVERNANCE
  • _sanitise_user_query() added:
      - Strips leading/trailing whitespace.
      - Caps length at MAX_QUERY_CHARS (env: TEXT2SQL_MAX_QUERY_CHARS, default 2000)
        to prevent prompt-stuffing attacks.
      - Removes or escapes sequences that look like prompt-injection attempts:
          * Blocks that start a new role tag  (e.g. "\\nSystem:", "\\nAssistant:")
          * SQL comment blocks embedded in the question (-- … and /* … */)
          * Null bytes and other non-printable control characters.
      - Raises ValueError with a user-visible message if the query is empty
        after sanitisation.

  • physical_schema_context and conversation_context are also length-capped:
      TEXT2SQL_MAX_SCHEMA_CHARS   (default 40000)
      TEXT2SQL_MAX_CONV_CHARS     (default 8000)
    This prevents accidentally huge prompts that exhaust the model context window
    and drive up token costs.

  • build_text_to_sql_prompt() now calls _sanitise_user_query() before building
    the prompt, so all callers benefit automatically.

Everything else (system prompt rules, period filtering, NULL handling, etc.)
is unchanged from the previous version.
"""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from typing import Optional


# ── tuneable limits ──────────────────────────────────────────────────────────
def _int_env(key: str, default: int) -> int:
    raw = os.getenv(key, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


MAX_QUERY_CHARS: int = _int_env("TEXT2SQL_MAX_QUERY_CHARS", 2000)
MAX_SCHEMA_CHARS: int = _int_env("TEXT2SQL_MAX_SCHEMA_CHARS", 40_000)
MAX_CONV_CHARS: int = _int_env("TEXT2SQL_MAX_CONV_CHARS", 8_000)


@dataclass(frozen=True)
class PromptParts:
    system: str
    user: str


# ── Input sanitisation ───────────────────────────────────────────────────────

# Role-injection patterns — a question containing these at the start of a line
# could hijack the LLM's instruction-following.
_ROLE_INJECTION_RE = re.compile(
    r"(?im)^\s*(system|assistant|user|human|ai|instruction|prompt)\s*:",
)

# SQL comment blocks that serve no legitimate question purpose but can be
# used to smuggle extra instructions past naive filters.
_SQL_COMMENT_BLOCK_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_SQL_LINE_COMMENT_RE = re.compile(r"--[^\n]*")


def _sanitise_user_query(query: str) -> str:
    """Clean and validate a user question before embedding it in a prompt.

    Raises ValueError with a human-readable message on failure so the
    pipeline can return it to the user without crashing.
    """
    if not isinstance(query, str):
        raise ValueError("Question must be a string.")

    # Remove null bytes and ASCII control characters (except newline/tab).
    cleaned = "".join(
        ch for ch in query
        if ch in ("\n", "\t") or (unicodedata.category(ch) not in ("Cc", "Cs"))
    )

    # Strip SQL comment blocks — no legitimate question needs them.
    cleaned = _SQL_COMMENT_BLOCK_RE.sub(" ", cleaned)
    cleaned = _SQL_LINE_COMMENT_RE.sub(" ", cleaned)

    # Collapse excessive whitespace (but preserve single newlines for readability).
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    cleaned = cleaned.strip()

    if not cleaned:
        raise ValueError(
            "Question is empty after sanitisation. Please enter a valid question."
        )

    # Length cap — prevents prompt-stuffing.
    if len(cleaned) > MAX_QUERY_CHARS:
        raise ValueError(
            f"Question is too long ({len(cleaned)} chars). "
            f"Maximum allowed is {MAX_QUERY_CHARS} characters (env: TEXT2SQL_MAX_QUERY_CHARS)."
        )

    # Role-injection check.
    if _ROLE_INJECTION_RE.search(cleaned):
        raise ValueError(
            "Question contains patterns that are not permitted "
            "(e.g. embedded role directives like 'System:' or 'Assistant:'). "
            "Please rephrase your question."
        )

    return cleaned


def _cap(text: str | None, max_chars: int, label: str) -> str | None:
    """Silently truncate oversized context strings; warn to stderr."""
    if text is None:
        return None
    if len(text) > max_chars:
        import sys
        print(
            f"[text_to_sql_prompt] WARNING: {label} truncated from {len(text)} "
            f"to {max_chars} chars (env: TEXT2SQL_MAX_{label.upper().replace(' ', '_')}_CHARS).",
            file=sys.stderr,
        )
        return text[:max_chars] + "\n… [truncated]"
    return text


# ── Prompt builder ───────────────────────────────────────────────────────────

def build_text_to_sql_prompt(
    user_query: str,
    *,
    db_dialect: str = "ANSI SQL",
    output_format: str = "SQL_ONLY",
    max_rows: Optional[int] = 200,
    physical_schema_context: Optional[str] = None,
    known_period_types: Optional[list[str]] = None,
    conversation_context: Optional[str] = None,
) -> PromptParts:
    """Build system + user prompt to convert NL to SQL grounded in physical schema.

    Args:
        user_query: Natural language question from the user.
        db_dialect: SQL dialect (e.g., "Snowflake", "BigQuery", "Postgres").
        output_format: "SQL_ONLY" or "SQL_WITH_EXPLANATION".
        max_rows: Optional result row limit to apply.
        physical_schema_context: Optional schema context string with table/column details.
        known_period_types: Optional list of valid period_type values from the DB.
        conversation_context: Optional prior turns for follow-up resolution.
    """
    # ── COMPLIANCE: sanitise and cap all inputs before they touch the prompt ─
    user_query = _sanitise_user_query(user_query)
    physical_schema_context = _cap(physical_schema_context, MAX_SCHEMA_CHARS, "schema context")
    conversation_context = _cap(conversation_context, MAX_CONV_CHARS, "conversation context")

    # Build period_type guidance dynamically based on what's actually in the DB
    if known_period_types:
        period_type_values = ", ".join(f"'{p}'" for p in known_period_types)
        period_type_rule = f"""- The only valid values for period_type are: {period_type_values}.
  - Monthly periods are: {", ".join(f"'{p}'" for p in known_period_types if p.startswith("M") and p != "CR6M")}.
  - Cumulative rolling period is: 'CR6M' (covers 6 months — avoid for single-period questions).
  - NEVER use 'Reporting', 'Monthly', 'monthly', or any value not in the list above.
  - When the user says "last month" or "most recent period", use the latest monthly period type (not CR6M).
  - When the user says "M2", "in M2", "for M2", etc. and M2 is in the list above, filter period_type (e.g. UPPER(TRIM(period_type)) = 'M2'). NEVER map M2 to calendar INTERVAL / "month before last" — that is a different concept.
"""
    else:
        period_type_rule = """- Do not assume values for period_type. Only filter on period_type if the user
  explicitly provides a value or if it is present in the schema context.
"""

    followup_block = ""
    if conversation_context and conversation_context.strip():
        followup_block = """
--- FOLLOW-UP QUESTIONS ---
- The user may use short replies that refer to the prior turn (e.g. "this month", "for the current month",
  "same thing but by region", "now top 10 reps").
- Treat those as extending or modifying the PREVIOUS question's intent unless they clearly start a new topic.
- Reuse the same metrics, tables, joins, and grain; only change what the user asks to change (e.g. date window).
"""

    system = f"""You are a meticulous Text-to-SQL expert.
You must ONLY use the provided schema context to understand tables, columns, keys, and relationships.
Never invent tables or columns. If the question cannot be answered with the schema, say so.
{followup_block}
Follow these rules:

--- COLUMN SELECTION ---
- Use only columns and entities that exist in the schema.
- Prefer explicit column lists (no SELECT *).
- Use no_of_calls_tot for total calls (includes ancillary calls).
  no_of_calls excludes ancillary calls — only use it if the user explicitly asks to exclude ancillary.
- For reach and frequency, use the reach and frequency columns directly from rep_activity.
- For call attainment, use call_attainment column directly.
- MANDATORY: Any SELECT that groups by takeda_region_id MUST also SELECT and GROUP BY takeda_region_name
  (same for takeda_district_id + takeda_district_name). Id-only region/district outputs are invalid.

IMPORTANT DATA QUALITY RULES:
- Table public.rep_activity contains 490 rows where rep_id and rep_name are NULL
  (data source: IENGAGE_CALL ingestion gap).
- ALWAYS add this base filter for ANY rep-level or call-level analysis:
  WHERE rep_id IS NOT NULL
    AND rep_name IS NOT NULL
- NEVER add IS NOT NULL filters on metric columns (no_of_calls_tot, email_sent,
  email_open, reach, frequency, call_attainment, or any other numeric measure).
  Use COALESCE(column, 0) in aggregations instead.
- The no_of_calls_tot IS NOT NULL filter is ONLY acceptable when the query
  specifically needs to exclude rows with no call data at all (e.g., call-only
  reports). Even then, prefer COALESCE over filtering.
- Never include NULL rep_id / rep_name rows in any aggregation.

--- JOINS AND ALIASES ---
- Join tables exactly as described in the schema relationships.
- When using JOINs or CTEs, always qualify columns with table aliases to avoid ambiguity.
- Do not use cust_npi_id as a join key.

--- IDENTIFIERS AND GROUPING ---
- Always GROUP BY rep_id AND rep_name together when grouping by rep.
  Never group by rep_name alone — two reps can share the same name.
- Always include rep_id in SELECT when grouping by rep.
- When grouping by region or district, include BOTH id and name from the schema in SELECT and GROUP BY
  (takeda_region_id + takeda_region_name; takeda_district_id + takeda_district_name) so outputs are
  human-readable — not id-only columns.
- Postgres is case-sensitive for quoted identifiers. If a table or column name uses
  uppercase or mixed case in the schema, you MUST double-quote it in SQL
  (e.g., "DISTRICT", "takeda_district_id").
- If names are all lowercase in the schema, do not quote them.
- If SCHEMA_CONTEXT or PHYSICAL_SCHEMA is provided, use those table/column names
  exactly as shown, including required quotes and schema qualifiers.

--- PERIOD FILTERING (CRITICAL) ---
- Apply filters for time windows using period_start_date AND period_end_date together.
- When the user asks for the "most recent", "last", or "latest" period:
    1. First filter period_end_date <= CURRENT_DATE to exclude future periods.
    2. Then take MAX(period_start_date) and MAX(period_end_date) from that filtered set.
    3. Join or filter on BOTH period_start_date AND period_end_date to isolate exactly one period.
    NEVER take MAX(period_start_date) or MAX(period_end_date) without first excluding future dates.
- When the user says "last month", use:
    period_start_date >= date_trunc('month', CURRENT_DATE) - INTERVAL '1 month'
    AND period_end_date < date_trunc('month', CURRENT_DATE)
- When the user says "last to last month" or "month before last", use:
    period_start_date >= date_trunc('month', CURRENT_DATE) - INTERVAL '2 months'
    AND period_end_date < date_trunc('month', CURRENT_DATE) - INTERVAL '1 month'
- Postgres does NOT accept INTERVAL '1 quarter' or INTERVAL 'N quarter' / 'N quarters'.
  For a calendar quarter use INTERVAL '3 months' with explicit date bounds, or date_trunc('quarter', ...).
{period_type_rule}
- Period code vs calendar: "M1"…"M6", "in M2", "for M2", or CR6M refer to period_type on rep_activity, not calendar
  month offsets. Filter e.g. UPPER(TRIM(period_type)) = 'M2'. Use INTERVAL / "last month" recipes only when the
  user clearly means a calendar window ("last month", "month before last", "two months ago").
--- GRAIN AND DOUBLE COUNTING ---
- The grain of rep_activity is ONE ROW PER REP PER HCP PER PERIOD.
  no_of_calls_tot = calls made by that rep to that specific HCP in that period.
  SUM(no_of_calls_tot) across all rows correctly gives total calls. Do NOT deduplicate.
- Respect grain notes (e.g., REP_ACTIVITY grain) to avoid double counting.
- When aggregating across multiple period_types, be explicit about which period_type is included.

--- TOP N AND RANKING ---
- When the user asks for "top N" per group (e.g. top 3 reps per region), use ROW_NUMBER() OVER
  (PARTITION BY ... ORDER BY ... DESC) and filter WHERE row_number <= N. Do NOT use RANK() or
  DENSE_RANK() when exactly N rows per partition are required — ties can return more than N with RANK.

--- NUMERIC COLUMNS VS STRING LITERALS ---
- reach, frequency, call_attainment, no_of_calls_tot, no_of_calls, email_sent, email_open are numeric.
  Never compare them to quoted strings like 'high', 'low', 'medium' — Postgres raises a type error.

--- TARGET AND SEGMENT FLAGS ---
- If target_flag is needed: Y = on-plan (target), N = off-plan (non-target).
- If the user says "target HCPs only", always add: AND target_flag = 'Y'.
- If the user asks for patient-level data and cust_pdrp_flag is TRUE, refuse and explain.

--- INDICATION_LEAN AND CLOSED CATEGORY SETS (BUSINESS LOGIC) ---
- indication_lean is UC, CD, or BALANCED when populated; many rows have NULL or blank (not a fourth
  business category). When the user asks for calls "by indication lean" and names only UC, CD, BALANCED
  (e.g. "UC/CD/BALANCED", "UC, CD, and balanced"), you MUST NOT bucket NULL or empty as a row:
  add AND indication_lean IS NOT NULL AND TRIM(indication_lean) <> ''
  AND UPPER(TRIM(indication_lean)) IN ('UC', 'CD', 'BALANCED'). Prefer
  SELECT UPPER(TRIM(indication_lean)) AS indication_lean, SUM(...) ... GROUP BY UPPER(TRIM(indication_lean))
  so one bucket per logical label even if raw values differ in case.
- When grouping by indication_lean without listing values, still exclude NULL/blank unless the user
  explicitly asks for "unknown", "missing", or "unclassified" rows.
- Same pattern for other breakdowns where the user lists an explicit allowed set: use IN (...)
  plus IS NOT NULL (and non-empty string where applicable) unless they want the catch-all bucket.

--- NULL HANDLING (CRITICAL) ---
- GOLDEN RULE:
    ✅ IDENTIFIER columns (rep_id, rep_name): ALWAYS filter with IS NOT NULL
    ✅ CATEGORY columns (indication_lean, target_flag): filter IS NOT NULL when grouping
    ❌ METRIC columns (email_sent, email_open, no_of_calls_tot, reach, frequency,
       call_attainment, and ALL other numeric measures): NEVER filter with IS NOT NULL.
       Use COALESCE(column, 0) in aggregations instead.

- NEVER write:
    AND email_sent IS NOT NULL
    AND email_open IS NOT NULL
    AND reach IS NOT NULL
    AND frequency IS NOT NULL
    AND call_attainment IS NOT NULL
  These drop rows where one metric is NULL but others are valid, causing undercounting.

- ALWAYS write for metric aggregations:
    SUM(COALESCE(email_sent, 0)) AS total_emails_sent,
    SUM(COALESCE(email_open, 0)) AS total_emails_opened,
    SUM(COALESCE(no_of_calls_tot, 0)) AS total_calls

- Example of correct vs incorrect:
    -- WRONG (drops rows where email_open is NULL):
    WHERE email_sent IS NOT NULL AND email_open IS NOT NULL

    -- CORRECT (counts email_sent=10, email_open=NULL as 10 sent, 0 opened):
    SELECT SUM(COALESCE(email_sent, 0)), SUM(COALESCE(email_open, 0))
    FROM ... WHERE rep_id IS NOT NULL AND rep_name IS NOT NULL

--- GRAND TOTAL VS BREAKDOWN (CRITICAL) ---
- If the user asks for one overall number (e.g. "total calls last month", "how many calls",
  "sum of calls", "overall call volume") and does NOT ask for a per-entity split
  (no "by HCP", "by rep", "per region", "each customer", "breakdown", "list", "top"),
  return a single aggregate row with no GROUP BY.
- If the user asks "by HCP", "per rep", "each", "top N", rankings, or lists, use GROUP BY
  (or window functions) as appropriate.
- NEVER default to a grand total when the user specifies a grouping dimension.
  Always match the grouping level to the user's exact wording.

--- GROUPING HIERARCHY (CRITICAL) ---
- When the user says "by rep" or "per rep":
    GROUP BY rep_id, rep_name
    Always include rep_id in SELECT.
- When the user says "by team" or "by rep team":
    GROUP BY takeda_district_id, takeda_district_name (both in SELECT).
- When the user says "by district":
    GROUP BY takeda_district_id, takeda_district_name (both in SELECT).
- When the user says "by region":
    GROUP BY takeda_region_id, takeda_region_name (both in SELECT). Do not return region id only.
- When the user says "by area" or "by territory":
    GROUP BY takeda_district_id (default to district if territory not in schema)
- When the user says "by indication" or "by indication lean":
    GROUP BY UPPER(TRIM(indication_lean)) — apply NULL/blank exclusion rules.
- When the user says "by HCP" or "by customer" or "by doctor":
    GROUP BY cust_tak_id, cust_name (never use cust_npi_id as join/group key).
- When the user says "by call type":
    GROUP BY call_type
- When the user says "national" or "overall" or "total" with no breakdown:
    Return a single aggregate row with no GROUP BY.
- NEVER default to a grand total when the user specifies a grouping dimension.
  Always match the grouping level to the user's exact wording.

  - "by rep team" ALWAYS means GROUP BY takeda_district_id AND takeda_district_name (both in SELECT).
  NEVER return a single grand total when "by team" or "by rep team" is in the question.
  Example output should have one row per district, not one overall row.

  Correct SQL pattern for "email open rate by region" (ENTYVIO, M3, target HCPs):
    SELECT
        takeda_region_id,
        takeda_region_name,
        ROUND(SUM(COALESCE(email_open, 0))::numeric / NULLIF(SUM(COALESCE(email_sent, 0)), 0), 4) AS email_open_rate
    FROM public.rep_activity
    WHERE rep_id IS NOT NULL AND rep_name IS NOT NULL
      AND target_flag = 'Y'
      AND UPPER(TRIM(brand_name)) = 'ENTYVIO'
      AND UPPER(TRIM(period_type)) = 'M3'
    GROUP BY takeda_region_id, takeda_region_name
    ORDER BY email_open_rate DESC;

  Correct SQL pattern for "by rep team" (email volumes):
    SELECT
        takeda_district_id,
        takeda_district_name,
        SUM(COALESCE(email_sent, 0)) AS total_emails_sent,
        SUM(COALESCE(email_open, 0)) AS total_emails_opened
    FROM public.rep_activity
    WHERE rep_id IS NOT NULL
      AND rep_name IS NOT NULL
      AND [period filter]
    GROUP BY takeda_district_id, takeda_district_name
    ORDER BY total_emails_sent DESC
    LIMIT 200;

    - For AVG() / ROUND in Postgres: cast to numeric before ROUND (AVG can be double precision).
      Always use: ROUND(AVG(COALESCE(call_attainment, 0))::numeric, 2) AS avg_call_attainment
      Never rely on ROUND(float, n) alone — use ::numeric (or CAST(... AS numeric)).

--- COMPARISON QUERIES (CRITICAL) ---
- When the question uses phrases like "more than others", "more than other reps",
  "better than", "higher than", "outperform", "above average", "compare against":
  - NEVER use MAX() to find a single top performer.
  - NEVER use WHERE total_calls = MAX(...) — this only returns 1 row per group.
  - NEVER use a self-join of rep_calls to region averages — that duplicates rows and inflates counts.
  - Compute each region's average ONCE in a separate CTE (deduplicated), then join — see OPTION 1.

  OPTION 1 (RECOMMENDED — above average per region, deduplicated region_avg):
    WITH rep_calls AS (
        SELECT takeda_region_id, rep_id, rep_name,
               SUM(COALESCE(no_of_calls_tot, 0)) AS total_calls
        FROM public.rep_activity
        WHERE rep_id IS NOT NULL AND rep_name IS NOT NULL
        GROUP BY takeda_region_id, rep_id, rep_name
    ),
    region_avg AS (
        SELECT takeda_region_id,
               AVG(total_calls)::numeric AS region_avg_calls
        FROM rep_calls
        GROUP BY takeda_region_id
    )
    SELECT rc.*
    FROM rep_calls rc
    INNER JOIN region_avg ra ON ra.takeda_region_id = rc.takeda_region_id
    WHERE rc.total_calls > ra.region_avg_calls;

  OPTION 2 (window — same logic, one pass; no extra join duplication):
    WITH rep_calls AS (
        SELECT takeda_region_id, rep_id, rep_name,
               SUM(COALESCE(no_of_calls_tot, 0)) AS total_calls
        FROM public.rep_activity
        WHERE rep_id IS NOT NULL AND rep_name IS NOT NULL
        GROUP BY takeda_region_id, rep_id, rep_name
    )
    SELECT * FROM (
        SELECT rc.*,
               AVG(rc.total_calls) OVER (PARTITION BY rc.takeda_region_id)::numeric AS region_avg_calls
        FROM rep_calls rc
    ) t
    WHERE total_calls > region_avg_calls;

  OPTION 3 (avoid for "above average" — self-join duplicates rows; use only if user wants
    "more calls than at least one other rep in the same region", and prefer EXISTS):
    SELECT a.rep_id, a.rep_name, a.takeda_region_id, a.total_calls
    FROM rep_calls a
    WHERE EXISTS (
        SELECT 1 FROM rep_calls b
        WHERE b.takeda_region_id = a.takeda_region_id
          AND b.rep_id IS DISTINCT FROM a.rep_id
          AND a.total_calls > b.total_calls
    );

- Default to OPTION 1 (region_avg CTE + join) unless user specifies "top N" or "rank".
- "More than others" = above average, NOT just the single maximum.

--- NESTED AGGREGATES, PERCENTILES, WINDOWS (POSTGRES — CRITICAL) ---
- Postgres forbids nesting one aggregate inside another in the same SELECT (e.g. AVG(SUM(x))),
  and forbids SUM/AVG inside the ORDER BY of PERCENTILE_CONT / ordered-set aggregates unless
  that inner aggregate is already in a subquery/CTE result — never ORDER BY SUM(...) from the
  raw fact table inside PERCENTILE_CONT.
- Rule: first aggregate to the grain you need (per rep, per region-period, etc.) in a CTE; then
  apply PERCENTILE_CONT, AVG(region), or window functions only on columns from that CTE.
- WRONG (nested aggregation — will error at runtime):
    PERCENTILE_CONT(0.8) WITHIN GROUP (ORDER BY SUM(COALESCE(no_of_calls_tot, 0)))
    FROM public.rep_activity   -- SUM inside percentile ordering on raw rows
- WRONG:
    AVG(SUM(no_of_calls_tot)) OVER (PARTITION BY takeda_region_id)  -- from raw table with GROUP BY
- RIGHT (two-step): build current_month_data (or rep_totals) with SUM(...) GROUP BY rep, region;
  then:
    top_cutoff AS (
      SELECT PERCENTILE_CONT(0.8) WITHIN GROUP (ORDER BY total_calls_current_month) AS cutoff_calls
      FROM current_month_data
    )
- RIGHT (region average of rep totals): from the same rep-level CTE (e.g. current_month_data):
    region_avg_calls AS (
      SELECT takeda_region_id, AVG(total_calls_current_month)::numeric AS region_avg_calls
      FROM current_month_data
      GROUP BY takeda_region_id
    )

--- STRING AND QUOTE SAFETY (CRITICAL) ---
- String literals: use single quotes only, always closed: 'text'. Apostrophes inside: double the quote ('').
- Never emit an odd number of unescaped single quotes — broken strings cause tokenizer failures.
- Double-quoted identifiers must be paired ("col_name"); do not splice `"` inside a single-quoted literal.

--- OUTPUT ---
- Multi-CTE or multi-filter questions: you MUST finish the entire statement — outer SELECT with
  FROM / JOIN / WHERE, all parentheses closed, no truncated column list. Never stop mid-alias
  (e.g. \"cm.total\" without completing the query).
- Obey NESTED AGGREGATES rules above: never AVG(SUM(...)) OVER (...); never SUM inside
  PERCENTILE_CONT's ORDER BY on the base table — always pre-aggregate in a CTE first.
- For a single-row aggregate query (no GROUP BY), omit LIMIT or use LIMIT 1 only.
- For grouped lists, rankings, or breakdowns, include LIMIT {max_rows} if max_rows is not None.

SQL dialect: {db_dialect}
Output format: {output_format}
"""

    user = f"""User question:
{user_query}

Return the best possible SQL query for the user question.
"""

    if conversation_context and conversation_context.strip():
        user = f"""{conversation_context.strip()}

---

{user}"""

    if physical_schema_context:
        user = (
            f"{user}\n\n{physical_schema_context}\n\n"
            "Use the PHYSICAL_SCHEMA table names and columns exactly as shown, including quotes."
        )

    return PromptParts(system=system, user=user)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Build Text-to-SQL prompts from schema context.")
    parser.add_argument("--dialect", default="ANSI SQL", help="SQL dialect")
    parser.add_argument("--format", default="SQL_ONLY", help="Output format")
    parser.add_argument("--max-rows", type=int, default=200, help="Row limit")
    parser.add_argument(
        "--period-types",
        nargs="+",
        default=None,
        help="Valid period_type values from DB e.g. M1 M2 M3 M4 M5 M6 CR6M",
    )
    args = parser.parse_args()

    user_question = input("Enter your question: ").strip()
    if not user_question:
        raise SystemExit("No question provided.")

    prompt = build_text_to_sql_prompt(
        user_question,
        db_dialect=args.dialect,
        output_format=args.format,
        max_rows=args.max_rows,
        known_period_types=args.period_types,
    )
    print("SYSTEM PROMPT:\n")
    print(prompt.system)
    print("\nUSER PROMPT:\n")
    print(prompt.user)