# /// script
# requires-python = ">=3.11"
# dependencies = ["polars", "numpy"]
# ///
"""Recompute the headline numbers from the published data, without the project's own code.

Nothing here imports slackwatt, so a mistake would have to be made twice to pass. Most formulas were
first written by separate AI sessions that were given docs/methods.md and the data, but not src/. The
session that wrote the project tidied them and added the intervals and the past winters.
docs/testing.md says more.

    uv run scripts/recheck.py        # exits with 1 if a published number cannot be reproduced

The published files are rounded to whole megawatts, which can move an hour across the limit: one
region-year in 88 comes out 4% different (DUK in 2024, Slackwatt's median as is).
"""

import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import polars as pl

BUDGET, STANDARD = 0.005, 0.001
MARGINS = np.r_[np.arange(0, 31) / 10, np.arange(13, 33) / 4]
DRAWS, LOADS = 5000, 500  # for the intervals: draws of weeks, and loads tried in each
LATE = 20  # percent of our miss that an operator shares, see docs/results.md
FORECASTS = ("Slackwatt", "operators as filed", "operators corrected", "both averaged")
PAIRS = {
    "Slackwatt v operators as filed": "filed",
    "Slackwatt v operators corrected": "unbiased",
    "both averaged v operators corrected": "average",
    "the same as the second, squared errors": "squared",
}
PLAIN = ("hindsight", "operator_point", "model_point")  # arms without a margin
FIGURES = ("GW", "set in advance GW", "hours over a year", "energy given up %")


def terms(load, slack, allowed):
    """Share of energy given up, and share of hours over the limit."""
    if load <= 0:
        return 0.0, 0.0
    x = np.minimum(load, np.maximum(allowed, 0.0))
    return 1 - np.mean(x) / load, np.mean(x > np.maximum(slack, 0.0))


def largest(slack, allowed, hours_over):
    """The largest load that gives up no more than its budget and is over the limit in at most
    `hours_over` hours. Exact, by sorting. The project's own code halves an interval instead."""
    told, slack = np.maximum(allowed, 0.0), np.maximum(slack, 0.0)
    # Were the load to step back in the k hours with the least room, it would give up exactly its
    # budget at sum / (k - budget). The smallest such load is the most that the budget allows.
    room = np.sort(told)
    k = np.arange(1, len(room) + 1) - BUDGET * len(room)
    by_energy = (np.cumsum(room)[k > 0] / k[k > 0]).min()
    # Where it was told more than there was, it is over the limit once it is larger than the slack.
    risky = np.sort(slack[told > slack])
    return min(by_energy, risky[hours_over]) if len(risky) > hours_over else by_energy


def ranged(point, demand, day):
    """A median and a 95% quantile for a single-number forecast, from its relative errors in the
    365 days that end two days before."""
    error, middle, high = demand / point - 1, *np.full((2, len(day)), np.nan)
    days, first = np.unique(day, return_index=True)
    for t, a, b in zip(days, first, np.r_[first[1:], len(day)], strict=True):
        i, j = np.searchsorted(day, (t - 366, t - 1))
        past = error[i:j][~np.isnan(error[i:j])]
        if len(past) >= 1440:
            ranks = [math.ceil((len(past) + 1) * q) - 1 for q in (0.5, 0.95)]
            shift = np.partition(past, ranks)[ranks]
            middle[a:b], high[a:b] = point[a:b] * (1 + shift[0]), point[a:b] * (1 + shift[1])
    return middle, high


def resampled(counts, week, slack, allowed, top):
    """The largest load for each draw of weeks, found on an even grid."""
    starts = np.flatnonzero(np.r_[True, np.diff(week) != 0])
    counts, hours = counts[:, week[starts]], np.diff(np.r_[starts, len(week)])
    total = (counts @ hours)[:, None]
    told, slack = (np.maximum(x, 0.0).astype(np.float32)[:, None] for x in (allowed, slack))
    while True:
        load = np.linspace(0, top, LOADS + 1, dtype=np.float32)
        x = np.minimum(load, told)
        lost, over = (np.add.reduceat(v, starts, dtype=float) for v in (load - x, x > slack))
        good = (counts @ lost <= BUDGET * load * total) & (counts @ over <= STANDARD * total)
        good[:, 1:] &= total > 0  # a draw without data allows nothing
        last = good.sum(1) - 1  # both terms only get harder as the load grows
        if last.max() < LOADS:
            return load[last]
        top *= 2


def dm(difference, lags=7):
    """Diebold-Mariano statistic with a Newey-West variance."""
    d = np.asarray(difference, float)
    u, n = d - d.mean(), len(d)
    variance = u @ u / n
    for k in range(1, lags + 1):
        variance += 2 * (1 - k / (lags + 1)) * (u[k:] @ u[:-k]) / n
    return d.mean() / np.sqrt(variance / n)


def corrected(g, days=28):
    """The operator's forecast times the median of demand / forecast at the same clock hour, over
    the 28 days that end with the last day known two days ahead.

    NaN in the first 29 days, whose history starts before the published file does.
    """
    day = g["day"].to_physical().to_numpy()
    day, hour = day - day.min(), g["hour"].to_numpy()
    demand, filed = (g[c].to_numpy().astype(float) for c in ("demand", "operator"))
    ratio = np.divide(demand, filed, out=np.zeros(len(demand)), where=filed > 0)
    ratio[(ratio < 1 / 3) | (ratio > 3)] = np.nan
    # Two places for each hour of a day, because one hour a year happens twice.
    again = np.r_[False, (np.diff(day) == 0) & (np.diff(hour) == 0)].astype(int)
    seen = np.full((day.max() + 1, 24, 2), np.nan)
    seen[day, hour, again] = ratio
    window = np.lib.stride_tricks.sliding_window_view(seen, days, axis=0)  # by its first day
    window = window.reshape(-1, 24, 2 * days)
    usable = (~np.isnan(window)).sum(-1) >= days / 2
    usable &= ~np.isnan(seen[days - 1 :]).all(-1)  # it ends on a day that is known
    middle = np.full(usable.shape, np.nan)
    middle[usable] = np.nanmedian(window[usable], axis=-1)
    factor = np.full((day.max() + 1, 24), np.nan)
    for t in range(days + 1, len(factor)):
        latest = middle[t - days - 1]
        factor[t] = np.where(np.isnan(latest), factor[t - 1], latest)
    return filed * factor[day, hour]


def ahead(day, ours, theirs):
    """Diebold-Mariano statistic on daily mean errors. Negative means the first is closer."""
    gap = pl.DataFrame({"day": day, "x": ours - theirs}).group_by("day").agg(pl.col("x").mean())
    return dm(gap.sort("day")["x"])


def shared(day, demand, ours, theirs):
    """On the tenth of days when our mean error was largest, how far theirs was off in the same
    direction, as a percentage of ours."""
    miss = pl.DataFrame({"day": day, "a": ours / demand - 1, "b": theirs / demand - 1})
    a, b = (miss.group_by("day").mean().sort("day")[c].to_numpy() for c in ("a", "b"))
    worst = np.argsort(-abs(a))[: math.ceil(len(a) / 10)]
    return 100 * np.sum(b[worst] * np.sign(a[worst])) / np.sum(abs(a[worst]))


def accuracy(g):
    """One region's forecast errors in the test years."""
    names = ("demand", "q50", "operator", "operator_unbiased")
    d, ours, filed, fixed = (g[c].to_numpy().astype(float) for c in names)
    both = (ours + fixed) / 2
    pairs = ((ours, filed), (ours, fixed), (both, fixed))
    return {
        "errors": [100 * np.mean(abs(x / d - 1)) for x in (ours, filed, fixed, both)],
        "inside": 100 * g["demand"].is_between(g["q05"], g["q95"]).mean(),
        "tests": [ahead(g["day"], abs(a - d), abs(b - d)) for a, b in pairs]
        + [ahead(g["day"], (ours - d) ** 2, (fixed - d) ** 2)],
        "shared": shared(g["day"], d, ours, fixed),
    }


def headroom(g, margins, counts):
    """One region's load in every arm and test year, with the margins that the study chose."""
    names = ("limit", "demand", "q50", "q95", "operator", "operator_unbiased")
    limit, demand, ours, high, filed, fixed = (g[c].to_numpy().astype(float) for c in names)
    day, year = g["day"].to_physical().to_numpy(), g["day"].dt.year().to_numpy()
    week = g["day"].dt.ordinal_day().to_numpy() // 7
    slack = limit - demand
    operator, flat = ranged(fixed, demand, day), ranged(ours, demand, day)
    both = ranged((operator[0] + flat[0]) / 2, demand, day)
    forecast = {
        "hindsight": (demand, demand),
        "operator_point": (filed, filed),
        "operator_margin": operator,
        "model_point": (ours, ours),
        "model_flat": flat,
        "model_margin": (ours, high),
        "combined_margin": both,
    }
    rows, draws = [], {}
    for y, picked in counts.items():
        now, past = year == y, (year >= 2021) & (year < y)
        top = max(2 * largest(slack[now], slack[now], now.sum() // 1000), 1.0)
        for arm, (middle, upper) in forecast.items():
            margin = margins[y, arm]
            scale = np.maximum(upper - middle, 1.0)
            told = limit - middle - (margin or 0.0) * scale
            load = largest(slack[now], told[now], now.sum() // 1000)
            hours = past.sum() // 1000 if margin is None else (past.sum() + 1) // 1000 - 1
            before = largest(slack[past], told[past], hours)
            energy, over = terms(before, slack[now], told[now])
            row = {"year": y, "arm": arm, "load": load, "before": before}
            row |= {"energy": 100 * energy, "hours": over * now.sum(), "beaten": 0}
            if margin is not None:  # would another one have allowed more before?
                for m in MARGINS:
                    e, o = terms(1.005 * before, slack[past], (limit - middle - m * scale)[past])
                    row["beaten"] |= int(e <= BUDGET and o * past.sum() <= hours)
            rows.append(row)
            if arm in ("operator_margin", "model_margin", "combined_margin"):
                draws[y, arm] = resampled(picked, week[now], slack[now], told[now], top)
    return rows, draws


def winters(hours, offered):
    """From 22 December to 31 March: every hour with a known demand, under the margin and the load
    offered to each region in that calendar year."""
    names = ("demand", "q05", "q50", "q95", "limit")
    found = {}
    for year in sorted({y for _, y in offered}):
        days = pl.date(year - 1, 12, 22), pl.date(year, 3, 31)
        season = hours.filter(pl.col("day").is_between(*days), pl.col("day") >= pl.date(2023, 1, 1))
        season = season.filter(pl.col("demand").is_not_null())
        inside = over = 0
        errors, given_up = {}, []
        for (ba, day), g in season.group_by("ba", "day"):
            demand, low, middle, high, limit = (g[c].to_numpy().astype(float) for c in names)
            margin, load = offered[ba, day.year]
            told = limit - middle - margin * np.maximum(high - middle, 1.0)
            drawn = np.minimum(load, np.maximum(told, 0.0))
            errors.setdefault(day, []).append(100 * np.mean(abs(middle - demand) / demand))
            given_up.append(100 * np.mean(load - drawn) / load)
            inside += np.sum((low <= demand) & (demand <= high))
            over += np.sum(drawn > np.maximum(limit - demand, 0.0))
        found[year] = {
            "days": len(errors),
            "cover90": 100 * inside / season.height,
            "mape": np.mean([np.median(e) for e in errors.values()]),
            "over": 100 * over / season.height,
            "energy": np.mean(given_up),
        }
    return {f"winter {y}, {k}": v for y, w in found.items() for k, v in w.items()}


def recompute(hours: pl.DataFrame, arms: pl.DataFrame) -> dict[str, float]:
    every = hours = hours.sort("ba", "valid")
    off = 0
    for _, g in hours.group_by("ba"):
        again, stated = corrected(g), g["operator_unbiased"].to_numpy()
        here = g["compared"].to_numpy() & (g["day"].dt.year() >= 2021).to_numpy()
        off += np.sum(~(abs(again[here] / stated[here] - 1) <= 0.001))
    hours = hours.filter("compared", pl.col("operator_unbiased").is_not_null())
    tested = hours.filter(pl.col("day").dt.year() >= 2023)
    acc = [accuracy(g) for _, g in tested.group_by("ba", maintain_order=True)]
    errors, tests = np.array([a["errors"] for a in acc]), np.array([a["tests"] for a in acc])
    late = np.array([a["shared"] for a in acc]) < LATE
    out = {
        "region-hours": tested.height,
        "corrected operator hours that differ": off,
        **{f"median error, {who} %": np.median(errors[:, k]) for k, who in enumerate(FORECASTS)},
        "inside the 90% range %": np.mean([a["inside"] for a in acc]),
        "operators that look late": late.sum(),
    }
    for where, kept in (("", late | True), ("without them, ", ~late)):
        for k, who in enumerate(PAIRS):
            out[f"{where}{who}, grids better"] = (tests[kept, k] < -1.96).sum()
            out[f"{where}{who}, grids worse"] = (tests[kept, k] > 1.96).sum()

    margins = {
        ba: {
            (r["year"], r["arm"]): r["margin"] if r["arm"] not in PLAIN else None
            for r in a.to_dicts()
        }
        for (ba,), a in arms.group_by("ba")
    }
    years = sorted(arms["year"].unique())
    rng = np.random.default_rng(0)
    counts = {y: rng.multinomial(53, np.full(53, 1 / 53), DRAWS) for y in years}
    groups = [(ba, g) for (ba,), g in hours.group_by("ba", maintain_order=True)]
    with ThreadPoolExecutor(8) as pool:
        done = list(pool.map(lambda x: headroom(x[1], margins[x[0]], counts), groups))
    rows = pl.DataFrame([r for region, _ in done for r in region])
    offered = {
        (ba, r["year"]): (margins[ba][r["year"], "model_margin"], r["before"])
        for (ba, _), (region, _) in zip(groups, done, strict=True)
        for r in region
        if r["arm"] == "model_margin"
    }
    out["margins that another beats by 0.5%"] = rows["beaten"].sum()
    mean = rows.group_by("arm").agg(
        pl.col("load", "before").sum() / 1e3 / len(years), pl.col("hours", "energy").mean()
    )
    for arm, *figures in mean.iter_rows():
        out |= {f"{arm}, {what}": x for what, x in zip(FIGURES, figures, strict=True)}
    for where, kept in (("", late | True), ("without them, ", ~late)):
        total = {
            arm: sum(d[y, arm] for (_, d), k in zip(done, kept, strict=True) if k for y in years)
            for arm in ("operator_margin", "model_margin", "combined_margin")
        }
        for arm in ("model_margin", "combined_margin"):
            gain = (total[arm] - total["operator_margin"]) / 1e3 / len(years)
            out[f"{where}{arm} v operators, low GW"] = np.quantile(gain, 0.025)
            out[f"{where}{arm} v operators, high GW"] = np.quantile(gain, 0.975)
    return out | winters(every, offered)


def published(s: dict) -> dict[str, tuple[float, float]]:
    """The study's figure for each, and how far off rounding or chance may put it."""
    acc, few = s["accuracy"], s["timely"]
    names = ("mape", "operator_mape", "unbiased_mape", "average_mape")
    out = {
        "region-hours": (s["hours"], 0),
        "corrected operator hours that differ": (0, 0),
        **{
            f"median error, {who} %": (acc[n], 0.01)
            for who, n in zip(FORECASTS, names, strict=True)
        },
        "inside the 90% range %": (acc["cover90"], 0.05),
        "operators that look late": (len(few["left_out"]), 0),
    }
    for where, a in (("", acc), ("without them, ", few)):
        for who, pair in PAIRS.items():
            for word in ("better", "worse"):
                out[f"{where}{who}, grids {word}"] = (a[f"{pair}_{word}"], 0)
    out["margins that another beats by 0.5%"] = (0, 0)
    for arm, a in s["arms"].items():
        out[f"{arm}, GW"] = (a["gw"], 0.05)
        out[f"{arm}, set in advance GW"] = (a["commit_gw"], 0.05)
        out[f"{arm}, hours over a year"] = (a["commit_hours_over"], 0.2)
        out[f"{arm}, energy given up %"] = (100 * a["commit_curtailed"], 0.01)
    for where, a in (("", s["gain"]), ("without them, ", few["gain"])):
        for name, g in a.items():  # other draws of weeks move an end by about 0.1
            out[f"{where}{name}_margin v operators, low GW"] = (g["lo"], 0.25)
            out[f"{where}{name}_margin v operators, high GW"] = (g["hi"], 0.25)
    off_by = {"days": 0, "cover90": 0.1, "mape": 0.01, "over": 0.01, "energy": 0.01}
    for w in s["winters"]:
        out |= {f"winter {w['winter']}, {k}": (w[k], slack) for k, slack in off_by.items()}
    return out


def compare(ours: dict[str, float], s: dict) -> int:
    """Print both sets of figures. Returns how many differ."""
    wrong = 0
    theirs = published(s)
    print(f"{'':64}{'published':>12}{'recomputed':>12}")
    for name, (figure, slack) in theirs.items():
        ok = abs(ours[name] - figure) <= slack
        wrong += not ok
        print(f"{name:64}{figure:12,.2f}{ours[name]:12,.2f}  {'' if ok else 'DIFFERS'}")
    print(f"{len(theirs) - wrong} of {len(theirs)} reproduced")
    return wrong


def load(root: Path) -> tuple[pl.DataFrame, pl.DataFrame]:
    """All published hours, and the margin that the study chose for each region, year and arm."""
    files = ("results/backtest_2020_2022.parquet", "web/public/data/backtest.parquet")
    hours = pl.concat([pl.read_parquet(root / f) for f in files])
    return hours, pl.read_csv(root / "results/region_arms.csv")


def main() -> int:
    root = Path(__file__).parents[1]
    study = json.loads((root / "web/public/data/study.json").read_text(encoding="utf-8"))
    return int(compare(recompute(*load(root)), study) > 0)


if __name__ == "__main__":
    sys.exit(main())
