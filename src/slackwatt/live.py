"""The daily run: fetch, forecast tomorrow, append to the ledger, score what has happened.

Scheduled at 17:20 UTC. By then EIA has published demand through the end of yesterday (about
15:45 UTC) and the 12Z weather run is in the archive. If either is missing the run fails
loudly instead of issuing a forecast from stale inputs; a gap in the record is honest, a
forecast that pretends to be fresh is not.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import polars as pl

from slackwatt import __version__, ledger
from slackwatt.backtest import QCOLS, to_frame
from slackwatt.calibrate import calibrate, history_needed
from slackwatt.clean import clean_demand
from slackwatt.config import USER_AGENT
from slackwatt.features import build, weather_paths
from slackwatt.ingest import eia930, mos
from slackwatt.models import Forecaster
from slackwatt.regions import REGIONS, STATIONS

log = logging.getLogger(__name__)

MIN_STATIONS = 0.9  # share of stations whose 12Z run must have arrived
MIN_REGIONS = 18  # regions with usable demand needed before anything is issued
MAX_REJECTED = 0.1  # share of a region's readings that may be missing or rejected over a week
WEEK = 168
PUBLISHED = ("q05", "q50", "q95")


class StaleInputsError(RuntimeError):
    """An input the forecast depends on has not been published yet."""


@dataclass(frozen=True, slots=True)
class Terms:
    """What a flexible load in one region has been offered; fixed when the model is trained."""

    load: float
    margin: float
    warm_limit: float
    cold_limit: float

    def limit(self, month: int) -> float:
        return self.warm_limit if 4 <= month <= 10 else self.cold_limit


def load_terms(path: Path) -> dict[str, Terms]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {k: Terms(**v) for k, v in raw.items()}


def fetch_demand(raw: Path, today: date) -> pl.DataFrame:
    """Cleaned demand covering the calibration window. Closed half-years are not re-fetched."""
    first = today - history_needed() - timedelta(days=40)
    names = eia930.periods(first, today)
    eia930.download(raw, names[:-1])
    eia930.download(raw, names[-1:], refresh=True)
    return clean_demand(eia930.read(raw / f"EIA930_BALANCE_{n}.csv" for n in names))


def fetch_weather(today: date, days: int = 11) -> pl.DataFrame:
    end = datetime.combine(today, time(12))
    with httpx.Client(timeout=60, headers={"User-Agent": USER_AGENT}) as client:
        parts = [mos.fetch(client, s, end - timedelta(days=days), end) for s in STATIONS]
    return pl.concat(parts)


def check_inputs(
    demand: pl.DataFrame, weather: pl.DataFrame, today: date, at_least: int = MIN_REGIONS
) -> dict[str, str]:
    """Regions to leave out today: "late" if yesterday has not arrived, "faulty" if cleaning had to
    reject much of the past week. Raises when too little is left to issue anything.

    `at_least` counts regions that have arrived, so the first run of the day can wait for late
    ones. It does not wait for faulty ones, which can stay that way for weeks.
    """
    run = datetime.combine(today, time(12))
    have = weather.filter(pl.col("run") == run)["station"].n_unique()
    if have < MIN_STATIONS * len(STATIONS):
        raise StaleInputsError(f"12Z weather run: {have} of {len(STATIONS)} stations")
    known = demand.filter(pl.col("demand").is_not_null())
    # Yesterday ends between 04Z and 08Z today, so this tolerates a few late hours.
    fresh = known.filter(pl.col("valid") >= run - timedelta(hours=16))["ba"].unique()
    late = sorted(set(REGIONS) - set(fresh))
    if len(REGIONS) - len(late) < at_least:
        raise StaleInputsError(f"demand: not up to date for {', '.join(late)}")
    # When cleaning rejects many readings, the ones it kept are suspect as well.
    end = run - timedelta(hours=8)
    week = known.filter(pl.col("valid").is_between(end - timedelta(hours=WEEK), end, closed="left"))
    kept = dict(week.group_by("ba").len().iter_rows())
    faulty = [c for c in REGIONS if c not in late and kept.get(c, 0) < (1 - MAX_REJECTED) * WEEK]
    if len(REGIONS) - len(late) - len(faulty) < MIN_REGIONS:
        raise StaleInputsError(f"demand: late or faulty for {', '.join([*late, *faulty])}")
    return dict.fromkeys(late, "late") | dict.fromkeys(faulty, "faulty")


def raw_from_ledger(entries: Sequence[ledger.Entry]) -> pl.DataFrame:
    """Uncalibrated quantiles as they were issued, which calibration needs as its history."""
    rows = [
        (code, date.fromisoformat(e["target_day"]), datetime.fromtimestamp(h, UTC), *q)
        for e in entries
        for code, r in e["regions"].items()
        for h, q in zip(r["hours"], r["raw"], strict=True)
    ]
    schema: dict[str, Any] = {
        "ba": pl.String,
        "day": pl.Date,
        "valid": pl.Datetime("us", "UTC"),
    }
    df = pl.DataFrame(rows, schema=schema | dict.fromkeys(QCOLS, pl.Float32), orient="row")
    return df.with_columns(pl.col("valid").dt.replace_time_zone(None))


def forecast(
    model: Forecaster,
    demand: pl.DataFrame,
    weather: pl.DataFrame,
    history: pl.DataFrame,
    day: date,
) -> pl.DataFrame:
    """Raw and calibrated quantiles in MW for one local day in every region."""
    x = build(demand, weather_paths(weather), day, day).filter(pl.col("level") > 0)
    raw = to_frame(x, model.predict(x))
    cols = ["ba", "day", "valid", "demand", *QCOLS]
    known = history.select("ba", "day", "valid", *QCOLS).join(
        demand.select("ba", "valid", "demand"), on=["ba", "valid"], how="left"
    )
    both = pl.concat([known.filter(pl.col("day") < day).select(cols), raw.select(cols)])
    cal = calibrate(both.unique(["ba", "valid"], keep="last")).filter(pl.col("day") == day)
    names = {c: f"raw_{c}" for c in QCOLS}
    return cal.join(raw.select("ba", "valid", *QCOLS).rename(names), on=["ba", "valid"])


def entry(
    fc: pl.DataFrame,
    terms: dict[str, Terms],
    day: date,
    issued: datetime,
    model_id: str,
    left_out: dict[str, str] | None = None,
) -> ledger.Entry:
    """The ledger body: forecasts and the instruction each region's flexible load receives."""
    if not fc["calibrated"].all():
        raise ValueError("too little history to calibrate: refusing to issue raw quantiles")
    regions: dict[str, Any] = {}
    for (code,), g in fc.sort("valid").group_by("ba", maintain_order=True):
        t = terms[str(code)]
        q = {c: np.rint(g[c].to_numpy()).astype(int) for c in QCOLS}
        limit = round(t.limit(day.month))
        upper = g["q50"].to_numpy() + t.margin * np.maximum(
            g["q95"].to_numpy() - g["q50"].to_numpy(), 1.0
        )
        draw = np.clip(np.floor(limit - upper), 0, round(t.load)).astype(int)
        regions[str(code)] = {
            "hours": g["valid"].dt.replace_time_zone("UTC").dt.epoch("s").to_list(),
            **{c: q[c].tolist() for c in PUBLISHED},
            "limit": limit,
            "load": round(t.load),
            "draw": draw.tolist(),
            "raw": np.rint(g.select(f"raw_{c}" for c in QCOLS).to_numpy()).astype(int).tolist(),
        }
    return {
        "target_day": day.isoformat(),
        "issued_at": issued.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "model": model_id,
        "version": __version__,
        "regions": regions,
        "left_out": left_out or {},
    }


def score(entries: Sequence[ledger.Entry], demand: pl.DataFrame) -> pl.DataFrame:
    """Join issued forecasts to what happened. One row per region and hour that has occurred."""
    rows = [
        (e["target_day"], code, datetime.fromtimestamp(h, UTC).replace(tzinfo=None), *x)
        for e in entries
        for code, r in e["regions"].items()
        for h, *x in zip(r["hours"], *(r[c] for c in PUBLISHED), r["draw"], strict=True)
    ]
    schema: dict[str, Any] = {"target_day": pl.String, "ba": pl.String, "valid": pl.Datetime("us")}
    schema |= dict.fromkeys((*PUBLISHED, "draw"), pl.Float64)
    limits = {(e["target_day"], c): (r["limit"], r["load"]) for e in entries
              for c, r in e["regions"].items()}  # fmt: skip
    lim = pl.DataFrame(
        [(*k, float(a), float(b)) for k, (a, b) in limits.items()],
        schema={"target_day": pl.String, "ba": pl.String, "limit": pl.Float64, "load": pl.Float64},
        orient="row",
    )
    return (
        pl.DataFrame(rows, schema=schema, orient="row")
        .join(lim, on=["target_day", "ba"])
        .join(
            demand.select("ba", "valid", "demand", "operator_forecast"),
            on=["ba", "valid"],
            how="left",
        )
        .filter(pl.col("demand").is_not_null())
        .with_columns(
            (pl.col("draw") > (pl.col("limit") - pl.col("demand")).clip(0)).alias("over_limit")
        )
        .sort("target_day", "ba", "valid")
    )
