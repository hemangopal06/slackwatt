"""The experiment. Turns stored backtest forecasts into every number the project publishes.

Arms, all judged on the same hours and against the same limit:

  hindsight        curtail exactly what turned out to be needed (the published-study assumption)
  operator_point   trust the grid operator's own day-ahead forecast as it stands
  operator_margin  the operator's forecast, calibrated on its own record, plus a safety margin
  model_point      trust our median forecast as it stands
  model_flat       our median put through exactly the operator_margin treatment
  model_margin     our median plus a margin scaled by the model's own uncertainty that hour
  combined_margin  the average of the operator's median and ours, treated like operator_margin

operator_margin and model_flat differ only in whose forecast goes in, so their gap is the value of
a better forecast. model_flat and model_margin differ only in whether the margin knows how unsure
the model is that hour, so their gap is the value of an hourly uncertainty estimate.
combined_margin asks what an operator would gain by adding our forecast to its own.

Margins are always chosen on earlier years. Two questions are asked of each arm:

  headroom    the largest load that would have met the terms in that year
  commitment  fix the load and margin on past years, then live with them for a year
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from typing import Any

import numpy as np
import numpy.typing as npt
import polars as pl

from slackwatt.backtest import QCOLS, TEST_START
from slackwatt.calibrate import calibrate
from slackwatt.evaluate import diebold_mariano, scores, valid_operator
from slackwatt.headroom import exceedance_rate, headroom, seasonal_limit
from slackwatt.policy import RHO, Trigger, V, choose_margin
from slackwatt.regions import REGIONS

F64 = npt.NDArray[np.float64]
HISTORY_START = 2021
ARMS = (
    "hindsight", "operator_point", "operator_margin", "model_point", "model_flat", "model_margin",
    "combined_margin",
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class RegionData:
    """One region's hours, with everything each arm may look at."""

    code: str
    day: npt.NDArray[np.int64]
    year: npt.NDArray[np.int64]
    week: npt.NDArray[np.int64]
    warm: npt.NDArray[np.bool_]  # April to October, when the summer record applies
    demand: F64
    limit: F64
    operator_raw: F64
    operator: Trigger
    flat: Trigger
    combined: Trigger
    model: Trigger

    def under(self, lim: dict[str, tuple[float, float]]) -> RegionData:
        """The same hours judged against other limits."""
        return replace(self, limit=np.where(self.warm, *lim[self.code]))


def _since_2016(demand: pl.DataFrame, code: str) -> pl.DataFrame:
    local = pl.col("valid").dt.replace_time_zone("UTC").dt.convert_time_zone(REGIONS[code].tz)
    return demand.filter(
        pl.col("ba") == code, pl.col("demand").is_not_null(), local.dt.year() >= 2016
    ).with_columns(local.dt.month().alias("m"), local.dt.year().alias("y"))


def limits(demand: pl.DataFrame) -> dict[str, tuple[float, float]]:
    """(April-October, November-March) record demand for each region since 2016."""
    out = {}
    for code in REGIONS:
        d = _since_2016(demand, code)
        lim = seasonal_limit(d["demand"].to_numpy(), m := d["m"].to_numpy())
        warm = (m >= 4) & (m <= 10)
        out[code] = (float(lim[warm][0]), float(lim[~warm][0]))
    return out


def record_years(demand: pl.DataFrame) -> dict[int, int]:
    """How many of the records in `limits`, two per region, were set in each calendar year."""
    years = [
        half.sort("demand")["y"][-1]
        for code in REGIONS
        for _, half in _since_2016(demand, code).group_by(pl.col("m").is_between(4, 10))
    ]
    return {int(y): years.count(y) for y in sorted(set(years))}


def from_point(df: pl.DataFrame, column: str) -> pl.DataFrame:
    """Give a bare point forecast a range, using only the record of its own past errors.

    This is the same rolling conformal calibration our model gets, started from a range of zero
    width: the median is corrected for bias, and the 95th percentile is learned from past misses.
    """
    point = df.with_columns(pl.col(column).cast(pl.Float32).alias(c) for c in QCOLS)
    return calibrate(point.drop("calibrated", strict=False))


def prepare(forecasts: pl.DataFrame, lim: dict[str, tuple[float, float]]) -> list[RegionData]:
    """`forecasts` are calibrated. Placeholder operator values are dropped before anything else,
    so they neither count against an operator nor inflate its margin."""
    keys = ["ba", "valid"]
    base = forecasts.filter(valid_operator()).sort("ba", "valid")
    for name, column in (
        ("operator", "operator_forecast"),
        ("flat", "q50"),
        ("combined", "both"),  # last, because it averages the other two
    ):
        if column == "both":
            both = pl.mean_horizontal("operator_mid", "flat_mid", ignore_nulls=False)
            base = base.with_columns(both.alias(column))
        ranged = from_point(base, column).select(
            *keys,
            pl.col("q50").alias(f"{name}_mid"),
            pl.col("q95").alias(f"{name}_high"),
            pl.col("calibrated").alias(f"{name}_ok"),
        )
        base = base.join(ranged, on=keys, how="left")
    out = []
    for (code,), g in base.sort("ba", "valid").group_by("ba", maintain_order=True):
        d = g.filter(
            pl.col("demand").is_not_null(),
            pl.all_horizontal("calibrated", "operator_ok", "flat_ok", "combined_ok"),
            pl.col("day").dt.year() >= HISTORY_START,
        )
        warm = d["day"].dt.month().is_between(4, 10).to_numpy()

        def trigger(mid: str, high: str, d: pl.DataFrame = d) -> Trigger:
            center = d[mid].to_numpy().astype(np.float64)
            return Trigger(center, np.maximum(d[high].to_numpy().astype(np.float64) - center, 1.0))

        out.append(
            RegionData(
                code=str(code),
                day=d["day"].to_physical().to_numpy().astype(np.int64),
                year=d["day"].dt.year().to_numpy().astype(np.int64),
                week=d["day"].dt.ordinal_day().to_numpy().astype(np.int64) // 7,
                demand=d["demand"].to_numpy().astype(np.float64),
                warm=warm,
                limit=np.where(warm, *lim[str(code)]),
                operator_raw=d["operator_forecast"].to_numpy().astype(np.float64),
                operator=trigger("operator_mid", "operator_high"),
                flat=trigger("flat_mid", "flat_high"),
                combined=trigger("combined_mid", "combined_high"),
                model=trigger("q50", "q95"),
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
    for arm, center in (("operator_point", d.operator_raw), ("model_point", d.model.center)):
        before = headroom(d.limit[past] - d.demand[past], rho, d.limit[past] - center[past], v)
        add(arm, before.load, 0.0, d.limit[now] - center[now])
    for arm, t in (
        ("operator_margin", d.operator),
        ("model_flat", d.flat),
        ("model_margin", d.model),
        ("combined_margin", d.combined),
    ):
        m, h = choose_margin(t.take(past), d.limit[past], d.demand[past], rho, v)
        add(arm, h.load, m, d.limit[now] - t.take(now).upper(m))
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
        pl.col("commit_curtailed").mean(),
    )
    m = {r["arm"]: r for r in t.group_by("arm").mean().iter_rows(named=True)}
    base = m["hindsight"]["load"]
    return {
        a: {
            "gw": m[a]["load"],
            "share": m[a]["load"] / base,
            "commit_gw": m[a]["commit_load"],
            "commit_hours_over": m[a]["commit_hours_over"],
            "commit_curtailed": m[a]["commit_curtailed"],
        }
        for a in ARMS
    }


def bootstrap_gain(
    data: list[RegionData], rows: pl.DataFrame, years: list[int], reps: int = 1000, seed: int = 5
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
                up = t.center[i] + margin[d.code, y, arm] * t.scale[i]
                got.append(headroom(slack, RHO, d.limit[i] - up, V, tol=1.0).load)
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


def combination(data: list[RegionData], years: list[int]) -> pl.DataFrame:
    """Is ours, or the average of ours and the operator's, better than the operator's alone?

    All three medians have had their steady bias removed by the same rolling calibration, so a
    gain here is not just a correction the operator could have made by itself.
    """
    out = []
    for d in data:
        now = np.isin(d.year, years)
        days, at = np.unique(d.day[now], return_inverse=True)
        row: dict[str, Any] = {"ba": d.code}
        daily = {}
        for name, t in (("operator", d.operator), ("model", d.flat), ("combined", d.combined)):
            miss = np.abs(t.center[now] - d.demand[now])
            row[f"{name}_mape"] = float(100 * np.mean(miss / d.demand[now]))
            daily[name] = np.bincount(at, miss) / np.bincount(at)
        row["dm_model"] = diebold_mariano(daily["model"], daily["operator"])[1]
        row["dm_combined"] = diebold_mariano(daily["combined"], daily["operator"])[1]
        out.append(row | {"days": len(days)})
    return pl.DataFrame(out)


def held_out(df: pl.DataFrame) -> pl.DataFrame:
    return df.filter(pl.col("day").dt.year() >= TEST_START)
