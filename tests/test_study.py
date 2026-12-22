from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import numpy as np
import polars as pl
import pytest

from slackwatt import study
from slackwatt.evaluate import diebold_mariano, pinball
from slackwatt.headroom import exceedance_rate, headroom
from slackwatt.models import QUANTILES
from slackwatt.policy import RHO, Trigger, V, choose_margin
from slackwatt.regions import REGIONS


def region(error: float, years: tuple[int, ...] = (2021, 2022, 2023)) -> study.RegionData:
    """Demand with a summer peak, forecast with noise of the given size (share of demand)."""
    rng = np.random.default_rng(4)
    n = 8760
    hour = np.arange(n)
    demand = np.concatenate(
        [
            1000
            + 300 * np.sin(2 * np.pi * (hour / n - 0.25))
            + 150 * np.sin(2 * np.pi * hour / 24)
            + rng.normal(0, 30, n)
            for _ in years
        ]
    )
    noise = rng.normal(0, 1, len(demand))
    forecast = demand * (1 + error * noise)
    year = np.repeat(np.array(years, dtype=np.int64), n)
    return study.RegionData(
        code="MISO",
        day=np.arange(len(demand)) // 24 + 366 * (year - year[0]),
        year=year,
        warm=np.ones(len(demand), dtype=bool),
        week=np.tile(hour // 168, len(years)).astype(np.int64),
        demand=demand,
        limit=np.full(len(demand), demand.max()),
        operator_raw=demand * (1 + 1.5 * error * noise),
        operator=Trigger(demand * (1 + 1.5 * error * noise), np.full(len(demand), 30.0)),
        flat=Trigger(forecast, np.full(len(demand), 1.645 * error * 1000)),
        combined=Trigger(demand * (1 + 1.25 * error * noise), np.full(len(demand), 30.0)),
        model=Trigger(forecast, np.full(len(demand), 1.645 * error * 1000)),
    )


def test_arms_rank_as_they_must() -> None:
    rows = study.run([region(0.02)], [2023])
    load = dict(rows.select("arm", "load").iter_rows())
    assert load["hindsight"] > load["model_margin"] > load["operator_margin"] > 0
    # A margin is only worth having if it beats trusting the forecast blindly.
    assert load["model_margin"] > load["model_point"]


def test_averaging_two_forecasts_helps_when_their_errors_differ() -> None:
    d = region(0.02)
    miss = np.random.default_rng(3).normal(0, 0.03, len(d.demand))  # unrelated to the model's
    operator = Trigger(d.demand * (1 + miss), d.operator.scale)
    both = Trigger((operator.center + d.flat.center) / 2, d.operator.scale)
    row = study.combination([replace(d, operator=operator, combined=both)], [2023]).row(
        0, named=True
    )
    assert row["combined_mape"] < min(row["operator_mape"], row["model_mape"])
    assert row["dm_combined"] < -1.96
    # Averaging a forecast with itself changes nothing, and must not look like a gain.
    same = study.combination([replace(d, operator=operator, combined=operator)], [2023])
    assert same["dm_combined"][0] == 0


def test_a_perfect_forecast_recovers_hindsight() -> None:
    rows = study.run([region(0.0)], [2023])
    load = dict(rows.select("arm", "load").iter_rows())
    assert load["model_margin"] == pytest.approx(load["hindsight"], rel=0.02)


def test_margins_ignore_the_year_being_judged() -> None:
    a = region(0.02)
    b = region(0.02)
    b.model.center[b.year == 2023] *= 0.8  # a forecast gone badly wrong, but only in 2023
    (ma,), (mb,) = (
        study.run([d], [2023]).filter(pl.col("arm") == "model_margin")["margin"].to_list()
        for d in (a, b)
    )
    assert ma == mb


def test_chosen_margin_meets_both_terms() -> None:
    d = region(0.03)
    m, h = choose_margin(d.model, d.limit, d.demand)
    called, slack = d.limit - d.model.upper(m), d.limit - d.demand
    assert h.curtailed <= RHO
    assert exceedance_rate(h.load, called, slack) <= V
    for other in (m - 0.3, m + 0.3):
        assert headroom(slack, RHO, d.limit - d.model.upper(other), V).load <= h.load + 2


def test_judging_under_another_limit() -> None:
    d = region(0.02)
    higher = d.under({"MISO": (float(d.limit[0]) + 100, 0.0)})
    a, b = (study.run([x], [2023]).filter(arm="hindsight")["load"][0] for x in (d, higher))
    assert b == pytest.approx(a + 100, abs=60)


def test_bootstrap_interval_covers_a_real_gain_and_not_zero() -> None:
    d = region(0.03)
    rows = study.run([d], [2023])
    load = dict(rows.select("arm", "load").iter_rows())
    b = study.bootstrap_gain([d], rows, [2023], reps=60)
    assert 0 < b["lo"] < b["hi"]
    assert b["lo"] * 1e3 - 25 < load["model_margin"] - load["operator_margin"] < b["hi"] * 1e3 + 25


def hourly(days: int) -> pl.DataFrame:
    """A calibrated-looking forecast frame whose operator is always 10% too high."""
    rng = np.random.default_rng(1)
    valid = [datetime(2022, 1, 1) + timedelta(hours=i) for i in range(24 * days)]
    demand = 1000 + rng.normal(0, 20, len(valid))
    return pl.DataFrame(
        {"valid": valid, "demand": demand, "operator_forecast": 1.1 * demand, "level": 1000.0}
        | {c: demand for c in study.QCOLS}
    ).with_columns(
        pl.lit("PJM").alias("ba"), pl.col("valid").dt.date().alias("day"), calibrated=True
    )


def test_operators_get_their_bias_corrected() -> None:
    d = study.from_point(hourly(100), "operator_forecast").filter("calibrated")
    assert d.height > 0
    assert (d["q50"] / d["demand"] - 1).abs().max() < 0.005


def test_placeholders_do_not_touch_an_operators_margin() -> None:
    df = hourly(120)
    broken = df.with_columns(
        pl.when(pl.col("valid").dt.day() == 7)
        .then(9999999.0)
        .otherwise("operator_forecast")
        .alias("operator_forecast")
    )
    lim = {"PJM": (1100.0, 1100.0)}
    (a,), (b,) = study.prepare(df, lim), study.prepare(broken, lim)
    assert len(b.demand) < len(a.demand)
    assert b.operator.scale.max() < 2 * a.operator.scale.max()


def test_seasonal_limits_split_by_local_month() -> None:
    # 1 April 02:00 UTC is still 31 March in every US zone, so it belongs to the cold half.
    valid = pl.datetime_range(datetime(2024, 3, 31, 12), datetime(2024, 4, 2), "1h", eager=True)
    df = pl.concat(
        pl.DataFrame({"valid": valid, "demand": np.arange(len(valid), dtype=float)}).with_columns(
            pl.lit(c).alias("ba")
        )
        for c in study.REGIONS
    )
    warm, cold = study.limits(df)["PJM"]
    assert cold == 15  # 03:00 UTC, the last hour of 31 March in New York
    assert warm == len(valid) - 1


def test_pinball_by_hand() -> None:
    q = np.zeros((2, len(QUANTILES)))
    got = pinball(np.array([10.0, -10.0]), q)
    p = np.array(QUANTILES)
    assert got == pytest.approx([10 * p.mean(), 10 * (1 - p).mean()])


def test_diebold_mariano_size_and_power() -> None:
    rng = np.random.default_rng(0)
    null = [abs(diebold_mariano(*rng.normal(0, 1, (2, 400)))[1]) > 1.96 for _ in range(400)]
    assert 0.02 < np.mean(null) < 0.1
    a = rng.normal(0, 1, 400)
    assert diebold_mariano(a, a + 0.3 + rng.normal(0, 1, 400))[1] < -1.96


def test_when_records_were_set() -> None:
    """Two per region: the April-October peak in 2023 and the November-March peak in 2024."""
    hours = pl.datetime_range(
        datetime(2023, 1, 1, 12), datetime(2024, 12, 30, 12), "1d", eager=True
    )
    peak = {datetime(2023, 7, 1, 12): 9.0, datetime(2024, 1, 15, 12): 8.0}
    one = pl.DataFrame({"valid": hours}).with_columns(
        pl.col("valid").replace_strict(peak, default=1.0).alias("demand")
    )
    demand = pl.concat([one.with_columns(pl.lit(c).alias("ba")) for c in REGIONS])
    assert study.record_years(demand) == {2023: len(REGIONS), 2024: len(REGIONS)}
