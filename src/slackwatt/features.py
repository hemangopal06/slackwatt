"""Point-in-time features for day-ahead demand forecasts.

The information set. A forecast for local day T is issued on day T-1, once the 12Z weather run
is out and EIA's morning file has been published. That file holds demand through the end of
local day T-2, and the operator's own forecast through T-1. So the model may use:

  * demand for hours before T-1 00:00 local time (the cutoff),
  * weather runs initialized at or before T-1 12:00 UTC,
  * operator forecasts for hours before T 00:00 local time.

Lags count local days, not hours. "Two days ago" is the same clock hour on T-2, all of which
lies before the cutoff, and stays right when the clocks change.

Everything here is written against that rule, and tests/test_leakage.py enforces it by
corrupting all later data and checking that no feature moves.
"""

from __future__ import annotations

import math
from datetime import date, timedelta

import polars as pl

from slackwatt.calendar import holiday_id
from slackwatt.regions import REGIONS

HOUR = pl.duration(hours=1)
WEATHER = ("tmp", "dpt", "wsp", "cld", "cdh", "hdh")
LAG_DAYS = (2, 3, 4, 5, 6, 7, 8, 14, 21, 28)

FEATURES: tuple[str, ...] = (
    "ba_id", "hour", "dow", "doy_sin", "doy_cos", "holiday", "holiday_prev", "holiday_next",
    *WEATHER, "tmp_24", "cdh_24", "hdh_24", "tmp_48", "tmp_day_max", "tmp_day_min",
    "tmp_vs_2d", "tmp_vs_7d", "tmp_lag_2d", "tmp_lag_7d",
    "y_2d", "y_3d", "y_7d", "y_14d", "y_week", "y_weekday", "y_day_mean", "y_day_max",
    "y_day_min", "op_1d", "op_err_2d",
)  # fmt: skip

NO_WEATHER = tuple(
    f for f in FEATURES if f not in WEATHER and not f.startswith(("tmp", "cdh", "hdh"))
)
NO_OPERATOR = tuple(f for f in FEATURES if not f.startswith("op_"))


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
    clock = _by_clock_hour(with_local_time(recent.select("ba", "valid", "_tmp")))
    for n in (2, 7):
        out = _join_days_ago(out, clock, "_tmp", n, f"tmp_lag_{n}d").with_columns(
            (pl.col("tmp") - pl.col(f"tmp_lag_{n}d")).alias(f"tmp_vs_{n}d")
        )
    return out


def with_local_time(df: pl.DataFrame) -> pl.DataFrame:
    """Add `day` and `hour`, each region's own calendar date and clock hour."""
    parts = []
    for r in REGIONS.values():
        local = pl.col("valid").dt.replace_time_zone("UTC").dt.convert_time_zone(r.tz)
        parts.append(
            df.filter(pl.col("ba") == r.code).with_columns(
                local.dt.date().alias("day"), local.dt.hour().cast(pl.Int32).alias("hour")
            )
        )
    return pl.concat(parts)


def _by_clock_hour(local: pl.DataFrame) -> pl.DataFrame:
    """One row per region, local day and clock hour: the hour that repeats in autumn is averaged.
    The hour skipped in spring has no row, so looking back to it gives a missing value."""
    return local.group_by("ba", "day", "hour").agg(pl.exclude("valid").mean())


def _join_days_ago(
    x: pl.DataFrame, clock: pl.DataFrame, column: str, days: int, name: str
) -> pl.DataFrame:
    """Attach `column` as it was at the same clock hour `days` local days earlier."""
    past = clock.select(
        "ba",
        (pl.col("day") + pl.duration(days=days)).alias("day"),
        "hour",
        pl.col(column).alias(name),
    )
    return x.join(past, on=["ba", "day", "hour"], how="left")


def _daily(local: pl.DataFrame) -> pl.DataFrame:
    """Per region and target day: level and shape of demand as of two days earlier."""
    daily = (
        local.group_by("ba", "day")
        .agg(
            pl.col("demand").mean().alias("mean"),
            pl.col("demand").max().alias("max"),
            pl.col("demand").min().alias("min"),
        )
        .sort("ba", "day")
    )
    return daily.with_columns(
        pl.col("mean").rolling_mean_by("day", "28d", min_samples=7).over("ba").alias("level"),
        (pl.col("day") + pl.duration(days=2)).alias("day"),
    )


def _calendar(days: list[date]) -> pl.DataFrame:
    one = timedelta(1)
    return pl.DataFrame(
        {
            "day": days,
            "holiday": [holiday_id(d) for d in days],
            "holiday_prev": [holiday_id(d - one) for d in days],
            "holiday_next": [holiday_id(d + one) for d in days],
        },
        schema_overrides=dict.fromkeys(("holiday", "holiday_prev", "holiday_next"), pl.Int32),
    )


def build(demand: pl.DataFrame, paths: pl.DataFrame, start: date, end: date) -> pl.DataFrame:
    """Features for every region and hour of the local days [start, end].

    `demand` needs (ba, valid, demand, operator_forecast) on a complete hourly grid. Demand-like
    features are divided by `level`, the region's mean demand over the 28 days before the cutoff,
    so one model can learn from regions 50 times apart in size and follow growth.

    `demand` and `operator_forecast` for the target hour are attached for scoring. They are not
    in FEATURES and are null when the day has not happened yet.
    """
    local = with_local_time(demand.select("ba", "valid", "demand", "operator_forecast"))
    clock = _by_clock_hour(local)
    x = _weather_features(region_hours(start, end), paths)
    x = x.join(_daily(local), on=["ba", "day"], how="left").join(
        _calendar(x["day"].unique().sort().to_list()), on="day", how="left"
    )
    level = pl.col("level")

    for days in LAG_DAYS:
        x = _join_days_ago(x, clock, "demand", days, f"y_{days}d")
    x = x.with_columns(pl.col(f"y_{days}d") / level for days in LAG_DAYS).with_columns(
        pl.mean_horizontal([f"y_{days}d" for days in range(2, 9)]).alias("y_week"),
        pl.mean_horizontal([f"y_{days}d" for days in (7, 14, 21, 28)]).alias("y_weekday"),
        *((pl.col(c) / level).alias(f"y_day_{c}") for c in ("mean", "max", "min")),
    )

    for days in (1, 2):  # the operator's forecast for T-1 is out by the time ours is made
        name = f"op_{days}d"
        x = _join_days_ago(x, clock, "operator_forecast", days, name).with_columns(
            # Some operators file placeholder values; drop any far from recent demand.
            pl.when((pl.col(name) / level / pl.col("y_week")).is_between(0.5, 2.0))
            .then(pl.col(name) / level)
            .alias(name)
        )

    angle = 2 * math.pi * pl.col("day").dt.ordinal_day() / 365.25
    x = x.with_columns(
        (pl.col("op_2d") - pl.col("y_2d")).alias("op_err_2d"),
        pl.col("day").dt.weekday().cast(pl.Int32).alias("dow"),
        angle.sin().alias("doy_sin"),
        angle.cos().alias("doy_cos"),
    )
    x = x.join(
        demand.select("ba", "valid", "demand", "operator_forecast"), on=["ba", "valid"], how="left"
    )
    keys = ["ba", "day", "valid", "cutoff", "level", "demand", "operator_forecast"]
    ints = {"ba_id", "hour", "dow", "holiday", "holiday_prev", "holiday_next"}
    return x.select(
        *keys, *(pl.col(c) if c in ints else pl.col(c).cast(pl.Float32) for c in FEATURES)
    ).sort("ba", "valid")
