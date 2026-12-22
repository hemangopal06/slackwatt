"""Quality control for reported demand.

EIA-930 contains reporting errors that look like record peaks, and a headroom estimate is set
by the peaks. Each rule below targets one kind of error and leaves a flag saying which rule
fired, so every edit can be audited. Real load ramps are smooth: no region here moves 20% away
from its own five-hour median, while single-hour reporting spikes routinely do.
"""

from __future__ import annotations

import polars as pl

SPIKE = 0.20  # allowed distance from the centred five-hour median
LEVEL = (0.50, 2.0)  # allowed ratio to the same hour's median over +/- 10 days
JUMP = 0.15  # one-hour move, relative to the usual daily shape, that starts or ends a burst
BURST_HOURS = 12  # longest burst treated as an error rather than as real behaviour
STUCK_HOURS = 6  # identical readings in a row that count as a frozen meter
MAX_GAP = 3  # longest gap, in hours, that is interpolated


def clean_demand(df: pl.DataFrame, value: str = "demand_raw", out: str = "demand") -> pl.DataFrame:
    """Add `out` (cleaned MW, null when unusable) and `{out}_flag` to an hourly frame."""
    # Work on a complete hourly grid so that "previous row" always means "previous hour".
    grid = (
        df.group_by("ba")
        .agg(pl.datetime_range(pl.col("valid").min(), pl.col("valid").max(), "1h").alias("valid"))
        .explode("valid")
    )
    x, flag = pl.col("_x"), f"{out}_flag"
    d = (
        grid.join(df, on=["ba", "valid"], how="left")
        .sort("ba", "valid")
        .with_columns(pl.when(pl.col(value) > 0).then(pl.col(value)).alias("_x"))
    )
    near = x.rolling_median(5, center=True, min_samples=3).over("ba")
    typical = x.rolling_median(21, center=True, min_samples=5).over("ba", pl.col("valid").dt.hour())
    run = pl.struct("ba", x).rle_id()
    d = d.with_columns(
        near.alias("_near"),
        typical.alias("_typ"),
        pl.len().over(run).alias("_run"),
    ).with_columns((x / pl.col("_typ")).alias("_rel"))
    # A burst is a short stretch that jumps away from the usual shape and jumps back. Real
    # extremes (heat waves, cold snaps, even load shedding) ramp, or do not reverse in hours.
    rel = pl.col("_rel")
    prev = rel.forward_fill().shift(1).over("ba")
    base = rel.rolling_median(25, center=True, min_samples=9).over("ba")
    d = (
        d.with_columns(
            ((rel / prev - 1).abs() > JUMP).fill_null(False).cum_sum().over("ba").alias("_seg"),
            (rel / base - 1).alias("_off"),
        )
        .with_columns(
            (
                (pl.len().over("ba", "_seg") <= BURST_HOURS)
                & (pl.col("_off").median().over("ba", "_seg").abs() > JUMP)
            )
            .fill_null(False)
            .alias("_burst")
        )
    )
    d = d.with_columns(
        pl.when(pl.col(value).is_null())
        .then(pl.lit("missing"))
        .when(x.is_null())
        .then(pl.lit("nonpositive"))
        .when((x / pl.col("_typ")).is_between(*LEVEL).not_())
        .then(pl.lit("level"))
        .when((x / pl.col("_near") - 1).abs() > SPIKE)
        .then(pl.lit("spike"))
        .when(pl.col("_burst"))
        .then(pl.lit("burst"))
        .when(pl.col("_run") >= STUCK_HOURS)
        .then(pl.lit("stuck"))
        .otherwise(pl.lit("ok"))
        .alias(flag)
    ).with_columns(pl.when(pl.col(flag) == "ok").then(x).alias(out))
    gap = pl.len().over("ba", pl.col(out).is_null().rle_id().over("ba"))
    filled = pl.col(out).interpolate().over("ba")
    d = d.with_columns(gap.alias("_gap"), filled.alias("_fill"))
    return d.with_columns(
        pl.when(pl.col(out).is_null() & (pl.col("_gap") <= MAX_GAP))
        .then(pl.col("_fill"))
        .otherwise(pl.col(out))
        .alias(out)
    ).drop(pl.selectors.starts_with("_"))
