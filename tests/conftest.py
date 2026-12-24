"""A small synthetic grid: every region, both sources, no network and no files."""

from __future__ import annotations

from datetime import date, datetime

import numpy as np
import polars as pl
import pytest

from slackwatt.features import with_local_time
from slackwatt.operators import FILED_EARLY
from slackwatt.regions import REGIONS, STATIONS

COLUMNS = ["ba", "valid", "demand_raw", "operator_forecast"]


def make_demand(start: datetime, end: datetime, seed: int = 0) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    valid = pl.datetime_range(start, end, "1h", closed="left", eager=True)
    hour = valid.dt.hour().to_numpy()
    frames = []
    for i, ba in enumerate(REGIONS):
        base = 2000 * (i + 1) * (1 + 0.2 * np.sin((hour - 14) / 24 * 2 * np.pi))
        y = base * (1 + rng.normal(0, 0.01, len(valid)))
        frame = with_local_time(pl.DataFrame({"ba": ba, "valid": valid, "demand": y}))
        # 1% high in every even hour of the day and 1% low in every odd one, and stamped an hour
        # early where the real operator does that.
        off = 1 + 0.01 * (-1.0) ** pl.col("hour")
        filed = (pl.col("demand") * off).shift(-1 if ba in FILED_EARLY else 0)
        frames.append(frame.with_columns(filed.alias("operator_forecast")).drop("day", "hour"))
    cleaning = pl.col("demand").alias("demand_raw"), pl.lit("ok").alias("demand_flag")
    more = pl.lit(False).alias("backup")
    return pl.concat(frames).select("ba", "valid", "demand", "operator_forecast", *cleaning, more)


def as_filed(demand: pl.DataFrame, today: date) -> pl.DataFrame:
    """What EIA's file holds on a normal day: demand to yesterday, operators' forecasts to today."""
    day = with_local_time(demand).select("ba", "valid", "day")
    known = demand.join(day, on=["ba", "valid"]).with_columns(
        pl.when(pl.col("day") < today).then("demand_raw").alias("demand_raw")
    )
    return known.filter(pl.col("day") <= today).select(COLUMNS)


def make_mos(start: datetime, end: datetime, seed: int = 1) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    runs = pl.datetime_range(start, end, "1d", closed="left", eager=True).dt.offset_by("12h")
    frames = []
    for s in STATIONS:
        f = (
            pl.DataFrame({"run": runs})
            .with_columns(
                pl.datetime_ranges(
                    pl.col("run") + pl.duration(hours=6),
                    pl.col("run") + pl.duration(hours=72),
                    "3h",
                ).alias("valid")
            )
            .explode("valid")
        )
        n = f.height
        frames.append(
            f.with_columns(
                pl.lit(s).alias("station"),
                pl.Series("tmp", rng.normal(60, 15, n), pl.Float32),
                pl.Series("dpt", rng.normal(45, 10, n), pl.Float32),
                pl.Series("wsp", rng.uniform(0, 25, n), pl.Float32),
                pl.Series("cld", rng.uniform(0, 1, n), pl.Float32),
            )
        )
    return pl.concat(frames).select("station", "run", "valid", "tmp", "dpt", "wsp", "cld")


@pytest.fixture(scope="session")
def demand() -> pl.DataFrame:
    return make_demand(datetime(2024, 9, 15), datetime(2024, 11, 12))


@pytest.fixture(scope="session")
def mos() -> pl.DataFrame:
    return make_mos(datetime(2024, 9, 20), datetime(2024, 11, 12))
