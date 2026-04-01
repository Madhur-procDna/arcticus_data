# """Validate generated SQL with SQLGlot (Postgres): parse, single statement, read-only."""

# from __future__ import annotations

# import os
# import sys
# from typing import Tuple, Type

# try:
#     import sqlglot
#     from sqlglot import exp
#     from sqlglot.errors import ParseError
# except ImportError:  # pragma: no cover
#     sqlglot = None  # type: ignore
#     exp = None  # type: ignore
#     ParseError = Exception  # type: ignore


# class SQLValidationError(RuntimeError):
#     """Raised when SQL fails parse or safety checks."""


# def _validation_enabled() -> bool:
#     flag = (os.getenv("SQLGLOT_VALIDATE") or os.getenv("sqlglot_validate") or "true").lower()
#     return flag not in ("0", "false", "no", "off")


# def _dialect() -> str:
#     return (os.getenv("SQLGLOT_DIALECT") or os.getenv("sqlglot_dialect") or "postgres").strip() or "postgres"


# def _verbose() -> bool:
#     """Validation steps print to stderr when True (default: on). Set SQLGLOT_VERBOSE=0 to silence."""
#     raw = os.getenv("SQLGLOT_VERBOSE") or os.getenv("sqlglot_verbose")
#     if raw is None or not str(raw).strip():
#         return True
#     s = str(raw).strip().lower()
#     if s in ("0", "false", "no", "off"):
#         return False
#     return s in ("1", "true", "yes", "on", "debug")


# def validation_verbose_enabled() -> bool:
#     """True when sqlglot validation logs go to stderr (see SQLGLOT_VERBOSE)."""
#     return _verbose()


# def _vprint(msg: str) -> None:
#     if _verbose():
#         print(msg, file=sys.stderr)


# def _forbidden_expression_types() -> Tuple[Type, ...]:
#     assert exp is not None
#     return (
#         exp.Insert,
#         exp.Update,
#         exp.Delete,
#         exp.Drop,
#         exp.Create,
#         exp.Alter,
#         exp.TruncateTable,
#         exp.Merge,
#         exp.Command,
#         exp.Execute,
#         exp.Copy,
#         exp.Attach,
#         exp.Grant,
#         exp.Revoke,
#         exp.Transaction,
#         exp.Set,
#         exp.Use,
#         exp.Describe,
#         exp.Show,
#     )


# def validate_read_only_sql(sql: str) -> str:
#     """
#     Parse SQL with SQLGlot and ensure a single read-only statement (no DML/DDL/session).

#     Returns stripped SQL. Raises SQLValidationError on failure.
#     """
#     if not _validation_enabled():
#         _vprint("[sqlglot] validation disabled (SQLGLOT_VALIDATE=false); skipping checks.")
#         return sql.strip()

#     if sqlglot is None or exp is None:
#         _vprint("[sqlglot] package missing -- validation cannot run.")
#         raise SQLValidationError(
#             "sqlglot is not installed. Install with: pip install sqlglot"
#         )

#     text = sql.strip()
#     if not text:
#         raise SQLValidationError("Empty SQL.")

#     dialect = _dialect()
#     ver = getattr(sqlglot, "__version__", "?")
#     _vprint(
#         f"[sqlglot] sqlglot {ver} -- parse (dialect={dialect}), "
#         "single-statement + read-only AST checks..."
#     )

#     try:
#         statements = sqlglot.parse(text, dialect=dialect)
#     except ParseError as e:
#         _vprint(f"[sqlglot] PARSE FAILED: {e}")
#         raise SQLValidationError(f"SQL parse error: {e}") from e

#     if not statements:
#         _vprint("[sqlglot] PARSE FAILED: empty statement list")
#         raise SQLValidationError("No SQL could be parsed.")
#     if len(statements) > 1:
#         _vprint(f"[sqlglot] REJECTED: {len(statements)} statements (only one allowed)")
#         raise SQLValidationError("Multiple SQL statements are not allowed.")

#     tree = statements[0]
#     _vprint(f"[sqlglot] parsed root: {type(tree).__name__}")
#     forbidden = _forbidden_expression_types()

#     for node in tree.walk():
#         if isinstance(node, forbidden):
#             _vprint(f"[sqlglot] REJECTED: disallowed node {type(node).__name__}")
#             raise SQLValidationError(f"Disallowed SQL operation: {type(node).__name__}")

#     if list(tree.find_all(exp.Lock)):
#         _vprint("[sqlglot] REJECTED: FOR UPDATE / lock clause")
#         raise SQLValidationError("Row-level locking (e.g. FOR UPDATE) is not allowed.")

#     root = tree
#     while isinstance(root, exp.Subquery):
#         root = root.this

#     allowed_root = (exp.Select, exp.Union)
#     if not isinstance(root, allowed_root):
#         _vprint(f"[sqlglot] REJECTED: root after unwrap is {type(root).__name__} (need Select/Union)")
#         raise SQLValidationError(
#             f"Only read-only SELECT queries are allowed (got {type(tree).__name__})."
#         )

#     _vprint("[sqlglot] OK -- validation passed (read-only SELECT/UNION).")
#     return text

"""Validate generated SQL with SQLGlot (Postgres): parse, single statement, read-only.

Defence layers (in order):
  1. Hard keyword block  — rejects DELETE/DROP/INSERT etc. before any parsing.
                           EXPLAIN is now also blocked (was previously whitelisted).
  2. sqlglot parse       — rejects unparseable SQL.
  3. Single-statement    — rejects multi-statement payloads.
  4. AST walk            — rejects forbidden expression nodes (DML/DDL/session).
  5. Lock check          — rejects FOR UPDATE / row-level locking.
  6. Root type check     — final guard: root must be Select or Union.
  7. CTE depth limit     — rejects deeply nested WITH clauses (default max 5).
                           Controlled by SQLGLOT_MAX_CTE_DEPTH env var.

Governance improvements over v1
--------------------------------
- EXPLAIN removed from hard-block whitelist and added to _BLOCKED_KEYWORDS.
  EXPLAIN ANALYZE can be used to probe query plans and expose schema details
  even in read-only mode.
- CTE depth limit (Layer 7) prevents runaway recursive CTEs from consuming
  excessive DB resources. Max depth configurable via SQLGLOT_MAX_CTE_DEPTH
  (default 5).
"""

from __future__ import annotations

import os
import re
import sys
from typing import Any, Tuple, Type

try:
    import sqlglot
    from sqlglot import exp
    from sqlglot.errors import ParseError, TokenError
except ImportError:  # pragma: no cover
    sqlglot = None  # type: ignore
    exp = None  # type: ignore
    ParseError = Exception  # type: ignore
    TokenError = Exception  # type: ignore


class SQLValidationError(RuntimeError):
    """Raised when SQL fails parse or safety checks."""


# ---------------------------------------------------------------------------
# Hard-blocked SQL keywords (Layer 1)
# ---------------------------------------------------------------------------

_BLOCKED_KEYWORDS: frozenset[str] = frozenset({
    "delete",
    "drop",
    "truncate",
    "insert",
    "update",
    "alter",
    "create",
    "replace",
    "grant",
    "revoke",
    "exec",
    "execute",
    "call",
    "merge",
    "attach",
    "detach",
    "vacuum",
    "reindex",
    "cluster",
    "copy",
    "import",
    "load",
    "savepoint",
    "rollback",
    "commit",
    "begin",
    "start",
    "lock",
    "unlock",
    "comment",
    "rename",
    # Governance fix v2: EXPLAIN blocked
    # EXPLAIN / EXPLAIN ANALYZE can expose query plans and schema internals.
    # Removing it from the whitelist (it was previously allowed via the
    # "select"/"with"/"explain" check in the old hard-block logic).
    "explain",
})


def _validation_enabled() -> bool:
    flag = (os.getenv("SQLGLOT_VALIDATE") or os.getenv("sqlglot_validate") or "true").lower()
    return flag not in ("0", "false", "no", "off")


def _dialect() -> str:
    return (
        os.getenv("SQLGLOT_DIALECT") or os.getenv("sqlglot_dialect") or "postgres"
    ).strip() or "postgres"


def _verbose() -> bool:
    """Validation steps print to stderr when True (default: on). SQLGLOT_VERBOSE=0 to silence."""
    raw = os.getenv("SQLGLOT_VERBOSE") or os.getenv("sqlglot_verbose")
    if raw is None or not str(raw).strip():
        return True
    s = str(raw).strip().lower()
    if s in ("0", "false", "no", "off"):
        return False
    return s in ("1", "true", "yes", "on", "debug")


def validation_verbose_enabled() -> bool:
    """True when sqlglot validation logs go to stderr (see SQLGLOT_VERBOSE)."""
    return _verbose()


def _vprint(msg: str) -> None:
    if _verbose():
        print(msg, file=sys.stderr)


def _max_cte_depth() -> int:
    """Maximum allowed WITH clause nesting depth. Controlled by SQLGLOT_MAX_CTE_DEPTH (default 5)."""
    raw = os.getenv("SQLGLOT_MAX_CTE_DEPTH", "5").strip()
    try:
        v = int(raw) if raw else 5
        return max(1, v)
    except ValueError:
        return 5


def _forbidden_expression_types() -> Tuple[Type, ...]:
    assert exp is not None
    return (
        exp.Insert,
        exp.Update,
        exp.Delete,
        exp.Drop,
        exp.Create,
        exp.Alter,
        exp.TruncateTable,
        exp.Merge,
        exp.Command,
        exp.Execute,
        exp.Copy,
        exp.Attach,
        exp.Grant,
        exp.Revoke,
        exp.Transaction,
        exp.Set,
        exp.Use,
        exp.Describe,
        exp.Show,
    )


# ---------------------------------------------------------------------------
# Layer 1: Hard keyword block
# ---------------------------------------------------------------------------

def _strip_sql_comments(sql: str) -> str:
    """Remove -- and /* */ comments for lightweight structural checks."""
    s = re.sub(r"--[^\n]*", "", sql)
    s = re.sub(r"/\*.*?\*/", "", s, flags=re.DOTALL)
    return s


def _skip_sql_single_quoted(s: str, start: int) -> int:
    """``start`` points at opening ``'``. Return index after closing quote."""
    i = start + 1
    n = len(s)
    while i < n:
        if s[i] == "'":
            if i + 1 < n and s[i + 1] == "'":
                i += 2
                continue
            return i + 1
        i += 1
    return n


def _skip_sql_double_quoted(s: str, start: int) -> int:
    """``start`` points at opening ``\"``. Return index after closing quote."""
    i = start + 1
    n = len(s)
    while i < n:
        if s[i] == '"':
            if i + 1 < n and s[i + 1] == '"':
                i += 2
                continue
            return i + 1
        i += 1
    return n


def _is_select_keyword_at(s: str, i: int) -> bool:
    if i + 6 > len(s) or s[i : i + 6].upper() != "SELECT":
        return False
    if i > 0 and (s[i - 1].isalnum() or s[i - 1] == "_" or s[i - 1] == '"'):
        return False
    j = i + 6
    if j < len(s) and (s[j].isalnum() or s[j] == "_"):
        return False
    return True


def _last_top_level_select_has_from(core: str) -> bool:
    """True if the last SELECT at paren depth 0 is followed by a FROM (outer query).

    Catches LLM output truncated mid--SELECT list (WITH ... SELECT a, b, c with no FROM).
    Skips string/identifier literals so parens inside quotes do not affect depth.
    """
    n = len(core)
    depth = 0
    last_sel: int | None = None
    i = 0
    while i < n:
        c = core[i]
        if c == "'":
            i = _skip_sql_single_quoted(core, i)
            continue
        if c == '"':
            i = _skip_sql_double_quoted(core, i)
            continue
        if c == "(":
            depth += 1
            i += 1
            continue
        if c == ")":
            depth = max(0, depth - 1)
            i += 1
            continue
        if depth == 0 and _is_select_keyword_at(core, i):
            last_sel = i
            i += 6
            continue
        i += 1
    if last_sel is None:
        return True
    tail = core[last_sel:]
    return bool(re.search(r"\bFROM\b", tail, re.IGNORECASE))


def _incomplete_sql_guard(sql: str) -> None:
    """Reject obviously truncated or unbalanced SQL before parse/execution.

    Catches common LLM cut-offs (trailing comma, unclosed paren) that might
    still parse incorrectly or fail obscurely at runtime.
    """
    stripped = sql.strip().rstrip(";").strip()
    if not stripped:
        raise SQLValidationError("Empty SQL.")

    core = _strip_sql_comments(stripped).strip()
    if not core:
        raise SQLValidationError("SQL contains only comments.")

    # Trailing comma (almost always incomplete SELECT list / GROUP BY)
    if re.search(r",\s*$", core, flags=re.IGNORECASE):
        _vprint("[sqlglot] REJECTED: SQL ends with a trailing comma (likely incomplete).")
        raise SQLValidationError(
            "SQL appears incomplete: trailing comma at end of statement. "
            "Regenerate a complete query."
        )

    # Naive paren balance after removing comments (strings may contain '(' — rare false positive)
    depth = 0
    for ch in core:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                _vprint("[sqlglot] REJECTED: unmatched closing parenthesis.")
                raise SQLValidationError(
                    "SQL appears malformed: unmatched ')' — check parentheses."
                )
    if depth != 0:
        _vprint("[sqlglot] REJECTED: unclosed '(' — likely incomplete SQL.")
        raise SQLValidationError(
            "SQL appears incomplete: unclosed parenthesis. "
            "Regenerate a complete query."
        )

    # Trailing incomplete clause starters (LLM stopped mid-keyword)
    tail = core.split()[-1].lower() if core.split() else ""
    incomplete_endings = frozenset({
        "select", "from", "where", "and", "or", "join", "inner", "left", "right",
        "full", "on", "group", "by", "having", "order", "limit", "offset", "union",
        "with", "as", "case", "when", "then", "else",
    })
    if tail in incomplete_endings:
        _vprint(f"[sqlglot] REJECTED: SQL ends with incomplete token '{tail}'.")
        raise SQLValidationError(
            f"SQL appears incomplete: statement ends with '{tail}'. "
            "Regenerate a complete query."
        )

    if not _last_top_level_select_has_from(core):
        _vprint("[sqlglot] REJECTED: outer SELECT has no FROM (likely truncated output).")
        raise SQLValidationError(
            "SQL appears incomplete: the final SELECT has no FROM clause — often caused by "
            "the model hitting max output length on long multi-CTE queries. "
            "Split the question into smaller steps or raise TEXT_TO_SQL_MAX_TOKENS in the environment."
        )


def _postgres_interval_guard(sql: str) -> None:
    """Postgres does not support INTERVAL '... quarter' — use INTERVAL '3 months' (or date_trunc)."""
    t = sql.strip()
    if re.search(r"INTERVAL\s+['\"]1\s+quarter['\"]", t, re.IGNORECASE):
        _vprint("[sqlglot] REJECTED: INTERVAL '1 quarter' is invalid in Postgres.")
        raise SQLValidationError(
            "Postgres does not support INTERVAL '1 quarter'. Use INTERVAL '3 months', or "
            "date_trunc('quarter', ...) with explicit bounds."
        )
    if re.search(r"INTERVAL\s+['\"]\d+\s+quarters?['\"]", t, re.IGNORECASE):
        _vprint("[sqlglot] REJECTED: INTERVAL 'N quarter(s)' is invalid in Postgres.")
        raise SQLValidationError(
            "Postgres does not support quarter units in INTERVAL literals. "
            "Use months (e.g. 3 months per quarter) or date_trunc('quarter', ...)."
        )


# Metric columns: comparing to arbitrary string literals causes type errors at runtime.
_METRIC_COLS = "reach|frequency|call_attainment|no_of_calls_tot|no_of_calls|email_sent|email_open"
_NUMERIC_METRIC_PATTERN = re.compile(
    rf"(?i)(?P<col>\"(?:{_METRIC_COLS})\"|\b(?:{_METRIC_COLS})\b)"
    rf"\s*(?:=|<>|!=|<|>|<=|>=)\s*(?:E)?'(?P<lit>[^']*)'"
)
# Reversed: WHERE 'high' < reach (same type bug, forward-only regex missed it)
_NUMERIC_METRIC_PATTERN_REV = re.compile(
    rf"(?i)(?:E)?'(?P<lit>[^']*)'\s*(?:=|<>|!=|<|>|<=|>=)\s*"
    rf"(?P<col>\"(?:{_METRIC_COLS})\"|\b(?:{_METRIC_COLS})\b)"
)

_ASCII_QUOTE_TRANS = str.maketrans(
    {
        "\u201c": '"',
        "\u201d": '"',
        "\u2018": "'",
        "\u2019": "'",
        "\u00a0": " ",
    }
)


def _normalize_for_type_guard(sql: str) -> str:
    """Map curly quotes to ASCII so patterns match LLM / editor output."""
    return _strip_sql_comments(sql).translate(_ASCII_QUOTE_TRANS)


def _group_by_column_names_lower(select: exp.Select) -> set[str]:
    """Lowercase column names appearing in GROUP BY (bare columns only)."""
    group = select.args.get("group")
    if not group:
        return set()
    names: set[str] = set()
    for expr in group.expressions:
        e = expr
        while isinstance(e, exp.Alias):
            e = e.this
        if isinstance(e, exp.Column):
            names.add(e.name.lower())
    return names


def _group_by_region_district_label_guard(tree: exp.Expression) -> None:
    """User-facing aggregates by region/district must include *_name with *_id (matches prompt rules)."""
    for sel in tree.find_all(exp.Select):
        if isinstance(getattr(sel, "parent", None), exp.CTE):
            continue
        g = _group_by_column_names_lower(sel)
        if not g:
            continue
        if "takeda_region_id" in g and "takeda_region_name" not in g:
            _vprint("[sqlglot] REJECTED: GROUP BY takeda_region_id without takeda_region_name")
            raise SQLValidationError(
                "When grouping by region, include takeda_region_name alongside takeda_region_id "
                "in both SELECT and GROUP BY."
            )
        if "takeda_district_id" in g and "takeda_district_name" not in g:
            _vprint("[sqlglot] REJECTED: GROUP BY takeda_district_id without takeda_district_name")
            raise SQLValidationError(
                "When grouping by district, include takeda_district_name alongside takeda_district_id "
                "in both SELECT and GROUP BY."
            )


def _numeric_metric_string_compare_guard(sql: str) -> None:
    """Reject comparisons like reach > 'high' or 'high' < reach (numeric vs non-numeric string)."""
    core = _normalize_for_type_guard(sql)
    for pattern in (_NUMERIC_METRIC_PATTERN, _NUMERIC_METRIC_PATTERN_REV):
        for m in pattern.finditer(core):
            lit = (m.group("lit") or "").strip()
            if re.fullmatch(r"-?\d+(\.\d+)?", lit):
                continue
            col = m.group("col").strip()
            _vprint(
                f"[sqlglot] REJECTED: metric column compared to non-numeric string ({col} ... '{lit}')."
            )
            raise SQLValidationError(
                f"Invalid comparison: `{col}` is numeric — do not compare to string literal '{lit}'. "
                "Use numeric thresholds (e.g. reach > 0, call_attainment >= 80) or COALESCE(...,0)."
            )


def _hard_block_check(sql: str) -> None:
    """Layer 1: Reject blocked SQL keywords before any parsing.

    Fastest and most reliable defence — catches DELETE, DROP, TRUNCATE,
    EXPLAIN etc. even if sqlglot's AST walk has a version-specific bug.

    Raises SQLValidationError if the first meaningful token is blocked.
    """
    stripped = sql.strip()
    if not stripped:
        raise SQLValidationError("Empty SQL.")

    # Remove single-line comments
    cleaned = re.sub(r"--[^\n]*", "", stripped)
    # Remove block comments
    cleaned = re.sub(r"/\*.*?\*/", "", cleaned, flags=re.DOTALL)
    cleaned = cleaned.strip()

    if not cleaned:
        raise SQLValidationError("SQL contains only comments.")

    first_word = cleaned.split()[0].lower().rstrip(";")

    if first_word in _BLOCKED_KEYWORDS:
        _vprint(
            f"[sqlglot] HARD BLOCK: '{first_word.upper()}' is not allowed. "
            "Only SELECT/WITH queries are permitted."
        )
        raise SQLValidationError(
            f"Blocked SQL operation: '{first_word.upper()}' is not allowed. "
            "Only read-only SELECT or WITH queries are permitted."
        )

    # Only SELECT and WITH are permitted entry points
    if first_word not in ("select", "with"):
        _vprint(
            f"[sqlglot] HARD BLOCK: SQL must begin with SELECT or WITH. "
            f"Got '{first_word.upper()}'."
        )
        raise SQLValidationError(
            f"SQL must begin with SELECT or WITH (got '{first_word.upper()}'). "
            "Only read-only queries are permitted."
        )


# ---------------------------------------------------------------------------
# Layer 7: CTE depth check (new in v2)
# ---------------------------------------------------------------------------

def _cte_depth_check(tree: Any) -> None:
    """Layer 7: Reject WITH clauses nested beyond SQLGLOT_MAX_CTE_DEPTH.

    Deep CTE nesting can cause runaway query plans or be used to obfuscate
    malicious logic (e.g. recursive CTEs for data exfiltration or DoS).
    The depth limit is a governance control independent of Postgres limits.

    Default max depth: 5 (override with SQLGLOT_MAX_CTE_DEPTH env var).

    Raises SQLValidationError if nesting depth exceeds the configured maximum.
    """
    max_depth = _max_cte_depth()

    def _max_depth_under(node: Any, current_depth: int) -> int:
        """Return the deepest WITH nesting level reachable from node."""
        result = current_depth
        for child in node.walk():
            if child is node:
                continue
            if isinstance(child, exp.With):
                result = max(result, _max_depth_under(child, current_depth + 1))
        return result

    actual_depth = 0
    for node in tree.walk():
        if isinstance(node, exp.With):
            actual_depth = max(actual_depth, _max_depth_under(node, 1))

    if actual_depth > max_depth:
        _vprint(
            f"[sqlglot] REJECTED: CTE nesting depth {actual_depth} "
            f"exceeds limit {max_depth} (SQLGLOT_MAX_CTE_DEPTH)"
        )
        raise SQLValidationError(
            f"CTE nesting depth {actual_depth} exceeds the allowed maximum of {max_depth}. "
            "Simplify the query or increase SQLGLOT_MAX_CTE_DEPTH."
        )

    if actual_depth > 0:
        _vprint(
            f"[sqlglot] CTE depth check: depth={actual_depth}, limit={max_depth} — OK"
        )


# ---------------------------------------------------------------------------
# Main validation entry point
# ---------------------------------------------------------------------------

def validate_read_only_sql(sql: str) -> str:
    """Parse SQL with SQLGlot and ensure a single read-only statement.

    Defence layers applied in order:
      1. Hard keyword block  (fastest — no parsing needed; EXPLAIN now blocked)
      1b. Incomplete SQL guard (trailing comma, unbalanced parens, dangling keywords,
          outer SELECT missing FROM — catches truncated LLM output)
      1c. Postgres interval guard (reject INTERVAL 'N quarter'); numeric metric vs string literal
      2. sqlglot parse
      3. Single-statement check
      3b. GROUP BY takeda_region_id / takeda_district_id must include matching *_name
      4. AST walk for forbidden nodes
      5. FOR UPDATE / row-level lock check
      6. Root type check (Select or Union only)
      7. CTE depth limit (prevents runaway recursive CTEs)

    Returns stripped SQL on success.
    Raises SQLValidationError on any failure.
    """
    if not _validation_enabled():
        _vprint("[sqlglot] validation disabled (SQLGLOT_VALIDATE=false); skipping checks.")
        return sql.strip()

    # ── Layer 1: Hard keyword block ────────────────────────────────────────
    _hard_block_check(sql)

    # ── Layer 1b: Obvious truncation / imbalance (before sqlglot) ───────────
    _incomplete_sql_guard(sql)

    # ── Layer 1c: Postgres interval + numeric vs string heuristics ───────────
    _postgres_interval_guard(sql)
    _numeric_metric_string_compare_guard(sql)

    # ── Layers 2–7: sqlglot AST validation ────────────────────────────────
    if sqlglot is None or exp is None:
        _vprint("[sqlglot] package missing -- validation cannot run.")
        raise SQLValidationError(
            "sqlglot is not installed. Install with: pip install sqlglot"
        )

    text = sql.strip()
    dialect = _dialect()
    ver = getattr(sqlglot, "__version__", "?")
    _vprint(
        f"[sqlglot] sqlglot {ver} -- parse (dialect={dialect}), "
        "single-statement + read-only AST checks..."
    )

    # Layer 2: Parse (TokenError = bad quotes / tokenizer — LLM output often breaks here)
    try:
        statements = sqlglot.parse(text, dialect=dialect)
    except TokenError as e:
        _vprint(f"[sqlglot] TOKENIZE FAILED: {e}")
        raise SQLValidationError(
            "SQL tokenizer error (often mismatched ' or \" in string literals or identifiers). "
            f"Details: {e}"
        ) from e
    except ParseError as e:
        _vprint(f"[sqlglot] PARSE FAILED: {e}")
        raise SQLValidationError(f"SQL parse error: {e}") from e

    if not statements:
        _vprint("[sqlglot] PARSE FAILED: empty statement list")
        raise SQLValidationError("No SQL could be parsed.")

    # Layer 3: Single statement only
    if len(statements) > 1:
        _vprint(f"[sqlglot] REJECTED: {len(statements)} statements (only one allowed)")
        raise SQLValidationError(
            f"Multiple SQL statements are not allowed. "
            f"Got {len(statements)} statements — submit one SELECT at a time."
        )

    tree = statements[0]
    _vprint(f"[sqlglot] parsed root: {type(tree).__name__}")

    # Layer 3b: Region / district labels in GROUP BY (user-facing breakdowns)
    _group_by_region_district_label_guard(tree)

    # Layer 4: AST walk — forbidden expression types
    forbidden = _forbidden_expression_types()
    for node in tree.walk():
        if isinstance(node, forbidden):
            _vprint(f"[sqlglot] REJECTED: disallowed node {type(node).__name__}")
            raise SQLValidationError(
                f"Disallowed SQL operation detected: {type(node).__name__}. "
                "Only read-only SELECT queries are permitted."
            )

    # Layer 5: FOR UPDATE / row-level locking
    if list(tree.find_all(exp.Lock)):
        _vprint("[sqlglot] REJECTED: FOR UPDATE / lock clause")
        raise SQLValidationError(
            "Row-level locking (e.g. FOR UPDATE) is not allowed in read-only mode."
        )

    # Layer 6: Root type must be Select or Union
    root = tree
    while isinstance(root, exp.Subquery):
        root = root.this

    allowed_root = (exp.Select, exp.Union)
    if not isinstance(root, allowed_root):
        _vprint(
            f"[sqlglot] REJECTED: root after unwrap is {type(root).__name__} "
            "(need Select/Union)"
        )
        raise SQLValidationError(
            f"Only read-only SELECT queries are allowed (got {type(tree).__name__}). "
            "Ensure your query starts with SELECT or WITH."
        )

    # Layer 7: CTE depth limit
    _cte_depth_check(tree)

    _vprint("[sqlglot] OK -- validation passed (read-only SELECT/UNION).")
    return text
