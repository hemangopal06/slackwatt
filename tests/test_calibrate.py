from __future__ import annotations

from datetime import date, datetime, timedelta

import numpy as np
import polars as pl
from hypothesis import given
from hypothesis import strategies as st

from slackwatt.backtest import QCOLS
from slackwatt.calibrate import calibrate, conformal_quantile
from slackwatt.evaluate import diebold_mariano, pinball
from slackwatt.models import QUANTILES


def forecasts(days: int, bias: float, width: float, seed: int = 0) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    n = days * 24
    valid = [datetime(2022, 1, 1) + timedelta(hours=i) for i in range(n)]
    y = 1000 + rng.normal(0, 50, n)
    z = np.array([-2.326, -1.645, -1.2816, -0.6745, 0, 0.6745, 1.2816, 1.645, 2.326])
    q = 1000 + bias + z * 50 * width
    return pl.DataFrame(
        {"ba": ["PJM"] * n, "day": [v.date() for v in valid], "valid": valid, "demand": y}
        | {c: np.full(n, q[i]) for i, c in enumerate(QCOLS)}
    )


def test_repairs_bias_and_overconfidence() -> None:
    raw = forecasts(500, bias=40, width=0.5)
    out = calibrate(raw).filter("calibrated")
    for name, p in zip(QCOLS, QUANTILES, strict=True):
        assert abs((out["demand"] <= out[name]).mean() - p) < 0.02
    assert (raw["demand"] <= raw["q50"]).mean() > 0.7  # the raw median really was biased


def test_uses_nothing_after_t_minus_2() -> None:
    raw = forecasts(120, 0, 1)
    day = date(2022, 4, 1)
    late = raw.with_columns(
        pl.when(pl.col("day") > day - timedelta(2)).then(1e6).otherwise("demand").alias("demand")
    )
    a, b = (calibrate(d).filter(pl.col("day") <= day).select(QCOLS) for d in (raw, late))
    assert a.equals(b)
    c = calibrate(late).filter(pl.col("day") == day + timedelta(3)).select(QCOLS)
    assert not c.equals(calibrate(raw).filter(pl.col("day") == day + timedelta(3)).select(QCOLS))


@given(st.lists(st.floats(-1e3, 1e3), min_size=1, max_size=300), st.sampled_from(QUANTILES))
def test_conformal_quantile_errs_outward(xs: list[float], q: float) -> None:
    x = np.array(xs)
    v = conformal_quantile(x, q)
    assert v in x
    if q >= 0.5:
        assert (x <= v).mean() >= min(q, 1 - 1 / len(x)) - 1e-9 or v == x.max()
    else:
        assert (x >= v).mean() >= min(1 - q, 1 - 1 / len(x)) - 1e-9 or v == x.min()


def test_pinball_by_hand() -> None:
    q = np.zeros((1, len(QUANTILES)))
    assert pinball(np.array([10.0]), q)[0] == np.mean([10 * p for p in QUANTILES])
    assert pinball(np.array([-10.0]), q)[0] == np.mean([10 * (1 - p) for p in QUANTILES])


def test_diebold_mariano_has_the_right_size() -> None:
    """Under no difference it should reject about 5% of the time, not far more."""
    rng = np.random.default_rng(3)
    reject = 0
    for _ in range(400):
        e = rng.normal(size=401)
        d = e[1:] + 0.4 * e[:-1]  # autocorrelated, mean zero
        reject += abs(diebold_mariano(d, np.zeros(400))[1]) > 1.96
    assert reject / 400 < 0.10
