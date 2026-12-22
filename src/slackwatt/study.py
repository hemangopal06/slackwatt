"""The experiment. Turns stored backtest forecasts into every number the project publishes.

Arms, all judged on the same hours and against the same limit:

  hindsight        curtail exactly what turned out to be needed (the published-study assumption)
  operator_point   trust the grid operator's own day-ahead forecast as it stands
  operator_margin  the operator's forecast without its steady error at each hour of the day,
                   calibrated on its own record, plus a safety margin
  model_point      trust our median forecast as it stands
  model_flat       our median, calibrated on its own record, plus a margin chosen the same way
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

import math
from collections.abc import Collection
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
from slackwatt.operators import unbias
from slackwatt.policy import RHO, Tie, Trigger, V, choose_margin
from slackwatt.regions import REGIONS

F64 = npt.NDArray[np.float64]
HISTORY_START = 2021
ARMS = (
    "hindsight", "operator_point", "operator_margin", "model_point", "model_flat", "model_margin",
    "combined_margin",
)  # fmt: skip
GRID = 1000  # loads tried in the bootstrap
# With a `shared_miss` below this percentage, an operator's forecast does not look like one made the
# day before. Set after seeing the values: two operators are at 10 or less, the rest at 26 or more.
LATE = 20.0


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
    """`forecasts` are calibrated. Placeholder operator values are dropped first, so they neither
    count against an operator nor inflate its margin. Then the operator's steady error at each hour
    of the day is removed. Ours goes without that step because it did not help it: see
    docs/decisions.md."""
    keys = ["ba", "valid"]
    base = unbias(forecasts).filter(valid_operator()).drop_nulls("operator_unbiased")
    base = base.sort("ba", "valid")
    for name, column in (
        ("operator", "operator_unbiased"),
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


def judge(
    d: RegionData, year: int, rho: float = RHO, v: float = V, tie: Tie = None
) -> list[dict[str, Any]]:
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
        m, h = choose_margin(t.take(past), d.limit[past], d.demand[past], rho, v, tie)
        add(arm, h.load, m, d.limit[now] - t.take(now).upper(m))
    return rows


def _share(load: float, called: F64) -> float:
    if load <= 0:
        return 0.0
    return float(np.mean(np.clip(load - np.maximum(called, 0), 0, None)) / load)


def run(
    data: list[RegionData], years: list[int], rho: float = RHO, v: float = V, tie: Tie = None
) -> pl.DataFrame:
    with ThreadPoolExecutor() as pool:
        jobs = [pool.submit(judge, d, y, rho, v, tie) for d in data for y in years]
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


def _resampled(weeks: F64, week: npt.NDArray[np.int64], slack: F64, called: F64, top: float) -> F64:
    """Headroom for each row of `weeks`, which says how often each week of the year was drawn.

    Both terms are sums over hours. So they are added up by week once, for a grid of loads, and a
    draw only changes how often each week counts. Bisection then runs on the grid, for all draws
    at once, and the result is rounded down to it. `top` is where the grid ends at first.
    """
    told, room = (np.maximum(x, 0.0).astype(np.float32)[:, None] for x in (called, slack))
    starts = np.flatnonzero(np.r_[True, np.diff(week) != 0])
    weeks = weeks[:, week[starts]]
    total = weeks @ np.diff(np.r_[starts, len(week)])
    top = max(top, 1.0)  # doubling zero would never end
    while True:
        load = np.linspace(0, top, GRID + 1, dtype=np.float32)
        drawn = np.minimum(load, told)
        lost = np.add.reduceat(load - drawn, starts, dtype=np.float64)
        over = np.add.reduceat(drawn > room, starts, dtype=np.float64)
        lo, hi = np.zeros(len(weeks), np.int64), np.full(len(weeks), GRID + 1)
        while (hi - lo > 1).any():
            mid = (lo + hi) // 2
            ok = total > 0  # weeks without data would allow any load
            ok &= (weeks * lost.T[mid]).sum(1) <= RHO * load[mid] * total
            ok &= (weeks * over.T[mid]).sum(1) <= V * total
            lo, hi = np.where(ok, mid, lo), np.where(ok, hi, mid)
        if lo.max() < GRID:
            return load[lo].astype(np.float64)
        top *= 2


def bootstrap_gain(
    data: list[RegionData], rows: pl.DataFrame, years: list[int], reps: int = 20_000, seed: int = 5
) -> dict[str, F64]:
    """Per region, `reps` draws of the headroom in GW that model_margin (first column) and
    combined_margin (second) add to operator_margin.

    Resamples whole weeks within each year, the same weeks in every region because weather is
    shared. Margins stay fixed, so this covers sampling noise, not the choice of margin.
    """
    known = {(r["ba"], r["year"], r["arm"]): r for r in rows.iter_rows(named=True)}
    rng = np.random.default_rng(seed)
    draws = {y: rng.multinomial(53, np.full(53, 1 / 53), reps).astype(np.float64) for y in years}

    def one(d: RegionData, y: int) -> F64:
        now = d.year == y
        limit, slack = d.limit[now], d.limit[now] - d.demand[now]
        top = 2 * known[d.code, y, "hindsight"]["load"]
        got = {}
        for name, t in (("operator", d.operator), ("model", d.model), ("combined", d.combined)):
            called = limit - t.take(now).upper(known[d.code, y, f"{name}_margin"]["margin"])
            got[name] = _resampled(draws[y], d.week[now], slack, called, top)
        return np.stack([got["model"] - got["operator"], got["combined"] - got["operator"]], 1)

    with ThreadPoolExecutor() as pool:
        jobs = {d.code: [pool.submit(one, d, y) for y in years] for d in data}
        return {c: np.mean([j.result() for j in by_year], 0) / 1e3 for c, by_year in jobs.items()}


def gain(
    rows: pl.DataFrame, draws: dict[str, F64], leave_out: Collection[str] = ()
) -> dict[str, dict[str, float]]:
    """What model_margin and combined_margin add to operator_margin in GW, summed over the regions
    that are not in `leave_out`: with 95% intervals, and the share of draws in which they add."""
    kept = [c for c in draws if c not in leave_out]
    mean = rows.filter(pl.col("ba").is_in(kept)).group_by("ba", "arm").agg(pl.col("load").mean())
    gw = dict(mean.group_by("arm").agg(pl.col("load").sum() / 1e3).iter_rows())
    total = sum((draws[c] for c in kept), np.zeros((1, 2)))
    lo, hi = np.quantile(total, [0.025, 0.975], axis=0)
    return {
        name: {
            "gw": gw.get(f"{name}_margin", 0.0) - gw.get("operator_margin", 0.0),
            "lo": float(lo[k]),
            "hi": float(hi[k]),
            "ahead": float((total[:, k] > 0).mean()),
            "reps": len(total),
        }
        for k, name in enumerate(("model", "combined"))
    }


def against_operators(df: pl.DataFrame) -> pl.DataFrame:
    """Per region: whose forecast is closer to demand, and is the gap larger than noise?

    Asked three times: ours against what the operator filed, ours against that without its steady
    error, and the average of those two against the operator's alone. Negative favors the first.
    `dm_squared` asks the second question again with squared errors, where large misses count more.

    `shared_miss` checks that the operator's forecast was made the day before, as ours was. The same
    weather would then surprise both. So take the tenth of days when ours was furthest off: by how
    much, as a percentage of our miss, was theirs off in the same direction?
    """
    columns = {"ours": "q50", "filed": "operator_forecast", "unbiased": "operator_unbiased"}
    rows = []
    for (code,), g in df.filter(pl.col("demand").is_not_null(), valid_operator()).group_by("ba"):
        miss = g.with_columns(
            average=(pl.col("q50") + pl.col("operator_unbiased")) / 2,
        ).select(
            "day",
            "demand",
            *(
                (pl.col(c) - pl.col("demand")).abs().alias(name)
                for name, c in (columns | {"average": "average"}).items()
            ),
        )
        daily = miss.group_by("day").agg(
            pl.exclude("demand").mean(),
            pl.col("ours", "unbiased").pow(2).mean().name.suffix("_squared"),
        )
        daily = daily.sort("day")
        off = g.group_by("day").agg(
            (pl.col(c) / pl.col("demand") - 1).mean() for c in ("q50", "operator_unbiased")
        )
        worst = off.top_k(math.ceil(off.height / 10), by=pl.col("q50").abs())
        same_way = pl.col("operator_unbiased") * pl.col("q50").sign()
        shared = worst.select(100 * same_way.sum() / pl.col("q50").abs().sum()).item()

        def dm(a: str, b: str, daily: pl.DataFrame = daily) -> float:
            return diebold_mariano(daily[a].to_numpy(), daily[b].to_numpy())[1]

        rows.append(
            {
                "ba": code,
                "unbiased_mape": 100 * (miss["unbiased"] / miss["demand"]).mean(),  # type: ignore[operator]
                "average_mape": 100 * (miss["average"] / miss["demand"]).mean(),  # type: ignore[operator]
                "dm_filed": dm("ours", "filed"),
                "dm_unbiased": dm("ours", "unbiased"),
                "dm_average": dm("average", "unbiased"),
                "dm_squared": dm("ours_squared", "unbiased_squared"),
                "shared_miss": float(shared),
            }
        )
    return scores(df).join(pl.DataFrame(rows), on="ba").sort("operator_mape", descending=True)


def held_out(df: pl.DataFrame) -> pl.DataFrame:
    return df.filter(pl.col("day").dt.year() >= TEST_START)
