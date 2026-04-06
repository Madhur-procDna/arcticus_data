# """Postgres fetcher: credentials from environment only (see .env)."""

# from __future__ import annotations

# import json
# import os
# from typing import Any, Dict, List, Tuple

# from env_loader import load_application_dotenv

# try:
#     import psycopg2
#     from psycopg2.extras import RealDictCursor
# except Exception as e:  # pragma: no cover - optional dependency
#     psycopg2 = None
#     RealDictCursor = None
#     _IMPORT_ERROR = e
# else:
#     _IMPORT_ERROR = None


# def _get_env_var(*keys: str) -> str | None:
#     for key in keys:
#         value = os.getenv(key)
#         if value:
#             return value
#     return None


# def _db_config() -> Dict[str, Any]:
#     load_application_dotenv()
#     host = _get_env_var("PGHOST", "pg_host")
#     dbname = _get_env_var("PGDATABASE", "pg_dbname")
#     user = _get_env_var("PGUSER", "pg_user")
#     password = _get_env_var("PGPASSWORD", "pg_password")
#     if not host or not dbname or not user or password is None or password == "":
#         raise RuntimeError(
#             "Postgres env missing. Set PGHOST, PGDATABASE, PGUSER, PGPASSWORD in .env "
#             "(optional PGPORT, default 5432)."
#         )
#     return {
#         "host": host,
#         "port": int(_get_env_var("PGPORT", "pg_port") or 5432),
#         "dbname": dbname,
#         "user": user,
#         "password": password,
#     }


# def _require_driver() -> None:
#     if psycopg2 is None:
#         raise RuntimeError(
#             "psycopg2 is not installed. Install it with: pip install psycopg2-binary"
#         ) from _IMPORT_ERROR


# def run_query(sql: str) -> List[Dict[str, Any]]:
#     """Execute SQL and return rows as list of dicts."""
#     _require_driver()
#     with psycopg2.connect(**_db_config()) as conn:
#         with conn.cursor(cursor_factory=RealDictCursor) as cur:
#             cur.execute(sql)
#             rows = cur.fetchall()
#             return [dict(r) for r in rows]


# def run_query_with_columns(sql: str) -> Tuple[List[str], List[Tuple[Any, ...]]]:
#     """Execute SQL and return (columns, rows) for table-like output."""
#     _require_driver()
#     with psycopg2.connect(**_db_config()) as conn:
#         with conn.cursor() as cur:
#             cur.execute(sql)
#             columns = [desc[0] for desc in cur.description]
#             rows = cur.fetchall()
#             return columns, rows


# def main() -> None:
#     sql = input("Enter SQL to run: ").strip()
#     if not sql:
#         raise SystemExit("No SQL provided.")

#     rows = run_query(sql)
#     print(json.dumps(rows, indent=2, default=str))


# if __name__ == "__main__":
#     main()


"""Postgres fetcher: credentials from environment only (see .env).

Governance & reliability improvements over v1
---------------------------------------------
1. connect_timeout   – psycopg2.connect() now passes connect_timeout (default 10s).
                       A hung DB will no longer block the pipeline indefinitely.
2. statement_timeout – SET LOCAL statement_timeout prevents runaway queries from
                       holding a connection open for minutes.
3. Row cap           – fetchmany(MAX_ROWS) replaces fetchall() to prevent OOM on
                       large result sets. Cap controlled by POSTGRES_MAX_ROWS env var
                       (default 5000).
4. Retry             – Transient OperationalError / InterfaceError (connection reset,
                       server restart) are retried with exponential backoff via
                       postgres_retry() from retry_utils.
5. Error handling    – run_query() now wraps execution in try/except and surfaces
                       clear RuntimeError messages instead of raw psycopg2 tracebacks.
6. Credential safety – _db_config() redacts the password in any __repr__ / log output
                       via a SafeConfig wrapper so it cannot leak into LangSmith traces.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, List, Tuple

from env_loader import load_application_dotenv
from retry_utils import postgres_retry

logger = logging.getLogger(__name__)

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor
except Exception as e:  # pragma: no cover - optional dependency
    psycopg2 = None  # type: ignore
    RealDictCursor = None  # type: ignore
    _IMPORT_ERROR = e
else:
    _IMPORT_ERROR = None


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DEFAULT_CONNECT_TIMEOUT = 10          # seconds — how long to wait for TCP connect
DEFAULT_STATEMENT_TIMEOUT_MS = 30000  # milliseconds — max query execution time (30s)
DEFAULT_MAX_ROWS = 5000               # hard cap on rows returned per query


def _env_int(key: str, default: int) -> int:
    raw = os.getenv(key, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _get_env_var(*keys: str) -> str | None:
    for key in keys:
        value = os.getenv(key)
        if value:
            return value
    return None


# ---------------------------------------------------------------------------
# Credential safety wrapper
# ---------------------------------------------------------------------------

class _SafeConfig(dict):
    """Dict subclass that redacts 'password' in repr/str so it never leaks
    into LangSmith trace payloads, log lines, or exception messages."""

    def __repr__(self) -> str:
        safe = {k: ("***" if k == "password" else v) for k, v in self.items()}
        return f"_SafeConfig({safe!r})"

    def __str__(self) -> str:
        return self.__repr__()


def _db_config() -> _SafeConfig:
    load_application_dotenv()
    host = _get_env_var("PGHOST", "pg_host", "POSTGRES_HOST")
    dbname = _get_env_var("PGDATABASE", "pg_dbname", "POSTGRES_DB")
    user = _get_env_var("PGUSER", "pg_user", "POSTGRES_USER")
    password = _get_env_var("PGPASSWORD", "pg_password", "POSTGRES_PASSWORD")

    missing: list[str] = []
    if not host or (isinstance(host, str) and not host.strip()):
        missing.append("PGHOST (or POSTGRES_HOST)")
    if not dbname or (isinstance(dbname, str) and not dbname.strip()):
        missing.append("PGDATABASE (or POSTGRES_DB)")
    if not user or (isinstance(user, str) and not user.strip()):
        missing.append("PGUSER (or POSTGRES_USER)")
    if password is None or (isinstance(password, str) and not password.strip()):
        missing.append("PGPASSWORD (or POSTGRES_PASSWORD)")
    if missing:
        raise RuntimeError(
            "Postgres env incomplete — empty or unset: "
            + ", ".join(missing)
            + ". Set them in DSA/src/.env (loaded before repo-root .env). "
            "Note: PGDATABASE must not be left blank after '='."
        )

    connect_timeout = _env_int("POSTGRES_CONNECT_TIMEOUT", DEFAULT_CONNECT_TIMEOUT)

    return _SafeConfig(
        host=host,
        port=int(_get_env_var("PGPORT", "pg_port") or 5432),
        dbname=dbname,
        user=user,
        password=password,
        connect_timeout=connect_timeout,
    )


def _require_driver() -> None:
    if psycopg2 is None:
        raise RuntimeError(
            "psycopg2 is not installed. Install it with: pip install psycopg2-binary"
        ) from _IMPORT_ERROR


# ---------------------------------------------------------------------------
# Core query runner (with retry)
# ---------------------------------------------------------------------------

@postgres_retry
def _execute_query(sql: str, max_rows: int) -> List[Dict[str, Any]]:
    """Inner function wrapped by postgres_retry for transient error handling.

    Kept separate from run_query() so the retry decorator only wraps the
    network/execution call, not the driver availability check or config load.
    """
    config = _db_config()
    statement_timeout_ms = _env_int(
        "POSTGRES_STATEMENT_TIMEOUT_MS", DEFAULT_STATEMENT_TIMEOUT_MS
    )

    with psycopg2.connect(**config) as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            # Postgres-side query timeout — independent of Python connect_timeout.
            cur.execute(f"SET LOCAL statement_timeout = {statement_timeout_ms};")
            cur.execute(sql)
            rows = cur.fetchmany(max_rows)
            if len(rows) == max_rows:
                logger.warning(
                    "[postgres_runner] Row cap reached (%d rows). "
                    "Results may be truncated. Increase POSTGRES_MAX_ROWS if needed.",
                    max_rows,
                )
            return [dict(r) for r in rows]


def run_query(sql: str) -> List[Dict[str, Any]]:
    """Execute a read-only SQL statement and return rows as list of dicts.

    Governance guarantees
    ---------------------
    - connect_timeout:    TCP connect times out after POSTGRES_CONNECT_TIMEOUT seconds (default 10).
    - statement_timeout:  Query execution capped at POSTGRES_STATEMENT_TIMEOUT_MS ms (default 30000).
    - row cap:            At most POSTGRES_MAX_ROWS rows returned (default 5000).
    - retry:              Transient OperationalError / InterfaceError retried with
                          exponential backoff (see retry_utils.postgres_retry).
    - error surfacing:    All psycopg2 exceptions caught and re-raised as RuntimeError
                          with human-readable messages; callers get consistent types.

    Args:
        sql: A validated read-only SQL statement (should have passed sql_validate).

    Returns:
        List of row dicts. May be empty. Capped at POSTGRES_MAX_ROWS.

    Raises:
        RuntimeError: On driver missing, config error, or DB execution failure.
    """
    _require_driver()
    max_rows = _env_int("POSTGRES_MAX_ROWS", DEFAULT_MAX_ROWS)

    try:
        return _execute_query(sql, max_rows)
    except RuntimeError:
        # Re-raise RuntimeErrors from _db_config() and _require_driver() as-is
        raise
    except psycopg2.ProgrammingError as exc:
        # Bad SQL syntax / unknown column — not retriable, surface clearly
        raise RuntimeError(
            f"Postgres query error (bad SQL): {exc}"
        ) from exc
    except psycopg2.DataError as exc:
        # Type mismatch, out-of-range — not retriable
        raise RuntimeError(f"Postgres data error: {exc}") from exc
    except psycopg2.extensions.QueryCanceledError as exc:
        # statement_timeout fired on Postgres side
        raise RuntimeError(
            f"Postgres query timed out after "
            f"{_env_int('POSTGRES_STATEMENT_TIMEOUT_MS', DEFAULT_STATEMENT_TIMEOUT_MS)}ms. "
            "Simplify the query or increase POSTGRES_STATEMENT_TIMEOUT_MS."
        ) from exc
    except Exception as exc:
        raise RuntimeError(f"Postgres execution failed: {exc}") from exc


# ---------------------------------------------------------------------------
# Table-output variant (used by CLI / non-pipeline callers)
# ---------------------------------------------------------------------------

@postgres_retry
def _execute_query_with_columns(
    sql: str, max_rows: int
) -> Tuple[List[str], List[Tuple[Any, ...]]]:
    config = _db_config()
    statement_timeout_ms = _env_int(
        "POSTGRES_STATEMENT_TIMEOUT_MS", DEFAULT_STATEMENT_TIMEOUT_MS
    )
    with psycopg2.connect(**config) as conn:
        with conn.cursor() as cur:
            cur.execute(f"SET LOCAL statement_timeout = {statement_timeout_ms};")
            cur.execute(sql)
            columns = [desc[0] for desc in cur.description]
            rows = cur.fetchmany(max_rows)
            return columns, list(rows)


def run_query_with_columns(sql: str) -> Tuple[List[str], List[Tuple[Any, ...]]]:
    """Execute SQL and return (columns, rows) for table-like output.

    Applies the same governance guarantees as run_query().
    """
    _require_driver()
    max_rows = _env_int("POSTGRES_MAX_ROWS", DEFAULT_MAX_ROWS)

    try:
        return _execute_query_with_columns(sql, max_rows)
    except RuntimeError:
        raise
    except psycopg2.ProgrammingError as exc:
        raise RuntimeError(f"Postgres query error (bad SQL): {exc}") from exc
    except psycopg2.DataError as exc:
        raise RuntimeError(f"Postgres data error: {exc}") from exc
    except psycopg2.extensions.QueryCanceledError as exc:
        raise RuntimeError(
            f"Postgres query timed out after "
            f"{_env_int('POSTGRES_STATEMENT_TIMEOUT_MS', DEFAULT_STATEMENT_TIMEOUT_MS)}ms."
        ) from exc
    except Exception as exc:
        raise RuntimeError(f"Postgres execution failed: {exc}") from exc


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> None:
    sql = input("Enter SQL to run: ").strip()
    if not sql:
        raise SystemExit("No SQL provided.")

    rows = run_query(sql)
    print(json.dumps(rows, indent=2, default=str))


if __name__ == "__main__":
    main()