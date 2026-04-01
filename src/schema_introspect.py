"""Schema introspection utilities for Postgres."""

from __future__ import annotations

from typing import Dict, List

from postgres_runner import run_query


def quote_ident(name: str) -> str:
    if not name:
        return name
    # Quote if any uppercase or non-standard chars
    if any(c.isupper() for c in name) or any(c in " -" for c in name):
        return f'"{name}"'
    return name


def get_schema_metadata(schema: str | None = None) -> Dict[str, List[Dict[str, str]]]:
    """Return table -> columns metadata from information_schema."""
    where_schema = (
        f"table_schema = '{schema}'" if schema else "table_schema NOT IN ('pg_catalog','information_schema')"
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
        full_table = f"{r['table_schema']}.{r['table_name']}" if r.get("table_schema") else r["table_name"]
        tables.setdefault(full_table, []).append(
            {"column": r["column_name"], "type": r["data_type"]}
        )
    return tables


def build_schema_context(schema: str | None = None) -> str:
    """Build a compact schema context string with quoted identifiers."""
    tables = get_schema_metadata(schema)
    lines: List[str] = ["PHYSICAL_SCHEMA:"]
    for table, cols in tables.items():
        schema_name, table_name = table.split(".", 1) if "." in table else (None, table)
        tname = quote_ident(table_name)
        if schema_name:
            tname = f"{quote_ident(schema_name)}.{tname}"
        col_parts = [f"{quote_ident(c['column'])} ({c['type']})" for c in cols]
        lines.append(f"- {tname}: {', '.join(col_parts)}")
    return "\n".join(lines)


def get_fk_relationships(schema: str | None = None) -> List[Dict[str, str]]:
    """Return FK relationships as list of dicts with fully qualified names."""
    where_schema = (
        f"tc.table_schema = '{schema}'"
        if schema
        else "tc.table_schema NOT IN ('pg_catalog','information_schema')"
    )
    sql = f"""
    SELECT
        tc.table_schema AS table_schema,
        tc.table_name AS table_name,
        kcu.column_name AS column_name,
        ccu.table_schema AS foreign_table_schema,
        ccu.table_name AS foreign_table_name,
        ccu.column_name AS foreign_column_name
    FROM information_schema.table_constraints tc
    JOIN information_schema.key_column_usage kcu
      ON tc.constraint_name = kcu.constraint_name
     AND tc.table_schema = kcu.table_schema
    JOIN information_schema.constraint_column_usage ccu
      ON ccu.constraint_name = tc.constraint_name
     AND ccu.table_schema = tc.table_schema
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
