"""Descriptive on/off splits: team performance with and without a player.

This is MASTER_PLAN §3.1 and §3.2. It is kept because it is interpretable and
it is what football fans actually want to read, but it is **not** the headline
metric — see `src.analytics.rapm` for that. On/off is reported here with an
explicit sample-size flag precisely because it is unreliable for most players:
a regular starter misses only a handful of matches a season, and the comparison
cannot separate them from the ten teammates they share a pitch with.

Definitions
-----------
* **ON**  — matches the player started.
* **OFF** — matches their team played in which the player did not start
  (unused substitute, benched, injured or not in the squad).

Elo adjustment
--------------
MASTER_PLAN specifies ``Adjusted = Raw × (1 + (OpponentElo − AvgElo) / ScaleFactor)``
but leaves ``ScaleFactor`` to be "determined through analysis". It is fitted
here rather than guessed — see :func:`fit_scale_factor` for the derivation.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import polars as pl

DEFAULT_METRICS: tuple[str, ...] = (
    "points",
    "goals_for",
    "goals_against",
    "xg_for",
    "xg_against",
    "possession",
    "passes",
)
"""Team-level metrics from MASTER_PLAN §3.1. Missing columns are skipped."""

DEFAULT_MIN_OFF_MATCHES = 5
"""Below this, an on/off differential is dominated by noise. Configurable per
MASTER_PLAN's 'minimum off game threshold' requirement."""


class OnOffInputError(ValueError):
    """Raised when the input frames are missing required columns."""


def _require(frame: pl.DataFrame, columns: Sequence[str], name: str) -> None:
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise OnOffInputError(f"{name} is missing required columns: {', '.join(missing)}")


def fit_scale_factor(
    values: np.ndarray | Sequence[float],
    opponent_elo: np.ndarray | Sequence[float],
    *,
    average_elo: float | None = None,
) -> float | None:
    """Fit the Elo ``ScaleFactor`` that makes a metric opponent-neutral.

    A team metric depends roughly linearly on opponent strength::

        E[stat | elo] = a + b * (elo - avg_elo)

    where ``b`` is negative for attacking metrics (harder against good sides).
    We want the adjusted value to have no residual dependence on the opponent::

        Adjusted = stat * (1 + (elo - avg_elo) / S)
        E[Adjusted] ~= a + (elo - avg_elo) * (b + a / S)

    which is flat when ``b + a / S = 0``, so ``S = -a / b``.

    The cancellation is only first order. The exact product leaves a
    ``b * (elo - avg_elo)**2 / S`` term, so a small residual dependence on
    opponent strength survives adjustment - typically a couple of percent of
    the raw effect. This is a limitation of MASTER_PLAN's multiplicative form,
    not of the fitting; the RAPM model handles opponent strength additively and
    does not suffer from it.

    Args:
        values: Observed metric, one entry per team-match.
        opponent_elo: Opponent Elo rating for the same team-matches.
        average_elo: League average Elo. Defaults to the mean of
            ``opponent_elo``.

    Returns:
        The fitted scale factor, or None when the metric has no usable
        dependence on opponent strength (a flat or near-flat slope), in which
        case no adjustment should be applied.

    Example:
        >>> import numpy as np
        >>> elo = np.array([1400.0, 1500.0, 1600.0, 1700.0])
        >>> # a = 1.5 at average Elo, slope -0.001 per Elo point
        >>> stat = 1.5 - 0.001 * (elo - elo.mean())
        >>> round(fit_scale_factor(stat, elo))
        1500
    """
    y = np.asarray(values, dtype=np.float64)
    elo = np.asarray(opponent_elo, dtype=np.float64)
    if y.size < 3 or elo.size != y.size:
        return None

    finite = np.isfinite(y) & np.isfinite(elo)
    y, elo = y[finite], elo[finite]
    if y.size < 3 or np.ptp(elo) == 0:
        return None

    centre = float(np.mean(elo)) if average_elo is None else average_elo
    design = np.column_stack([np.ones_like(elo), elo - centre])
    (intercept, slope), *_ = np.linalg.lstsq(design, y, rcond=None)

    # A flat slope means the metric does not respond to opponent strength, so
    # there is nothing to correct and S would blow up to infinity.
    if not np.isfinite(slope) or abs(slope) < 1e-9 or intercept == 0:
        return None

    scale = -intercept / slope
    return float(scale) if np.isfinite(scale) and scale != 0 else None


def elo_adjust(
    values: pl.Expr | str,
    opponent_elo: pl.Expr | str,
    scale_factor: float,
    average_elo: float,
) -> pl.Expr:
    """Apply the MASTER_PLAN Elo adjustment to a metric.

    Args:
        values: Column or expression holding the raw metric.
        opponent_elo: Column or expression holding the opponent's Elo.
        scale_factor: Normalising constant, ideally from :func:`fit_scale_factor`.
        average_elo: League average Elo.

    Returns:
        An expression evaluating to ``Raw × (1 + (OpponentElo − AvgElo) / S)``.
    """
    raw = pl.col(values) if isinstance(values, str) else values
    elo = pl.col(opponent_elo) if isinstance(opponent_elo, str) else opponent_elo
    return raw * (1.0 + (elo - average_elo) / scale_factor)


def build_appearances(
    starts: pl.DataFrame,
    team_match: pl.DataFrame,
    *,
    restrict_to_spell: bool = True,
) -> pl.DataFrame:
    """Expand starts into a full ON/OFF row per player per team-match.

    A player's OFF matches are their team's matches in which they did not
    start. That set cannot be read off an appearance table alone — an unused
    substitute leaves no appearance row at all — so it is built by crossing
    each player against every match their team played.

    Args:
        starts: Rows for matches a player **started**, with ``match_id``,
            ``player_id`` and ``team_id``.
        team_match: One row per team per match, with ``match_id``, ``team_id``
            and (when ``restrict_to_spell``) ``date``.
        restrict_to_spell: Limit a player's OFF matches to the window between
            their first and last start for that team. Without this, a January
            signing is charged with their new club's entire first half of the
            season as OFF matches, which badly inflates the differential.

    Returns:
        Frame with ``player_id``, ``team_id``, ``match_id`` and ``started``.

    Raises:
        OnOffInputError: If required columns are absent.
    """
    _require(starts, ["match_id", "player_id", "team_id"], "starts")
    required = ["match_id", "team_id"] + (["date"] if restrict_to_spell else [])
    _require(team_match, required, "team_match")

    started = starts.select("match_id", "player_id", "team_id").unique()
    player_teams = started.select("player_id", "team_id").unique()

    candidates = player_teams.join(
        team_match.select(required),
        on="team_id",
        how="inner",
    )

    if restrict_to_spell:
        spells = (
            started.join(team_match.select("match_id", "date"), on="match_id", how="inner")
            .group_by("player_id", "team_id")
            .agg(
                pl.col("date").min().alias("spell_start"),
                pl.col("date").max().alias("spell_end"),
            )
        )
        candidates = candidates.join(spells, on=["player_id", "team_id"], how="inner").filter(
            pl.col("date").is_between(pl.col("spell_start"), pl.col("spell_end"))
        )

    return (
        candidates.join(
            started.with_columns(started=pl.lit(True)),
            on=["player_id", "team_id", "match_id"],
            how="left",
        )
        .with_columns(pl.col("started").fill_null(False))
        .select("player_id", "team_id", "match_id", "started")
        .unique()
        .sort("player_id", "team_id", "match_id")
    )


def add_points(team_match: pl.DataFrame) -> pl.DataFrame:
    """Derive league points and result flags from goals, if not already present.

    Args:
        team_match: One row per team per match with ``goals_for`` and
            ``goals_against``.

    Returns:
        The frame with ``points``, ``win``, ``draw`` and ``loss`` columns added.
    """
    _require(team_match, ["goals_for", "goals_against"], "team_match")
    win = pl.col("goals_for") > pl.col("goals_against")
    draw = pl.col("goals_for") == pl.col("goals_against")

    return team_match.with_columns(
        win=win.cast(pl.Int8),
        draw=draw.cast(pl.Int8),
        loss=(~win & ~draw).cast(pl.Int8),
        points=pl.when(win).then(3).when(draw).then(1).otherwise(0).cast(pl.Int16),
    )


def compute_on_off(
    starts: pl.DataFrame,
    team_match: pl.DataFrame,
    *,
    metrics: Sequence[str] = DEFAULT_METRICS,
    min_off_matches: int = DEFAULT_MIN_OFF_MATCHES,
    restrict_to_spell: bool = True,
    elo_column: str | None = None,
) -> pl.DataFrame:
    """Compute per-player ON/OFF team metrics and their differentials.

    Args:
        starts: Matches each player started (``match_id``, ``player_id``,
            ``team_id``).
        team_match: One row per team per match, carrying the metric columns and
            ``date``. ``points``/``win``/``draw``/``loss`` are derived if absent.
        metrics: Metric columns to split. Columns not present are skipped
            rather than raising, so a provider missing e.g. possession still works.
        min_off_matches: Threshold below which ``sufficient_sample`` is False.
        restrict_to_spell: See :func:`build_appearances`.
        elo_column: Opponent Elo column in ``team_match``. When given, each
            metric additionally gets an Elo-adjusted ON/OFF/differential set,
            with the scale factor fitted per metric by :func:`fit_scale_factor`.

    Returns:
        One row per (player_id, team_id) with ``matches_on``, ``matches_off``,
        ``sufficient_sample``, and ``{metric}_on`` / ``{metric}_off`` /
        ``{metric}_diff`` for each available metric (plus ``{metric}_adj_*``
        when ``elo_column`` is supplied).

    Note:
        Differentials are ON minus OFF, so a positive ``goals_against_diff``
        means the team conceded **more** with the player, which is bad. Only
        the direction of the underlying metric tells you which way is good.
    """
    if "points" not in team_match.columns:
        team_match = add_points(team_match)

    available = [m for m in (*metrics, "win", "draw", "loss") if m in team_match.columns]
    if not available:
        raise OnOffInputError("team_match contains none of the requested metric columns.")

    appearances = build_appearances(starts, team_match, restrict_to_spell=restrict_to_spell)

    columns = ["match_id", "team_id", *available]
    adjusted_names: list[str] = []
    if elo_column is not None:
        _require(team_match, [elo_column], "team_match")
        columns.append(elo_column)

    joined = appearances.join(team_match.select(columns), on=["match_id", "team_id"], how="inner")

    if elo_column is not None:
        elo_values = joined[elo_column].to_numpy()
        average_elo = float(np.nanmean(elo_values))
        for metric in available:
            scale = fit_scale_factor(joined[metric].to_numpy(), elo_values, average_elo=average_elo)
            if scale is None:
                continue
            name = f"{metric}_adj"
            joined = joined.with_columns(
                elo_adjust(metric, elo_column, scale, average_elo).alias(name)
            )
            adjusted_names.append(name)

    all_metrics = [*available, *adjusted_names]
    aggregations = [
        pl.col("started").sum().cast(pl.Int32).alias("matches_on"),
        (~pl.col("started")).sum().cast(pl.Int32).alias("matches_off"),
    ]
    for metric in all_metrics:
        aggregations.append(pl.col(metric).filter(pl.col("started")).mean().alias(f"{metric}_on"))
        aggregations.append(pl.col(metric).filter(~pl.col("started")).mean().alias(f"{metric}_off"))

    summary = joined.group_by("player_id", "team_id").agg(aggregations)

    return (
        summary.with_columns(
            [
                (pl.col(f"{metric}_on") - pl.col(f"{metric}_off")).alias(f"{metric}_diff")
                for metric in all_metrics
            ]
            + [
                (pl.col("matches_off") >= min_off_matches).alias("sufficient_sample"),
            ]
        )
        .sort("player_id", "team_id")
        .select(
            "player_id",
            "team_id",
            "matches_on",
            "matches_off",
            "sufficient_sample",
            *[f"{m}_{suffix}" for m in all_metrics for suffix in ("on", "off", "diff")],
        )
    )
