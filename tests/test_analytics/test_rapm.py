"""RAPM tests.

The load-bearing test is coefficient recovery: simulate a season where every
player's true offensive and defensive effect is known, then check the fit
recovers the ordering. If that fails, nothing downstream is trustworthy.
"""

import numpy as np
import polars as pl
import pytest

from src.analytics.rapm import (
    MINUTES_PER_MATCH,
    InsufficientDataError,
    bootstrap_intervals,
    build_dataset,
    fit,
    select_alpha,
)

BASE_XG = 1.4  # league-average xG per team per match
HOME_EDGE = 0.25


def simulate_season(
    n_teams: int = 20,
    squad_size: int = 16,
    noise: float = 0.05,
    seed: int = 7,
):
    """Build a synthetic stint frame with known true player effects.

    Returns:
        Tuple of (stints frame, truth frame with true o/d/total per player).
    """
    rng = np.random.default_rng(seed)

    squads = {f"t{t}": [f"t{t}_p{p}" for p in range(squad_size)] for t in range(n_teams)}
    players = [p for squad in squads.values() for p in squad]
    # Signs follow the module's convention: true_o is xG added to your own
    # attack, true_d is xG you let the opposition's attack generate. So higher
    # true_d is a *worse* defender, and net impact is true_o - true_d.
    true_o = {p: float(rng.normal(0, 0.10)) for p in players}
    true_d = {p: float(rng.normal(0, 0.10)) for p in players}

    rows = []
    for home in squads:
        for away in squads:
            if home == away:
                continue
            match_id = f"{home}v{away}"
            home_on = list(rng.choice(squads[home], 11, replace=False))
            away_on = list(rng.choice(squads[away], 11, replace=False))
            home_bench = [p for p in squads[home] if p not in home_on]
            away_bench = [p for p in squads[away] if p not in away_on]

            segments = []
            cursor = 0.0
            for boundary, bench, side in ((60.0, home_bench, "h"), (75.0, away_bench, "a")):
                segments.append((cursor, boundary, list(home_on), list(away_on)))
                cursor = boundary
                if bench:
                    incoming = bench.pop()
                    target = home_on if side == "h" else away_on
                    target[rng.integers(0, 11)] = incoming
            segments.append((cursor, 90.0, list(home_on), list(away_on)))

            for start, end, h_on, a_on in segments:
                duration = end - start
                share = duration / MINUTES_PER_MATCH
                xg_home = share * (
                    BASE_XG
                    + HOME_EDGE
                    + sum(true_o[p] for p in h_on)
                    + sum(true_d[p] for p in a_on)
                ) + rng.normal(0, noise * share)
                xg_away = share * (
                    BASE_XG + sum(true_o[p] for p in a_on) + sum(true_d[p] for p in h_on)
                ) + rng.normal(0, noise * share)

                rows.append(
                    {
                        "stint_id": f"{match_id}-{start:g}",
                        "match_id": match_id,
                        "duration_min": duration,
                        "home_players": sorted(h_on),
                        "away_players": sorted(a_on),
                        "xg_home": max(xg_home, 0.0),
                        "xg_away": max(xg_away, 0.0),
                        "score_diff": 0,
                        "red_card_imbalance": 0,
                    }
                )

    truth = pl.DataFrame(
        {
            "player_id": players,
            "true_o": [true_o[p] for p in players],
            "true_d": [true_d[p] for p in players],
            "true_total": [true_o[p] - true_d[p] for p in players],
        }
    )
    return pl.DataFrame(rows), truth


@pytest.fixture(scope="module")
def season():
    return simulate_season()


@pytest.fixture(scope="module")
def dataset(season):
    return build_dataset(season[0])


# --------------------------------------------------------------------------- #
# Design matrix
# --------------------------------------------------------------------------- #


def test_dataset_has_two_rows_per_stint(season, dataset):
    assert dataset.n_rows == 2 * season[0].height


def test_every_row_has_eleven_attackers_and_eleven_defenders(dataset):
    assert np.unique(dataset.player_matrix.sum(axis=1).A1).tolist() == [22.0]


def test_offensive_and_defensive_blocks_are_separate(dataset):
    n = dataset.n_players
    assert dataset.player_matrix.shape[1] == 2 * n
    first = dataset.player_matrix[0].toarray().ravel()
    assert first[:n].sum() == 11  # attackers
    assert first[n:].sum() == 11  # defenders


def test_rows_are_weighted_by_stint_duration(season, dataset):
    # Each stint contributes its duration twice, once per attacking direction.
    assert dataset.weights.sum() == pytest.approx(2 * season[0]["duration_min"].sum())


def test_short_stints_are_filtered(season):
    stints = season[0]
    padded = pl.concat(
        [
            stints,
            stints.head(1).with_columns(stint_id=pl.lit("blip"), duration_min=pl.lit(0.2)),
        ]
    )

    dataset = build_dataset(padded, min_stint_minutes=1.0)

    assert dataset.n_rows == 2 * stints.height


def test_empty_input_raises():
    empty = pl.DataFrame(
        schema={
            "stint_id": pl.String,
            "match_id": pl.String,
            "duration_min": pl.Float64,
            "home_players": pl.List(pl.String),
            "away_players": pl.List(pl.String),
            "xg_home": pl.Float64,
            "xg_away": pl.Float64,
            "score_diff": pl.Int32,
            "red_card_imbalance": pl.Int32,
        }
    )

    with pytest.raises(InsufficientDataError):
        build_dataset(empty)


# --------------------------------------------------------------------------- #
# Recovery - the core correctness check
# --------------------------------------------------------------------------- #


def test_recovers_planted_coefficients(season, dataset):
    truth = season[1]

    result = fit(dataset, alpha=100.0)
    joined = result.coefficients.join(truth, on="player_id")

    total_corr = np.corrcoef(joined["rapm"], joined["true_total"])[0, 1]
    off_corr = np.corrcoef(joined["o_rapm"], joined["true_o"])[0, 1]
    def_corr = np.corrcoef(joined["d_rapm"], joined["true_d"])[0, 1]

    assert total_corr > 0.75, f"total correlation only {total_corr:.3f}"
    assert off_corr > 0.65, f"offensive correlation only {off_corr:.3f}"
    assert def_corr > 0.65, f"defensive correlation only {def_corr:.3f}"


def test_best_players_rank_near_the_top(season, dataset):
    truth = season[1]
    result = fit(dataset, alpha=100.0)
    joined = result.coefficients.join(truth, on="player_id")

    top_estimated = set(joined.sort("rapm", descending=True).head(40)["player_id"])
    top_true = set(joined.sort("true_total", descending=True).head(40)["player_id"])

    # Ridge attenuates, so demand meaningful overlap rather than an exact match.
    assert len(top_estimated & top_true) >= 16


def test_home_advantage_control_is_recovered(dataset):
    result = fit(dataset, alpha=100.0)

    assert result.control_coefficients["is_home_attacking"] == pytest.approx(HOME_EDGE, abs=0.08)


def test_intercept_is_not_identified_as_league_average_xg(dataset):
    """The overall level is shared between the intercept and the player columns.

    Every row has the same count of attacking and defending entries, so the
    player block is collinear with the intercept and the two absorb the level
    between them in a way the penalty decides. This test pins the documented
    behaviour: the intercept lands in a plausible range but is *not* an
    estimate of league-average xG, so nothing downstream should treat it as one.
    """
    intercept = fit(dataset, alpha=100.0).control_coefficients["intercept"]

    assert 0.5 < intercept < 2.5
    assert intercept != pytest.approx(BASE_XG, abs=0.01)


# --------------------------------------------------------------------------- #
# Shrinkage behaviour
# --------------------------------------------------------------------------- #


def test_larger_alpha_shrinks_coefficients(dataset):
    spreads = [
        fit(dataset, alpha=alpha).coefficients["rapm"].std() for alpha in (30.0, 1_000.0, 30_000.0)
    ]

    assert spreads[0] > spreads[1] > spreads[2]
    assert spreads[-1] < 0.05  # heavy shrinkage collapses toward the average


def test_a_player_present_in_every_stint_is_shrunk_not_exploded(season):
    """An unidentifiable player must not blow up the fit."""
    stints = season[0].with_columns(
        home_players=pl.col("home_players").list.concat(pl.lit(["omnipresent"])),
        away_players=pl.col("away_players").list.concat(pl.lit(["omnipresent"])),
    )

    result = fit(build_dataset(stints), alpha=100.0)
    value = result.coefficients.filter(pl.col("player_id") == "omnipresent")["rapm"][0]

    assert np.isfinite(value)
    assert abs(value) < 1.0


# --------------------------------------------------------------------------- #
# Cross-validation and bootstrap
# --------------------------------------------------------------------------- #


def test_select_alpha_returns_a_candidate_and_scores_all(dataset):
    alphas = (100.0, 1_000.0, 10_000.0)

    best, scores = select_alpha(dataset, alphas=alphas, n_splits=3)

    assert best in alphas
    assert set(scores) == set(alphas)
    assert scores[best] == min(scores.values())


def test_cv_grouping_keeps_matches_whole(dataset):
    """Both rows of a stint share a match, so they must never straddle a fold."""
    from sklearn.model_selection import GroupKFold

    for train_idx, test_idx in GroupKFold(n_splits=3).split(
        dataset.player_matrix, dataset.y, dataset.groups
    ):
        assert not set(dataset.groups[train_idx]) & set(dataset.groups[test_idx])


def test_fit_without_alpha_runs_cross_validation(dataset):
    result = fit(dataset, alphas=(100.0, 10_000.0), n_splits=3)

    assert result.alpha in (100.0, 10_000.0)
    assert result.cv_scores


def test_too_few_matches_for_cv_raises(season):
    one_match = season[0].filter(pl.col("match_id") == season[0]["match_id"][0])

    with pytest.raises(InsufficientDataError, match="at least 5 matches"):
        select_alpha(build_dataset(one_match))


def test_bootstrap_intervals_bracket_the_estimate(dataset):
    result = fit(dataset, alpha=1_000.0)
    intervals = bootstrap_intervals(dataset, alpha=1_000.0, n_boot=12, seed=1)

    joined = result.coefficients.join(intervals, on="player_id")

    assert (joined["rapm_low"] <= joined["rapm_high"]).all()
    # The point estimate should sit inside its own interval for the vast
    # majority of players; a handful of edge cases is expected with n_boot=12.
    inside = (
        (joined["rapm"] >= joined["rapm_low"]) & (joined["rapm"] <= joined["rapm_high"])
    ).sum()
    assert inside / joined.height > 0.85


def test_bootstrap_is_reproducible(dataset):
    first = bootstrap_intervals(dataset, alpha=1_000.0, n_boot=6, seed=42)
    second = bootstrap_intervals(dataset, alpha=1_000.0, n_boot=6, seed=42)

    assert first.equals(second)


def test_elo_control_is_accepted_and_centred(season):
    stints = season[0]
    matches = stints["match_id"].unique().sort()
    elo = pl.DataFrame(
        {
            "match_id": matches,
            "home_elo": np.linspace(1500, 1900, len(matches)),
            "away_elo": np.linspace(1900, 1500, len(matches)),
        }
    )

    dataset = build_dataset(stints, elo=elo)

    elo_column = dataset.controls[:, dataset.control_names.index("defending_elo")]
    assert elo_column.mean() == pytest.approx(0.0, abs=1e-9)
    assert elo_column.std() > 0
