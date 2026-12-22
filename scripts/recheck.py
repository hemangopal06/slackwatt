# /// script
# requires-python = ">=3.11"
# dependencies = ["polars", "numpy"]
# ///
"""Recompute the headline numbers from the published data, without the project's own code.

Nothing here imports slackwatt, so a mistake would have to be made twice to pass. Most formulas were
written by a separate AI session that was given docs/methods.md and the data, but not src/. The parts
about the operators' corrected forecasts were added later by the session that wrote the project.
Another separate session then got the same figures from docs/methods.md before it opened the code.

    uv run scripts/recheck.py        # exits with 1 if a published number cannot be reproduced

The published file is rounded to whole megawatts, which can move an hour across the limit: one
region-year in 88 comes out 4% different (DUK in 2024, Slackwatt's median as is).
"""

import json
import math
import sys
from pathlib import Path

import numpy as np
import polars as pl

DATA, RESULTS = Path("web/public/data"), Path("results")
BUDGET, STANDARD = 0.005, 0.001
LATE = 20  # percent of our miss that an operator shares, see docs/results.md
PAIRS = {
    "Slackwatt v operators as filed": "filed",
    "Slackwatt v operators corrected": "unbiased",
    "both averaged v operators corrected": "average",
}


def drawn(load, allowed):
    return np.minimum(load, np.maximum(allowed, 0.0))


def terms(load, slack, allowed):
    """Share of energy given up, and share of hours over the limit."""
    x = drawn(load, allowed)
    return np.mean((load - x) / load), np.mean(x > np.maximum(slack, 0.0))


def largest(slack, allowed):
    """The largest load that keeps both terms, by halving an interval 60 times."""
    low, high = 0.0, 4 * max(slack.max(), 1.0) + 1e3
    for _ in range(60):
        mid = (low + high) / 2
        energy, hours = terms(mid, slack, allowed)
        low, high = (mid, high) if energy <= BUDGET and hours <= STANDARD else (low, mid)
    return low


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


def recompute(hours: pl.DataFrame, arms: pl.DataFrame) -> dict[str, float]:
    hours = hours.sort("ba", "valid")
    off = 0
    for _, g in hours.group_by("ba"):
        again, stated = corrected(g), g["operator_unbiased"].to_numpy()
        here = g["compared"].to_numpy() & ~np.isnan(again)
        off += np.sum(abs(again[here] / stated[here] - 1) > 0.001)
    hours = hours.filter("compared")
    margin = {
        (r["ba"], r["year"]): r for r in arms.filter(pl.col("arm") == "model_margin").to_dicts()
    }
    error, load, broke, gave_up, tests, same = [], [], [], [], [], []
    for (ba,), g in hours.group_by("ba", maintain_order=True):
        names = ("demand", "q50", "operator", "operator_unbiased")
        d, ours, filed, fixed = (g[c].to_numpy().astype(float) for c in names)
        both = (ours + fixed) / 2
        inside = g["demand"].is_between(g["q05"], g["q95"]).mean()
        error.append(
            (*(np.mean(abs(x / d - 1)) for x in (ours, filed, fixed, both)), inside, len(d))
        )
        pairs = ((ours, filed), (ours, fixed), (both, fixed))
        tests.append([ahead(g["day"], abs(a - d), abs(b - d)) for a, b in pairs])
        same.append(shared(g["day"], d, ours, fixed))
        for (year,), y in g.group_by(pl.col("day").dt.year(), maintain_order=True):
            names = ("limit", "demand", "q50", "q95", "operator")
            limit, d, mid, high, filed = (y[c].to_numpy().astype(float) for c in names)
            slack, r = limit - d, margin[ba, year]
            cautious = limit - (mid + r["margin"] * (high - mid))
            allowed = (slack, limit - filed, limit - mid, cautious)
            load.append((year, *(largest(slack, a) / 1e3 for a in allowed)))
            energy, over = terms(r["commit_load"], slack, cautious)
            broke.append(over * len(d))
            gave_up.append(energy)
    e, t, late = np.array(error), np.array(tests), np.array(same) < LATE
    total = pl.DataFrame(load, orient="row").group_by("column_0").sum().drop("column_0").mean()
    hindsight, operator, median, own = total.row(0)
    return {
        "region-hours": e[:, 5].sum(),
        "corrected operator hours that differ": off,
        "median error, Slackwatt %": 100 * np.median(e[:, 0]),
        "median error, operators as filed %": 100 * np.median(e[:, 1]),
        "median error, operators corrected %": 100 * np.median(e[:, 2]),
        "median error, both averaged %": 100 * np.median(e[:, 3]),
        "inside the 90% range %": 100 * e[:, 4].mean(),
        **{
            f"{who}, {word}": (hit[:, k]).sum()
            for k, who in enumerate(PAIRS)
            for word, hit in (("grids better", t < -1.96), ("grids worse", t > 1.96))
        },
        "operators that look late": late.sum(),
        **{
            f"without them, {who}, {word}": (hit[~late, k]).sum()
            for k, who in enumerate(PAIRS)
            for word, hit in (("grids better", t < -1.96), ("grids worse", t > 1.96))
        },
        "hindsight GW": hindsight,
        "operator as is GW": operator,
        "Slackwatt median as is GW": median,
        "Slackwatt with its margin GW": own,
        "hours over, load set in advance": np.mean(broke),
        "energy given up, load set in advance %": 100 * np.mean(gave_up),
    }


def published(s: dict) -> dict[str, tuple[float, float]]:
    """The study's figure for each, and how far off rounding to whole megawatts may put it."""
    arm, acc = s["arms"], s["accuracy"]
    own = arm["model_margin"]
    return {
        "region-hours": (s["hours"], 0),
        "median error, Slackwatt %": (acc["mape"], 0.01),
        "corrected operator hours that differ": (0, 0),
        "median error, operators as filed %": (acc["operator_mape"], 0.01),
        "median error, operators corrected %": (acc["unbiased_mape"], 0.01),
        "median error, both averaged %": (acc["average_mape"], 0.01),
        "inside the 90% range %": (acc["cover90"], 0.05),
        **{
            f"{who}, grids {word}": (acc[f"{pair}_{word}"], 0)
            for who, pair in PAIRS.items()
            for word in ("better", "worse")
        },
        "operators that look late": (len(s["timely"]["left_out"]), 0),
        **{
            f"without them, {who}, grids {word}": (s["timely"][f"{pair}_{word}"], 0)
            for who, pair in PAIRS.items()
            for word in ("better", "worse")
        },
        "hindsight GW": (arm["hindsight"]["gw"], 0.05),
        "operator as is GW": (arm["operator_point"]["gw"], 0.05),
        "Slackwatt median as is GW": (arm["model_point"]["gw"], 0.05),
        "Slackwatt with its margin GW": (own["gw"], 0.05),
        "hours over, load set in advance": (own["commit_hours_over"], 0.1),
        "energy given up, load set in advance %": (100 * own["commit_curtailed"], 0.01),
    }


def main() -> int:
    ours = recompute(
        pl.read_parquet(DATA / "backtest.parquet"), pl.read_csv(RESULTS / "region_arms.csv")
    )
    theirs = published(json.loads((DATA / "study.json").read_text(encoding="utf-8")))
    wrong = 0
    print(f"{'':64}{'published':>12}{'recomputed':>12}")
    for name, (figure, slack) in theirs.items():
        ok = abs(ours[name] - figure) <= slack
        wrong += not ok
        print(f"{name:64}{figure:12,.2f}{ours[name]:12,.2f}  {'' if ok else 'DIFFERS'}")
    print(f"{len(theirs) - wrong} of {len(theirs)} reproduced")
    return int(wrong > 0)


if __name__ == "__main__":
    sys.exit(main())
