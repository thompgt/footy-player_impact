"""Stint reconstruction: intervals during which the on-pitch player set is constant.

A *stint* is a half-open interval ``[start_min, end_min)`` of a match during
which neither side's set of on-pitch players changes and the score does not
change. Boundaries are created by kickoff, every substitution, every red card,
every goal, and full time.

Stints are the unit of observation for RAPM (see `src.analytics.rapm`): each one
contributes a duration-weighted row recording which players were on the pitch
and how much xG each side generated while they were.

This module is deliberately **source-agnostic**. It consumes the normalised
schemas documented below, so swapping the upstream provider only requires a new
transformer, never a change here.

Input schemas
-------------
``lineups`` (one row per player per match):
    match_id: str, player_id: str, team_id: str, is_home: bool, started: bool

``events`` (one row per match event):
    match_id: str, minute: float, event_type: str, team_id: str,
    player_id: str | None, player_in_id: str | None

    ``event_type`` is one of ``substitution``, ``red_card``, ``goal``.
    For ``substitution``, ``player_id`` leaves and ``player_in_id`` enters.
    For ``red_card``, ``player_id`` leaves.
    For ``goal``, ``team_id`` is the team **credited with the goal** (so an own
    goal must be recorded against the benefiting team, not the scorer's team).

Minutes are floats measured from kickoff, with stoppage time added to the
preceding period: ``45+2`` is ``47.0`` and ``90+3`` is ``93.0``. Use
:func:`parse_minute` to normalise provider strings.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

import polars as pl

# Event type constants. Any other value in the events frame is ignored, so a
# provider emitting yellow cards or VAR events costs nothing.
SUBSTITUTION = "substitution"
RED_CARD = "red_card"
GOAL = "goal"

EventType = Literal["substitution", "red_card", "goal"]

REGULATION_MINUTES = 90.0
"""Nominal full-time. The real match end is extended if events run past it."""

# The trailing mark varies by provider. FBref emits a Unicode right single
# quotation mark (U+2019), as in "23’" and "90+1’", not an ASCII apostrophe -
# matching only "'" silently drops every event and yields one stint per match.
_MINUTE_MARKS = "'’ʼ´`"
_MINUTE_PATTERN = re.compile(rf"^\s*(\d+)\s*(?:\+\s*(\d+))?\s*[{_MINUTE_MARKS}]?\s*$")


class StintReconstructionError(ValueError):
    """Raised when a match's events are inconsistent with its lineup."""


def parse_minute(value: str | int | float | None) -> float | None:
    """Normalise a provider minute label to a float minute from kickoff.

    Stoppage time is added to the preceding period, so ``"45+2"`` becomes
    ``47.0``. This keeps minutes monotonic, which the interval logic relies on.

    Args:
        value: Minute as reported upstream, e.g. ``"67"``, ``"45+2"``, ``"90+3'"``
            or an already-numeric minute.

    Returns:
        The minute as a float, or ``None`` if ``value`` is null or unparseable.

    Example:
        >>> parse_minute("45+2")
        47.0
        >>> parse_minute(67)
        67.0
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)

    match = _MINUTE_PATTERN.match(str(value))
    if match is None:
        return None

    base = int(match.group(1))
    stoppage = int(match.group(2)) if match.group(2) else 0
    return float(base + stoppage)


@dataclass(frozen=True)
class Stint:
    """One interval of constant on-pitch personnel and constant score.

    Attributes:
        stint_id: Unique identifier, ``"{match_id}-{seq}"``.
        match_id: Match this stint belongs to.
        seq: Zero-based ordinal of the stint within the match.
        start_min: Inclusive start minute from kickoff.
        end_min: Exclusive end minute from kickoff.
        home_players: Player IDs on the pitch for the home side.
        away_players: Player IDs on the pitch for the away side.
        home_score: Home goals scored *before* this stint began.
        away_score: Away goals scored *before* this stint began.
    """

    stint_id: str
    match_id: str
    seq: int
    start_min: float
    end_min: float
    home_players: frozenset[str]
    away_players: frozenset[str]
    home_score: int
    away_score: int

    @property
    def duration_min(self) -> float:
        """Length of the stint in minutes."""
        return self.end_min - self.start_min


@dataclass
class _Side:
    """Mutable on-pitch state for one team while walking a match's events."""

    team_id: str
    on_pitch: set[str] = field(default_factory=set)
    score: int = 0


def build_match_stints(
    match_id: str,
    home_team_id: str,
    away_team_id: str,
    starters_home: set[str],
    starters_away: set[str],
    events: list[dict],
    *,
    split_on_goals: bool = True,
    strict: bool = False,
) -> list[Stint]:
    """Reconstruct the stints of a single match.

    Walks the match's events in minute order, mutating the on-pitch sets and
    emitting a stint whenever a boundary is crossed. Events sharing a minute are
    applied together, which is what makes simultaneous substitutions produce one
    boundary rather than several zero-length stints.

    Args:
        match_id: Identifier of the match.
        home_team_id: Team ID of the home side.
        away_team_id: Team ID of the away side.
        starters_home: Player IDs in the home starting XI.
        starters_away: Player IDs in the away starting XI.
        events: Event dicts with keys ``minute``, ``event_type``, ``team_id``,
            ``player_id`` and ``player_in_id``. Order does not matter; they are
            sorted here.
        split_on_goals: If True, goals end a stint. Score state is a RAPM
            control (teams that lead concede more xG), so a stint must not
            straddle a goal. Set False only for diagnostics.
        strict: If True, raise on inconsistencies such as substituting off a
            player who is not on the pitch. If False, the event is skipped so a
            single bad record cannot lose a whole season.

    Returns:
        Stints in chronological order. Zero-length stints are never emitted.

    Raises:
        StintReconstructionError: If ``strict`` is True and the events cannot be
            reconciled with the lineup.
    """
    home = _Side(home_team_id, set(starters_home))
    away = _Side(away_team_id, set(starters_away))

    def side_for(team_id: str) -> _Side | None:
        if team_id == home_team_id:
            return home
        if team_id == away_team_id:
            return away
        return None

    def complain(message: str) -> None:
        if strict:
            raise StintReconstructionError(f"{match_id}: {message}")

    relevant = [
        event
        for event in events
        if event.get("event_type") in {SUBSTITUTION, RED_CARD, GOAL}
        and parse_minute(event.get("minute")) is not None
    ]
    # Goals only matter as boundaries when we are splitting on score state, but
    # they always matter for tracking the score carried into later stints.
    for event in relevant:
        event["_minute"] = parse_minute(event["minute"])

    relevant.sort(key=lambda e: e["_minute"])

    # Full time is nominally 90', extended if anything happened later. Without
    # this, second-half stoppage-time events would fall outside the last stint.
    # The +1 matters: a substitution at 90+3 must leave the incoming player a
    # non-zero interval, otherwise the final stint is empty and dropped and the
    # substitution effectively never happened.
    last_event_min = max((e["_minute"] for e in relevant), default=0.0)
    match_end = max(REGULATION_MINUTES, last_event_min + 1.0)

    stints: list[Stint] = []
    cursor = 0.0
    seq = 0

    def emit(up_to: float) -> None:
        nonlocal cursor, seq
        # Zero-length stints carry no duration weight and make shot assignment
        # ambiguous, so they are dropped rather than emitted.
        if up_to <= cursor:
            return
        stints.append(
            Stint(
                stint_id=f"{match_id}-{seq}",
                match_id=match_id,
                seq=seq,
                start_min=cursor,
                end_min=up_to,
                home_players=frozenset(home.on_pitch),
                away_players=frozenset(away.on_pitch),
                home_score=home.score,
                away_score=away.score,
            )
        )
        seq += 1
        cursor = up_to

    index = 0
    while index < len(relevant):
        minute = relevant[index]["_minute"]
        group = []
        while index < len(relevant) and relevant[index]["_minute"] == minute:
            group.append(relevant[index])
            index += 1

        # Only close the current stint if something in this group actually
        # changes state we model; otherwise we would fragment for nothing.
        if any(
            event["event_type"] in {SUBSTITUTION, RED_CARD}
            or (event["event_type"] == GOAL and split_on_goals)
            for event in group
        ):
            emit(min(minute, match_end))

        for event in group:
            kind = event["event_type"]
            side = side_for(str(event.get("team_id")))
            if side is None:
                complain(f"event at {minute}' references unknown team {event.get('team_id')!r}")
                continue

            if kind == GOAL:
                side.score += 1

            elif kind == RED_CARD:
                player = event.get("player_id")
                if player in side.on_pitch:
                    side.on_pitch.discard(player)
                else:
                    # Reds shown to a substituted or benched player do not
                    # change the on-pitch set and are correctly a no-op.
                    complain(f"red card at {minute}' for off-pitch player {player!r}")

            elif kind == SUBSTITUTION:
                player_off = event.get("player_id")
                player_on = event.get("player_in_id")
                if player_off in side.on_pitch:
                    side.on_pitch.discard(player_off)
                else:
                    complain(f"sub at {minute}' takes off non-playing {player_off!r}")
                if player_on:
                    side.on_pitch.add(player_on)
                else:
                    complain(f"sub at {minute}' has no incoming player")

    emit(match_end)
    return stints


def stints_to_frame(stints: list[Stint]) -> pl.DataFrame:
    """Convert reconstructed stints to the ``fact_stint`` frame.

    Args:
        stints: Stints from :func:`build_match_stints`, possibly across matches.

    Returns:
        A frame with one row per stint. ``home_players`` and ``away_players``
        are list columns; ``score_diff`` is from the home side's perspective and
        ``red_card_imbalance`` is positive when the home side has more players.
    """
    schema = {
        "stint_id": pl.String,
        "match_id": pl.String,
        "seq": pl.Int32,
        "start_min": pl.Float64,
        "end_min": pl.Float64,
        "duration_min": pl.Float64,
        "home_players": pl.List(pl.String),
        "away_players": pl.List(pl.String),
        "n_home": pl.Int32,
        "n_away": pl.Int32,
        "home_score": pl.Int32,
        "away_score": pl.Int32,
        "score_diff": pl.Int32,
        "red_card_imbalance": pl.Int32,
    }
    if not stints:
        return pl.DataFrame(schema=schema)

    return pl.DataFrame(
        [
            {
                "stint_id": s.stint_id,
                "match_id": s.match_id,
                "seq": s.seq,
                "start_min": s.start_min,
                "end_min": s.end_min,
                "duration_min": s.duration_min,
                # Sorted so the output is deterministic across runs.
                "home_players": sorted(s.home_players),
                "away_players": sorted(s.away_players),
                "n_home": len(s.home_players),
                "n_away": len(s.away_players),
                "home_score": s.home_score,
                "away_score": s.away_score,
                "score_diff": s.home_score - s.away_score,
                "red_card_imbalance": len(s.home_players) - len(s.away_players),
            }
            for s in stints
        ],
        schema=schema,
    )


def player_minutes_from_stints(stints: pl.DataFrame) -> pl.DataFrame:
    """Derive per-player minutes by summing the stints they appear in.

    This is the reconciliation check for the whole module: derived minutes must
    match the provider's reported minutes. A mismatch means a substitution or
    red card was mishandled, which would silently corrupt every RAPM estimate.

    Args:
        stints: Output of :func:`stints_to_frame`.

    Returns:
        Frame with ``match_id``, ``player_id`` and ``minutes``.
    """
    sides = [
        stints.select(
            "match_id",
            "duration_min",
            pl.col(column).alias("player_id"),
        ).explode("player_id", empty_as_null=False)
        for column in ("home_players", "away_players")
    ]

    return (
        pl.concat(sides)
        .drop_nulls("player_id")
        .group_by("match_id", "player_id")
        .agg(pl.col("duration_min").sum().alias("minutes"))
        .sort("match_id", "player_id")
    )


def assign_shots_to_stints(stints: pl.DataFrame, shots: pl.DataFrame) -> pl.DataFrame:
    """Aggregate shot xG onto the stint containing each shot's minute.

    Args:
        stints: Output of :func:`stints_to_frame`.
        shots: Frame with ``match_id``, ``minute`` (float), ``xg`` and
            ``is_home`` (bool) identifying the shooting side.

    Returns:
        ``stints`` with ``xg_home``, ``xg_away`` and ``xg_diff`` columns added.
        Stints containing no shots get zeros, never nulls, so the RAPM design
        matrix has no gaps.

    Note:
        Assignment uses the half-open interval ``[start_min, end_min)``. Shots
        recorded after the final boundary — stoppage-time shots when the last
        event was earlier — are clamped into the final stint, so total xG is
        conserved. `sum(xg_home + xg_away) == sum(shots.xg)` per match is the
        invariant to test.
    """
    if shots.is_empty():
        return stints.with_columns(
            xg_home=pl.lit(0.0),
            xg_away=pl.lit(0.0),
            xg_diff=pl.lit(0.0),
        )

    # join_where + filter would be O(stints x shots); an as-of join on the stint
    # start minute is the linear equivalent and clamps trailing shots naturally.
    ordered_stints = stints.sort("match_id", "start_min")
    ordered_shots = shots.sort("match_id", "minute")

    assigned = ordered_shots.join_asof(
        ordered_stints.select("match_id", "start_min", "stint_id"),
        left_on="minute",
        right_on="start_min",
        by="match_id",
        strategy="backward",
        # Both sides are sorted immediately above; Polars cannot verify that
        # per-group and only warns, so skip the check rather than emit noise.
        check_sortedness=False,
    )

    totals = (
        assigned.drop_nulls("stint_id")
        .group_by("stint_id")
        .agg(
            pl.col("xg").filter(pl.col("is_home")).sum().alias("xg_home"),
            pl.col("xg").filter(~pl.col("is_home")).sum().alias("xg_away"),
        )
    )

    return (
        stints.join(totals, on="stint_id", how="left")
        .with_columns(
            pl.col("xg_home").fill_null(0.0),
            pl.col("xg_away").fill_null(0.0),
        )
        .with_columns(xg_diff=pl.col("xg_home") - pl.col("xg_away"))
    )
