"""Hourly demand and operators' own day-ahead forecasts, from EIA Form 930.

EIA's bulk files are the source. A data service of EIA's can fill their gaps in recent weeks.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import httpx
import polars as pl

from slackwatt.config import USER_AGENT
from slackwatt.ingest import SourceError
from slackwatt.regions import REGIONS

log = logging.getLogger(__name__)

URL = "https://www.eia.gov/electricity/gridmonitor/sixMonthFiles/EIA930_BALANCE_{}.csv"
# What EIA's own grid monitor page reads. It needs no key, but EIA does not document it.
SERVICE = "https://www.eia.gov/electricity/930-api/region_data/series_data"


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


def recent(first: datetime, last: datetime) -> pl.DataFrame:
    """The columns of `read` for the hours that start from `first` to `last`, from the service."""
    hour = timedelta(hours=1)
    ask = {"type[0]": "D", "type[1]": "DF", "frequency": "hourly", "timezone": "UTC"}
    ask |= {f"respondent[{i}]": code for i, code in enumerate(REGIONS)}
    # It stamps hours by their end, like the files.
    ask |= {"start": f"{first + hour:%m%d%Y %H:%M:%S}", "end": f"{last + hour:%m%d%Y %H:%M:%S}"}
    transport = httpx.HTTPTransport(retries=3)
    headers = {"User-Agent": USER_AGENT}
    timeout = httpx.Timeout(60, connect=10)  # a backup must not use up the job's time
    with httpx.Client(timeout=timeout, transport=transport, headers=headers) as client:
        r = client.get(SERVICE, params=ask)
        r.raise_for_status()
    try:
        rows = [
            (
                s["RESPONDENT_ID"],
                datetime.strptime(end, "%m/%d/%Y %H:%M:%S") - hour,
                s["TYPE_ID"],
                None if mw is None else float(mw),
            )
            for part in r.json()
            for s in part["data"]
            for end, mw in zip(s["VALUES"]["DATES"], s["VALUES"]["DATA"], strict=True)
        ]
    except (KeyError, TypeError, ValueError) as e:
        raise SourceError(f"EIA's data service has changed its answers: {e!r}") from e
    schema: dict[str, Any] = {"ba": pl.String, "valid": pl.Datetime("us"), "type": pl.String}
    schema["mw"] = pl.Float64
    mw = pl.col("mw")
    return (
        pl.DataFrame(rows, schema=schema, orient="row")
        .group_by("ba", "valid")
        .agg(
            mw.filter(pl.col("type") == "D").first().alias("demand_raw"),
            mw.filter(pl.col("type") == "DF").first().alias("operator_forecast"),
        )
        .sort("ba", "valid")
    )
