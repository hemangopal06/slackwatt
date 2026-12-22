"""The most important tests here: no feature may depend on anything after its cutoff."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from slackwatt.features import FEATURES, build, weather_paths
from slackwatt.regions import REGIONS

# An ordinary day, and the 25-hour day on which a lag of 48 hours would read past the cutoff.
DAYS = [date(2024, 10, 23), date(2024, 11, 3), date(2024, 11, 4)]


def corrupt(df: pl.DataFrame, when: pl.Expr, columns: list[str]) -> pl.DataFrame:
    return df.with_columns(pl.when(when).then(pl.col(c) * -7 + 1e6).otherwise(c).alias(c)
                           for c in columns)  # fmt: skip


@pytest.mark.parametrize("day", DAYS)
def test_features_ignore_everything_after_the_cutoff(
    day: date, demand: pl.DataFrame, mos: pl.DataFrame
) -> None:
    clean = build(demand, weather_paths(mos), day, day)

    cutoffs = clean.select("ba", "cutoff").unique()
    assert cutoffs.height == len(REGIONS)
    d = demand.join(cutoffs, on="ba")
    # Operators publish through the end of the issue day, i.e. up to local midnight of T.
    midnight = clean.group_by("ba").agg(pl.col("valid").min().alias("midnight"))
    d = d.join(midnight, on="ba")
    d = corrupt(d, pl.col("valid") >= pl.col("cutoff"), ["demand"])
    d = corrupt(d, pl.col("valid") >= pl.col("midnight"), ["operator_forecast"])
    issued = datetime.combine(day - timedelta(1), time(12))
    m = corrupt(mos, pl.col("run") > issued, ["tmp", "dpt", "wsp", "cld"])
    dirty = build(d.drop("cutoff", "midnight"), weather_paths(m), day, day)

    # Corrupted values are around a million, so this tolerance only forgives float32 rounding.
    cols = ["ba", "valid", *FEATURES]
    assert_frame_equal(clean.select(cols), dirty.select(cols), rel_tol=0, abs_tol=1e-3)
    assert not clean["demand"].equals(dirty["demand"])  # the corruption did reach the target


def test_the_check_above_can_fail(demand: pl.DataFrame, mos: pl.DataFrame) -> None:
    """Corrupting data just *before* the cutoff must move features, or the test proves nothing."""
    day = DAYS[0]
    clean = build(demand, weather_paths(mos), day, day)
    cut = clean["cutoff"].min()
    d = corrupt(demand, pl.col("valid") >= cut - timedelta(hours=24), ["demand"])
    dirty = build(d, weather_paths(mos), day, day)
    assert not clean["y_2d"].equals(dirty["y_2d"])
    m = corrupt(mos, pl.col("run") == datetime.combine(day - timedelta(1), time(12)), ["tmp"])
    assert not clean["tmp"].equals(build(demand, weather_paths(m), day, day)["tmp"])


@pytest.mark.parametrize(("day", "hours"), [(DAYS[0], 24), (DAYS[1], 25), (date(2025, 3, 9), 23)])
def test_clock_changes(day: date, hours: int, demand: pl.DataFrame, mos: pl.DataFrame) -> None:
    n = build(demand, weather_paths(mos), day, day).group_by("ba").len()
    n = dict(n.iter_rows())
    assert n["MISO"] == hours
    assert n["AZPS"] == 24  # Arizona does not change its clocks


def clock_demand(start: datetime, end: datetime) -> pl.DataFrame:
    """Demand that spells out each region's own clock hour: 1000 at midnight, 1010 at 1 am..."""
    valid = pl.datetime_range(start, end, "1h", closed="left", eager=True)
    parts = []
    for r in REGIONS.values():
        hour = valid.dt.replace_time_zone("UTC").dt.convert_time_zone(r.tz).dt.hour()
        y = 1000.0 + 10 * hour.cast(pl.Float64)
        parts.append(
            pl.DataFrame({"valid": valid, "demand": y, "operator_forecast": y}).with_columns(
                pl.lit(r.code).alias("ba")
            )
        )
    return pl.concat(parts)


@pytest.mark.parametrize("day", [date(2024, 11, 5), date(2024, 11, 9), date(2025, 3, 11)])
def test_lags_follow_the_local_clock_through_a_change(day: date, mos: pl.DataFrame) -> None:
    """The days looked back to lie on both sides of a clock change."""
    start = datetime.combine(day, time(0))
    d = clock_demand(start - timedelta(60), start + timedelta(2))
    x = build(d, weather_paths(mos), day, day)
    want = 1000.0 + 10 * x["hour"]
    for name in ("y_2d", "y_3d", "y_7d", "y_14d", "y_week", "y_weekday", "op_1d"):
        got = x[name] * x["level"]
        assert (got - want).abs().max() < 0.01, name
    skipped = x.filter(pl.col("y_2d").is_null())
    if day == date(2025, 3, 11):  # two days earlier there was no 2 am, except in Arizona
        assert set(skipped["hour"]) == {2}
        assert set(REGIONS) - set(skipped["ba"]) == {"AZPS", "SRP"}
    else:
        assert skipped.is_empty()


def test_missing_run_falls_back_to_the_previous_one(
    demand: pl.DataFrame, mos: pl.DataFrame
) -> None:
    day = DAYS[0]
    issued = datetime.combine(day - timedelta(1), time(12))
    gone = build(demand, weather_paths(mos.filter(pl.col("run") != issued)), day, day)
    assert gone["tmp"].null_count() == 0
    late = datetime.combine(day - timedelta(2), time(12))
    two = mos.filter(~pl.col("run").is_in([issued, late]))
    assert build(demand, weather_paths(two), day, day)["tmp"].null_count() == gone.height
