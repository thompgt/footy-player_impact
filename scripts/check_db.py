"""Smoke-test the Supabase connection and report on the `elo` table.

Run with ``python -m scripts.check_db`` from the project root.

Replaces the connectivity spike that used to live in
`src/etl/loaders/database.py` and executed on import.
"""

from __future__ import annotations

from src.utils.db import MissingCredentialsError, get_connection


def main() -> int:
    """Print row count and date range of the `elo` table.

    Returns:
        Process exit code: 0 on success, 1 on failure.
    """
    try:
        with get_connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM elo;")
            (row_count,) = cur.fetchone()
            print(f"Connected. elo rows: {row_count:,}")

            cur.execute(
                """
                SELECT column_name, data_type
                FROM information_schema.columns
                WHERE table_name = 'elo'
                ORDER BY ordinal_position;
                """
            )
            print("elo columns:")
            for name, dtype in cur.fetchall():
                print(f"  {name}: {dtype}")
    except MissingCredentialsError as exc:
        print(f"Configuration error: {exc}")
        return 1
    except Exception as exc:  # noqa: BLE001 - top-level script boundary
        print(f"Failed to query Postgres: {exc}")
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
