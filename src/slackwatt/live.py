"""The daily run: fetch, forecast tomorrow, append to the ledger, score what has happened.

The first run of the day comes after 17:20 UTC. By then EIA has published demand through the end of
yesterday (about 15:45 UTC) and the 12Z weather run is in the archive. Until 18:50 a run waits for
regions whose inputs are late. After that it leaves them out, up to four of the 22. If more are
missing, nothing is issued: a gap in the record is honest, a forecast that pretends to be fresh is
not.
However late a run starts, it uses the same hours of demand and the same weather run.

EIA's daily file can stop a day short: on 23 December 2026 it did, and the 24th has no forecast.
Since then a second service of EIA's fills the hours that the file lacks.
"""

from __future__ import annotations

import json
import logging
import time as clock
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import numpy as np
import polars as pl

from slackwatt import __version__, ledger
from slackwatt.backtest import QCOLS, to_frame
from slackwatt.calibrate import calibrate, history_needed
from slackwatt.clean import clean_demand
from slackwatt.config import USER_AGENT
from slackwatt.features import build, weather_paths, with_local_time
from slackwatt.ingest import SourceError, eia930, mos
from slackwatt.models import Forecaster
from slackwatt.operators import line_up, unbias
from slackwatt.regions import REGIONS, STATIONS

log = logging.getLogger(__name__)

MIN_WEATHER = 0.5  # share of a region's stations, by weight, whose 12Z run must have arrived
MIN_REGIONS = 18  # regions with usable demand needed before anything is issued
MAX_MISSING = 3  # hours of yesterday that may not have arrived; they add 0.06 points of error
MAX_REJECTED = 0.1  # share of a region's readings that may be missing or rejected over a week
WEEK = 168
WEATHER_SECONDS = 600  # an archive that hangs must not use up the job's time
GAP_DAYS = 35  # how far back gaps are filled: the model looks back 28 days, cleaning a bit further
AGREE = 0.02  # EIA's two sources agree on an hour if they are this close
TRUST = 0.8  # share of hours on which they must agree before one fills the other's gaps
EASTERN = ZoneInfo("America/New_York")  # the first of the 22 regions to reach midnight
DATA_HOUR = 11  # Eastern; by then operators have corrected yesterday and EIA's file is out
PUBLISHED = ("q05", "q50", "q95")


class StaleInputsError(SourceError):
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


def eastern_now() -> datetime:
    return datetime.now(EASTERN)


def data_day() -> date:
    """The day before this one is the newest whose demand can be trusted to be final."""
    return (eastern_now() - timedelta(hours=DATA_HOUR)).date()


def midnights(day: date) -> pl.DataFrame:
    """When `day` begins in each region, in UTC."""
    starts = [
        datetime.combine(day, time(0), ZoneInfo(r.tz)).astimezone(UTC).replace(tzinfo=None)
        for r in REGIONS.values()
    ]
    return pl.DataFrame({"ba": list(REGIONS), "midnight": starts})


def fetch_demand(raw: Path, today: date) -> pl.DataFrame:
    """Cleaned demand through yesterday, covering the calibration window."""
    first = today - history_needed() - timedelta(days=40)
    files = eia930.download(raw, eia930.periods(first, today), refresh=True)
    demand = eia930.read(files)
    try:
        start = datetime.combine(today, time(0)) - timedelta(days=GAP_DAYS)
        more = eia930.recent(start, start + timedelta(days=GAP_DAYS + 2))
    except (SourceError, httpx.HTTPError) as e:
        log.warning("no backup for EIA's file today: %s: %s", type(e).__name__, e)
        more = demand.clear()
    return clean_demand(fill_gaps(demand, more, today))


def fill_gaps(demand: pl.DataFrame, more: pl.DataFrame, today: date) -> pl.DataFrame:
    """Hours that EIA's file lacks, from its other service. `backup` marks demand that came so.

    The file always comes first. Like the file, the additions end with yesterday, and with today
    for the operators' forecasts. Nothing documents the service, so a change in its units or its
    clock must not slip in: a region is filled only if the two agree on most hours that both have.
    """
    ends = midnights(today).join(midnights(today + timedelta(1)), on="ba", suffix="_next")
    more = more.join(ends, on="ba").select(
        "ba",
        "valid",
        pl.when(pl.col("valid") < pl.col("midnight")).then("demand_raw").alias("other"),
        pl.when(pl.col("valid") < pl.col("midnight_next")).then("operator_forecast").alias("filed"),
    )
    more = more.filter(pl.any_horizontal(pl.col("other", "filed").is_not_null()))
    mw, other = pl.col("demand_raw"), pl.col("other")
    same = (other - mw).abs() <= AGREE * mw
    trusted = (same.count() >= WEEK).over("ba") & (same.mean() >= TRUST).over("ba")
    both = demand.join(more, on=["ba", "valid"], how="full", coalesce=True).with_columns(
        trusted.alias("trusted")
    )
    doubtful = both.filter(~pl.col("trusted") & other.is_not_null())["ba"].unique().sort()
    if len(doubtful):
        log.warning("EIA's two sources disagree. Gaps stay open in %s", ", ".join(doubtful))
    use = pl.when("trusted")
    return (
        both.with_columns(
            pl.coalesce(mw, use.then(other)).alias("demand_raw"),
            pl.coalesce("operator_forecast", use.then("filed")).alias("operator_forecast"),
            (pl.col("trusted") & mw.is_null() & other.is_not_null()).alias("backup"),
        )
        .drop("other", "filed", "trusted")
        .sort("ba", "valid")
    )


def from_backup(demand: pl.DataFrame, today: date) -> dict[str, int]:
    """Hours of the 28 days up to yesterday, by region, that EIA's file lacked."""
    recent = pl.col("valid") >= pl.col("midnight") - timedelta(days=28)
    used = demand.filter("backup").join(midnights(today), on="ba").filter(recent)
    return dict(used.group_by("ba").len().sort("ba").iter_rows())


def fetch_weather(today: date, days: int = 11) -> pl.DataFrame:
    """What the stations that answer in time have to say. `check_inputs` decides if it is enough."""
    end = datetime.combine(today, time(12))
    parts = [pl.DataFrame(schema=mos.SCHEMA)]
    stop = clock.monotonic() + WEATHER_SECONDS
    urls = deque(mos.URLS)
    wait = httpx.Timeout(60, connect=10)  # an address that is down should fail fast
    with httpx.Client(timeout=wait, headers={"User-Agent": USER_AGENT}) as client:
        for s in STATIONS:
            if clock.monotonic() > stop:
                log.warning("weather archive too slow: stopped before %s", s)
                break
            try:
                start = end - timedelta(days=days)
                parts.append(mos.fetch(client, s, start, end, attempts=3, urls=urls))
            except SourceError as e:
                log.warning("%s", e)
    return pl.concat(parts)


def check_inputs(
    demand: pl.DataFrame, weather: pl.DataFrame, today: date, at_least: int = MIN_REGIONS
) -> dict[str, str]:
    """Regions to leave out today, and why. Raises when too little is left to issue anything.

    "late": part of yesterday's demand, or most of the region's weather, has not arrived.
    "faulty": much of the past week was never reported, or was rejected by cleaning.

    `at_least` counts regions that are not late, so the first run of the day can wait for them. It
    does not wait for faulty ones, which can stay that way for weeks.
    """
    run = datetime.combine(today, time(12))
    have = set(weather.filter(pl.col("run") == run)["station"])
    dark = {
        c
        for c, r in REGIONS.items()
        if sum(r.stations[s] for s in have & {*r.stations}) < MIN_WEATHER
    }
    # Yesterday ends at a different hour in every time zone. Age 1 is its last hour, 24 its first.
    age = (pl.col("midnight") - pl.col("valid")).dt.total_hours()
    # Not `demand`, which also holds the short gaps that cleaning filled in.
    good = pl.col("demand_flag") == "ok"
    counts = (
        midnights(today)
        .join(demand, on="ba", how="left")
        .group_by("ba")
        .agg(
            (pl.col("demand_raw").is_not_null() & age.is_between(1, 24)).sum().alias("yesterday"),
            (good & age.is_between(1, WEEK)).sum().alias("week"),
            (good & age.is_between(25, 24 + WEEK)).sum().alias("before"),
        )
    )
    hours = {row["ba"]: row for row in counts.iter_rows(named=True)}
    enough = (1 - MAX_REJECTED) * WEEK
    left_out = {}
    for code in REGIONS:
        n = hours[code]
        missing = n["yesterday"] < 24 - MAX_MISSING
        # A feed that was already bad before yesterday is not worth waiting for.
        if n["week"] < enough and (not missing or n["before"] < enough):
            left_out[code] = "faulty"
        elif missing or code in dark:
            left_out[code] = "late"
    late = [c for c, why in left_out.items() if why == "late"]
    if len(REGIONS) - len(late) < at_least:
        parts = {"weather": [c for c in late if c in dark], "demand": {*late} - dark}
        said = [f"{what} for {', '.join(sorted(codes))}" for what, codes in parts.items() if codes]
        raise StaleInputsError(f"late: {'; '.join(said)}")
    _enough_regions(left_out)
    return left_out


def _enough_regions(left_out: dict[str, str]) -> None:
    if len(REGIONS) - len(left_out) < MIN_REGIONS:
        why = ", ".join(f"{c} ({w})" for c, w in left_out.items())
        raise StaleInputsError(f"too few regions: without {why}")


def keep_ready(fc: pl.DataFrame, left_out: dict[str, str]) -> tuple[pl.DataFrame, dict[str, str]]:
    """The regions that can be published, and why the others cannot.

    A region that returns after most of a year has too little recent history to calibrate. It has to
    wait for the next model bundle, and must not hold up the rest until then.
    """
    ready = set(fc.filter("calibrated")["ba"])
    out = left_out | {c: "uncalibrated" for c in REGIONS if c not in ready and c not in left_out}
    _enough_regions(out)
    return fc.filter(~pl.col("ba").is_in(list(out))), out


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
    backup: dict[str, int] | None = None,
) -> ledger.Entry:
    """The ledger body: forecasts and the instruction each region's flexible load receives."""
    if not fc["calibrated"].all():
        raise ValueError("too little history to calibrate: refusing to issue raw quantiles")
    if issued >= datetime.combine(day, time(0), EASTERN):
        raise ValueError(f"{day} has begun in the East: refusing to issue a forecast for it")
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
        "backup": {c: n for c, n in (backup or {}).items() if c in regions},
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
    filed = line_up(demand.select("ba", "valid", "demand", "operator_forecast"))
    actual = unbias(with_local_time(filed)).drop("day", "hour")
    return (
        pl.DataFrame(rows, schema=schema, orient="row")
        .join(lim, on=["target_day", "ba"])
        .join(actual, on=["ba", "valid"], how="left")
        .filter(pl.col("demand").is_not_null())
        .with_columns(
            (pl.col("draw") > (pl.col("limit") - pl.col("demand")).clip(0)).alias("over_limit")
        )
        .sort("target_day", "ba", "valid")
    )
