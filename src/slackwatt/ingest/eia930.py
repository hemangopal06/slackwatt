"""Hourly demand and operators' own day-ahead forecasts, from EIA Form 930 bulk files."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from datetime import date
from pathlib import Path

import duckdb
import httpx
import polars as pl

from slackwatt.config import USER_AGENT
from slackwatt.ingest import SourceError
from slackwatt.regions import REGIONS

log = logging.getLogger(__name__)

URL = "https://www.eia.gov/electricity/gridmonitor/sixMonthFiles/EIA930_BALANCE_{}.csv"


def periods(first: date, last: date) -> list[str]:
    """Names of the half-year files that cover [first, last], oldest first."""
    halves = [(y, h) for y in range(first.year, last.year + 1) for h in (1, 2)]
    lo, hi = (first.year, 1 + (first.month > 6)), (last.year, 1 + (last.month > 6))
    return [f"{y}_{'Jan_Jun' if h == 1 else 'Jul_Dec'}" for y, h in halves if lo <= (y, h) <= hi]


def download(out: Path, names: Sequence[str], refresh: bool = False) -> list[Path]:
    """Download half-year files, given oldest first, and return those that exist.

    `refresh` downloads the last two again even if they are here: the older of them may have been
    saved before it was complete. The newest may not exist in the first days of January and July.
    """
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    transport = httpx.HTTPTransport(retries=3)
    headers = {"User-Agent": USER_AGENT}
    timeout = httpx.Timeout(300, connect=30)  # four tries to connect must not use up the job's time
    with httpx.Client(timeout=timeout, transport=transport, headers=headers) as client:
        for name in names:
            path = out / f"EIA930_BALANCE_{name}.csv"
            if (refresh and name in names[-2:]) or not path.exists():
                tmp = path.with_suffix(".tmp")
                with client.stream("GET", URL.format(name)) as r:
                    r.raise_for_status()
                    # For a file it does not have, EIA sends a web page with status 200.
                    if "html" in r.headers.get("content-type", ""):
                        if name != names[-1]:
                            raise SourceError(f"EIA sent a web page instead of {name}")
                        log.warning("EIA has not started %s yet", name)
                        continue
                    with tmp.open("wb") as f:
                        for chunk in r.iter_bytes(1 << 20):
                            f.write(chunk)
                tmp.replace(path)
                log.info("EIA %s: %.0f MB", name, path.stat().st_size / 1e6)
            paths.append(path)
    return paths


def read(paths: Iterable[Path]) -> pl.DataFrame:
    """Read half-year files into (ba, valid, demand_raw, operator_forecast).

    EIA stamps each hour by its end. We stamp by start, so `valid` 17:00 means 17:00-18:00.
    As in Norris et al. (2025), EIA's adjusted value is used when there is one.
    """
    files = [str(p) for p in paths]
    con = duckdb.connect()
    num = "try_cast(replace(\"{}\", ',', '') as double)"
    query = f"""
        select "Balancing Authority" as ba,
               strptime("UTC Time at End of Hour", '%m/%d/%Y %-I:%M:%S %p')
                   - interval 1 hour as valid,
               coalesce({num.format("Demand (MW) (Adjusted)")}, {num.format("Demand (MW)")})
                   as demand_raw,
               {num.format("Demand Forecast (MW)")} as operator_forecast
        from read_csv($files, all_varchar = true, union_by_name = true, header = true)
        where "Balancing Authority" in (select unnest($codes))
        order by ba, valid
    """  # noqa: S608 - column names are constants; values are bound parameters
    out: pl.DataFrame = con.sql(query, params={"files": files, "codes": list(REGIONS)}).pl()
    return out
