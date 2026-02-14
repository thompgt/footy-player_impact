
# MASTER_PLAN.md

## Section 1: Executive Summary
- **Mission:** To engineer a robust, cloud-native pipeline that quantifies player impact beyond the box score.
- **The "Why":** Traditional football statistics often fail to account for the context in which they are achieved. A goal scored against a top-tier team like Manchester City holds more intrinsic value than one scored against a lower-ranked team. This project aims to normalize player performance by adjusting for opponent strength and team context, providing a more accurate measure of a player's true impact on the pitch.

## Section 2: Data Architecture & Storage
- **Data Sources:** 
    - **Raw Stats:** FotMob API (unofficial — under evaluation). Provides player-match level statistics including goals, assists, xG, xA, and more for top 5 European leagues. *(Originally considered FBref/StatsBomb but FBref has Opta access restrictions.)*
    - **Strength Context:** Club Elo API (API endpoint) — confirmed, good coverage.
- **Scope:** Premier League 2025-26 as starting point, then expand to top 5 leagues, then historical seasons.
- **Storage Strategy:**
    - **Raw Layer (Local Dev Cache):** During development, raw API responses are cached locally in `data/raw/` (gitignored) to avoid repeatedly hitting external APIs. In production, raw data could be stored in Supabase Storage or Azure Blob Storage.
    - **Curated Layer (Supabase / PostgreSQL):** Structured and cleaned data will be loaded into Supabase (hosted PostgreSQL). *(Database choice pending teammate confirmation — fallback is raw Postgres in Docker. Code is identical either way, only the connection string changes.)*
- **Schema Design:**
    ```sql
    -- Dimension table for players
    CREATE TABLE dim_players (
        player_id SERIAL PRIMARY KEY,
        player_name VARCHAR(255) NOT NULL,
        team_name VARCHAR(255),
        position VARCHAR(50)
    );

    -- Fact table for match-level statistics
    CREATE TABLE fact_match_stats (
        match_id INT,
        player_id INT REFERENCES dim_players(player_id),
        goals INT,
        assists INT,
        xg FLOAT,
        xa FLOAT,
        minutes_played INT,
        on_off_goal_diff INT,
        PRIMARY KEY (match_id, player_id)
    );

    -- Reference table for Elo ratings
    CREATE TABLE ref_elo_ratings (
        team_name VARCHAR(255) PRIMARY KEY,
        elo_rating FLOAT NOT NULL,
        last_updated TIMESTAMP
    );
    ```

## Section 3: Methodology & Metrics

> **Design philosophy:** Architect for the final vision from day one. The codebase at any point is a subset of the finished product, not a prototype. Interfaces, schemas, and function signatures account for all planned features — even those not yet implemented.

### 3.1 Team On/Off Analysis (Core Feature)
The central analysis measures **team-level performance** when a player starts vs when they don't.

- **Definition:** "ON" = player was in the starting XI. "OFF" = player was not in the starting XI (sub appearance, unused sub, or not in squad).
- **Team-level metrics tracked:**

| Metric | What it measures |
|--------|-----------------|
| PPG (points per game) | Points earned with/without the player |
| W/D/L record | Full outcome distribution |
| Team xG/90 | Chance creation quality — does the team create better chances with this player? |
| Team goals/90 | Actual goal output |
| Team passes/90 | Ball circulation and buildup |
| Team possession % | Game control |
| Team xGA/90 | Defensive vulnerability — expected goals conceded |
| Team goals against/90 | Actual goals conceded |

- **Display:** ON value, OFF value, and **Differential** (ON minus OFF) for each metric.
- **Position segmentation:** Metrics are segmented by position group (grouping TBD based on data source).
- **Configurable parameters:**
    - Minimum "off" game threshold — user-adjustable minimum number of "off" games before comparison is shown (guards against small sample sizes).

### 3.2 Elo-Adjusted On/Off
The same on/off metrics, weighted by opponent strength to control for fixture difficulty.

- **Formula:**
    $AdjustedStat = RawStat \times (1 + \frac{(OpponentElo - AvgElo)}{ScaleFactor})$
    Where `AvgElo` is the league average Elo and `ScaleFactor` is a normalizing constant.
- **Why this matters:** A star player often rests against weaker teams and plays against stronger ones. Raw on/off stats will overstate their absence impact. Elo adjustment corrects for this bias.
- **Display:** Raw and Elo-adjusted side by side.

### 3.3 Historical H2H Baseline (Requires Multi-Season Data)
For each match, calculate what the "expected" result is based on the team's historical head-to-head record against that specific opponent, then measure whether actual results with/without the player deviate from that baseline.

- **Why this matters:** If Arsenal always lose to Man City, losing to City without Saka is not evidence of Saka's impact. But losing to Bournemouth (a team Arsenal consistently beat) is a strong signal.
- **Requires:** 3+ seasons of data to build meaningful H2H baselines.
- **Design now, implement later:** Schema and analytics interfaces should accommodate H2H data from day one, even though implementation happens once multi-season data is available.

### 3.4 Player Profile (Individual Stats)
Individual player statistics shown alongside on/off data to explain *how* a player creates their team-level impact.

- **Metrics:** Goals/90, assists/90, xG/90, xA/90, key passes, dribbles, etc. (dependent on data source availability).
- **No "off" comparison** — these are the player's own stats when they play.
- **Elo-adjusted individual stats:** A goal against Man City is weighted higher than a goal against a weaker side.

### 3.5 Composite Impact Score
A single number summarizing a player's overall impact.

- **Formula:** `ImpactScore = w1 * AdjustedOnOffDifferential + w2 * AdjustedIndividualMetrics`
- **Weights** (`w1`, `w2`) determined through back-testing and validation.
- **Inputs:** Elo-adjusted on/off differentials + Elo-adjusted individual stats.

### 3.6 Player Comparison
Side-by-side comparison of 2+ players on any metric. Filterable by position, league, season. Falls out naturally once the data and analytics layers are in place.

### Implementation Order
All features are part of the same architecture. Implementation is sequenced by data dependency:

| Order | Feature | Dependency |
|-------|---------|------------|
| 1st | Raw on/off team stats (started vs not) | ETL pipeline (Phase 1) |
| 2nd | Elo-adjusted on/off | Club Elo data in DB |
| 3rd | Player profile (individual stats) | Player-level data in DB |
| 4th | Composite Impact Score | On/off + individual analytics |
| 5th | H2H baseline adjustment | Multi-season data (Phase 6) |
| 6th | Player comparison | All of the above |

## Section 4: Application Infrastructure (The Tech Stack)
- **Architecture:** Flask is the **single backend gateway**. The frontend communicates exclusively with Flask — never directly with the database.
    ```
    Frontend  →  Flask API  →  Supabase (PostgreSQL)
    ETL Scripts  →  Supabase (PostgreSQL)
    ```
- **Backend API:** A Flask application will serve the calculated metrics.
    - **Structure:**
        ```
        src/
        ├── api/
        │   ├── __init__.py
        │   ├── routes/
        │   ├── services/
        │   └── models/
        ├── etl/
        │   ├── scrapers/
        │   ├── transformers/
        │   └── loaders/
        ├── analytics/
        └── utils/
        ```
    - **Endpoint Design:**
        - `GET /api/v1/players`: Searchable/filterable player list.
        - `GET /api/v1/players/{player_id}/impact`: Returns the composite impact score for a player.
        - `GET /api/v1/teams/{team_name}/players`: Returns impact scores for all players on a team.
        - `GET /api/v1/matches/{match_id}/stats`: Returns match-level player statistics.
- **Containerization:**
    - **`Dockerfile`:** We will use a multi-stage build to create a lean production image.
        ```dockerfile
        # Build stage
        FROM python:3.12-slim as builder
        WORKDIR /app
        COPY requirements.txt .
        RUN pip install --no-cache-dir -r requirements.txt
        COPY . .

        # Final stage
        FROM python:3.12-slim
        WORKDIR /app
        COPY --from=builder /app /app
        CMD ["gunicorn", "-b", "0.0.0.0:8000", "app:create_app()"]
        ```
    - **`docker-compose.yml`:** For local development, this will orchestrate the Flask app and the PostgreSQL database.
- **Cloud Deployment (Azure):**
    - **Registry:** Azure Container Registry (ACR) will store our Docker images.
    - **Compute:** Azure Container Apps provide a serverless, scalable environment perfect for our API, or Azure App Service for a more traditional PaaS offering.
    - **CI/CD:** A GitHub Actions workflow will automate the process of building the Docker image, pushing it to ACR, and deploying it to Azure Container Apps.

## Section 5: Development Roadmap

> Detailed task breakdown is maintained in [TODO.md](TODO.md).

- **Phase 0 (Foundation):** Project setup, learning spikes (Supabase CRUD, FotMob API evaluation, Club Elo exploration).
- **Phase 1 (Data Core):** Schema design, FotMob + Club Elo scrapers, data transformation, DB loading. Target: PL 2025-26.
- **Phase 2 (Analytics Engine):** Elo-adjustment, On/Off calculation, composite Impact Score. Validate through back-testing.
- **Phase 3 (API):** Flask endpoints for player impact, team rosters, match stats. Caching and error handling.
- **Phase 4 (DevOps):** Docker, GitHub Actions CI/CD, Azure deployment.
- **Phase 5 (Frontend):** User-facing interface (tech TBD). Player search, detail pages, team views.
- **Phase 6 (Scale):** Expand to top 5 leagues, add historical seasons, automate data refreshes.

## Section 7: Risk Management
- **Data Source Reliability:**
    - **Risk:** FotMob API is unofficial and could change or break without notice.
    - **Mitigation:** Cache raw API responses locally. Design scrapers with clean interfaces so swapping to a different source (FBref, Understat) requires changing only the scraper, not the transformer or loader.
- **Data Integrity:**
    - **Risk:** Mismatched player names between FotMob and Club Elo; missing Elo ratings for smaller clubs.
    - **Mitigation:** Implement fuzzy string matching for player names and establish a fallback for missing Elo ratings (e.g., using league average).
- **Cost Control:**
    - **Risk:** Uncontrolled Azure spending from compute and storage.
    - **Mitigation:** Utilize serverless and consumption-based pricing models (e.g., Azure Container Apps, Azure Functions for ETL) to pay only for what is used. Set up budget alerts in Azure Cost Management.
