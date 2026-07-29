# TODO — Development Roadmap

> **Design philosophy:** Architect for the final vision from day one. No throwaway MVPs. The codebase at any point is a subset of the finished product. Interfaces, schemas, and function signatures account for all planned features — even those not yet implemented.

> Tasks are person-agnostic. Assign initials (e.g. `[GK]`, `[TM]`) once work is divided.
> Check off tasks as you go. Each phase builds on the previous one.

> **Plan revised.** The headline metric is now **RAPM on stint-level xG**, the data
> source is **FBref**, and the near-term product is a **published dataset** rather than
> an API + frontend. See the Decisions Log at the bottom for what changed and why.
> Deferred work is preserved below under "Deferred".

---

## Phase 0: Foundation & Setup ✅ complete
_Project skeleton, tooling, and validated database access._

- [x] Set up project directory structure (`src/`, `tests/`, `scripts/`, `docs/`)
- [x] `.gitignore` covering `data/`, `dist/`, `.env`, `__pycache__/`, `.venv/` at any depth
- [x] Python venv (3.13) with dependencies **pinned** in `pyproject.toml`
      — replaces the unpinned `requirements.txt`, which also named the wrong
      `dotenv` package and omitted the only dependency actually in use
- [x] Create `.env.example` with required variable names (no secrets)
- [x] `src/utils/db.py` — context-managed Postgres access, no import-time side
      effects. Fixes the `dbname` vs `database` env-var bug in the old
      `src/etl/loaders/database.py`, which silently connected to the wrong database
- [x] `src/utils/paths.py` — canonical pipeline paths, so output no longer depends
      on the current working directory
- [x] `scripts/check_db.py` connectivity smoke test
- [x] ruff (Google docstrings + type hints enforced) and pytest configured
- [x] GitHub Actions CI: `ruff check`, `ruff format --check`, `pytest`
- [x] README rewritten to describe what is actually true
- [ ] Confirm database choice with teammate (Supabase vs raw Postgres in Docker)
- [ ] Agree on Git branching strategy with teammate (feature branches off `main`)

### Learning Spikes
- [x] **Supabase spike:** connection working; `elo` table exists and is queryable
- [x] **Data source spike:** FotMob and Understat evaluated and rejected — see
      Decisions Log. Understat has no lineup data, which rules it out entirely
- [ ] **Club Elo spike:** confirm coverage and date granularity of the loaded `elo`
      table; document findings in `docs/data-sources.md`

---

## Phase 1: FBref Fetch Layer
_Cache-first, throttled fetching of everything stint reconstruction needs._

- [ ] **Decide fetch mechanism** — R `worldfootballR` vs Python `soccerdata`. Same
      source (FBref) either way; R is not currently installed on the dev machine
- [ ] Fetch per league-season: match list, **lineups** (starting XI + minutes),
      **match summary events** (subs, cards, goals with minute), **per-shot data**
      (xG + minute), advanced per-player match stats
- [ ] Cache-first: skip any match already present in `data/raw/`; re-runs are cheap
- [ ] Throttle (~3s/request) with backoff — FBref rate-limits aggressively and will block
- [ ] Write one parquet per (endpoint, league, season) into `data/raw/`
- [ ] Never delete `data/raw/` — it is the reproducibility anchor
- [ ] Backfill Premier League 2017-18 → current season
- [ ] Document endpoints, fields and gotchas in `docs/data-sources.md`

---

## Phase 2: Staging & Warehouse
_Raw parquet → typed staging → DuckDB star schema._

- [ ] Polars readers per raw endpoint: typed, deduplicated staging parquet
- [ ] **Identity resolution:** stable `player_id` / `team_id` from FBref URL slugs,
      **not** display names — names are inconsistent across endpoints and seasons
- [ ] `player_alias` table for name variants (needed for the Elo join)
- [ ] DuckDB schema: `dim_player`, `dim_team`, `dim_match`, `fact_player_match`,
      `fact_shot`, `fact_match_event`, `ref_elo`
- [ ] Idempotent loaders — re-running does not duplicate rows
- [ ] Document schema decisions in `docs/schema.md`
- [ ] Spot-check 5 known matches against FBref manually

---

## Phase 3: Stint Reconstruction ⭐ the core
_Intervals during which the set of 22 on-pitch players is constant._

- [ ] `src/analytics/stints.py`: boundaries at kickoff, each substitution, each red
      card, full time
- [ ] Handle unused subs, injury-time subs, <3 subs, red cards, 5-sub era (2020+)
- [ ] `fact_stint`: stint_id, match_id, start/end minute, duration, on-pitch player
      sets, score state, red-card imbalance
- [ ] `fact_stint_xg`: assign each shot's xG to its stint by minute
- [ ] **Fixture tests** on 4–5 real matches, including one red card and one 5-sub match
- [ ] **Minutes reconciliation:** derived per-player minutes match FBref's reported
      minutes for >99% of player-matches, within 1 minute. Investigate every outlier
- [ ] **Shot accounting:** `sum(fact_stint_xg.xg) == sum(fact_shot.xg)` per match, exactly

---

## Phase 4: Club Elo Join

- [ ] Join `elo` to each match by team + match date (rating as of that date)
- [ ] Fuzzy-match club names against `dim_team`, with a hand-maintained override map
      for the stubborn cases (`Wolves` / `Wolverhampton Wanderers`, etc.)
- [ ] Fall back to league average with an explicit `elo_imputed` flag — never silently
- [ ] Tests for the matcher, including the known-difficult names

---

## Phase 5: RAPM Engine ⭐ the metric

- [ ] Sparse design matrix over stints: one offensive and one defensive coefficient
      per player (`+1` attacking side, `-1` defending side)
- [ ] Controls: home advantage, opponent Elo differential, **score state** (teams
      leading concede more xG — omitting this biases players on strong teams),
      red-card imbalance
- [ ] Response: xG difference per stint, scaled per-96; rows weighted by stint duration
- [ ] Ridge fit (`scipy.sparse` + `sklearn.linear_model.Ridge`)
- [ ] Choose λ by cross-validation **grouped by match** — never by stint, or stints
      from the same match leak across folds
- [ ] 90% credible intervals via match-level bootstrap (resample matches, refit)
- [ ] `reliability` field driven by minutes and stint count
- [ ] Tests: recover planted coefficients from synthetic data; coefficients shrink
      toward zero as λ grows; a player present in every stint is unidentifiable and
      handled gracefully

---

## Phase 6: Descriptive On/Off Layer
_Interpretable splits, published alongside RAPM._

- [ ] On/off split: "ON" = started, "OFF" = did not start
- [ ] Team-level metrics per match: PPG, W/D/L, team xG/90, goals/90, passes/90,
      possession %, xGA/90, goals against/90
- [ ] Aggregate per player; compute ON − OFF differentials
- [ ] Configurable minimum "off" game threshold
- [ ] Segment by position group
- [ ] Elo adjustment `RawStat × (1 + (OpponentElo − AvgElo) / ScaleFactor)` as a
      **descriptive view**, with `ScaleFactor` **fitted from data** (regress observed
      team xG on opponent Elo) rather than guessed
- [ ] Tests for on/off and the Elo adjustment

---

## Phase 7: Validation & Publication

- [ ] **Retrodictive test:** train on seasons ≤ N, predict season N+1 team xG-difference
      from lineups actually fielded. Compare RAPM against raw on/off differential,
      minutes-weighted box score, and team-strength-only. Report out-of-sample RMSE
- [ ] If RAPM does **not** beat raw on/off, publish that result honestly — it is
      informative either way
- [ ] `dist/player_impact_ENG1_{season}.parquet` + `.csv`, one row per player-season
- [ ] `docs/data-dictionary.md` — every column, units, how to read it
- [ ] `docs/methodology.md` — model, controls, and known limitations (xG-based RAPM
      under-credits goalkeepers and set-piece specialists)
- [ ] Charts: impact leaderboard with credible-interval bars, offensive-vs-defensive
      scatter, minutes-vs-uncertainty
- [ ] Eyeball check: if the top of the leaderboard isn't substantially players a fan
      would recognise as elite, the model is wrong — investigate before publishing

---

## Deferred
_Not abandoned; out of scope until the dataset is published and validated._

- **Serving layer:** FastAPI (superseding Flask), endpoints for player list, impact,
  profile, comparison, team roster, match stats
- **Frontend:** player search, detail pages, team views, comparison
- **DevOps:** Dockerfile, docker-compose, Azure Container Registry / Container Apps, CD
- **Scale:** remaining top-5 leagues, automated refreshes, monitoring
- **H2H baseline** (MASTER_PLAN §3.3): expected result from historical head-to-head
  record, then measure deviation with/without the player
- **Player comparison:** falls out of the published dataset almost for free
- **Composite Impact Score** (MASTER_PLAN §3.5): **dropped.** RAPM supersedes it. A
  hand-weighted blend of a principled estimate and a noisy one is strictly worse than
  the principled estimate alone

---

## Decisions Log

| Decision | Status | Notes |
|----------|--------|-------|
| Headline metric: **RAPM on stint-level xG** | **Confirmed (revised)** | Replaces the hand-weighted composite. Raw on/off has ~3–6 OFF matches per starter (noise) and cannot separate a player from teammates. Ridge shrinkage + simultaneous fit fixes both. |
| Data source: **FBref** | **Confirmed (revised)** | Only free source with all three of starting XI, timestamped subs, and per-shot xG with minute — exactly what stint reconstruction needs. |
| Data source: FotMob | **Rejected** | Unofficial, no contract, breaks without notice. Never had code written against it despite being the documented source. |
| Data source: Understat | **Rejected** | **No lineup data at all** — cannot support an on/off or stint-based metric. The `understat` branch spike is superseded. |
| Data source: Club Elo | Confirmed | Already loaded into the Supabase `elo` table. |
| Analytical engine: **DuckDB** | **Confirmed (revised)** | Single file, no server, fast, ideal for a reproducible data product. Supabase retained for the `elo` table and as an optional serving mirror later. |
| Transform library: **Polars** | **Confirmed (revised)** | Predictable types and faster on the join-heavy work here. |
| Near-term product: **published dataset** | **Confirmed (revised)** | Data product first. API and frontend deferred until the metric is validated. |
| Backend: Flask | **Deferred** | When a serving layer is built, prefer FastAPI. |
| Starting scope: **PL 2017-18 → current** | **Confirmed (revised)** | Was PL 2025-26 only. Multi-season is a requirement: RAPM needs volume to stabilise and validation compares consecutive seasons. |
| Python version: **3.13** | Confirmed | Docs previously said 3.12; the venv has always been 3.13. |
| Database: Supabase | Pending teammate confirmation | Now a much smaller role — reference data only. |
| Frontend tech | TBD | Deferred with the rest of the serving layer. |
| On/Off definition | Confirmed | "ON" = started. "OFF" = did not start. Retained as a descriptive layer. |
| On/Off metrics are team-level | Confirmed | Measure team performance with/without the player. |
| Position groups | TBD | Determined by FBref's position field. |
| No v1/v2 approach | Confirmed | Architect for final vision, implement incrementally. |
| H2H baseline | Confirmed (design now) | Needs multi-season data, which the revised scope now provides. |
