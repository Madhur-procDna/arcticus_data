"""takeda_new_db schema definitions aligned with ERD.md (text-to-SQL grounding).

Database : takeda_new_db
Schema   : public  (override via SDA_TAKEDA_SCHEMA / PGSCHEMA)
Tables   : public.rep_activity   — call actuals, HCP engagement, territory hierarchy
           public.hcp_call_plan  — call-planning targets (multiple rows per HCP)
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List, Tuple


# ══════════════════════════════════════════════════════════════
# ERD path helpers
# ══════════════════════════════════════════════════════════════

def erd_markdown_path() -> Path:
    """Default: ``src/ERD.md``. Override with ``SDA_ERD_PATH`` or ``ERD_PATH``
    (absolute or relative to project root)."""
    override = (os.getenv("SDA_ERD_PATH") or os.getenv("ERD_PATH") or "").strip()
    if override:
        p = Path(override).expanduser()
        if not p.is_absolute():
            p = (Path(__file__).resolve().parent.parent / p).resolve()
        return p
    return Path(__file__).resolve().parent / "ERD.md"


def read_erd_markdown(max_chars: int | None = None) -> str:
    """Return ERD.md body for prompt appendix; empty string if missing."""
    p = erd_markdown_path()
    if not p.is_file() or p.stat().st_size == 0:
        return ""
    text = p.read_text(encoding="utf-8", errors="replace").strip()
    if max_chars is not None and len(text) > max_chars:
        return text[:max_chars] + "\n… [truncated]"
    return text


# ══════════════════════════════════════════════════════════════
# Environment / mode flags
# ══════════════════════════════════════════════════════════════

def takeda_only_mode() -> bool:
    """When True, schema index is built from ERD only (no information_schema scan).
    Env: SDA_TAKEDA_ONLY (default: true)."""
    return (os.getenv("SDA_TAKEDA_ONLY") or "true").lower() in ("1", "true", "yes", "on")


def _takeda_schema() -> str:
    """Postgres schema for takeda_new_db tables (default: public)."""
    for key in ("SDA_TAKEDA_SCHEMA", "PGSCHEMA", "pg_schema"):
        v = (os.getenv(key) or "").strip()
        if v:
            return v
    return "public"


# ══════════════════════════════════════════════════════════════
# Qualified table name helpers
# ══════════════════════════════════════════════════════════════

def takeda_qualified_table(table: str) -> str:
    """Return schema-qualified table name, e.g. ``public.rep_activity``.

    Uses SDA_TAKEDA_SCHEMA / PGSCHEMA env vars (default: public).
    """
    schema = _takeda_schema()
    return f'"{schema}"."{table}"'


def get_all_tables() -> List[str]:
    """Return all fully-qualified table names in takeda_new_db."""
    schema = _takeda_schema()
    return [
        f"{schema}.rep_activity",
        f"{schema}.hcp_call_plan",
    ]


# ══════════════════════════════════════════════════════════════
# Table docs — retrieval documents for embedding index
# ══════════════════════════════════════════════════════════════

def takeda_table_docs() -> List[Dict[str, str]]:
    """Retrieval documents for the FAISS embedding index (must match ERD.md)."""
    schema = _takeda_schema()
    rep    = f"{schema}.rep_activity"
    hcp    = f"{schema}.hcp_call_plan"

    return [
        # ── rep_activity ──────────────────────────────────────
        {
            "id":    rep,
            "table": rep,
            "text": (
                f"Table: {rep} — source of truth for HCP engagement, call actuals, "
                "attainment, reach, and territory hierarchy. "
                "Grain: ONE ROW PER rep x HCP x period x interaction_type. "

                # identity / HCP
                "takeda_customer_id (TEXT, HCP identifier, JOIN key to hcp_call_plan.tak_cust_id), "
                "cust_npi_id (TEXT, National Provider Identifier), "
                "cust_full_name (TEXT, HCP full name), "
                "cust_title (TEXT), "
                "hcp_decile (INT, 1–10), "
                "hcp_segment (TEXT, e.g. HIGH UC / HIGH CD / NON-ENTYVIO USER / LOW WRITER), "
                "indication_lean (TEXT, UC or CD or BALANCED), "
                "roa_preference (TEXT, route-of-administration preference), "
                "cust_specialty_code (TEXT, e.g. GAST INTM RGNR ONCO PEDI SURG), "
                "cust_specialty_desc (TEXT, e.g. GASTROENTEROLOGY INTERNAL MEDICINE), "
                "cust_address (TEXT), cust_city (TEXT), cust_state (TEXT), cust_zip_code (TEXT), "

                # territory hierarchy
                "takeda_territory_id (TEXT), takeda_territory_name (TEXT, e.g. NEW ORLEANS LA), "
                "takeda_district_id (TEXT, e.g. DS414), takeda_district_name (TEXT, e.g. SOUTH CENTRAL DELTA), "
                "takeda_region_id (TEXT, e.g. RS103), takeda_region_name (TEXT, e.g. WEST CENTRAL EAST SOUTH), "

                # rep
                "rep_id (TEXT), rep_name (TEXT), rep_team (TEXT), "

                # product
                "brand_name (TEXT, e.g. ENTYVIO), market_name (TEXT, e.g. INFLAMMATORY BOWEL DISEASE), "

                # planning
                "period_type (TEXT, CR6M or M1 or M2), "
                "target_flag (TEXT, Y or N), "
                "interaction_type (TEXT, 17 possible values e.g. F2F_CALL PRESCRIBER_CALL NON_PRESCRIBER_CALL), "
                "total_planned_calls (INT), initial_planned_calls (INT), "
                "call_plan_type_territory (TEXT, Non-planned or Planned or Target), "

                # call metrics — KEY RULES
                "no_of_calls (INT, actual face-to-face calls for this grain row), "
                "no_of_anc_calls (INT, ancillary/non-personal calls), "
                "no_of_calls_tot (INT, = no_of_calls + no_of_anc_calls per ERD — total calls), "
                "call_attainment (NUMERIC 5,2, attainment ratio), "
                "reach (INT), frequency (NUMERIC 5,2), hcp_reach (INT), target_hcps (INT), "
                "email_sent (INT), email_open (INT), email_clicked (INT), samples_distributed (INT), "

                # dates / time
                "last_called_by (TEXT), last_called_date (DATE), "
                "no_of_days_from_last_interaction (INT), "
                "refresh_date (DATE), period_start_date (DATE), period_end_date (DATE), "
                "active_days (INT), created_at (TIMESTAMPTZ DEFAULT NOW). "

                # aggregation rules
                "Total calls = SUM(no_of_calls_tot) or SUM(no_of_calls) + SUM(no_of_anc_calls). "
                "Time filters: use period_start_date / period_end_date / last_called_date — "
                "NO sofie_calendar, warehouse.*, or raw.* tables exist in takeda_new_db. "
                "Relative phrases (last year, YTD): anchor to MAX(COALESCE(period_end_date, period_start_date)). "
                "JOIN to hcp_call_plan on: takeda_customer_id = tak_cust_id."
            ),
        },

        # ── hcp_call_plan ─────────────────────────────────────
        {
            "id":    hcp,
            "table": hcp,
            "text": (
                f"Table: {hcp} — call-planning targets per HCP per territory slice. "
                "IMPORTANT: multiple rows per HCP (territory slices) — hcp_name is NOT unique. "
                "Grain: ONE ROW PER tak_cust_id x territory slice. "

                "tak_cust_id (TEXT, HCP identifier, JOIN key to rep_activity.takeda_customer_id), "
                "hcp_name (TEXT, display name — NOT unique; same name may have multiple tak_cust_id), "
                "territory_cd (TEXT, territory code), "
                "territory_name (TEXT, territory display name), "
                "priority (TEXT, Y or N — priority HCPs), "
                "tier (TEXT, may be NULL — use COALESCE or IS NOT NULL as needed), "
                "planned_calls (INT, may be NULL), "
                "created_at (TIMESTAMPTZ DEFAULT NOW). "

                # aggregation rules
                "HCP headcount = COUNT(DISTINCT tak_cust_id) — never COUNT(*) for HCP count. "
                "Duplicate name check: GROUP BY hcp_name HAVING COUNT(*) > 1 with "
                "COUNT(*) AS total_records, COUNT(DISTINCT tak_cust_id) AS unique_ids, ORDER BY total_records DESC. "
                "Priority HCPs: WHERE priority = 'Y'. "
                "JOIN to rep_activity on: tak_cust_id = takeda_customer_id. "
                "Aggregate rep_activity per HCP (CTE) BEFORE joining hcp_call_plan — "
                "never SUM(no_of_calls) on a raw rep_activity JOIN hcp_call_plan."
            ),
        },
    ]


# ══════════════════════════════════════════════════════════════
# Relationships — FK edges for SCHEMA_CONTEXT
# ══════════════════════════════════════════════════════════════

def takeda_relationships() -> List[Dict[str, str]]:
    """FK / join edges for SCHEMA_CONTEXT prompt block."""
    schema = _takeda_schema()
    rep    = f"{schema}.rep_activity"
    hcp    = f"{schema}.hcp_call_plan"

    return [
        {
            "left":      f"{rep}.takeda_customer_id",
            "right":     f"{hcp}.tak_cust_id",
            "join_type": "FK",
            "note": (
                "Join ONLY when plan fields (planned_calls, tier, priority) are needed alongside actuals. "
                "Always aggregate rep_activity into a CTE first, then join hcp_call_plan."
            ),
        },
    ]


# ══════════════════════════════════════════════════════════════
# Combined helper
# ══════════════════════════════════════════════════════════════

def takeda_docs_and_relationships() -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    """Return (table_docs, relationships) for schema index and prompt builder."""
    return takeda_table_docs(), takeda_relationships()