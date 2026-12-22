"""Time the parts whose speed matters: the solver, one daily forecast, and the API.

uv run python scripts/benchmark.py        # needs bundle/, the data lake and website data
"""

from __future__ import annotations

import platform
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta

import numpy as np
import polars as pl
from fastapi.testclient import TestClient

from slackwatt import bundle, live
from slackwatt.api import app
from slackwatt.config import lake_dir, raw_dir
from slackwatt.headroom import headroom


def clock(name: str, f: Callable[[], object], n: int) -> None:
    f()  # warm caches: the steady state is what a user meets
    t = []
    for _ in range(n):
        a = time.perf_counter()
        f()
        t.append(1e3 * (time.perf_counter() - a))
    p50, p95 = np.percentile(t, [50, 95])
    print(f"| {name} | {p50:,.1f} | {p95:,.1f} | {n} |")


def main() -> None:
    print(f"{platform.processor()}, Python {platform.python_version()}\n")
    print("| What | Median, ms | 95th percentile, ms | Runs |\n| --- | ---: | ---: | ---: |")
    rng = np.random.default_rng(0)
    slack = rng.gamma(4, 2000, 35_000)
    called = slack - rng.normal(1500, 800, 35_000)
    clock("Headroom solver, 4 years of hours", lambda: headroom(slack, 0.005, called, 1e-3), 200)

    api = TestClient(app)
    clock("GET /v1/outlook/MISO", lambda: api.get("/v1/outlook/MISO").raise_for_status(), 300)
    body = {"region": "MISO", "load_mw": 2000}
    clock("POST /v1/simulate", lambda: api.post("/v1/simulate", json=body).raise_for_status(), 200)

    model, _, history, _ = bundle.load(live.Path("bundle"))
    demand = pl.read_parquet(lake_dir() / "demand.parquet")
    last = demand.filter(pl.col("demand").is_not_null())["valid"].max()
    assert isinstance(last, datetime)
    day: date = last.date() + timedelta(1)
    files = (raw_dir() / "mos").glob(f"*_{day.year}.parquet")
    since = pl.col("run") > last - timedelta(days=11)
    weather = pl.concat([pl.read_parquet(f).filter(since) for f in files])
    recent = demand.filter(pl.col("valid") > last - timedelta(days=420))
    clock(
        "One day's forecast, 22 regions, calibrated",
        lambda: live.forecast(model, recent, weather, history, day),
        10,
    )


if __name__ == "__main__":
    main()
