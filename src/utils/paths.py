"""Canonical filesystem locations for every layer of the pipeline.

Every module resolves paths through this file rather than building them ad hoc.
The previous `fetch_data.py` spike wrote CSVs into the current working directory,
which made output location depend on where you happened to run the script from.
"""

from pathlib import Path

# src/utils/paths.py -> src/utils -> src -> project root
PROJECT_ROOT = Path(__file__).resolve().parents[2]

DATA_DIR = PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
"""Immutable cache of upstream responses. Never deleted, never edited in place.

Re-fetching from FBref is slow and rate-limited, so this directory is the
reproducibility anchor for the whole pipeline.
"""

STAGING_DIR = DATA_DIR / "staging"
"""Typed, deduplicated parquet derived from RAW_DIR. Safe to delete and rebuild."""

WAREHOUSE_PATH = DATA_DIR / "warehouse.duckdb"
"""DuckDB analytical database. Safe to delete and rebuild from STAGING_DIR."""

DIST_DIR = PROJECT_ROOT / "dist"
"""Published dataset artefacts (parquet + csv) intended for downstream consumers."""

DOCS_DIR = PROJECT_ROOT / "docs"


def ensure_dirs() -> None:
    """Create every pipeline directory if it does not already exist.

    Safe to call repeatedly; existing directories are left untouched.
    """
    for directory in (RAW_DIR, STAGING_DIR, DIST_DIR, DOCS_DIR):
        directory.mkdir(parents=True, exist_ok=True)


def raw_path(endpoint: str, league: str, season: int) -> Path:
    """Build the canonical raw-layer parquet path for one fetched endpoint.

    Args:
        endpoint: Upstream endpoint name, e.g. ``"lineups"`` or ``"shooting"``.
        league: League code, e.g. ``"ENG1"`` for the Premier League.
        season: Season start year, e.g. ``2023`` for the 2023-24 season.

    Returns:
        Path to the parquet file for that (endpoint, league, season) triple.
    """
    return RAW_DIR / f"{endpoint}_{league}_{season}.parquet"
