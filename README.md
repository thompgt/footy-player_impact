# Footy Player Impact

A football analytics pipeline that quantifies player impact beyond traditional statistics by adjusting for opponent strength and measuring on/off pitch differentials.

## The Problem

Traditional football stats fail to account for context. A goal scored against Manchester City holds the same weight as one scored against a newly promoted side. This project addresses that by:

- **Adjusting stats for opponent strength** using Elo ratings
- **Measuring on/off impact** — how the team performs with vs without a player
- **Producing a composite Impact Score** that combines both dimensions

## Tech Stack

| Component | Technology |
|-----------|------------|
| Language | Python 3.12 |
| Database | Supabase (PostgreSQL) |
| Backend API | Flask |
| Frontend | TBD |
| Containerization | Docker |
| Cloud | Azure (future) |
| Testing | pytest |

## Data Sources

| Source | Purpose |
|--------|---------|
| [FotMob](https://www.fotmob.com/) | Player-match level statistics (goals, assists, xG, xA, etc.) |
| [Club Elo](http://clubelo.com/) | Team Elo ratings for opponent strength adjustment |

## Scope

Starting with the **Premier League 2025-26** season, then expanding to:
- Top 5 European leagues (PL, La Liga, Bundesliga, Serie A, Ligue 1)
- Historical seasons

## Architecture

```
Frontend  →  Flask API  →  Supabase (PostgreSQL)
ETL Scripts  →  Supabase (PostgreSQL)
```

Flask serves as the single backend gateway. The frontend communicates exclusively with Flask endpoints — never directly with the database.

## Analytics

### Team On/Off Analysis (Core Feature)
Measures **team-level performance** when a player starts vs when they don't. "ON" = player in starting XI. "OFF" = player not in starting XI.

| Metric | What it measures |
|--------|-----------------|
| PPG | Points earned with/without the player |
| W/D/L record | Full outcome distribution |
| Team xG/90 | Chance creation quality |
| Team goals/90 | Actual goal output |
| Team passes/90 | Ball circulation and buildup |
| Team possession % | Game control |
| Team xGA/90 | Defensive vulnerability |
| Team goals against/90 | Actual goals conceded |

Each metric is shown as: ON value, OFF value, and the **differential**.

### Elo-Adjusted On/Off
Same metrics, weighted by opponent strength to control for fixture difficulty:
```
AdjustedStat = RawStat × (1 + (OpponentElo - AvgElo) / ScaleFactor)
```

### Player Profile
Individual stats (goals/90, assists/90, xG/90, xA/90, etc.) shown alongside on/off data to explain *how* a player creates their team-level impact. Also Elo-adjusted.

### Composite Impact Score
A single number summarizing a player's overall impact:
```
ImpactScore = w1 × AdjustedOnOffDifferential + w2 × AdjustedIndividualMetrics
```

### H2H Baseline (Future — Multi-Season)
Compares actual results with/without a player against the team's historical head-to-head record with that opponent.

### Player Comparison
Side-by-side comparison of players on any metric, filterable by position, league, and season.

## Project Structure

```
footy-player_impact/
├── src/
│   ├── etl/                # Extract, Transform, Load
│   │   ├── scrapers/       # Data source scrapers (FotMob, Club Elo)
│   │   ├── transformers/   # Data cleaning & transformation
│   │   └── loaders/        # Database loading
│   ├── analytics/          # Metric calculations
│   ├── api/                # Flask application
│   │   ├── routes/         # API endpoint definitions
│   │   ├── services/       # Business logic
│   │   └── models/         # Data models
│   └── utils/              # Shared utilities
├── tests/                  # Mirrors src/ structure
├── frontend/               # Frontend application (TBD)
├── docker/                 # Docker configuration
├── data/
│   └── raw/                # Local scraper cache (gitignored)
├── docs/                   # Additional documentation
├── .env.example            # Environment variable template
├── requirements.txt        # Python dependencies
├── MASTER_PLAN.md          # Detailed project plan
└── TODO.md                 # Development roadmap
```

## API Endpoints (Planned)

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/v1/players` | Searchable player list |
| GET | `/api/v1/players/{id}/impact` | On/off analysis + composite score (raw & Elo-adjusted) |
| GET | `/api/v1/players/{id}/profile` | Individual player stats (Elo-adjusted) |
| GET | `/api/v1/players/compare` | Side-by-side player comparison |
| GET | `/api/v1/teams/{name}/players` | Team roster with impact scores |
| GET | `/api/v1/matches/{id}/stats` | Match-level player statistics |

## Getting Started

_Project is in early development. Setup instructions coming soon._

## Contributing

This project is developed by a two-person team. See [TODO.md](TODO.md) for the current roadmap and task list.

## License

TBD
