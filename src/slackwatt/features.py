"""Point-in-time features for day-ahead demand forecasts.

The information set. A forecast for local day T is issued on day T-1, once the 12Z weather run
is out and EIA's morning file has been published. That file holds demand through the end of
local day T-2, and the operator's own forecast through T-1. So the model may use:

  * demand for hours before T-1 00:00 local time (the cutoff),
  * weather runs initialised at or before T-1 12:00 UTC,
  * operator forecasts for hours before T 00:00 local time.

Everything here is written against that rule, and tests/test_leakage.py enforces it by
corrupting all later data and checking that no feature moves.
"""

from __future__ import annotations

from datetime import date, timedelta

import polars as pl

from slackwatt.calendar import holiday_id
from slackwatt.regions import REGIONS

HOUR = pl.duration(hours=1)
WEATHER = ("tmp", "dpt", "wsp", "cld", "cdh", "hdh")
LAGS = (48, 72, 96, 120, 144, 168, 192, 336, 504, 672)

FEATURES: tuple[str, ...] = (
    "ba_id", "hour", "dow", "doy_sin", "doy_cos", "holiday", "holiday_prev", "holiday_next",
    *WEATHER, "tmp_24", "cdh_24", "hdh_24", "tmp_48", "tmp_day_max", "tmp_day_min",
    "tmp_vs_48", "tmp_vs_168", "tmp_lag48", "tmp_lag168",
    "y_48", "y_72", "y_168", "y_336", "y_week", "y_weekday", "y_day_mean", "y_day_max",
    "y_day_min", "op_24", "op_err_48",
)  # fmt: skip


def region_hours(start: date, end: date) -> pl.DataFrame:
    """Every hour of every local target day in [start, end], with its information cutoff."""
    frames = []
    for i, r in enumerate(REGIONS.values()):
        local = pl.datetime_range(
            pl.lit(start).cast(pl.Datetime("us")).dt.replace_time_zone(r.tz),
            pl.lit(end + timedelta(1)).cast(pl.Datetime("us")).dt.replace_time_zone(r.tz),
            "1h",
            closed="left",
        )
        frames.append(
            pl.select(local.alias("local"))
            .with_columns(
                pl.lit(r.code).alias("ba"),
                pl.lit(i, pl.Int32).alias("ba_id"),
                pl.col("local").dt.date().alias("day"),
                pl.col("local").dt.hour().cast(pl.Int32).alias("hour"),
            )
            .with_columns(
                (pl.col("day") - pl.duration(days=1))
                .cast(pl.Datetime("us"))
                .dt.replace_time_zone(r.tz)
                .dt.convert_time_zone("UTC")
                .dt.replace_time_zone(None)
                .alias("cutoff"),
                pl.col("local")
                .dt.convert_time_zone("UTC")
                .dt.replace_time_zone(None)
                .alias("valid"),
            )
            .drop("local")
        )
    return pl.concat(frames)


def weather_paths(mos: pl.DataFrame) -> pl.DataFrame:
    """Turn 3-hourly station guidance into hourly region weather, one path per issue day.

    Returns (ba, issue, valid, tmp, ...). `issue` is the date the 12Z run belongs to; when it is
    missing, the latest run from the preceding 24 hours stands in, as it would have live.
    """
    runs = (
        mos.select("station", "run")
        .unique()
        .with_columns(pl.col("run").dt.date().alias("issue"))
        # A run can serve its own day and, if that is all there is, the following one.
        .with_columns(pl.concat_list("issue", pl.col("issue") + pl.duration(days=1)).alias("issue"))
        .explode("issue")
        .filter(pl.col("run") >= pl.col("issue").cast(pl.Datetime("us")) - pl.duration(hours=12))
        .sort("run")
        .unique(["station", "issue"], keep="last")
    )
    hourly = (
        mos.lazy()
        .sort("station", "run", "valid")
        .with_columns(pl.col("valid").shift(-1).over("station", "run").alias("_next"))
        .with_columns(
            pl.datetime_ranges(
                "valid", pl.coalesce("_next", pl.col("valid") + HOUR), "1h", closed="left"
            ).alias("_h"),
            *(pl.col(c).shift(-1).over("station", "run").alias(f"_{c}") for c in WEATHER[:4]),
        )
        .explode("_h")
        .with_columns(
            ((pl.col("_h") - pl.col("valid")) / (pl.col("_next") - pl.col("valid")))
            .fill_null(0.0)
            .alias("_w")
        )
        .select(
            "station",
            "run",
            pl.col("_h").alias("valid"),
            *(
                (pl.col(c) + pl.col("_w") * (pl.col(f"_{c}").fill_null(pl.col(c)) - pl.col(c)))
                .cast(pl.Float32)
                .alias(c)
                for c in WEATHER[:4]
            ),
        )
        # Degree hours are nonlinear, so they are taken per station and only then averaged.
        .with_columns(
            (pl.col("tmp") - 65).clip(0).alias("cdh"), (55 - pl.col("tmp")).clip(0).alias("hdh")
        )
    )
    weights = pl.DataFrame(
        [(r.code, s, w) for r in REGIONS.values() for s, w in r.stations.items()],
        schema={"ba": pl.String, "station": pl.String, "w": pl.Float32},
        orient="row",
    )

    def mean(c: str) -> pl.Expr:
        w = pl.when(pl.col(c).is_not_null()).then(pl.col("w"))
        return ((pl.col(c) * pl.col("w")).sum() / w.sum()).cast(pl.Float32).alias(c)

    return (
        hourly.join(runs.lazy(), on=["station", "run"])
        .join(weights.lazy(), on="station")
        .group_by("ba", "issue", "valid")
        .agg(*(mean(c) for c in WEATHER))
        .collect()
    )


def _weather_features(hours: pl.DataFrame, paths: pl.DataFrame) -> pl.DataFrame:
    noon = pl.col("issue").cast(pl.Datetime("us")) + pl.duration(hours=18)
    # Recent past: for each hour, the freshest forecast of it. Stands in for an observation.
    recent = paths.filter(pl.col("valid").is_between(noon, noon + pl.duration(hours=24), "left"))
    recent = recent.select("ba", "valid", *(pl.col(c).alias(f"_{c}") for c in WEATHER))
    days = hours.group_by("ba", "day").agg(pl.col("valid").min().alias("a"), pl.col("valid").max())
    # A path per target day that starts 48 h early: the issued run where it reaches, else `recent`.
    lead = days.select(
        "ba",
        "day",
        (pl.col("day") - pl.duration(days=1)).alias("issue"),
        pl.datetime_ranges(pl.col("a") - pl.duration(hours=48), "valid", "1h").alias("valid"),
    ).explode("valid")
    start = pl.col("issue").cast(pl.Datetime("us")) + pl.duration(hours=18)
    path = (
        lead.join(paths, on=["ba", "issue", "valid"], how="left")
        .join(recent, on=["ba", "valid"], how="left")
        .with_columns(
            pl.when(pl.col("valid") >= start).then(c).otherwise(pl.col(f"_{c}")).alias(c)
            for c in WEATHER
        )
        .sort("ba", "day", "valid")
    )
    key = ["ba", "day"]
    path = path.with_columns(
        *(
            pl.col(c).rolling_mean(24, min_samples=12).over(key).alias(f"{c}_24")
            for c in ("tmp", "cdh", "hdh")
        ),
        pl.col("tmp").rolling_mean(48, min_samples=24).over(key).alias("tmp_48"),
    ).drop([f"_{c}" for c in WEATHER] + ["issue"])
    out = hours.join(path, on=["ba", "day", "valid"], how="left")
    out = out.with_columns(
        pl.col("tmp").max().over(key).alias("tmp_day_max"),
        pl.col("tmp").min().over(key).alias("tmp_day_min"),
    )
    for lag in (48, 168):
        past = recent.select(
            "ba",
            (pl.col("valid") + pl.duration(hours=lag)).alias("valid"),
            pl.col("_tmp").alias(f"tmp_lag{lag}"),
        )
        out = out.join(past, on=["ba", "valid"], how="left").with_columns(
            (pl.col("tmp") - pl.col(f"tmp_lag{lag}")).alias(f"tmp_vs_{lag}")
        )
    return out


def build(
    demand: pl.DataFrame, paths: pl.DataFrame, start: date, end: date, *, target: bool = True
) -> pl.DataFrame:
    """Features for all regions and hours of the local days [start, end].

    Demand-like columns are divided by `level`, the region's mean demand over the 28 days before
    the cutoff, so one model can learn from regions 50 times apart in size and follow growth.
    """
    hours = _weather_features(region_hours(start, end), paths)
    d = demand.select("ba", "valid", "demand", "operator_forecast")
    op = pl.col("operator_forecast")
    d = d.with_columns(
        # A forecast a third away from the same hour's usual demand is a reporting error.
        pl.when(op.is_between(0.4 * pl.col("demand").rolling_median(168).over("ba"),
                              2.5 * pl.col("demand").rolling_median(168).over("ba")))
        .then(op).alias("operator_forecast")
    ) if False else d  # noqa: SIM108, E501
    for lag in LAGS:
        usable = pl.col("valid") - pl.duration(hours=lag) < pl.col("cutoff")
        past = d.select(
            "ba", (pl.col("valid") + pl.duration(hours=lag)).alias("valid"),
            pl.col("demand").alias(f"y_{lag}"),
        )  # fmt: skip
        hours = hours.join(past, on=["ba", "valid"], how="left").with_columns(
            pl.when(usable).then(pl.col(f"y_{lag}")).alias(f"y_{lag}")
        )
    return hours
