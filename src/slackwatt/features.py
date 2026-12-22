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

import math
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


def _local_day(df: pl.DataFrame) -> pl.DataFrame:
    """Add `day`, the local calendar date of each region's UTC hour."""
    parts = []
    for r in REGIONS.values():
        local = pl.col("valid").dt.replace_time_zone("UTC").dt.convert_time_zone(r.tz)
        parts.append(df.filter(pl.col("ba") == r.code).with_columns(local.dt.date().alias("day")))
    return pl.concat(parts)


def _daily(demand: pl.DataFrame) -> pl.DataFrame:
    """Per region and target day: level and shape of demand as of two days earlier."""
    daily = (
        _local_day(demand.select("ba", "valid", "demand"))
        .group_by("ba", "day")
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


def _lag(df: pl.DataFrame, column: str, hours: int, name: str) -> pl.DataFrame:
    """`column` as it was `hours` earlier, keyed by the later hour."""
    return df.select(
        "ba",
        (pl.col("valid") + pl.duration(hours=hours)).alias("valid"),
        pl.col(column).alias(name),
    )


def build(demand: pl.DataFrame, paths: pl.DataFrame, start: date, end: date) -> pl.DataFrame:
    """Features for every region and hour of the local days [start, end].

    `demand` needs (ba, valid, demand, operator_forecast) on a complete hourly grid. Demand-like
    features are divided by `level`, the region's mean demand over the 28 days before the cutoff,
    so one model can learn from regions 50 times apart in size and follow growth.

    `demand` and `operator_forecast` for the target hour are attached for scoring. They are not
    in FEATURES and are null when the day has not happened yet.
    """
    x = _weather_features(region_hours(start, end), paths)
    x = x.join(_daily(demand), on=["ba", "day"], how="left").join(
        _calendar(x["day"].unique().sort().to_list()), on="day", how="left"
    )
    level = pl.col("level")

    cols = {f"y_{h}": h for h in LAGS}
    for name, h in cols.items():
        # The guard matters on the 25-hour day in autumn, when a 48 h lag crosses the cutoff.
        known = pl.col("valid") - pl.duration(hours=h) < pl.col("cutoff")
        x = x.join(_lag(demand, "demand", h, name), on=["ba", "valid"], how="left").with_columns(
            pl.when(known).then(pl.col(name) / level).alias(name)
        )
    x = x.with_columns(
        pl.mean_horizontal([f"y_{h}" for h in range(48, 193, 24)]).alias("y_week"),
        pl.mean_horizontal([f"y_{h}" for h in range(168, 673, 168)]).alias("y_weekday"),
        *((pl.col(c) / level).alias(f"y_day_{c}") for c in ("mean", "max", "min")),
    )

    for name, h, offset in (("op_24", 24, 24), ("op_48", 48, 0)):
        known = pl.col("valid") - pl.duration(hours=h) < pl.col("cutoff") + pl.duration(
            hours=offset
        )
        x = x.join(
            _lag(demand, "operator_forecast", h, name), on=["ba", "valid"], how="left"
        ).with_columns(
            # Some operators file placeholder values; drop any far from recent demand.
            pl.when(known & (pl.col(name) / level / pl.col("y_week")).is_between(0.5, 2.0))
            .then(pl.col(name) / level)
            .alias(name)
        )

    angle = 2 * math.pi * pl.col("day").dt.ordinal_day() / 365.25
    x = x.with_columns(
        (pl.col("op_48") - pl.col("y_48")).alias("op_err_48"),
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
