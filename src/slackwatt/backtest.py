"""Rolling-origin backtest: every year is forecast by models that never saw it.

Protocol, fixed before looking at results. Folds are calendar years. The fold for year Y trains
on days up to 29 December of Y-1: the forecast for 1 January is issued on 31 December, when
demand is known only through the 30th, and one further day is dropped as an embargo.

2021-2022 is for design decisions. 2023 onwards is the test period.
"""

from __future__ import annotations

import logging
import time
from datetime import date
from pathlib import Path

import polars as pl

from slackwatt.config import lake_dir, raw_dir
from slackwatt.features import build, weather_paths
from slackwatt.models import F32, QUANTILES, Forecaster, usable

log = logging.getLogger(__name__)

TRAIN_START = date(2018, 1, 15)
FIRST_FOLD, TEST_START = 2020, 2023
QCOLS = tuple(f"q{round(q * 100):02d}" for q in QUANTILES)
KEYS = ("ba", "day", "valid", "hour", "level", "demand", "operator_forecast")


def dataset(end: date, refresh: bool = False) -> pl.DataFrame:
    """The full feature table from TRAIN_START to `end`, cached in the lake."""
    path = lake_dir() / "features.parquet"
    if path.exists() and not refresh:
        return pl.read_parquet(path)
    demand = pl.read_parquet(lake_dir() / "demand.parquet")
    parts = []
    for year in range(TRAIN_START.year, end.year + 1):  # yearly parts keep memory flat
        files = [p for y in (year - 1, year) for p in (raw_dir() / "mos").glob(f"*_{y}.parquet")]
        lo, hi = max(TRAIN_START, date(year, 1, 1)), min(end, date(year, 12, 31))
        mos = pl.concat([pl.read_parquet(p) for p in files])
        parts.append(build(demand, weather_paths(mos), lo, hi))
    out = pl.concat(parts)
    out.write_parquet(path)
    return out


def split(data: pl.DataFrame, year: int) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Training rows and target rows for one fold."""
    train = usable(data.filter(pl.col("day") <= date(year - 1, 12, 29)))
    return train, data.filter(pl.col("day").dt.year() == year, pl.col("level") > 0)


def to_frame(x: pl.DataFrame, pred: F32) -> pl.DataFrame:
    """Predictions back in MW, next to what actually happened."""
    q = pl.DataFrame(pred, schema=dict.fromkeys(QCOLS, pl.Float32))
    out = pl.concat([x.select(KEYS), q], how="horizontal")
    return out.with_columns((pl.col(c) * pl.col("level")).cast(pl.Float32) for c in QCOLS)


def run_fold(data: pl.DataFrame, year: int, model: Forecaster, out: Path) -> None:
    """Fit on the past, forecast one year, write it down."""
    t = time.perf_counter()
    train, test = split(data, year)
    model.fit(train)
    out.mkdir(parents=True, exist_ok=True)
    to_frame(test, model.predict(test)).write_parquet(out / f"{year}.parquet")
    log.info("%s %d: %d rows, %.0f s", out.name, year, train.height, time.perf_counter() - t)


def average(frames: list[pl.DataFrame]) -> pl.DataFrame:
    """Quantile average of several forecasts of the same hours."""
    base = frames[0]
    for f in frames[1:]:
        if not f.select("ba", "valid").equals(base.select("ba", "valid")):
            raise ValueError("forecasts cover different hours")
    return base.with_columns(
        (sum((f[c] for f in frames[1:]), base[c]) / len(frames)).alias(c) for c in QCOLS
    )
