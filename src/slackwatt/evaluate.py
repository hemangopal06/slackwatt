"""Scores, and tests of whether a difference in scores means anything."""

from __future__ import annotations

import numpy as np
import numpy.typing as npt
import polars as pl

from slackwatt.backtest import QCOLS
from slackwatt.models import QUANTILES

F64 = npt.NDArray[np.float64]


def pinball(y: F64, q: F64) -> F64:
    """Quantile loss, averaged over quantiles, for each row."""
    p = np.asarray(QUANTILES)
    e = y[:, None] - q
    loss: F64 = np.maximum(p * e, (p - 1) * e).mean(axis=1)
    return loss


def scores(df: pl.DataFrame, operator: bool = True) -> pl.DataFrame:
    """Per-region accuracy and calibration, on hours where every compared value exists."""
    keep = pl.col("demand").is_not_null()
    if operator:
        keep &= valid_operator()
    d = df.filter(keep)
    q = d.select(QCOLS).to_numpy().astype(np.float64)
    y = d["demand"].to_numpy().astype(np.float64)
    err = (pl.col("q50") - pl.col("demand")).abs()
    op = (pl.col("operator_forecast") - pl.col("demand")).abs()
    return (
        d.with_columns(pl.Series("_pin", pinball(y, q)))
        .group_by("ba", maintain_order=True)
        .agg(
            pl.len().alias("hours"),
            (100 * (err / pl.col("demand")).mean()).alias("mape"),
            (100 * (op / pl.col("demand")).mean()).alias("operator_mape"),
            (100 * (pl.col("_pin").sum() / pl.col("demand").sum())).alias("pinball_pct"),
            (100 * pl.col("demand").is_between("q05", "q95").mean()).alias("cover90"),
            (100 * (pl.col("demand") > pl.col("q95")).mean()).alias("above95"),
            (100 * (pl.col("demand") > pl.col("q99")).mean()).alias("above99"),
        )
    )


def valid_operator() -> pl.Expr:
    """Operator forecasts worth comparing against: present and not a placeholder.

    The bound is wide and is applied to forecasts, never to outcomes, so it cannot remove
    an operator's genuine misses. Its effect is reported in docs/results.md.
    """
    return (pl.col("operator_forecast") / pl.col("level")).is_between(0.3, 3.0).fill_null(False)


def diebold_mariano(loss_a: F64, loss_b: F64, lags: int = 7) -> tuple[float, float]:
    """Mean loss difference (a - b) and its t-statistic on daily means.

    Hourly errors within a day are strongly dependent, so losses must be averaged by day first.
    The variance is Newey-West with Bartlett weights to absorb what day-to-day dependence is left.
    """
    d = np.asarray(loss_a) - np.asarray(loss_b)
    n = len(d)
    e = d - d.mean()
    var = e @ e / n
    for k in range(1, lags + 1):
        var += 2 * (1 - k / (lags + 1)) * (e[k:] @ e[:-k]) / n
    return float(d.mean()), float(d.mean() / np.sqrt(max(float(var), 1e-30) / n))
