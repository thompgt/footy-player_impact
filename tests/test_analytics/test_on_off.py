"""On/off split tests.

The subtle part is not the arithmetic - it is deciding which matches count as
OFF. An unused substitute leaves no appearance row anywhere, so OFF matches
have to be derived from the team's fixture list, not from the player's.
"""

from datetime import date

import numpy as np
import polars as pl
import pytest

from src.analytics.on_off import (
    OnOffInputError,
    add_points,
    build_appearances,
    compute_on_off,
    fit_scale_factor,
)


def team_match_frame(n_matches=10, team="T", **overrides):
    base = {
        "match_id": [f"m{i}" for i in range(n_matches)],
        "team_id": [team] * n_matches,
        "date": [date(2024, 1, 1 + i) for i in range(n_matches)],
        "goals_for": [1] * n_matches,
        "goals_against": [0] * n_matches,
        "xg_for": [1.5] * n_matches,
        "xg_against": [0.8] * n_matches,
        "possession": [55.0] * n_matches,
        "passes": [450] * n_matches,
    }
    base.update(overrides)
    return pl.DataFrame(base)


def starts_frame(player, team, match_ids):
    return pl.DataFrame(
        {
            "match_id": list(match_ids),
            "player_id": [player] * len(match_ids),
            "team_id": [team] * len(match_ids),
        }
    )


# --------------------------------------------------------------------------- #
# fit_scale_factor
# --------------------------------------------------------------------------- #


def test_scale_factor_recovers_the_planted_relationship():
    elo = np.linspace(1400, 1800, 40)
    intercept, slope = 1.5, -0.001
    stat = intercept + slope * (elo - elo.mean())

    # S = -a / b by the derivation in the module docstring.
    assert fit_scale_factor(stat, elo) == pytest.approx(-intercept / slope, rel=1e-6)


def test_scale_factor_makes_the_metric_opponent_neutral():
    """The whole point: after adjusting, no residual dependence on opponent Elo."""
    elo = np.linspace(1400, 1800, 60)
    stat = 1.5 - 0.001 * (elo - elo.mean())

    scale = fit_scale_factor(stat, elo)
    adjusted = stat * (1 + (elo - elo.mean()) / scale)

    residual_slope = np.polyfit(elo - elo.mean(), adjusted, 1)[0]
    assert abs(residual_slope) < 1e-6


def test_scale_factor_is_none_when_metric_ignores_opponent():
    elo = np.linspace(1400, 1800, 40)

    assert fit_scale_factor(np.full(40, 1.5), elo) is None


def test_scale_factor_is_none_without_elo_variation():
    assert fit_scale_factor([1.0, 2.0, 3.0], [1500.0, 1500.0, 1500.0]) is None


def test_scale_factor_is_none_with_too_few_points():
    assert fit_scale_factor([1.0, 2.0], [1500.0, 1600.0]) is None


def test_scale_factor_ignores_non_finite_values():
    elo = np.linspace(1400, 1800, 40)
    stat = 1.5 - 0.001 * (elo - elo.mean())
    stat[3] = np.nan

    assert fit_scale_factor(stat, elo) is not None


# --------------------------------------------------------------------------- #
# Points derivation
# --------------------------------------------------------------------------- #


def test_points_and_result_flags():
    frame = add_points(pl.DataFrame({"goals_for": [2, 1, 0], "goals_against": [0, 1, 3]}))

    assert frame["points"].to_list() == [3, 1, 0]
    assert frame["win"].to_list() == [1, 0, 0]
    assert frame["draw"].to_list() == [0, 1, 0]
    assert frame["loss"].to_list() == [0, 0, 1]


# --------------------------------------------------------------------------- #
# OFF-match derivation
# --------------------------------------------------------------------------- #


def test_unused_substitute_counts_as_off():
    """The player has no row at all for m3-m9; those are still OFF matches."""
    appearances = build_appearances(
        starts_frame("p1", "T", ["m0", "m1", "m2"]),
        team_match_frame(),
        restrict_to_spell=False,
    )

    assert appearances.height == 10
    assert appearances["started"].sum() == 3
    off = appearances.filter(~pl.col("started"))["match_id"].sort().to_list()
    assert off == [f"m{i}" for i in range(3, 10)]


def test_spell_restriction_excludes_matches_before_a_transfer():
    """A January signing must not be charged with the first half of the season."""
    starts = starts_frame("newbie", "T", ["m5", "m7"])

    unrestricted = build_appearances(starts, team_match_frame(), restrict_to_spell=False)
    restricted = build_appearances(starts, team_match_frame(), restrict_to_spell=True)

    assert unrestricted.height == 10
    # Window is m5..m7 inclusive, so only m6 is a genuine OFF match.
    assert restricted.height == 3
    assert restricted.filter(~pl.col("started"))["match_id"].to_list() == ["m6"]


def test_player_with_two_teams_gets_a_row_per_team():
    starts = pl.concat([starts_frame("p1", "A", ["a0", "a1"]), starts_frame("p1", "B", ["b0"])])
    team_match = pl.concat(
        [
            team_match_frame(3, team="A").with_columns(match_id=pl.Series(["a0", "a1", "a2"])),
            team_match_frame(3, team="B").with_columns(match_id=pl.Series(["b0", "b1", "b2"])),
        ]
    )

    appearances = build_appearances(starts, team_match, restrict_to_spell=False)

    assert set(appearances["team_id"].unique()) == {"A", "B"}
    assert appearances.filter(pl.col("team_id") == "A").height == 3


def test_missing_columns_raise():
    with pytest.raises(OnOffInputError, match="player_id"):
        build_appearances(
            pl.DataFrame({"match_id": ["m0"], "team_id": ["T"]}),
            team_match_frame(),
        )


# --------------------------------------------------------------------------- #
# On/off aggregation
# --------------------------------------------------------------------------- #


def test_differential_is_on_minus_off():
    team_match = team_match_frame(
        10,
        xg_for=[2.0] * 4 + [1.0] * 6,  # better in the four matches p1 starts
        goals_for=[2] * 4 + [1] * 6,
    )

    result = compute_on_off(
        starts_frame("p1", "T", ["m0", "m1", "m2", "m3"]),
        team_match,
        restrict_to_spell=False,
    ).to_dicts()[0]

    assert result["matches_on"] == 4
    assert result["matches_off"] == 6
    assert result["xg_for_on"] == pytest.approx(2.0)
    assert result["xg_for_off"] == pytest.approx(1.0)
    assert result["xg_for_diff"] == pytest.approx(1.0)


def test_sufficient_sample_flag_respects_threshold():
    team_match = team_match_frame(10)
    starts = starts_frame("p1", "T", [f"m{i}" for i in range(7)])  # 3 OFF matches

    lenient = compute_on_off(starts, team_match, min_off_matches=3, restrict_to_spell=False)
    strict = compute_on_off(starts, team_match, min_off_matches=5, restrict_to_spell=False)

    assert lenient["sufficient_sample"][0] is True
    assert strict["sufficient_sample"][0] is False


def test_points_are_split_even_though_not_an_input_column():
    team_match = team_match_frame(10, goals_for=[3] * 4 + [0] * 6, goals_against=[0] * 4 + [1] * 6)

    result = compute_on_off(
        starts_frame("p1", "T", ["m0", "m1", "m2", "m3"]),
        team_match,
        restrict_to_spell=False,
    ).to_dicts()[0]

    assert result["points_on"] == pytest.approx(3.0)  # four wins
    assert result["points_off"] == pytest.approx(0.0)  # six losses
    assert result["win_on"] == pytest.approx(1.0)
    assert result["loss_off"] == pytest.approx(1.0)


def test_absent_metric_columns_are_skipped_not_fatal():
    team_match = team_match_frame(10).drop("possession", "passes")

    result = compute_on_off(
        starts_frame("p1", "T", ["m0", "m1"]), team_match, restrict_to_spell=False
    )

    assert "xg_for_diff" in result.columns
    assert "possession_diff" not in result.columns


def test_no_recognised_metrics_raises():
    team_match = (
        team_match_frame(10).select("match_id", "team_id", "date").with_columns(points=pl.lit(0))
    )

    with pytest.raises(OnOffInputError, match="none of the requested"):
        compute_on_off(
            starts_frame("p1", "T", ["m0"]),
            team_match,
            metrics=("xg_for",),
            restrict_to_spell=False,
        )


def test_elo_adjustment_adds_columns_and_changes_values():
    n = 20
    elo = np.linspace(1400, 1800, n)
    team_match = team_match_frame(
        n,
        # xG falls against stronger opponents - exactly what adjustment corrects.
        xg_for=list(1.5 - 0.001 * (elo - elo.mean())),
        opponent_elo=list(elo),
    )
    # The player starts only the easy fixtures, which flatters their raw on/off.
    starts = starts_frame("p1", "T", [f"m{i}" for i in range(8)])

    result = compute_on_off(
        starts, team_match, restrict_to_spell=False, elo_column="opponent_elo"
    ).to_dicts()[0]

    assert "xg_for_adj_diff" in result
    assert result["xg_for_diff"] > 0  # raw split favours the player
    # Adjustment removes almost all of the fixture-difficulty edge. It cannot
    # remove all of it: the multiplicative form is only first-order exact, so a
    # second-order term survives (see the module docstring).
    assert abs(result["xg_for_adj_diff"]) < 0.05 * abs(result["xg_for_diff"])


def test_player_who_never_sits_has_zero_off_matches():
    result = compute_on_off(
        starts_frame("p1", "T", [f"m{i}" for i in range(10)]),
        team_match_frame(10),
        restrict_to_spell=False,
    ).to_dicts()[0]

    assert result["matches_off"] == 0
    assert result["sufficient_sample"] is False
    assert result["xg_for_off"] is None  # no data, not a fabricated zero
    assert result["xg_for_diff"] is None
