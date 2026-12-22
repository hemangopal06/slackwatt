"""A small synthetic grid: every region, both sources, no network and no files."""

from __future__ import annotations

from datetime import datetime

import numpy as np
import polars as pl
import pytest

from slackwatt.regions import REGIONS, STATIONS


def make_demand(start: datetime, end: datetime, seed: int = 0) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    valid = pl.datetime_range(start, end, "1h", closed="left", eager=True)
    hour = valid.dt.hour().to_numpy()
    frames = []
    for i, ba in enumerate(REGIONS):
        base = 2000 * (i + 1) * (1 + 0.2 * np.sin((hour - 14) / 24 * 2 * np.pi))
        y = base * (1 + rng.normal(0, 0.01, len(valid)))
        frames.append(
            pl.DataFrame({"valid": valid, "demand": y, "operator_forecast": y * 1.01}).with_columns(
                pl.lit(ba).alias("ba")
            )
        )
    cleaning = pl.col("demand").alias("demand_raw"), pl.lit("ok").alias("demand_flag")
    return pl.concat(frames).select("ba", "valid", "demand", "operator_forecast", *cleaning)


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
