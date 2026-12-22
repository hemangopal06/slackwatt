"""Rolling conformal calibration.

A model's 95th percentile is only a claim. Conformal calibration checks the claim against the
model's own recent record and shifts it by whatever that record says is missing. Scores are
divided by the forecast's own spread, so a day the model finds uncertain gets a larger shift.

Everything is walk-forward: the correction for local day T uses outcomes up to T-2 only, which
is what has been published when the forecast is issued.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import numpy as np
import numpy.typing as npt
import polars as pl

from slackwatt.backtest import QCOLS
from slackwatt.models import QUANTILES

F64 = npt.NDArray[np.float64]
WINDOW_DAYS = 365
MIN_DAYS = 60
KNOWN_LAG_DAYS = 2


def conformal_quantile(scores: F64, q: float) -> float:
    """Quantile with the finite-sample correction: rank ceil((n + 1) q), capped at the maximum.

    For lower quantiles the same correction is applied from below, so both tails err outward.
    """
    n = len(scores)
    if q < 0.5:
        return -conformal_quantile(-scores, 1 - q)
    k = min(int(np.ceil((n + 1) * q)), n) - 1
    return float(np.partition(scores, k)[k])


def spread(q: F64) -> F64:
    """Width between the 5th and 95th percentile forecasts, kept away from zero."""
    lo, hi = QUANTILES.index(0.05), QUANTILES.index(0.95)
    return np.maximum(q[:, hi] - q[:, lo], 1e-3 * np.abs(q[:, QUANTILES.index(0.5)]) + 1e-9)


def _calibrate_region(df: pl.DataFrame, window: int) -> pl.DataFrame:
    df = df.sort("valid")
    q = df.select(QCOLS).to_numpy().astype(np.float64)
    y = df["demand"].to_numpy().astype(np.float64)
    s = spread(q)
    day = df["day"].to_numpy().astype("datetime64[D]").astype(np.int64)
    known = ~np.isnan(y)
    scores = (y[:, None] - q) / s[:, None]
    kd, ks = day[known], scores[known]
    out = q.copy()
    ready = np.zeros(len(y), dtype=bool)
    starts = np.flatnonzero(np.r_[True, day[1:] != day[:-1]])
    for a, b in zip(starts, np.r_[starts[1:], len(day)], strict=True):
        last = day[a] - KNOWN_LAG_DAYS
        i, j = np.searchsorted(kd, last - window + 1), np.searchsorted(kd, last + 1)
        if j - i < MIN_DAYS * 24:
            continue
        shift = np.array([conformal_quantile(ks[i:j, c], p) for c, p in enumerate(QUANTILES)])
        out[a:b] = np.sort(q[a:b] + shift * s[a:b, None], axis=1)
        ready[a:b] = True
    cal = pl.DataFrame(out.astype(np.float32), schema=list(QCOLS))
    return df.drop(QCOLS).hstack(cal).with_columns(pl.Series("calibrated", ready))


def calibrate(df: pl.DataFrame, window: int = WINDOW_DAYS) -> pl.DataFrame:
    """Calibrate every region's forecasts. `calibrated` is false until enough history exists."""
    parts = [g for _, g in df.group_by("ba", maintain_order=True)]
    with ThreadPoolExecutor() as pool:
        return pl.concat(pool.map(lambda g: _calibrate_region(g, window), parts))


def history_needed() -> timedelta:
    """How much forecast history a live run has to keep."""
    return timedelta(days=WINDOW_DAYS + KNOWN_LAG_DAYS + 5)
