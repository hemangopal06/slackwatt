"""HTTP API for the program that would act on a forecast: a data center's workload scheduler.

The website needs no server. This exists for machine clients, and for simulations over the
full backtest. It only reads: forecasts are issued by the scheduled job and nowhere else.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

import numpy as np
import polars as pl
from fastapi import FastAPI, HTTPException, Query, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from pydantic import BaseModel, Field

from slackwatt import __version__, ledger
from slackwatt.headroom import exceedance_rate, headroom
from slackwatt.policy import RHO, V
from slackwatt.regions import REGIONS

REQUESTS = Counter("slackwatt_requests_total", "Requests served", ["route", "status"])
LATENCY = Histogram("slackwatt_request_seconds", "Request latency", ["route"])
FORECAST_AGE = Gauge("slackwatt_forecast_age_seconds", "Time since the latest forecast was issued")

HOURS_A_YEAR = 8766
LEFT_OUT = {
    "late": "its data had not arrived",
    "faulty": "its demand data is faulty",
    "uncalibrated": "it has too little recent history",
}


def site_dir() -> Path:
    """Folder holding `ledger/`, `backtest.parquet` and `study.json`."""
    return Path(os.environ.get("SLACKWATT_SITE", "web/public/data"))


app = FastAPI(title="Slackwatt", version=__version__, description=__doc__ or "")


@app.middleware("http")
async def observe(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    start = time.perf_counter()
    response = await call_next(request)
    route = request.scope.get("route")
    path = getattr(route, "path", "unmatched")  # the template, so label values stay bounded
    REQUESTS.labels(path, str(response.status_code)).inc()
    LATENCY.labels(path).observe(time.perf_counter() - start)
    return response


def _region(code: str) -> str:
    code = code.upper()
    if code not in REGIONS:
        raise HTTPException(404, f"unknown region {code!r}; see /v1/regions")
    return code


def _latest() -> ledger.Entry:
    found = ledger.files(site_dir() / "ledger")
    if not found:
        raise HTTPException(503, "no forecast has been issued yet")
    entry: ledger.Entry = json.loads(found[-1].read_text(encoding="utf-8"))
    return entry


def _now() -> datetime:
    return datetime.now(UTC)


@lru_cache(maxsize=1)
def _margins() -> dict[str, float]:
    """Each region's margin as it was fixed before the test years that a simulation replays."""
    study = json.loads((site_dir() / "study.json").read_text(encoding="utf-8"))
    return {r["ba"]: r["margin"] for r in study["regions"]}


@lru_cache(maxsize=len(REGIONS))
def _hours(code: str) -> dict[str, np.ndarray[Any, np.dtype[np.float64]]]:
    table = pl.scan_parquet(site_dir() / "backtest.parquet")
    df = table.filter("compared", pl.col("ba") == code).collect()  # the hours the study judges
    cols = ("demand", "q50", "q95", "operator", "limit")
    return {c: df[c].to_numpy().astype(np.float64) for c in cols}


class Hour(BaseModel):
    start: datetime
    may_draw_mw: float = Field(description="Most the site should draw during this hour")
    curtailed: bool
    demand_p05: int
    demand_p50: int
    demand_p95: int


class Outlook(BaseModel):
    region: str
    target_day: str
    issued_at: str
    ledger_hash: str
    site_mw: float
    pool_mw: int = Field(description="Total flexible load the instruction was computed for")
    limit_mw: int
    hours: list[Hour]


class Simulation(BaseModel):
    region: str
    load_mw: float
    trigger: str
    energy_kept: float
    hours_cut_per_year: float
    hours_over_limit_per_year: float
    largest_load_mw: float


class SimulationRequest(BaseModel):
    region: str
    load_mw: float = Field(gt=0, le=200_000)
    trigger: Literal["slackwatt", "operator", "hindsight"] = "slackwatt"
    margin: float | None = Field(
        default=None, ge=0, le=20, description="Default: set before the test years"
    )


@app.get("/healthz")
def health() -> dict[str, str]:
    """Liveness. Says nothing about freshness; /metrics carries the forecast's age."""
    return {"status": "ok", "version": __version__}


@app.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    found = ledger.files(site_dir() / "ledger")
    if found:
        issued = datetime.fromisoformat(_latest()["issued_at"])
        FORECAST_AGE.set((_now() - issued).total_seconds())
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/v1/regions")
def regions() -> list[dict[str, str]]:
    return [{"code": r.code, "name": r.name, "tz": r.tz} for r in REGIONS.values()]


@app.get("/v1/outlook/{region}")
def outlook(
    region: str, site_mw: Annotated[float | None, Query(gt=0, le=200_000)] = None
) -> Outlook:
    """Tomorrow's instruction. With `site_mw`, one site's equal share of the regional pool."""
    code, e = _region(region), _latest()
    if code not in e["regions"]:
        why = LEFT_OUT.get(e["left_out"].get(code, ""), "no reason was recorded")
        raise HTTPException(404, f"{code} was left out of this forecast: {why}")
    r = e["regions"][code]
    if r["hours"][-1] + 3600 <= _now().timestamp():
        # Acting on an expired instruction is worse than knowing there is none.
        raise HTTPException(503, f"the latest forecast was for {e['target_day']}, which is over")
    pool = r["load"]
    site = float(site_mw or pool)
    if site > pool:
        raise HTTPException(422, f"{code}'s flexible pool is {pool} MW; {site:g} MW does not fit")
    return Outlook(
        region=code,
        target_day=e["target_day"],
        issued_at=e["issued_at"],
        ledger_hash=e["hash"],
        site_mw=site,
        pool_mw=pool,
        limit_mw=r["limit"],
        hours=[
            Hour(
                start=datetime.fromtimestamp(h, UTC),
                may_draw_mw=round(site * d / pool, 3) if pool else 0.0,
                curtailed=d < pool,
                demand_p05=a,
                demand_p50=b,
                demand_p95=c,
            )
            for h, d, a, b, c in zip(
                r["hours"], r["draw"], r["q05"], r["q50"], r["q95"], strict=True
            )
        ],
    )


@app.post("/v1/simulate")
def simulate(body: SimulationRequest) -> Simulation:
    """Replay the test years with a load of your choice."""
    code = _region(body.region)
    h = _hours(code)
    slack = h["limit"] - h["demand"]
    margin = _margins()[code] if body.margin is None else body.margin
    if body.trigger == "hindsight":
        called = slack
    elif body.trigger == "operator":
        called = h["limit"] - h["operator"]
    else:
        called = h["limit"] - h["q50"] - margin * np.maximum(h["q95"] - h["q50"], 1.0)
    allowed = np.maximum(called, 0)
    best = headroom(slack, RHO, called, 0.0 if body.trigger == "hindsight" else V)
    return Simulation(
        region=code,
        load_mw=body.load_mw,
        trigger=body.trigger,
        energy_kept=float(np.minimum(allowed, body.load_mw).mean() / body.load_mw),
        hours_cut_per_year=float((called < body.load_mw).mean() * HOURS_A_YEAR),
        hours_over_limit_per_year=exceedance_rate(body.load_mw, called, slack) * HOURS_A_YEAR,
        largest_load_mw=best.load,
    )
