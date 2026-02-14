# TODO — Development Roadmap

> **Design philosophy:** Architect for the final vision from day one. No throwaway MVPs. The codebase at any point is a subset of the finished product. Interfaces, schemas, and function signatures account for all planned features — even those not yet implemented.

> Tasks are person-agnostic. Assign initials (e.g. `[GK]`, `[TM]`) once work is divided.
> Check off tasks as you go. Each phase builds on the previous one.

---

## Phase 0: Foundation & Setup
_Get the project skeleton in place and validate key technical decisions._

- [ ] Set up project directory structure (`src/`, `tests/`, `data/raw/`, `docs/`, etc.)
- [ ] Update `.gitignore` for project needs (`data/raw/`, `.env`, `__pycache__/`, `.venv/`, etc.)
- [ ] Set up Python virtual environment (venv) and pin dependency versions in `requirements.txt`
- [ ] Confirm database choice with teammate (Supabase vs raw Postgres in Docker)
- [ ] Set up Supabase project (or local Postgres) and store credentials in `.env`
- [ ] Create `.env.example` with required environment variable names (no secrets)
- [ ] Agree on Git branching strategy with teammate (e.g. feature branches off `main`)

### Learning Spikes
- [ ] **Supabase spike:** On your own branch, connect Python to Supabase and do basic CRUD — insert a player, query it back, update, delete. Get comfortable with the connection.
- [ ] **FotMob spike:** Evaluate the FotMob API — what endpoints exist, what data comes back, how far back it goes, rate limits. Document findings in `docs/data-sources.md`.
- [ ] **Club Elo spike:** Fetch PL team Elo ratings, understand the data format, check coverage for top 5 leagues.

---

## Phase 1: Data Core (ETL)
_Build the pipeline that fetches, cleans, and stores match data._

### Schema
- [ ] Design database schema for the **full vision** — on/off analysis, Elo adjustment, player profiles, H2H baselines, composite scores. Tables may be empty initially but the structure should support all planned features.
- [ ] Deploy schema to Supabase (or local Postgres)
- [ ] Document schema decisions in `docs/schema.md`

### Scrapers
- [ ] Write FotMob scraper: fetch player-match stats for PL 2025-26
- [ ] Write Club Elo fetcher: fetch current team Elo ratings
- [ ] Add rate limiting / politeness to scrapers (don't hammer APIs)
- [ ] Save raw responses to `data/raw/` as local dev cache

### Transformers
- [ ] Build transformer: clean raw data, normalize column names and types
- [ ] Handle player/team name discrepancies between FotMob and Club Elo (fuzzy matching)
- [ ] Handle missing data: fallback Elo for smaller clubs, missing stats

### Loaders
- [ ] Build loader: push transformed data to database
- [ ] Make loader idempotent (re-running doesn't create duplicates)

### Validation
- [ ] Write tests for scrapers, transformers, and loaders
- [ ] Run full ETL pipeline end-to-end
- [ ] Spot-check: pick 5 known matches and verify DB data against FotMob manually

---

## Phase 2: Analytics Engine
_Implement the analytics in implementation order. All features share the same interfaces — later features slot into the existing architecture._

### Raw On/Off Team Stats (1st)
- [ ] Implement on/off split logic: "ON" = started, "OFF" = did not start
- [ ] Calculate team-level metrics per match: PPG, W/D/L, team xG/90, team goals/90, team passes/90, possession %, team xGA/90, team goals against/90
- [ ] Aggregate on/off stats per player across matches
- [ ] Compute differentials (ON minus OFF) for each metric
- [ ] Add configurable minimum "off" game threshold (user parameter)
- [ ] Segment results by position group
- [ ] Write tests for on/off calculations

### Elo-Adjusted On/Off (2nd)
- [ ] Implement Elo-adjustment formula: `AdjustedStat = RawStat * (1 + (OpponentElo - AvgElo) / ScaleFactor)`
- [ ] Apply Elo adjustment to all on/off team metrics
- [ ] Determine appropriate `ScaleFactor` value through analysis
- [ ] Produce both raw and Elo-adjusted on/off side by side
- [ ] Write tests for Elo adjustment

### Player Profile — Individual Stats (3rd)
- [ ] Aggregate individual player stats: goals/90, assists/90, xG/90, xA/90, key passes, etc.
- [ ] Apply Elo adjustment to individual stats
- [ ] Write tests for player profile calculations

### Composite Impact Score (4th)
- [ ] Implement composite formula: `ImpactScore = w1 * AdjustedOnOffDifferential + w2 * AdjustedIndividualMetrics`
- [ ] Determine weights (`w1`, `w2`) — start with equal weights, refine through back-testing
- [ ] Back-test: validate scores against known standout/underperforming players
- [ ] Write tests for composite score

### H2H Baseline Adjustment (5th — requires multi-season data from Phase 6)
- [ ] Build H2H historical record per team-pair
- [ ] Calculate expected result baseline per match
- [ ] Measure deviation of actual results (with/without player) from H2H baseline
- [ ] Integrate into on/off analysis
- [ ] Write tests for H2H adjustment

### Player Comparison (6th)
- [ ] Implement side-by-side comparison for 2+ players on any metric
- [ ] Filter by position, league, season
- [ ] Write tests for comparison logic

### Validation & Refinement
- [ ] Build mini Elo calculator and compare results to Club Elo
- [ ] End-to-end validation: pick 5-10 well-known players and sanity-check all analytics outputs

---

## Phase 3: Flask API
_Serve the calculated metrics through a RESTful API._

- [ ] Set up Flask application structure (app factory pattern)
- [ ] Implement database connection layer (Flask → Supabase/Postgres via SQLAlchemy or psycopg2)
- [ ] `GET /api/v1/players` — searchable/filterable player list
- [ ] `GET /api/v1/players/{id}/impact` — on/off analysis + composite score (raw and Elo-adjusted)
- [ ] `GET /api/v1/players/{id}/profile` — individual player stats (Elo-adjusted)
- [ ] `GET /api/v1/players/compare` — side-by-side player comparison
- [ ] `GET /api/v1/teams/{name}/players` — team roster with impact scores
- [ ] `GET /api/v1/matches/{id}/stats` — match-level player statistics
- [ ] Input validation and meaningful error responses (400, 404, 500)
- [ ] Add response caching (Flask-Caching or similar)
- [ ] Write tests for all endpoints
- [ ] API documentation (Swagger/OpenAPI or at minimum a `docs/api.md`)

---

## Phase 4: DevOps & Deployment
_Containerize and deploy to the cloud._

- [ ] Write `Dockerfile` (multi-stage build, Python 3.12)
- [ ] Write `docker-compose.yml` for local development (Flask + Postgres if not using Supabase)
- [ ] Set up GitHub Actions CI: lint + test on every push/PR
- [ ] Set up Azure Container Registry (ACR)
- [ ] Deploy to Azure Container Apps (or App Service)
- [ ] Set up CD pipeline: merge to `main` → build → deploy
- [ ] Configure environment variables for production
- [ ] Set up Azure budget alerts to control costs

---

## Phase 5: Frontend
_Build the user-facing interface. Tech stack TBD (likely JS framework)._

- [ ] Decide on frontend technology
- [ ] Basic layout: navigation, search bar, footer
- [ ] Player search/browse page
- [ ] Player detail page: impact score, stat breakdown, match history
- [ ] Team view: roster with sortable impact scores
- [ ] Responsive design (mobile-friendly)
- [ ] Connect to Flask API

---

## Phase 6: Scale & Expand
_Grow the dataset and refine the product._

- [ ] Expand ETL to remaining top 5 leagues (La Liga, Bundesliga, Serie A, Ligue 1)
- [ ] Add historical seasons (work backwards from 2025-26)
- [ ] Performance optimization: DB indexes, query caching, pagination
- [ ] Data refresh automation (scheduled ETL runs — cron or Azure Functions)
- [ ] Monitoring and logging in production
- [ ] Revisit Impact Score formula based on expanded data

---

## Decisions Log

| Decision | Status | Notes |
|----------|--------|-------|
| Database: Supabase | Pending teammate confirmation | Fallback: Postgres in Docker. Code is the same either way. |
| Backend: Flask (single gateway) | Confirmed | Frontend talks only to Flask, never to DB directly. |
| Data source: FotMob | Needs evaluation spike | Unofficial API — assess reliability before committing. |
| Data source: Club Elo | Confirmed | Simple API, good coverage. |
| Starting scope: PL 2025-26 | Confirmed | One league, one season, then expand. |
| Frontend tech | TBD | Likely JS framework. Decision deferred to Phase 5. |
| Python env: venv | Tentative | May revisit. |
| On/Off definition | Confirmed | "ON" = started. "OFF" = did not start. No grey zone for now. |
| On/Off metrics are team-level | Confirmed | All metrics measure team performance with/without the player, not individual stats. |
| Position groups | TBD | Will be determined by data source. Not standard 4, not super granular. |
| No v1/v2 approach | Confirmed | Architect for final vision, implement incrementally. No throwaway prototypes. |
| H2H baseline | Confirmed (design now) | Needs multi-season data. Schema and interfaces designed to accommodate it from day one. |
