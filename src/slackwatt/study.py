"""The experiment. Turns stored backtest forecasts into every number the project publishes.

Arms, all judged on the same hours and against the same limit:

  hindsight        curtail exactly what turned out to be needed (the published-study assumption)
  operator_point   trust the grid operator's own day-ahead forecast as it stands
  operator_margin  the operator's forecast plus a safety margin sized from its past errors
  model_point      trust our median forecast as it stands
  model_margin     our median plus a margin scaled by the model's own uncertainty that hour

Margins are always chosen on earlier years. Two questions are asked of each arm:

  headroom    the largest load that would have met the terms in that year
  commitment  fix the load and margin on past years, then live with them for a year
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import numpy.typing as npt
import polars as pl

from slackwatt.backtest import TEST_START
from slackwatt.evaluate import diebold_mariano, scores, valid_operator
from slackwatt.headroom import exceedance_rate, headroom, seasonal_limit
from slackwatt.policy import RHO, Trigger, V, choose_margin
from slackwatt.regions import REGIONS

F64 = npt.NDArray[np.float64]
HISTORY_START = 2021
ARMS = ("hindsight", "operator_point", "operator_margin", "model_point", "model_margin")


@dataclass(frozen=True, slots=True)
class RegionData:
    """One region's hours, with everything each arm may look at."""

    code: str
    year: npt.NDArray[np.int64]
    week: npt.NDArray[np.int64]
    demand: F64
    limit: F64
    operator: Trigger
    model: Trigger


def limits(demand: pl.DataFrame) -> dict[str, tuple[float, float]]:
    """(April-October, November-March) record demand for each region since 2016."""
    out = {}
    for code, r in REGIONS.items():
        local = pl.col("valid").dt.replace_time_zone("UTC").dt.convert_time_zone(r.tz)
        d = demand.filter(
            pl.col("ba") == code, pl.col("demand").is_not_null(), local.dt.year() >= 2016
        ).with_columns(local.dt.month().alias("m"))
        lim = seasonal_limit(d["demand"].to_numpy(), m := d["m"].to_numpy())
        warm = (m >= 4) & (m <= 10)
        out[code] = (float(lim[warm][0]), float(lim[~warm][0]))
    return out


def operator_scale(df: pl.DataFrame) -> pl.Series:
    """Typical size of the operator's error over the year before each forecast was used.

    Shifted by three local days, more than the publication lag, so it is always known in time.
    """
    daily = (
        df.group_by("day")
        .agg((pl.col("operator_forecast") - pl.col("demand")).abs().mean().alias("e"))
        .sort("day")
        .with_columns(pl.col("e").rolling_mean(365, min_samples=30).shift(3).alias("s"))
    )
    return df.join(daily.select("day", "s"), on="day", how="left", maintain_order="left")["s"]


def prepare(forecasts: pl.DataFrame, lim: dict[str, tuple[float, float]]) -> list[RegionData]:
    out = []
    for (code,), g in forecasts.sort("valid").group_by("ba", maintain_order=True):
        d = g.with_columns(operator_scale(g).alias("_s"))
        d = d.filter(
            pl.col("demand").is_not_null(),
            pl.col("calibrated"),
            pl.col("_s") > 0,
            pl.col("day").dt.year() >= HISTORY_START,
            valid_operator(),
        )
        warm = d["day"].dt.month().is_between(4, 10).to_numpy()
        a, b = lim[str(code)]
        col = {c: d[c].to_numpy().astype(np.float64) for c in ("q50", "q95", "operator_forecast")}
        out.append(
            RegionData(
                code=str(code),
                year=d["day"].dt.year().to_numpy().astype(np.int64),
                week=d["day"].dt.ordinal_day().to_numpy().astype(np.int64) // 7,
                demand=d["demand"].to_numpy().astype(np.float64),
                limit=np.where(warm, a, b),
                operator=Trigger(col["operator_forecast"], d["_s"].to_numpy()),
                model=Trigger(col["q50"], np.maximum(col["q95"] - col["q50"], 1.0)),
            )
        )
    return out


def judge(d: RegionData, year: int, rho: float = RHO, v: float = V) -> list[dict[str, Any]]:
    """All arms, one region, one test year."""
    past, now = d.year < year, d.year == year
    slack = d.limit[now] - d.demand[now]
    rows: list[dict[str, Any]] = []

    def add(arm: str, load: float, margin: float | None, called: F64, **extra: float) -> None:
        best = headroom(slack, rho, called, v)
        rows.append(
            {"ba": d.code, "year": year, "arm": arm, "margin": margin, "hours": int(now.sum())}
            | asdict(best)
            | {"commit_load": load, "commit_exceeded": exceedance_rate(load, called, slack)}
            | {"commit_curtailed": _share(load, called)}
            | extra
        )

    perfect = headroom(d.limit[past] - d.demand[past], rho)
    add("hindsight", perfect.load, None, slack)
    for name, t in (("operator", d.operator), ("model", d.model)):
        before = t.take(past)
        point = headroom(
            d.limit[past] - d.demand[past], rho, d.limit[past] - before.centre, v
        )  # fmt: skip
        add(f"{name}_point", point.load, 0.0, d.limit[now] - t.centre[now])
        m, h = choose_margin(before, d.limit[past], d.demand[past], rho, v)
        add(f"{name}_margin", h.load, m, d.limit[now] - t.take(now).upper(m))
    return rows


def _share(load: float, called: F64) -> float:
    if load <= 0:
        return 0.0
    return float(np.mean(np.clip(load - np.maximum(called, 0), 0, None)) / load)


def run(data: list[RegionData], years: list[int], rho: float = RHO, v: float = V) -> pl.DataFrame:
    with ThreadPoolExecutor() as pool:
        jobs = [pool.submit(judge, d, y, rho, v) for d in data for y in years]
        return pl.DataFrame([r for j in jobs for r in j.result()], infer_schema_length=None)


def totals(rows: pl.DataFrame) -> dict[str, dict[str, float]]:
    """Fleet totals in GW, averaged over years, and the share of hindsight headroom kept."""
    t = rows.group_by("arm", "year").agg(
        pl.col("load").sum() / 1e3,
        pl.col("commit_load").sum() / 1e3,
        (pl.col("commit_exceeded") * pl.col("hours")).mean().alias("commit_hours_over"),
    )
    m = {r["arm"]: r for r in t.group_by("arm").mean().iter_rows(named=True)}
    base = m["hindsight"]["load"]
    return {
        a: {
            "gw": m[a]["load"],
            "share": m[a]["load"] / base,
            "commit_gw": m[a]["commit_load"],
            "commit_hours_over": m[a]["commit_hours_over"],
        }
        for a in ARMS
    }


def bootstrap_gain(
    data: list[RegionData], rows: pl.DataFrame, years: list[int], reps: int = 200, seed: int = 5
) -> dict[str, float]:
    """95% interval for the extra headroom of model_margin over operator_margin, in GW.

    Resamples whole weeks within each year, the same weeks in every region because weather is
    shared. Margins stay fixed, so this covers sampling noise, not the choice of margin.
    """
    margin = {(r["ba"], r["year"], r["arm"]): r["margin"] for r in rows.iter_rows(named=True)}
    rng = np.random.default_rng(seed)
    draws = {y: rng.integers(0, 53, (reps, 53)) for y in years}

    def one(d: RegionData, y: int) -> F64:
        now = np.flatnonzero(d.year == y)
        members = [now[d.week[now] == w] for w in range(53)]
        out = np.empty(reps)
        for r in range(reps):
            i = np.concatenate([members[w] for w in draws[y][r]])
            slack = d.limit[i] - d.demand[i]
            got = []
            for arm, t in (("model_margin", d.model), ("operator_margin", d.operator)):
                up = t.centre[i] + margin[d.code, y, arm] * t.scale[i]
                got.append(headroom(slack, RHO, d.limit[i] - up, V, tol=5.0).load)
            out[r] = got[0] - got[1]
        return out

    with ThreadPoolExecutor() as pool:
        jobs = [pool.submit(one, d, y) for d in data for y in years]
        gain = sum(j.result() for j in jobs) / len(years) / 1e3
    lo, hi = np.quantile(gain, [0.025, 0.975])
    return {"lo": float(lo), "hi": float(hi), "reps": reps}


def against_operators(df: pl.DataFrame) -> pl.DataFrame:
    """Per region: whose median error is smaller, and is the gap larger than noise?"""
    s = scores(df)
    stats = []
    for (code,), g in df.filter(pl.col("demand").is_not_null(), valid_operator()).group_by("ba"):
        daily = (
            g.group_by("day")
            .agg(
                (pl.col("q50") - pl.col("demand")).abs().mean().alias("a"),
                (pl.col("operator_forecast") - pl.col("demand")).abs().mean().alias("b"),
            )
            .sort("day")
        )
        stats.append((code, diebold_mariano(daily["a"].to_numpy(), daily["b"].to_numpy())[1]))
    t = pl.DataFrame(stats, schema={"ba": pl.String, "dm_t": pl.Float64}, orient="row")
    return s.join(t, on="ba").sort("operator_mape", descending=True)


def held_out(df: pl.DataFrame) -> pl.DataFrame:
    return df.filter(pl.col("day").dt.year() >= TEST_START)
