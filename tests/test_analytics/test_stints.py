"""Stint reconstruction tests.

The load-bearing check is minutes reconciliation: minutes derived by summing
stint durations must equal the minutes a provider reports. Every substitution
and red-card bug shows up there.
"""

import polars as pl
import pytest

from src.analytics.stints import (
    GOAL,
    RED_CARD,
    SUBSTITUTION,
    StintReconstructionError,
    assign_shots_to_stints,
    build_match_stints,
    parse_minute,
    player_minutes_from_stints,
    stints_to_frame,
)

HOME = "H"
AWAY = "A"
HOME_XI = {f"h{i}" for i in range(1, 12)}
AWAY_XI = {f"a{i}" for i in range(1, 12)}


def make_match(events, **kwargs):
    return build_match_stints("m1", HOME, AWAY, HOME_XI, AWAY_XI, events, **kwargs)


def sub(minute, team, off, on):
    return {
        "minute": minute,
        "event_type": SUBSTITUTION,
        "team_id": team,
        "player_id": off,
        "player_in_id": on,
    }


def red(minute, team, player):
    return {
        "minute": minute,
        "event_type": RED_CARD,
        "team_id": team,
        "player_id": player,
        "player_in_id": None,
    }


def goal(minute, team):
    return {
        "minute": minute,
        "event_type": GOAL,
        "team_id": team,
        "player_id": None,
        "player_in_id": None,
    }


# --------------------------------------------------------------------------- #
# parse_minute
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("67", 67.0),
        ("45+2", 47.0),  # stoppage folds into the preceding period
        ("90+3'", 93.0),
        # FBref uses a Unicode right single quote, not an ASCII apostrophe.
        ("23’", 23.0),
        ("90+1’", 91.0),
        ("45+2 ’", 47.0),
        (" 12 ", 12.0),
        (67, 67.0),
        (67.5, 67.5),
        (None, None),
        ("", None),
        ("halftime", None),
    ],
)
def test_parse_minute(raw, expected):
    assert parse_minute(raw) == expected


# --------------------------------------------------------------------------- #
# Structure
# --------------------------------------------------------------------------- #


def test_match_with_no_events_is_one_stint():
    stints = make_match([])

    assert len(stints) == 1
    assert (stints[0].start_min, stints[0].end_min) == (0.0, 90.0)
    assert stints[0].home_players == frozenset(HOME_XI)
    assert stints[0].duration_min == 90.0


def test_single_substitution_splits_the_match():
    stints = make_match([sub(60, HOME, "h11", "h12")])

    assert [(s.start_min, s.end_min) for s in stints] == [(0.0, 60.0), (60.0, 90.0)]
    assert "h11" in stints[0].home_players and "h12" not in stints[0].home_players
    assert "h12" in stints[1].home_players and "h11" not in stints[1].home_players
    # The opposition set is untouched by a home substitution.
    assert stints[0].away_players == stints[1].away_players == frozenset(AWAY_XI)


def test_simultaneous_substitutions_produce_one_boundary():
    """Two subs in the same minute must not create a zero-length stint."""
    stints = make_match([sub(60, HOME, "h11", "h12"), sub(60, HOME, "h10", "h13")])

    assert len(stints) == 2
    assert all(s.duration_min > 0 for s in stints)
    assert {"h12", "h13"} <= stints[1].home_players
    assert not {"h10", "h11"} & stints[1].home_players


def test_red_card_leaves_the_side_short():
    stints = make_match([red(30, AWAY, "a5")])

    assert len(stints[1].away_players) == 10
    assert len(stints[1].home_players) == 11
    frame = stints_to_frame(stints)
    # Positive imbalance means the home side has the extra player.
    assert frame["red_card_imbalance"].to_list() == [0, 1]


def test_goals_split_stints_and_carry_score_forward():
    stints = make_match([goal(20, HOME), goal(70, AWAY)])

    assert [(s.home_score, s.away_score) for s in stints] == [(0, 0), (1, 0), (1, 1)]
    assert [s.start_min for s in stints] == [0.0, 20.0, 70.0]


def test_split_on_goals_can_be_disabled():
    assert len(make_match([goal(20, HOME)], split_on_goals=False)) == 1


def test_events_in_stoppage_time_extend_the_match():
    """A 90+3 substitution must still give the incoming player a real interval."""
    stints = make_match([sub("90+3", HOME, "h11", "h12")])

    assert len(stints) == 2
    assert stints[0].end_min == 93.0
    assert stints[-1].end_min == 94.0
    assert stints[-1].duration_min > 0
    assert "h12" in stints[-1].home_players


def test_regulation_length_is_unaffected_by_ordinary_events():
    """Extending for stoppage time must not lengthen a match with no late events."""
    stints = make_match([sub(60, HOME, "h11", "h12")])

    assert stints[-1].end_min == 90.0


def test_events_are_sorted_regardless_of_input_order():
    unordered = make_match([sub(80, HOME, "h10", "h13"), sub(60, HOME, "h11", "h12")])

    assert [s.start_min for s in unordered] == [0.0, 60.0, 80.0]


def test_five_substitutions_are_handled():
    """Five subs became legal in 2020; the pre-2020 assumption of three breaks here."""
    events = [sub(60 + i, HOME, f"h{11 - i}", f"h{12 + i}") for i in range(5)]

    stints = make_match(events)

    assert len(stints) == 6
    assert all(len(s.home_players) == 11 for s in stints)


# --------------------------------------------------------------------------- #
# Minutes reconciliation - the core correctness check
# --------------------------------------------------------------------------- #


def test_every_stint_has_eleven_a_side_without_red_cards():
    events = [sub(55, HOME, "h9", "h12"), sub(70, AWAY, "a9", "a12"), goal(80, AWAY)]

    for stint in make_match(events):
        assert len(stint.home_players) == 11
        assert len(stint.away_players) == 11


def test_derived_minutes_match_expectations():
    events = [
        sub(60, HOME, "h11", "h12"),
        red(75, AWAY, "a5"),
        goal(80, HOME),
    ]
    minutes = player_minutes_from_stints(stints_to_frame(make_match(events)))
    lookup = dict(zip(minutes["player_id"], minutes["minutes"], strict=True))

    assert lookup["h11"] == 60.0  # started, off on the hour
    assert lookup["h12"] == 30.0  # on for the last half hour
    assert lookup["a5"] == 75.0  # sent off
    assert lookup["h1"] == 90.0  # played the full match
    # A substituted-off player and their replacement together account for 90.
    assert lookup["h11"] + lookup["h12"] == 90.0


def test_total_minutes_equal_players_on_pitch_times_duration():
    events = [sub(60, HOME, "h11", "h12"), red(30, AWAY, "a5")]
    frame = stints_to_frame(make_match(events))
    minutes = player_minutes_from_stints(frame)

    expected = (frame["duration_min"] * (frame["n_home"] + frame["n_away"])).sum()
    assert minutes["minutes"].sum() == pytest.approx(expected)


def test_substituted_player_does_not_reappear():
    stints = make_match([sub(60, HOME, "h11", "h12")])

    assert all("h11" not in s.home_players for s in stints[1:])


# --------------------------------------------------------------------------- #
# Robustness
# --------------------------------------------------------------------------- #


def test_strict_mode_raises_on_impossible_substitution():
    with pytest.raises(StintReconstructionError, match="non-playing"):
        make_match([sub(60, HOME, "not-in-squad", "h12")], strict=True)


def test_lenient_mode_skips_bad_events():
    """One malformed record must not cost us the whole match."""
    stints = make_match([sub(60, HOME, "not-in-squad", "h12")], strict=False)

    assert "h12" in stints[-1].home_players
    assert len(stints[-1].home_players) == 12  # the bad removal is visible, not silent


def test_red_card_for_already_substituted_player_is_a_noop():
    events = [sub(60, HOME, "h11", "h12"), red(70, HOME, "h11")]

    stints = make_match(events, strict=False)

    assert all(len(s.home_players) == 11 for s in stints)


def test_unknown_team_is_rejected_in_strict_mode():
    with pytest.raises(StintReconstructionError, match="unknown team"):
        make_match([goal(20, "SOMEONE_ELSE")], strict=True)


def test_unrecognised_event_types_are_ignored():
    yellow = {
        "minute": 30,
        "event_type": "yellow_card",
        "team_id": HOME,
        "player_id": "h5",
        "player_in_id": None,
    }

    assert len(make_match([yellow])) == 1


# --------------------------------------------------------------------------- #
# Frames and shot assignment
# --------------------------------------------------------------------------- #


def test_empty_stint_list_yields_typed_empty_frame():
    frame = stints_to_frame([])

    assert frame.is_empty()
    assert frame.schema["home_players"] == pl.List(pl.String)


def test_shot_xg_is_conserved_and_assigned_to_the_right_stint():
    frame = stints_to_frame(make_match([sub(60, HOME, "h11", "h12")]))
    shots = pl.DataFrame(
        {
            "match_id": ["m1", "m1", "m1"],
            "minute": [10.0, 65.0, 88.0],
            "xg": [0.10, 0.25, 0.40],
            "is_home": [True, False, True],
        }
    )

    result = assign_shots_to_stints(frame, shots)

    # Total xG is conserved - the invariant that catches lost or duplicated shots.
    assert result["xg_home"].sum() + result["xg_away"].sum() == pytest.approx(0.75)
    first, second = result.sort("seq").to_dicts()
    assert first["xg_home"] == pytest.approx(0.10)
    assert first["xg_away"] == pytest.approx(0.0)
    assert second["xg_home"] == pytest.approx(0.40)
    assert second["xg_away"] == pytest.approx(0.25)
    assert second["xg_diff"] == pytest.approx(0.40 - 0.25)


def test_stoppage_time_shots_are_clamped_into_the_final_stint():
    """A shot after the last boundary must still be counted, not dropped."""
    frame = stints_to_frame(make_match([sub(60, HOME, "h11", "h12")]))
    shots = pl.DataFrame({"match_id": ["m1"], "minute": [94.0], "xg": [0.5], "is_home": [True]})

    result = assign_shots_to_stints(frame, shots)

    assert result["xg_home"].sum() == pytest.approx(0.5)


def test_stints_without_shots_get_zero_not_null():
    frame = stints_to_frame(make_match([sub(60, HOME, "h11", "h12")]))
    shots = pl.DataFrame({"match_id": ["m1"], "minute": [10.0], "xg": [0.3], "is_home": [True]})

    result = assign_shots_to_stints(frame, shots)

    assert result["xg_home"].null_count() == 0
    assert result["xg_away"].null_count() == 0


def test_no_shots_at_all_yields_zero_columns():
    frame = stints_to_frame(make_match([]))
    empty = pl.DataFrame(
        schema={
            "match_id": pl.String,
            "minute": pl.Float64,
            "xg": pl.Float64,
            "is_home": pl.Boolean,
        }
    )

    result = assign_shots_to_stints(frame, empty)

    assert result["xg_diff"].to_list() == [0.0]
