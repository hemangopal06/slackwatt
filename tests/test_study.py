from __future__ import annotations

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


def test_who_is_ahead_depends_on_the_right_comparison() -> None:
    """An operator that files 10% too low, and is otherwise better than we are."""
    df = hourly(120)
    rng = np.random.default_rng(3)
    ours, theirs = (rng.normal(1, size, df.height) for size in (0.03, 0.02))
    df = df.with_columns(
        *(pl.Series(c, df["demand"] * ours) for c in study.QCOLS),
        operator_forecast=pl.Series(0.9 * df["demand"] * theirs),
        operator_unbiased=pl.Series(df["demand"] * theirs),
    )
    row = study.against_operators(df).row(0, named=True)
    assert row["mape"] < row["operator_mape"]
    assert row["dm_filed"] < -1.96
    assert row["unbiased_mape"] < row["mape"]
    assert row["dm_unbiased"] > 1.96
    # The two miss at different times, so their average beats either.
    assert row["average_mape"] < row["unbiased_mape"]
    assert row["dm_average"] < -1.96
    # Averaging a forecast with itself changes nothing, and must not look like a gain.
    same = study.against_operators(df.with_columns(operator_unbiased="q50"))
    assert same["dm_average"][0] == 0


def test_squared_errors_punish_rare_large_misses() -> None:
    """The operator is 1% off, and 20% off on one day in twenty. We are always 3% off."""
    df = hourly(400)
    theirs = np.repeat(np.where(np.arange(400) % 20 == 0, 1.20, 1.01), 24)
    df = df.with_columns(
        *((1.03 * pl.col("demand")).alias(c) for c in study.QCOLS),
        operator_unbiased=pl.Series(df["demand"] * theirs),
    )
    row = study.against_operators(df).row(0, named=True)
    assert row["dm_unbiased"] > 1.96
    assert row["dm_squared"] < -1.96


def test_a_forecast_made_later_shares_none_of_our_misses() -> None:
    df = hourly(400)
    rng = np.random.default_rng(4)
    weather, own = (1 + np.repeat(rng.normal(0, 0.03, 400), 24) for _ in range(2))
    df = df.with_columns(
        *(pl.Series(c, df["demand"] * weather) for c in study.QCOLS),
        operator_unbiased=pl.Series(df["demand"] * (1 + (weather - 1) / 2)),
    )
    assert study.against_operators(df)["shared_miss"][0] == pytest.approx(50)
    later = df.with_columns(operator_unbiased=pl.Series(df["demand"] * own))
    assert abs(study.against_operators(later)["shared_miss"][0]) < 20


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


def test_ties_between_margins_can_go_either_way() -> None:
    """One hour that no forecast saw coming limits the load to 40, whatever the margin."""
    demand = np.full(1000, 20.0)
    trigger = Trigger(demand.copy(), np.ones(1000))
    demand[0] = 60.0
    limit = np.full(1000, 100.0)
    picked = {tie: choose_margin(trigger, limit, demand, tie=tie) for tie in (min, None, max)}
    assert picked[min][0] == 0
    assert picked[max][0] == 8
    for _, best in picked.values():
        assert best.load == pytest.approx(40, abs=1)


def test_judging_under_another_limit() -> None:
    d = region(0.02)
    higher = d.under({"MISO": (float(d.limit[0]) + 100, 0.0)})
    a, b = (study.run([x], [2023]).filter(arm="hindsight")["load"][0] for x in (d, higher))
    assert b == pytest.approx(a + 100, abs=60)


def test_weekly_sums_match_years_put_together_hour_by_hour() -> None:
    d = region(0.03, (2023,))
    late = d.week >= 9  # as when a region's data start in March
    slack, called = (d.limit - d.demand)[late], (d.limit - d.model.upper(0.3))[late]
    weeks = np.random.default_rng(1).multinomial(53, np.full(53, 1 / 53), 20).astype(np.float64)
    nothing = 53.0 * np.eye(1, 53)  # one more draw, which hits only a week before the data start
    *quick, empty = study._resampled(np.r_[weeks, nothing], d.week[late], slack, called, 0.0)
    assert empty == 0
    slow = []
    for counts in weeks:
        i = np.repeat(np.arange(len(slack)), counts[d.week[late]].astype(np.int64))
        slow.append(headroom(slack[i], RHO, called[i], V, tol=0.01).load)
    assert np.ptp(slow) > 40
    assert quick == pytest.approx(slow, abs=1)


def test_bootstrap_intervals_cover_a_real_gain_and_not_zero() -> None:
    d = region(0.03)
    rows = study.run([d], [2023])
    load = dict(rows.select("arm", "load").iter_rows())
    draws = study.bootstrap_gain([d], rows, [2023], reps=2000)
    gains = study.gain(rows, draws)
    assert gains["model"]["lo"] > 0
    for arm in ("model", "combined"):
        b = gains[arm]
        assert 0 <= b["lo"] < b["gw"] < b["hi"]
        assert 0.9 < b["ahead"] <= 1
        assert b["gw"] * 1e3 == pytest.approx(load[f"{arm}_margin"] - load["operator_margin"])
        assert b["lo"] - 0.025 < b["gw"] < b["hi"] + 0.025
    assert gains["model"] != gains["combined"]


def test_a_gain_can_leave_regions_out() -> None:
    names = ("operator_margin", "model_margin", "combined_margin")
    rows = pl.DataFrame(
        [
            {"ba": ba, "year": year, "arm": arm, "load": load + year - 2023}
            for ba, loads in (("A", (1000.0, 1500.0, 1700.0)), ("B", (3000.0, 2000.0, 3100.0)))
            for year in (2023, 2024)
            for arm, load in zip(names, loads, strict=True)
        ]
    )
    draws = {"A": np.array([[0.4, 0.6], [0.6, 0.8]]), "B": np.array([[-1.1, 0.0], [-0.9, 0.2]])}
    both, rest = study.gain(rows, draws), study.gain(rows, draws, ["B"])
    assert both["model"]["gw"] == pytest.approx(-0.5)
    assert both["combined"]["gw"] == pytest.approx(0.8)
    assert rest["model"]["gw"] == pytest.approx(0.5)
    # Draws are added up region by region: the same weeks were drawn for all of them.
    assert (both["model"]["lo"], both["model"]["hi"]) == pytest.approx((-0.69, -0.31), abs=0.01)
    assert (rest["model"]["lo"], rest["model"]["hi"]) == pytest.approx((0.405, 0.595))


def hourly(days: int) -> pl.DataFrame:
    """A calibrated-looking forecast frame whose operator is always 10% too high."""
    rng = np.random.default_rng(1)
    valid = [datetime(2022, 1, 1) + timedelta(hours=i) for i in range(24 * days)]
    demand = 1000 + rng.normal(0, 20, len(valid))
    return pl.DataFrame(
        {"valid": valid, "demand": demand, "operator_forecast": 1.1 * demand, "level": 1000.0}
        | {c: demand for c in study.QCOLS}
    ).with_columns(
        pl.lit("PJM").alias("ba"),
        pl.col("valid").dt.date().alias("day"),
        pl.col("valid").dt.hour().alias("hour"),
        calibrated=True,
    )


def test_operators_get_their_bias_corrected() -> None:
    d = study.from_point(hourly(100), "operator_forecast").filter("calibrated")
    assert d.height > 0
    assert (d["q50"] / d["demand"] - 1).abs().max() < 0.005


def test_placeholders_are_dropped_and_do_not_touch_an_operators_margin() -> None:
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
    assert b.operator.center.max() < 2 * a.operator.center.max()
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
