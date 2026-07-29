"""Postgres/Supabase connectivity.

Replaces the `src/etl/loaders/database.py` spike, which ran a query at import
time and read the wrong environment variable: it asked for ``dbname`` while
`.env` defines ``database``, so `psycopg2` silently fell back to defaulting the
database name to the username.

Supabase hosts the `elo` reference table only. Everything else lives in DuckDB
(see `src.utils.paths.WAREHOUSE_PATH`).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

import psycopg2
from dotenv import load_dotenv

if TYPE_CHECKING:  # pragma: no cover - import only needed for type checking
    from psycopg2.extensions import connection as PgConnection

load_dotenv()

# Keys as they appear in `.env` / `.env.example`. Lowercase is unusual for
# environment variables but matches the existing file, and changing it would
# silently break the teammate's local setup.
_REQUIRED_KEYS = ("host", "port", "database", "user", "password")


class MissingCredentialsError(RuntimeError):
    """Raised when required Postgres environment variables are absent."""


def connection_params() -> dict[str, str]:
    """Read Postgres connection parameters from the environment.

    Returns:
        Keyword arguments suitable for :func:`psycopg2.connect`.

    Raises:
        MissingCredentialsError: If any required key is unset or empty. Failing
            loudly here beats connecting to the wrong database, which is what
            the previous implementation did.
    """
    values = {key: os.getenv(key) for key in _REQUIRED_KEYS}
    missing = [key for key, value in values.items() if not value]
    if missing:
        raise MissingCredentialsError(
            f"Missing Postgres credentials in environment: {', '.join(missing)}. "
            "Copy .env.example to .env and fill it in."
        )

    return {
        "host": values["host"],
        "port": values["port"],
        "dbname": values["database"],  # psycopg2 calls it dbname; .env calls it database
        "user": values["user"],
        "password": values["password"],
    }


@contextmanager
def get_connection() -> Iterator[PgConnection]:
    """Open a Postgres connection, closing it on exit.

    Yields:
        An open `psycopg2` connection.

    Raises:
        MissingCredentialsError: If credentials are absent.
        psycopg2.Error: If the connection itself fails. Deliberately not caught
            so callers see the real failure rather than a printed message.

    Example:
        >>> with get_connection() as conn:  # doctest: +SKIP
        ...     with conn.cursor() as cur:
        ...         cur.execute("SELECT count(*) FROM elo;")
        ...         print(cur.fetchone())
    """
    conn = psycopg2.connect(**connection_params())
    try:
        yield conn
    finally:
        conn.close()
