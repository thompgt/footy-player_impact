"""Ridge-regularised adjusted plus-minus (RAPM) on stint-level xG.

Model
-----
Each stint contributes **two** rows, one per attacking direction:

===============  =======================================================
Row              Response
===============  =======================================================
home attacking   home xG during the stint, scaled to per-96 minutes
away attacking   away xG during the stint, scaled to per-96 minutes
===============  =======================================================

For a given row, every player on the **attacking** side gets a ``+1`` in their
*offensive* column and every player on the **defending** side gets a ``+1`` in
their *defensive* column. So:

* ``o_p`` — xG per 96 that player *p* adds to their own team's attack.
* ``d_p`` — xG per 96 that player *p* concedes to the opposing attack, so
  **lower is better** for defenders.
* ``total_p = o_p - d_p`` — net xG per 96.

Rows are weighted by stint duration, so a 40-minute stint counts ten times a
4-minute one.

Why ridge
---------
Two problems make unpenalised plus-minus useless in football, and ridge
addresses both:

* **Collinearity.** Teammates share the pitch almost always, so the design
  matrix is near-singular and OLS coefficients explode in offsetting pairs.
* **Small samples.** A fringe player with 200 minutes has almost no
  information. Shrinkage pulls them toward the league average rather than
  letting noise put them atop the leaderboard.

Controls
--------
Confounders are removed by residualising the response on control variables
first (weighted OLS), then fitting the ridge to the residual. This keeps the
penalty off the controls — `sklearn`'s ``Ridge`` would otherwise shrink them
along with the player coefficients, which is not what we want.

The controls are home advantage, **defending-team Elo**, score state and player
imbalance. Note it is deliberately the *defending* team's Elo, not the Elo
difference: controlling for the attacking team's own strength would absorb
exactly the player quality we are trying to measure.

Identifiability
---------------
Every row has the same number of attacking and defending entries, so the player
columns are collinear with an intercept. The ridge penalty still yields a unique
solution, but it means coefficients are only interpretable **relative to a
shrunk league-average player**, not on an absolute scale. Compare players to
each other, never to zero in isolation.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import polars as pl
import scipy.sparse as sp
from sklearn.linear_model import Ridge
from sklearn.model_selection import GroupKFold

MINUTES_PER_MATCH = 96.0
"""Scaling denominator. 96 rather than 90 to reflect typical played time."""

DEFAULT_ALPHAS: tuple[float, ...] = (
    30.0,
    100.0,
    300.0,
    1_000.0,
    3_000.0,
    10_000.0,
    30_000.0,
)
"""Ridge penalties to search. Football RAPM optima are large - the signal per
stint is tiny, so heavy shrinkage usually wins."""

CONTROL_COLUMNS = ("is_home_attacking", "defending_elo", "score_diff", "player_imbalance")


class InsufficientDataError(ValueError):
    """Raised when there are too few stints to fit a meaningful model."""


@dataclass(frozen=True)
class RapmDataset:
    """Design matrix and response for a RAPM fit.

    Attributes:
        player_matrix: Sparse ``(n_rows, 2 * n_players)`` matrix. The first
            ``n_players`` columns are offensive, the rest defensive.
        controls: Dense ``(n_rows, n_controls)`` control matrix, with an
            intercept column prepended.
        y: Response - xG per 96 minutes for the attacking side of each row.
        weights: Stint duration in minutes, used as regression weights.
        groups: Match ID per row, for cross-validation grouping.
        players: Player IDs, in the column order of ``player_matrix``.
        control_names: Names matching ``controls`` columns.
    """

    player_matrix: sp.csr_matrix
    controls: np.ndarray
    y: np.ndarray
    weights: np.ndarray
    groups: np.ndarray
    players: list[str]
    control_names: list[str]

    @property
    def n_players(self) -> int:
        """Number of distinct players in the design."""
        return len(self.players)

    @property
    def n_rows(self) -> int:
        """Number of regression rows (two per stint)."""
        return self.y.shape[0]


@dataclass(frozen=True)
class RapmFit:
    """Result of fitting RAPM.

    Attributes:
        coefficients: One row per player with offensive, defensive and total
            ratings in xG per 96 minutes.
        alpha: Selected ridge penalty.
        cv_scores: Mean out-of-sample MSE per candidate alpha.
        control_coefficients: Fitted control effects, for diagnostics.
    """

    coefficients: pl.DataFrame
    alpha: float
    cv_scores: dict[float, float]
    control_coefficients: dict[str, float]


def build_dataset(
    stints: pl.DataFrame,
    *,
    elo: pl.DataFrame | None = None,
    min_stint_minutes: float = 1.0,
) -> RapmDataset:
    """Turn a stint frame into a RAPM design matrix.

    Args:
        stints: Output of :func:`src.analytics.stints.assign_shots_to_stints`.
            Requires ``match_id``, ``duration_min``, ``home_players``,
            ``away_players``, ``xg_home``, ``xg_away``, ``score_diff``,
            ``red_card_imbalance``.
        elo: Optional frame with ``match_id``, ``home_elo``, ``away_elo``. When
            absent, the Elo control is held constant and contributes nothing.
        min_stint_minutes: Drop stints shorter than this. Very short stints
            carry almost no information but produce extreme per-96 responses,
            so they add variance without adding signal.

    Returns:
        The assembled dataset.

    Raises:
        InsufficientDataError: If no stints survive filtering.
    """
    frame = stints.filter(pl.col("duration_min") >= min_stint_minutes)
    if frame.is_empty():
        raise InsufficientDataError(f"No stints of at least {min_stint_minutes} minutes to fit on.")

    if elo is not None:
        frame = frame.join(
            elo.select("match_id", "home_elo", "away_elo"), on="match_id", how="left"
        )
    if "home_elo" not in frame.columns:
        frame = frame.with_columns(home_elo=pl.lit(0.0), away_elo=pl.lit(0.0))

    frame = frame.with_columns(
        pl.col("home_elo").fill_null(0.0),
        pl.col("away_elo").fill_null(0.0),
    )

    # Stable, deterministic column ordering.
    players = sorted(
        set(frame["home_players"].explode(empty_as_null=False).drop_nulls().to_list())
        | set(frame["away_players"].explode(empty_as_null=False).drop_nulls().to_list())
    )
    index = {player: i for i, player in enumerate(players)}
    n_players = len(players)

    rows: list[int] = []
    cols: list[int] = []
    y: list[float] = []
    weights: list[float] = []
    groups: list[str] = []
    controls: list[list[float]] = []

    row = 0
    for stint in frame.iter_rows(named=True):
        duration = stint["duration_min"]
        home = stint["home_players"]
        away = stint["away_players"]

        # (attacking players, defending players, xG, is_home, defending Elo,
        #  score diff and player imbalance from the attacker's perspective)
        directions = (
            (
                home,
                away,
                stint["xg_home"],
                1.0,
                stint["away_elo"],
                float(stint["score_diff"]),
                float(stint["red_card_imbalance"]),
            ),
            (
                away,
                home,
                stint["xg_away"],
                0.0,
                stint["home_elo"],
                float(-stint["score_diff"]),
                float(-stint["red_card_imbalance"]),
            ),
        )

        for attackers, defenders, xg, is_home, def_elo, score_diff, imbalance in directions:
            for player in attackers:
                rows.append(row)
                cols.append(index[player])
            for player in defenders:
                rows.append(row)
                cols.append(n_players + index[player])

            y.append(xg / duration * MINUTES_PER_MATCH)
            weights.append(duration)
            groups.append(stint["match_id"])
            controls.append([1.0, is_home, def_elo, score_diff, imbalance])
            row += 1

    player_matrix = sp.coo_matrix(
        (np.ones(len(rows), dtype=np.float64), (rows, cols)),
        shape=(row, 2 * n_players),
    ).tocsr()

    control_array = np.asarray(controls, dtype=np.float64)
    # Centre the Elo control so the intercept stays interpretable and the
    # normal equations stay well conditioned (raw Elo is ~1500-2000).
    elo_column = control_array[:, 2]
    if elo_column.any():
        control_array[:, 2] = elo_column - elo_column.mean()

    return RapmDataset(
        player_matrix=player_matrix,
        controls=control_array,
        y=np.asarray(y, dtype=np.float64),
        weights=np.asarray(weights, dtype=np.float64),
        groups=np.asarray(groups),
        players=players,
        control_names=["intercept", *CONTROL_COLUMNS],
    )


def _residualise(
    controls: np.ndarray,
    y: np.ndarray,
    weights: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Remove control effects from the response by weighted least squares.

    Args:
        controls: Control matrix including an intercept column.
        y: Response vector.
        weights: Regression weights.

    Returns:
        Tuple of (residual response, fitted control coefficients).
    """
    sqrt_w = np.sqrt(weights)[:, None]
    beta, *_ = np.linalg.lstsq(controls * sqrt_w, y * sqrt_w.ravel(), rcond=None)
    return y - controls @ beta, beta


def _fit_ridge(
    matrix: sp.csr_matrix,
    target: np.ndarray,
    weights: np.ndarray,
    alpha: float,
) -> np.ndarray:
    """Fit a weighted ridge with no intercept and return the coefficients."""
    model = Ridge(alpha=alpha, fit_intercept=False, solver="sparse_cg", tol=1e-8)
    model.fit(matrix, target, sample_weight=weights)
    return model.coef_


def select_alpha(
    dataset: RapmDataset,
    *,
    alphas: tuple[float, ...] = DEFAULT_ALPHAS,
    n_splits: int = 5,
) -> tuple[float, dict[float, float]]:
    """Choose the ridge penalty by cross-validation grouped on match.

    Grouping on match is essential. Both rows of a stint, and every stint of a
    match, share the same players and the same match context; splitting on rows
    would leak that context across folds and select a penalty far too small.

    Args:
        dataset: Design built by :func:`build_dataset`.
        alphas: Candidate penalties.
        n_splits: Number of CV folds.

    Returns:
        Tuple of (best alpha, mean weighted out-of-sample MSE per alpha).

    Raises:
        InsufficientDataError: If there are fewer matches than folds.
    """
    n_matches = len(np.unique(dataset.groups))
    if n_matches < n_splits:
        raise InsufficientDataError(
            f"Need at least {n_splits} matches for {n_splits}-fold CV, got {n_matches}."
        )

    residual, _ = _residualise(dataset.controls, dataset.y, dataset.weights)
    splitter = GroupKFold(n_splits=n_splits)
    scores: dict[float, float] = {}

    for alpha in alphas:
        fold_scores = []
        for train_idx, test_idx in splitter.split(dataset.player_matrix, residual, dataset.groups):
            coef = _fit_ridge(
                dataset.player_matrix[train_idx],
                residual[train_idx],
                dataset.weights[train_idx],
                alpha,
            )
            predicted = dataset.player_matrix[test_idx] @ coef
            error = residual[test_idx] - predicted
            test_weights = dataset.weights[test_idx]
            fold_scores.append(float(np.average(error**2, weights=test_weights)))
        scores[alpha] = float(np.mean(fold_scores))

    return min(scores, key=scores.__getitem__), scores


def fit(
    dataset: RapmDataset,
    *,
    alpha: float | None = None,
    alphas: tuple[float, ...] = DEFAULT_ALPHAS,
    n_splits: int = 5,
) -> RapmFit:
    """Fit RAPM and return per-player offensive, defensive and total ratings.

    Args:
        dataset: Design built by :func:`build_dataset`.
        alpha: Ridge penalty. If None, chosen by :func:`select_alpha`.
        alphas: Candidate penalties when ``alpha`` is None.
        n_splits: CV folds when ``alpha`` is None.

    Returns:
        The fitted model. ``coefficients`` has one row per player with
        ``o_rapm``, ``d_rapm`` and ``rapm`` in xG per 96 minutes.
    """
    cv_scores: dict[float, float] = {}
    if alpha is None:
        alpha, cv_scores = select_alpha(dataset, alphas=alphas, n_splits=n_splits)

    residual, control_beta = _residualise(dataset.controls, dataset.y, dataset.weights)
    coef = _fit_ridge(dataset.player_matrix, residual, dataset.weights, alpha)

    n = dataset.n_players
    offensive = coef[:n]
    defensive = coef[n:]

    coefficients = pl.DataFrame(
        {
            "player_id": dataset.players,
            "o_rapm": offensive,
            "d_rapm": defensive,
            # Defensive coefficients measure xG conceded, so they subtract.
            "rapm": offensive - defensive,
        }
    ).sort("rapm", descending=True)

    return RapmFit(
        coefficients=coefficients,
        alpha=alpha,
        cv_scores=cv_scores,
        control_coefficients=dict(zip(dataset.control_names, control_beta, strict=True)),
    )


def bootstrap_intervals(
    dataset: RapmDataset,
    alpha: float,
    *,
    n_boot: int = 200,
    level: float = 0.90,
    seed: int = 0,
) -> pl.DataFrame:
    """Estimate credible intervals by resampling matches with replacement.

    Matches, not rows, are the resampling unit: rows within a match are highly
    dependent, so resampling rows would badly understate uncertainty.

    Resampling is implemented by multiplying regression weights rather than
    rebuilding the matrix. For weighted least squares these are exactly
    equivalent - duplicating a row k times is identical to scaling its weight by
    k - and it avoids reallocating a large sparse matrix on every iteration.

    Args:
        dataset: Design built by :func:`build_dataset`.
        alpha: Ridge penalty, normally taken from a prior :func:`fit`.
        n_boot: Number of bootstrap replicates.
        level: Credible interval mass, e.g. 0.90 for a 5th-95th percentile band.
        seed: Seed for reproducibility.

    Returns:
        Frame with ``player_id`` plus ``rapm_low`` / ``rapm_high`` and the same
        for ``o_rapm`` and ``d_rapm``.
    """
    rng = np.random.default_rng(seed)
    residual, _ = _residualise(dataset.controls, dataset.y, dataset.weights)

    unique_matches, match_codes = np.unique(dataset.groups, return_inverse=True)
    n_matches = len(unique_matches)
    n = dataset.n_players

    draws = np.empty((n_boot, 2 * n), dtype=np.float64)
    for i in range(n_boot):
        counts = np.bincount(
            rng.integers(0, n_matches, size=n_matches),
            minlength=n_matches,
        )
        boot_weights = dataset.weights * counts[match_codes]
        # Rows from matches drawn zero times get weight 0 and drop out.
        draws[i] = _fit_ridge(dataset.player_matrix, residual, boot_weights, alpha)

    tail = (1.0 - level) / 2.0
    low = np.quantile(draws, tail, axis=0)
    high = np.quantile(draws, 1.0 - tail, axis=0)
    total = draws[:, :n] - draws[:, n:]

    return pl.DataFrame(
        {
            "player_id": dataset.players,
            "o_rapm_low": low[:n],
            "o_rapm_high": high[:n],
            "d_rapm_low": low[n:],
            "d_rapm_high": high[n:],
            "rapm_low": np.quantile(total, tail, axis=0),
            "rapm_high": np.quantile(total, 1.0 - tail, axis=0),
        }
    )
