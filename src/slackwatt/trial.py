"""Targets for the first 100 live days, set on 22 December 2026 before any of them was scored.

docs/decisions.md says where they come from and what to expect. They stay as they are until the
last day is in: a target only means something if it was there before the result.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

import polars as pl

from slackwatt import ledger

START, END = date(2026, 12, 22), date(2027, 3, 31)
TARGETS = {
    "on_time": (95.0, 100.0),  # days whose forecast was on record before they began
    "cover90": (88.0, 92.0),  # % of hours with demand inside the 90% range
    "mape": (0.0, 3.0),  # error of the median grid, %
    "over": (0.0, 0.1),  # % of hours in which a load took its grid over the limit
    "energy": (0.0, 0.5),  # % of their energy that the loads gave up
}


def measure(hours: pl.DataFrame) -> dict[str, float]:
    """The scored figures, from one row per region and hour whose demand is known."""
    given_up = 100 * (1 - pl.col("draw") / pl.col("load"))
    grid = hours.group_by("day", "ba").agg(
        (100 * (pl.col("q50") / pl.col("demand") - 1).abs()).mean().alias("mape"),
        pl.col("demand").is_between("q05", "q95").sum().alias("cover90"),
        pl.col("over_limit").sum().alias("over"),
        given_up.filter(pl.col("load") > 0).mean().alias("energy"),
        pl.len().alias("hours"),
    )
    days = grid.group_by("day").agg(pl.col("mape").median())
    shares = pl.col("cover90", "over").sum() * 100 / pl.col("hours").sum()
    total: dict[str, float] = grid.select(shares, pl.col("energy").mean()).row(0, named=True)
    total["mape"] = days.select(pl.col("mape").mean()).item()
    return {k: total[k] for k in TARGETS if k in total}


def progress(book: Sequence[ledger.Entry], scored: pl.DataFrame) -> dict[str, Any]:
    """Where the 100 days stand. `now` and `ok` are None for as long as nothing has been scored.

    `days` had their forecast on record before they began. The website sets them against the
    calendar itself: this runs with the daily job, so it cannot know of a day the job never ran.
    """
    days = []
    for e in book:
        issued = datetime.strptime(e["issued_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        begins = min(r["hours"][0] for r in e["regions"].values())
        in_trial = START <= date.fromisoformat(e["target_day"]) <= END
        if in_trial and issued.timestamp() < begins:
            days.append(e["target_day"])
    hours = scored.with_columns(day=pl.col("target_day").str.to_date()).filter(
        pl.col("day").is_between(START, END)
    )
    now = measure(hours) if hours.height else {}
    return {
        "start": START.isoformat(),
        "end": END.isoformat(),
        "needed": TARGETS["on_time"][0],
        "days": days,
        "scored": hours["day"].n_unique(),
        "targets": {
            k: {
                "low": low,
                "high": high,
                "now": now.get(k),
                "ok": low <= now[k] <= high if k in now else None,
            }
            for k, (low, high) in TARGETS.items()
            if k != "on_time"
        },
    }


def winters(
    forecasts: pl.DataFrame, terms: pl.DataFrame, lim: dict[str, tuple[float, float]]
) -> pl.DataFrame:
    """The backtest on the same days of the year, measured the same way.

    `terms` has the load and the margin of each region in each calendar year.
    """
    limit = pl.DataFrame([(k, v[1]) for k, v in lim.items()], schema=["ba", "limit"], orient="row")
    month, day = pl.col("day").dt.month(), pl.col("day").dt.day()
    upper = pl.col("q50") + pl.col("margin") * (pl.col("q95") - pl.col("q50")).clip(1.0)
    hours = (
        forecasts.filter(
            pl.col("demand").is_not_null(), (month <= 3) | ((month == 12) & (day >= START.day))
        )
        .with_columns(year=pl.col("day").dt.year().cast(pl.Int64))
        .join(limit, on="ba")
        .join(terms, on=["ba", "year"])
        .with_columns(draw=pl.min_horizontal((pl.col("limit") - upper).clip(0.0), "load"))
        .with_columns(over_limit=pl.col("draw") > (pl.col("limit") - pl.col("demand")).clip(0.0))
        .with_columns(winter=pl.col("year") + (month == 12))
    )
    return pl.DataFrame(
        [
            {"winter": y, "days": g["day"].n_unique()} | measure(g)
            for (y,), g in hours.sort("winter").group_by("winter", maintain_order=True)
        ]
    )
