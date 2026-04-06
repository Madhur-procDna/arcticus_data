"""
SQL Validation Layer for Takeda DSA (takeda_dsa_db).
VERSION: 3.1 (Balanced Governance & Production-Ready)

Defense Layers:
  1. Hard Keyword Block: Immediate rejection of DML/DDL.
  2. Incompleteness Guard: Rejects truncated LLM output.
  3. Syntax Validation: Ensures valid Postgres dialect.
  4. AST Security Walk: Rejects forbidden nodes (Grant, Revoke, Set, etc.).
  5. Read-Only Enforcement: Rejects locking (FOR UPDATE).
  6. Complexity Limit: Prevents Denial of Service via deep CTEs.
"""

from __future__ import annotations

import os
import re
from typing import Tuple, Type, Optional

# Requirement: pip install sqlglot
try:
    import sqlglot
    from sqlglot import exp
    from sqlglot.errors import ParseError, TokenError
except ImportError:
    sqlglot = None  # type: ignore[assignment]
    exp = None  # type: ignore[assignment]
    ParseError = Exception
    TokenError = Exception


class SQLValidationError(RuntimeError):
    """Raised when generated SQL fails security, syntax, or structural checks."""


def _vprint(msg: str) -> None:
    """Echo to stdout when ``SQLGLOT_VERBOSE`` is truthy (matches legacy pipeline UX)."""
    raw = (os.getenv("SQLGLOT_VERBOSE") or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        print(msg, flush=True)


def _sqlglot_ast_enabled() -> bool:
    """AST / sqlglot parse + walk. Set ``SQLGLOT_VALIDATE=false`` to skip (regex layers still run)."""
    return (os.getenv("SQLGLOT_VALIDATE") or "true").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )


# ---------------------------------------------------------------------------
# Layer 1: Forbidden Operation Block
# ---------------------------------------------------------------------------

_BLOCKED_KEYWORDS: frozenset[str] = frozenset({
    "delete", "drop", "truncate", "insert", "update", "alter", "create",
    "replace", "grant", "revoke", "exec", "execute", "call", "merge",
    "attach", "detach", "vacuum", "reindex", "cluster", "copy", "import",
    "load", "savepoint", "rollback", "commit", "begin", "start", "lock",
    "unlock", "comment", "rename", "explain", "analyze"
})


def _hard_block_check(sql: str) -> None:
    """Fast-path rejection of non-read-only keywords and malicious patterns."""
    # Remove SQL comments to prevent keyword hiding
    cleaned = re.sub(r"--.*|/\*.*?\*/", "", sql, flags=re.DOTALL).strip()
    if not cleaned:
        raise SQLValidationError("SQL is empty or contains only comments.")

    # Rule: Query must start with SELECT or WITH
    tokens = cleaned.split()
    first_word = tokens[0].lower().rstrip(";")
    
    if first_word in _BLOCKED_KEYWORDS:
        raise SQLValidationError(f"Operation '{first_word.upper()}' is forbidden. Access restricted to SELECT/WITH.")
    
    if first_word not in ("select", "with"):
        raise SQLValidationError(f"SQL must start with SELECT or WITH (detected '{first_word.upper()}').")

    # Rule: Prohibit semicolons in the middle of strings (prevent multi-statement attacks)
    if ";" in cleaned[:-1]:
        raise SQLValidationError("Multiple SQL statements detected via semicolon. Only one query allowed.")


# ---------------------------------------------------------------------------
# Layer 2: Structural Integrity (Anti-Truncation)
# ---------------------------------------------------------------------------

def _incomplete_sql_guard(sql: str) -> None:
    """Detects if the LLM output was cut off mid-query."""
    core = re.sub(r"--.*|/\*.*?\*/", "", sql, flags=re.DOTALL).strip()
    
    # 1. Trailing Comma Rejection
    if core.endswith(","):
        raise SQLValidationError("SQL ends with a trailing comma; the query appears truncated.")

    # 2. Parentheses Balance Check
    if core.count("(") != core.count(")"):
        raise SQLValidationError("Unbalanced parentheses; the query appears incomplete or cut off.")

    # 3. Dangling Keyword Check
    dangling_ends = {"where", "and", "or", "from", "select", "join", "on", "with", "as", "by", "order"}
    last_token = core.split()[-1].lower().rstrip(";")
    if last_token in dangling_ends:
        raise SQLValidationError(f"SQL ends with a dangling keyword '{last_token.upper()}'; query is incomplete.")


def _select_list_comma_guard(sql: str) -> None:
    """Catch patterns sqlglot may *recover* from (comma with no expression before a clause).

    Example: ``SELECT id, FROM t`` parses as valid in sqlglot but is almost always truncated LLM output.
    """
    core = re.sub(r"--.*|/\*.*?\*/", "", sql, flags=re.DOTALL)
    low = core.lower()
    for pat, hint in (
        (r",\s+from\b", "comma immediately before FROM"),
        (r",\s+where\b", "comma immediately before WHERE"),
        (r",\s+group\s+by\b", "comma immediately before GROUP BY"),
        (r",\s+having\b", "comma immediately before HAVING"),
        (r",\s+order\s+by\b", "comma immediately before ORDER BY"),
        (r",\s+limit\b", "comma immediately before LIMIT"),
    ):
        if re.search(pat, low):
            raise SQLValidationError(
                f"Invalid or truncated SELECT list ({hint}); sqlglot may still parse this - rejected."
            )


# ---------------------------------------------------------------------------
# Layer 3: AST-Based Dialect & Security Walk
# ---------------------------------------------------------------------------

def _get_forbidden_nodes() -> Tuple[Type, ...]:
    """Nodes representing DML, DDL, or Session state changes."""
    if exp is None: return ()
    return (
        exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create,
        exp.Alter, exp.TruncateTable, exp.Merge, exp.Command,
        exp.Execute, exp.Copy, exp.Grant, exp.Revoke, 
        exp.Transaction, exp.Set, exp.Use
    )


def validate_sql_for_production(sql: str, dialect: str | None = None) -> str:
    """
    Final production entry point.
    Returns cleaned SQL if valid; raises SQLValidationError if compromised.
    """
    # 1. Run Regex and Keyword Fast-Blocks
    _hard_block_check(sql)
    _incomplete_sql_guard(sql)
    _select_list_comma_guard(sql)

    if sqlglot is None or exp is None:
        raise SQLValidationError(
            "sqlglot is not installed - cannot run AST validation. "
            "Install with: pip install sqlglot"
        )

    if not _sqlglot_ast_enabled():
        _vprint("[sql_validate] SQLGLOT_VALIDATE disabled - skipping sqlglot parse/AST (regex layers applied).")
        return sql.strip()

    d = (dialect or os.getenv("SQLGLOT_DIALECT") or "postgres").strip() or "postgres"
    ver = getattr(sqlglot, "__version__", "?")
    _vprint(
        f"[sql_validate] sqlglot {ver} - parse (dialect={d}), single-statement + read-only AST checks..."
    )

    # 2. Deep Parsing using Postgres dialect
    try:
        statements = sqlglot.parse(sql, dialect=d)
    except (TokenError, ParseError) as e:
        _vprint(f"[sql_validate] PARSE FAILED: {e}")
        raise SQLValidationError(f"Syntax Error in generated SQL: {e}") from e

    if not statements:
        raise SQLValidationError("SQLGlot could not parse any valid statements.")
    if len(statements) > 1:
        raise SQLValidationError("Security violation: Multiple SQL statements detected.")

    tree = statements[0]
    _vprint(f"[sql_validate] parsed root: {type(tree).__name__}")

    # 3. Security Walk (Forbidden Operation Types)
    forbidden = _get_forbidden_nodes()
    for node in tree.walk():
        if isinstance(node, forbidden):
            _vprint(f"[sql_validate] REJECTED: forbidden node {type(node).__name__}")
            raise SQLValidationError(
                f"Security Alert: Forbidden SQL node '{type(node).__name__}' detected."
            )

        if isinstance(node, exp.Lock):
            raise SQLValidationError("Operation 'FOR UPDATE' or row-locking is not permitted.")

    # 4. Complexity Guard (Preventing DoS / CPU Spikes)
    cte_depth = len(list(tree.find_all(exp.CTE)))
    max_ctes = int(os.getenv("SQL_MAX_CTE_DEPTH", "12"))
    if cte_depth > max_ctes:
        raise SQLValidationError(
            f"Query complexity exceeded: {cte_depth} CTEs (Limit: {max_ctes})."
        )

    # 5. Final Root Verification
    root = tree
    while isinstance(root, exp.Subquery):
        root = root.this
    if not isinstance(root, (exp.Select, exp.Union)):
        raise SQLValidationError(
            f"Invalid Root: {type(root).__name__}. Only SELECT/WITH allowed."
        )

    _vprint("[sql_validate] OK - validation passed (read-only SELECT/UNION).")
    return sql.strip()


def validate_read_only_sql(sql: str) -> str:
    """Same as :func:`validate_sql_for_production` — name kept for ``qa_pipeline`` and caches."""
    return validate_sql_for_production(sql)


# ---------------------------------------------------------------------------
# TEST SUITE (Run this file directly to verify security)
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    print("--- Running Takeda SQL Validator v3.1 Security Tests ---")
    
    test_cases = [
        ("SELECT * FROM hcp_call_plan", "VALID"),
        ("TRUNCATE TABLE rep_activity", "INVALID (DML)"),
        ("SELECT * FROM users; DROP TABLE hcp_call_plan", "INVALID (Multi-Statement)"),
        ("SELECT takeda_customer_id, FROM rep_activity", "INVALID (Truncated Comma)"),
        ("WITH cte AS (SELECT 1) SELECT * FROM cte FOR UPDATE", "INVALID (Locking)"),
        ("INSERT INTO hcp_call_plan (id) VALUES (1)", "INVALID (DML)"),
    ]

    for query, expected in test_cases:
        try:
            validate_sql_for_production(query)
            print(f"[ PASS] Expected {expected}: {query[:40]}...")
        except SQLValidationError as e:
            print(f"[ BLOCKED] Expected {expected}: {e}")