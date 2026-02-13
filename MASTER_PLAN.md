
# MASTER_PLAN.md

## Section 1: Executive Summary
- **Mission:** To engineer a robust, cloud-native pipeline that quantifies player impact beyond the box score.
- **The "Why":** Traditional football statistics often fail to account for the context in which they are achieved. A goal scored against a top-tier team like Manchester City holds more intrinsic value than one scored against a lower-ranked team. This project aims to normalize player performance by adjusting for opponent strength and team context, providing a more accurate measure of a player's true impact on the pitch.

## Section 2: Data Architecture & Storage
- **Data Sources:** 
    - **Raw Stats:** FBref/StatsBomb (CSV/API)
    - **Strength Context:** Club Elo API (API endpoint)
- **Storage Strategy:**
    - **Raw Layer (Blob Storage):** Raw data from sources will be stored in its original format (JSON/CSV) in a cost-effective blob storage solution like Azure Blob Storage. This preserves the original data for reprocessing and historical analysis.
    - **Curated Layer (Relational DB):** Structured and cleaned data will be loaded into a relational database like PostgreSQL or DuckDB for efficient querying and analysis. This layer will house the dimensional and fact tables.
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
- **Opponent-Adjusted Value:** The core of the model is to weight statistics based on the quality of the opposition.
    - **Formula:** 
        $AdjustedStat = RawStat 	imes (1 + \frac{(OpponentElo - AvgElo)}{ScaleFactor})$
    - Where `AvgElo` is the average Elo rating across the league and `ScaleFactor` is a normalizing constant.
- **On/Off Impact:**
    - We will calculate the team's goal differential per 90 minutes when a player is on the pitch versus off it.
    - To handle small sample sizes, we can use Bayesian smoothing or require a minimum number of minutes played.
- **Composite Score:**
    - The final "Player Impact Score" will be a weighted composite of the adjusted value stats and the on/off impact.
    - `ImpactScore = w1 * AdjustedValue + w2 * OnOffImpact`
    - Weights (`w1`, `w2`) will be determined through back-testing and validation.

## Section 4: Application Infrastructure (The Tech Stack)
- **Backend API:** A Flask application will serve the calculated metrics.
    - **Structure:**
        ```
        app/
        ├── api/
        │   ├── __init__.py
        │   └── routes.py
        ├── models/
        ├── services/
        └── __init__.py
        ```
    - **Endpoint Design:**
        - `GET /api/v1/player/{player_id}/impact`: Returns the composite impact score for a player.
        - `GET /api/v1/team/{team_name}/players`: Returns impact scores for all players on a team.
- **Containerization:**
    - **`Dockerfile`:** We will use a multi-stage build to create a lean production image.
        ```dockerfile
        # Build stage
        FROM python:3.10-slim as builder
        WORKDIR /app
        COPY requirements.txt .
        RUN pip install --no-cache-dir -r requirements.txt
        COPY . .

        # Final stage
        FROM python:3.10-slim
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
- **Phase 1 (Data Core):**
    - Develop scrapers/ETL scripts for FBref and Club Elo.
    - Set up the PostgreSQL database schema.
    - Integrate basic Elo data with match logs.
- **Phase 2 (Analytics Engine):**
    - Implement the On/Off calculation logic in Pandas or Polars for performance.
    - Develop and test the Elo-adjustment algorithms.
- **Phase 3 (API & App):**
    - Build the Flask API with endpoints to serve the calculated metrics.
    - Add basic caching to improve API response times.
- **Phase 4 (DevOps):**
    - Dockerize the Flask application.
    - Set up the GitHub Actions CI/CD pipeline for deployment to Azure.

## Section 6: Implementation Checklist
- [ ] Initialize Git repo and populate `requirements.txt`.
- [ ] Design and deploy PostgreSQL schema to a local Docker container.
- [ ] Write Python ETL scripts to fetch, clean, and merge Elo data with match logs.
- [ ] Create Flask routes and services for querying player stats.
- [ ] Write `Dockerfile` and `docker-compose.yml` and test the container locally.
- [ ] Configure the Azure CLI, create an ACR instance, and push the image.
- [ ] Set up a new Azure Container App and deploy the image.

## Section 7: Risk Management
- **Data Integrity:**
    - **Risk:** Mismatched player names between FBref and other sources; missing Elo ratings for smaller clubs.
    - **Mitigation:** Implement fuzzy string matching for player names and establish a fallback for missing Elo ratings (e.g., using league average).
- **Cost Control:**
    - **Risk:** Uncontrolled Azure spending from compute and storage.
    - **Mitigation:** Utilize serverless and consumption-based pricing models (e.g., Azure Container Apps, Azure Functions for ETL) to pay only for what is used. Set up budget alerts in Azure Cost Management.
