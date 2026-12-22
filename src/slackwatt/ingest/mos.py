"""Archived weather *forecasts*, exactly as the National Weather Service issued them.

Backtests that use observed weather quietly assume a perfect weather forecast. We use GFS MOS
station guidance from the Iowa Environmental Mesonet archive instead: every row carries the
model run that produced it, so a backtest can only see what had been published at the time.
"""

from __future__ import annotations

import io
import logging
import time
from collections import deque
from collections.abc import Iterable
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import polars as pl

from slackwatt.config import USER_AGENT
from slackwatt.ingest import SourceError

log = logging.getLogger(__name__)

# Two addresses of one archive. Its owner redirects some traffic to the second to keep the site up:
# https://mesonet.agron.iastate.edu/onsite/news.phtml?id=1488
URLS = (
    "https://mesonet.agron.iastate.edu/cgi-bin/request/mos.py",
    "https://iem.weather.im/cgi-bin/request/mos.py",
)
RUN_HOURS = (6, 12)  # 12Z is what we use; 06Z is the fallback when a 12Z run is missing.
PAUSE = 2.5  # seconds before each request; closer together, the archive sometimes answers 429
SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "station": pl.String,
    "run": pl.Datetime("us"),
    "valid": pl.Datetime("us"),
    "tmp": pl.Float32,
    "dpt": pl.Float32,
    "wsp": pl.Float32,
    "cld": pl.Float32,
}
# Sky cover categories, as the midpoint of the tenths of sky each one covers.
CLOUD = {"CL": 0.0, "FW": 0.2, "SC": 0.45, "BK": 0.75, "OV": 1.0}


def parse(text: str) -> pl.DataFrame:
    """Parse one CSV response into tidy rows, keeping only the runs we use."""
    if not text.strip() or text.count("\n") < 1:
        return pl.DataFrame(schema=SCHEMA)
    df = pl.read_csv(io.StringIO(text), infer_schema=False)
    if df.is_empty():
        return pl.DataFrame(schema=SCHEMA)
    ts = "%Y-%m-%d %H:%M:%S"
    return (
        df.select(
            "station",
            pl.col("runtime").str.to_datetime(ts, time_unit="us").alias("run"),
            pl.col("ftime").str.to_datetime(ts, time_unit="us").alias("valid"),
            *(pl.col(c).cast(pl.Float32, strict=False) for c in ("tmp", "dpt", "wsp")),
            pl.col("cld").str.strip_chars().replace_strict(CLOUD, default=None).cast(pl.Float32),
        )
        .filter(pl.col("run").dt.hour().is_in(RUN_HOURS), pl.col("tmp").is_between(-80, 140))
        .unique(["station", "run", "valid"], keep="last")
        .sort("station", "run", "valid")
    )


def fetch(
    client: httpx.Client,
    station: str,
    start: datetime,
    end: datetime,
    attempts: int = 6,
    urls: deque[str] | None = None,
) -> pl.DataFrame:
    """Fetch GFS MOS for one station over [start, end], paced, and backing off when asked to.

    After a failure it turns to the other address. Passing the same `urls` for every station makes
    each one start with the address that answered last.
    """
    urls = deque(URLS) if urls is None else urls
    params = {
        "station": station,
        "model": "GFS",
        "sts": start.strftime("%Y-%m-%dT%H:%MZ"),
        "ets": end.strftime("%Y-%m-%dT%H:%MZ"),
        "format": "csv",
    }
    for attempt in range(attempts):
        time.sleep(PAUSE)
        try:
            r = client.get(urls[0], params=params)
            if r.status_code == httpx.codes.OK:
                return parse(r.text)
            log.warning("MOS %s %s: HTTP %s", station, start.date(), r.status_code)
        except httpx.TransportError as e:
            log.warning("MOS %s %s: %s", station, start.date(), e)
        urls.rotate()
        time.sleep(5 * 2**attempt)
    raise SourceError(f"MOS download failed for {station} from {start.date()}")


def backfill(out: Path, stations: Iterable[str], years: Iterable[int]) -> None:
    """Download station-years one at a time. The archive is a free university service, so this is
    deliberately serial. Finished files are skipped, so it can be stopped and resumed."""
    out.mkdir(parents=True, exist_ok=True)
    today = datetime.now(UTC).replace(tzinfo=None)
    urls = deque(URLS)
    wait = httpx.Timeout(180, connect=10)
    with httpx.Client(timeout=wait, headers={"User-Agent": USER_AGENT}) as client:
        for year in years:
            for station in stations:
                path = out / f"{station}_{year}.parquet"
                if path.exists():
                    continue
                start = datetime.combine(date(year, 1, 1), datetime.min.time())
                end = min(start.replace(year=year + 1), today)
                df = fetch(client, station, start, end, urls=urls)
                tmp = path.with_suffix(".tmp")
                df.write_parquet(tmp)
                tmp.replace(path)
                log.info("MOS %s %s: %d rows", station, year, df.height)
