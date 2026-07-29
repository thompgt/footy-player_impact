# Footy Player Impact

Quantifying football player impact beyond the box score — by estimating each player's
effect on their team's expected-goal difference while controlling for who else was on
the pitch, who the opponent was, and the state of the game.

The headline metric is **RAPM** (ridge-regularised adjusted plus-minus) computed on
**stint-level xG**. Descriptive on/off splits are published alongside it.

> **Status:** early development. The foundation (tooling, config, database access) is in
> place; the data pipeline and analytics are being built. See [TODO.md](TODO.md) for
> exactly what is and is not done. Nothing here produces numbers yet.

## The Problem

Traditional football stats fail to account for context. A goal against Manchester City
counts the same as one against a newly promoted side.

The obvious fix — comparing team results when a player starts versus when they don't —
has two problems that make raw on/off numbers unreliable:

1. **Tiny samples.** A regular starter misses ~3–6 league matches a season. Differentials
   built on that are mostly noise.
2. **Teammate confounding.** A player never appears alone. On/off credits them for the
   ten teammates who happened to share the pitch.

RAPM addresses both: it regresses stint-level xG difference on *every* player
simultaneously, so teammates are controlled for, and applies ridge shrinkage so
low-minute players are pulled toward average instead of topping the leaderboard on noise.

## Approach

**Stints** are intervals of a match during which the set of 22 on-pitch players is
constant — bounded by kickoff, each substitution, each red card, and full time. Every
shot's xG is assigned to the stint containing its minute.

RAPM then fits, over all stints:

```
xG_difference_per_96  ~  Σ (offensive & defensive player coefficients)
                       + home advantage
                       + opponent Elo differential
                       + score state
                       + red-card imbalance
```

as a duration-weighted sparse ridge regression. Each player gets an offensive and a
defensive coefficient in xG per 96 minutes, with credible intervals from a match-level
bootstrap and a reliability flag driven by minutes played.

Full detail — including known limitations — will live in `docs/methodology.md`.

## Tech Stack

| Component | Technology |
|-----------|------------|
| Language | Python 3.13 |
| Transform | Polars |
| Analytical warehouse | DuckDB (single file, no server) |
| Modelling | NumPy / SciPy sparse / scikit-learn |
| Reference DB | Supabase (PostgreSQL) — hosts the `elo` table only |
| Data fetch | FBref (mechanism under decision — see TODO.md) |
| Testing / lint | pytest, ruff |

**Not in scope for now:** Flask/FastAPI service, frontend, Docker, Azure. This is a data
product first — a reproducible pipeline and a published, documented dataset. A serving
layer can be built on top later.

## Data Sources

| Source | Purpose |
|--------|---------|
| [FBref](https://fbref.com/) | Lineups, timestamped match events (subs, cards, goals), per-shot xG with minute, per-player match stats |
| [Club Elo](http://clubelo.com/) | Team Elo ratings for opponent-strength control |

FBref is used because it is the only free source providing all three of starting XI,
timestamped substitutions, and per-shot xG with minutes — which is exactly what stint
reconstruction requires. FotMob (unofficial) and Understat were evaluated and dropped;
Understat in particular has no lineup data at all. See the Decisions Log in
[TODO.md](TODO.md).

## Scope

**Premier League, 2017-18 through the current season.** Multiple seasons are a
requirement, not a nice-to-have: RAPM needs volume to stabilise, and the out-of-sample
validation compares consecutive seasons. Expansion to the rest of the top-5 leagues
comes after the metric is validated.

## Architecture

```
FBref fetch  ──▶  data/raw/*.parquet       (immutable, cached, gitignored)
                       │
                       ▼
Staging (Polars) ─▶  data/staging/*.parquet  (typed, deduped, IDs resolved)
                       │
                       ▼
Warehouse ────────▶  data/warehouse.duckdb   (star schema + stint tables)
                       │
                       ▼
Analytics ────────▶  RAPM engine + descriptive on/off
                       │
                       ▼
Published ────────▶  dist/player_impact_*.parquet | .csv + data dictionary
```

Supabase sits to the side as the home of the `elo` reference table, read during the
staging step.

## Project Structure

```
footy-player_impact/
├── src/
│   ├── etl/
│   │   ├── scrapers/       # data fetching
│   │   ├── transformers/   # raw -> staging (Polars)
│   │   └── loaders/        # staging -> DuckDB
│   ├── analytics/          # stints, RAPM, on/off, validation
│   └── utils/              # paths, db  (implemented)
├── scripts/                # operational entry points
├── tests/                  # mirrors src/
├── data/                   # gitignored: raw / staging / warehouse.duckdb
├── dist/                   # gitignored: published dataset artefacts
├── docs/                   # methodology, data dictionary
├── .env.example
├── pyproject.toml          # pinned dependencies, ruff + pytest config
├── MASTER_PLAN.md
└── TODO.md
```

## Getting Started

Requires Python 3.13.

```bash
python -m venv .venv
.venv/Scripts/activate          # Windows;  source .venv/bin/activate on macOS/Linux
pip install -e ".[dev]"

cp .env.example .env            # then fill in the Supabase credentials
python -m scripts.check_db      # verifies connectivity and describes the elo table
```

Checks:

```bash
ruff check .
ruff format --check .
pytest
```

Tests run entirely against fixtures — no database or network access required.

## Contributing

Two-person team. See [TODO.md](TODO.md) for the roadmap, current status, and the
Decisions Log.

## License

TBD
