"""Schema introspection utilities for Postgres (takeda_new_db)."""

from __future__ import annotations

import os
from typing import Dict, FrozenSet, List, Set

from postgres_runner import run_query


# ---------------------------------------------------------------------------
# NOTE: All Sofie star-schema references (sofie_act_fact, sofie_territory,
# sofie_calendar, sofie_hcp, sofie_product) have been removed.
# This file now targets takeda_new_db — public schema with two tables:
#   - rep_activity       (PK: takeda_customer_id)
#   - hcp_call_plan      (PK: id, FK: tak_cust_id → rep_activity.takeda_customer_id)
# ---------------------------------------------------------------------------

# Physical table base names for takeda_new_db (used for capability checks).
TAKEDA_TABLE_BASES: FrozenSet[str] = frozenset({"rep_activity", "hcp_call_plan"})


def quote_ident(name: str) -> str:
    if not name:
        return name
    if any(c.isupper() for c in name) or any(c in " -" for c in name):
        return f'"{name}"'
    return name


# ---------------------------------------------------------------------------
# Core metadata retrieval
# ---------------------------------------------------------------------------

def get_schema_metadata(schema: str | None = None) -> Dict[str, List[Dict[str, str]]]:
    """Return table -> columns metadata from information_schema.

    Args:
        schema: Postgres schema name (e.g. ``"public"``). When *None*, all
                non-system schemas are returned.
    """
    where_schema = (
        f"table_schema = '{schema}'"
        if schema
        else "table_schema NOT IN ('pg_catalog','information_schema')"
    )
    sql = f"""
    SELECT table_schema, table_name, column_name, data_type
    FROM information_schema.columns
    WHERE {where_schema}
    ORDER BY table_schema, table_name, ordinal_position;
    """
    rows = run_query(sql)

    tables: Dict[str, List[Dict[str, str]]] = {}
    for r in rows:
        full_table = (
            f"{r['table_schema']}.{r['table_name']}"
            if r.get("table_schema")
            else r["table_name"]
        )
        tables.setdefault(full_table, []).append(
            {"column": r["column_name"], "type": r["data_type"]}
        )
    return tables


def get_takeda_dsa_db_metadata() -> Dict[str, List[Dict[str, str]]]:
    """Column metadata for takeda_new_db.

    Reads the ``SDA_TAKEDA_DSA_SCHEMAS`` env-var (default: ``public``) to
    determine which Postgres schemas to introspect. Override with a
    comma-separated list (e.g. ``public,staging``) if you run a multi-schema
    migration variant.

    ERD tables (as of 2026-03-23): ``rep_activity``, ``hcp_call_plan``.
    """
    raw = (os.getenv("SDA_TAKEDA_DSA_SCHEMAS") or "public").strip()
    schemas = [s.strip() for s in raw.split(",") if s.strip()]
    if not schemas:
        return get_schema_metadata(None)
    safe = [s.replace("'", "''") for s in schemas]
    in_list = ", ".join(f"'{s}'" for s in safe)
    sql = f"""
    SELECT table_schema, table_name, column_name, data_type
    FROM information_schema.columns
    WHERE table_schema IN ({in_list})
    ORDER BY table_schema, table_name, ordinal_position;
    """
    rows = run_query(sql)
    tables: Dict[str, List[Dict[str, str]]] = {}
    for r in rows:
        full_table = f"{r['table_schema']}.{r['table_name']}"
        tables.setdefault(full_table, []).append(
            {"column": r["column_name"], "type": r["data_type"]}
        )
    return tables


# ---------------------------------------------------------------------------
# Capability / existence checks
# ---------------------------------------------------------------------------

def physical_table_bases(schema: str | None = None) -> Set[str]:
    """Lowercase ``table_name`` only (no schema qualifier) for capability checks."""
    return {k.split(".", 1)[-1].lower() for k in get_schema_metadata(schema).keys()}


def database_has_physical_table(schema: str | None, table_base: str) -> bool:
    """Return True if *table_base* exists in the given schema (or any non-system schema)."""
    return table_base.lower() in physical_table_bases(schema)


def database_has_takeda_tables(schema: str | None = "public") -> bool:
    """Return True when **both** ERD tables are present and accessible."""
    present = physical_table_bases(schema)
    return TAKEDA_TABLE_BASES.issubset(present)


# ---------------------------------------------------------------------------
# Schema context builders (for prompt injection)
# ---------------------------------------------------------------------------

def build_schema_context_from_metadata(tables: Dict[str, List[Dict[str, str]]]) -> str:
    """Compact ``PHYSICAL_SCHEMA`` string; reuses metadata (no extra DB round trip)."""
    lines: List[str] = ["PHYSICAL_SCHEMA:"]
    for table, cols in tables.items():
        schema_name, table_name = table.split(".", 1) if "." in table else (None, table)
        tname = quote_ident(table_name)
        if schema_name:
            tname = f"{quote_ident(schema_name)}.{tname}"
        col_parts = [f"{quote_ident(c['column'])} ({c['type']})" for c in cols]
        lines.append(f"- {tname}: {', '.join(col_parts)}")
    return "\n".join(lines)


def build_schema_context(schema: str | None = None) -> str:
    """Build a compact schema context string with quoted identifiers."""
    return build_schema_context_from_metadata(get_schema_metadata(schema))


# ---------------------------------------------------------------------------
# FK / relationship retrieval
# ---------------------------------------------------------------------------

def get_fk_relationships(schema: str | None = None) -> List[Dict[str, str]]:
    """Return FK relationships as a list of dicts with fully-qualified column names.

    Each dict: ``{"left": "schema.table.column", "right": "schema.table.column"}``
    where *left* is the FK side and *right* is the referenced (PK) side.

    For takeda_new_db the live DB should return:
        left  = public.hcp_call_plan.tak_cust_id
        right = public.rep_activity.takeda_customer_id
    """
    where_schema = (
        f"tc.table_schema = '{schema}'"
        if schema
        else "tc.table_schema NOT IN ('pg_catalog','information_schema')"
    )
    sql = f"""
    SELECT
        tc.table_schema          AS table_schema,
        tc.table_name            AS table_name,
        kcu.column_name          AS column_name,
        ccu.table_schema         AS foreign_table_schema,
        ccu.table_name           AS foreign_table_name,
        ccu.column_name          AS foreign_column_name
    FROM information_schema.table_constraints tc
    JOIN information_schema.key_column_usage kcu
      ON tc.constraint_name = kcu.constraint_name
     AND tc.table_schema    = kcu.table_schema
    JOIN information_schema.constraint_column_usage ccu
      ON ccu.constraint_name = tc.constraint_name
     AND ccu.table_schema   = tc.table_schema
    WHERE tc.constraint_type = 'FOREIGN KEY'
      AND {where_schema}
    ORDER BY tc.table_schema, tc.table_name;
    """
    rows = run_query(sql)
    relationships: List[Dict[str, str]] = []
    for r in rows:
        left = f"{r['table_schema']}.{r['table_name']}.{r['column_name']}"
        right = (
            f"{r['foreign_table_schema']}.{r['foreign_table_name']}.{r['foreign_column_name']}"
        )
        relationships.append({"left": left, "right": right})
    return relationships


def filter_relationships_to_allowed_tables(
    relationships: List[Dict[str, str]],
    allowed_table_keys: Set[str],
) -> List[Dict[str, str]]:
    """Keep FK rows where **both** endpoints live in ``allowed_table_keys`` (``schema.table``)."""
    allowed = set(allowed_table_keys)
    out: List[Dict[str, str]] = []
    for r in relationships:
        left = r.get("left") or ""
        right = r.get("right") or ""
        if left.count(".") < 2 or right.count(".") < 2:
            continue
        lt = ".".join(left.split(".")[:2])
        rt = ".".join(right.split(".")[:2])
        if lt in allowed and rt in allowed:
            out.append(r)
    return out


# ---------------------------------------------------------------------------
# Prompt formatting helpers
# ---------------------------------------------------------------------------

def quote_fqn_column_ref(fqn: str) -> str:
    """Quote ``schema.table.column`` for SQL prompt text."""
    parts = fqn.split(".")
    if len(parts) == 3:
        return (
            f"{quote_ident(parts[0])}.{quote_ident(parts[1])}.{quote_ident(parts[2])}"
        )
    return fqn


def format_relationship_lines_for_prompt(relationships: List[Dict[str, str]]) -> str:
    """Format FK relationships as a ``RELATIONSHIPS:`` block for LLM prompt injection."""
    if not relationships:
        return ""
    lines = ["RELATIONSHIPS:"]
    for r in relationships:
        lines.append(
            f"- {quote_fqn_column_ref(r['left'])} = {quote_fqn_column_ref(r['right'])}"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Connection diagnostics (takeda_new_db aware)
# ---------------------------------------------------------------------------

def postgres_connection_table_diagnostic(limit: int = 40) -> str:
    """Human-readable diagnostic for troubleshooting missing takeda_new_db tables.

    Reports: live session info, visible user tables, and whether both ERD
    tables (``rep_activity``, ``hcp_call_plan``) are accessible.
    """
    lines: List[str] = []

    # 1. Session info
    try:
        sess = run_query(
            "SELECT current_database() AS db, current_user AS usr, "
            "inet_server_addr()::text AS server_addr, inet_server_port() AS server_port"
        )
        if sess:
            row = sess[0]
            lines.append(
                f"Live session: database={row.get('db')!r} user={row.get('usr')!r} "
                f"server={row.get('server_addr')}:{row.get('server_port')}"
            )
    except Exception as e:
        return f"Diagnostic: could not query session ({e})."

    # 2. Visible user tables
    try:
        r2 = run_query(
            f"""
            SELECT table_schema, table_name
            FROM information_schema.tables
            WHERE table_schema NOT IN ('pg_catalog', 'information_schema')
              AND table_type = 'BASE TABLE'
            ORDER BY table_schema, table_name
            LIMIT {int(limit)}
            """
        )
        if not r2:
            lines.append(
                "Visible user tables: **none** in information_schema — "
                "often wrong PGDATABASE, an empty database, or missing "
                "USAGE on schemas / SELECT on tables."
            )
        else:
            lines.append(f"Visible user tables (up to {limit}):")
            for row in r2:
                lines.append(f"  {row['table_schema']}.{row['table_name']}")
    except Exception as e:
        lines.append(f"Table listing failed: {e}")

    # 3. Takeda ERD table probe
    try:
        hit = run_query(
            """
            SELECT table_schema, table_name
            FROM information_schema.tables
            WHERE table_schema NOT IN ('pg_catalog', 'information_schema')
              AND table_name IN ('rep_activity', 'hcp_call_plan')
            ORDER BY 1, 2
            """
        )
        if hit:
            lines.append("Takeda ERD tables visible:")
            for row in hit:
                lines.append(f"  {row['table_schema']}.{row['table_name']}")
            found = {row["table_name"] for row in hit}
            missing = TAKEDA_TABLE_BASES - found
            if missing:
                lines.append(
                    f"  WARNING: missing ERD table(s): {', '.join(sorted(missing))}"
                )
        else:
            lines.append(
                "Takeda ERD tables (rep_activity, hcp_call_plan): "
                "**none** visible in information_schema for this user — "
                "check PGDATABASE=takeda_new_db, schema privileges, "
                "or run the migration script."
            )
    except Exception as e:
        lines.append(f"Takeda table probe failed: {e}")

    return "\n".join(lines)