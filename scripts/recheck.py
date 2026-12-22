# /// script
# requires-python = ">=3.11"
# dependencies = ["polars", "numpy"]
# ///
"""Recompute the headline numbers from the published data, without the project's own code.

The formulas were written by a separate AI session that was given docs/methods.md and the data but
not src/. Nothing here imports slackwatt, so a mistake would have to be made twice to pass.

    uv run scripts/recheck.py        # exits with 1 if a published number cannot be reproduced

The published file is rounded to whole megawatts, which can move an hour across the limit: one
region-year in 88 comes out 4% different (DUK in 2024, Slackwatt's median as is).
"""

import json
import sys
from pathlib import Path

import numpy as np
import polars as pl

DATA, RESULTS = Path("web/public/data"), Path("results")
BUDGET, STANDARD = 0.005, 0.001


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


def recompute(hours: pl.DataFrame, arms: pl.DataFrame) -> dict[str, float]:
    hours = hours.filter("compared").sort("ba", "valid")
    margin = {
        (r["ba"], r["year"]): r for r in arms.filter(pl.col("arm") == "model_margin").to_dicts()
    }
    error, load, broke, gave_up, tests = [], [], [], [], []
    for (ba,), g in hours.group_by("ba", maintain_order=True):
        d, ours, theirs = (g[c].to_numpy().astype(float) for c in ("demand", "q50", "operator"))
        inside = g["demand"].is_between(g["q05"], g["q95"]).mean()
        error.append((np.mean(abs(ours / d - 1)), np.mean(abs(theirs / d - 1)), inside, len(d)))
        gap = pl.DataFrame({"day": g["day"], "x": abs(d - ours) - abs(d - theirs)})
        tests.append(dm(gap.group_by("day").agg(pl.col("x").mean()).sort("day")["x"]))
        for (year,), y in g.group_by(pl.col("day").dt.year(), maintain_order=True):
            names = ("limit", "demand", "q50", "q95", "operator")
            limit, d, mid, high, theirs = (y[c].to_numpy().astype(float) for c in names)
            slack, r = limit - d, margin[ba, year]
            cautious = limit - (mid + r["margin"] * (high - mid))
            allowed = (slack, limit - theirs, limit - mid, cautious)
            load.append((year, *(largest(slack, a) / 1e3 for a in allowed)))
            energy, over = terms(r["commit_load"], slack, cautious)
            broke.append(over * len(d))
            gave_up.append(energy)
    e, t = np.array(error), np.array(tests)
    total = pl.DataFrame(load, orient="row").group_by("column_0").sum().drop("column_0").mean()
    hindsight, operator, median, own = total.row(0)
    return {
        "region-hours": e[:, 3].sum(),
        "median error, Slackwatt %": 100 * np.median(e[:, 0]),
        "median error, operators %": 100 * np.median(e[:, 1]),
        "inside the 90% range %": 100 * e[:, 2].mean(),
        "better by more than chance": (t < -1.96).sum(),
        "worse by more than chance": (t > 1.96).sum(),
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
        "median error, operators %": (acc["operator_mape"], 0.01),
        "inside the 90% range %": (acc["cover90"], 0.05),
        "better by more than chance": (acc["better"], 0),
        "worse by more than chance": (acc["worse"], 0),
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
    print(f"{'':42}{'published':>12}{'recomputed':>12}")
    for name, (figure, slack) in theirs.items():
        ok = abs(ours[name] - figure) <= slack
        wrong += not ok
        print(f"{name:42}{figure:12,.2f}{ours[name]:12,.2f}  {'' if ok else 'DIFFERS'}")
    print(f"{len(theirs) - wrong} of {len(theirs)} reproduced")
    return int(wrong > 0)


if __name__ == "__main__":
    sys.exit(main())
