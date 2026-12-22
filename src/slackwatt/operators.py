"""Grid operators' own day-ahead forecasts, as fair opponents.

What operators file with EIA carries errors that say little about how well they forecast. PJM's is
stamped an hour early. Others are off by about the same share at the same time every day:
California's runs far below demand around noon and close to it at night. An operator could remove
such errors with its own past data. Leaving them in would flatter our own forecast, so they are
removed here, using only what was known the day before.
"""

from __future__ import annotations

import polars as pl

from slackwatt.calibrate import KNOWN_LAG_DAYS

# PJM's filed forecast fits its filed demand best one hour later, in every year since 2019. The
# demand is the column to trust: on the ten peak days PJM lists for 2023 and 2024 it is highest in
# the very hour PJM names. docs/data.md has the links.
FILED_EARLY = ("PJM",)
WINDOW_DAYS = 28  # the best of five windows on 2021 and 2022, see docs/decisions.md


def line_up(df: pl.DataFrame) -> pl.DataFrame:
    """Move forecasts that are filed an hour early to the hour they are for."""
    before = df.select(
        "ba",
        pl.col("valid") + pl.duration(hours=1),
        pl.col("operator_forecast").alias("_before"),
    )
    early = pl.when(pl.col("ba").is_in(FILED_EARLY)).then("_before").otherwise("operator_forecast")
    return (
        df.join(before, on=["ba", "valid"], how="left", maintain_order="left")
        .with_columns(early.alias("operator_forecast"))
        .drop("_before")
    )


def unbias(
    df: pl.DataFrame,
    column: str = "operator_forecast",
    name: str = "operator_unbiased",
    days: int = WINDOW_DAYS,
    hourly: bool = True,
) -> pl.DataFrame:
    """Add `name`: the forecast in `column` without its steady error at each clock hour.

    For day T the forecast is multiplied by the median of demand / forecast at the same clock hour
    over the `days` up to T-2, the last day whose demand is known when forecasts are issued. It is
    null until half that many days exist. `df` needs the local `day` and `hour`.
    """
    keys = ["ba", "hour"] if hourly else ["ba"]
    ratio = pl.col("demand") / pl.col(column)
    past = (
        df.filter(ratio.is_between(1 / 3, 3))  # placeholder values teach nothing about bias
        .select(*keys, "day", ratio.alias("_ratio"))
        .sort(*keys, "day")
        .with_columns(
            pl.col("_ratio").rolling_median_by("day", f"{days}d", min_samples=days // 2).over(keys)
        )
        .drop_nulls("_ratio")
        .unique([*keys, "day"])
        .with_columns(pl.col("day") + pl.duration(days=KNOWN_LAG_DAYS))
        .sort("day")
    )
    return (
        df.with_row_index("_row")
        .sort("day")
        .join_asof(past, on="day", by=keys, strategy="backward", check_sortedness=False)
        .sort("_row")
        .with_columns((pl.col(column) * pl.col("_ratio")).alias(name))
        .drop("_row", "_ratio")
    )
