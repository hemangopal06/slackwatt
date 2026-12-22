"""Runs the study once and writes every published number from that one run.

Nothing in the README, the website or docs/results.md is typed in by hand from a console:
the site reads study.json, docs/results.md is generated here, and tests/test_docs.py compares
the README's figures with study.json.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import polars as pl

from slackwatt import bundle, export, trial
from slackwatt import study as st
from slackwatt.backtest import FIRST_FOLD, QCOLS, TEST_START, average
from slackwatt.calibrate import calibrate, history_needed
from slackwatt.config import lake_dir
from slackwatt.evaluate import scores, valid_operator
from slackwatt.headroom import headroom, seasonal_limit
from slackwatt.live import Terms
from slackwatt.models import Boosted, usable
from slackwatt.neural import Neural
from slackwatt.operators import line_up, unbias
from slackwatt.policy import RHO, Trigger, V, choose_margin
from slackwatt.regions import REGIONS

log = logging.getLogger(__name__)

ENSEMBLE = ("boosted", "neural")
# Norris, Profeta, Patino-Echeverri and Cowie-Haskell (2025), 22 regions, 2016-2024, in GW.
PUBLISHED_GW = {0.0025: 76, 0.005: 98, 0.01: 126}
WINDOWS = (28, 56, 91, 182, 365)  # days tried for the operators' correction
EARLIER = f"backtest_{FIRST_FOLD}_{TEST_START - 1}.parquet"
TIES = {"smallest": min, "largest": max}  # `tie` in policy.choose_margin
NAMES = {
    "vanilla": "Hong's vanilla regression",
    "no_weather": "Boosted trees, weather removed",
    "no_operator": "Boosted trees, operator history removed",
    "boosted": "Boosted trees",
    "neural": "Neural network",
    "ensemble": "Trees and network averaged (deployed)",
}


def stored(model: str, first: int = FIRST_FOLD, last: int = 9999) -> pl.DataFrame:
    """Raw out-of-sample forecasts of one model, or of the deployed average."""
    if model == "ensemble":
        return average([stored(m, first, last) for m in ENSEMBLE])
    files = sorted((lake_dir() / "forecasts" / model).glob("*.parquet"))
    keep = [f for f in files if first <= int(f.stem) <= last]
    return line_up(pl.concat([pl.read_parquet(f) for f in keep]).sort("ba", "valid"))


def tested(model: str) -> bool:
    """Whether a model was run on the held-out years. Some variants only informed the design."""
    folder = lake_dir() / "forecasts" / model
    return model == "ensemble" or any(int(f.stem) >= TEST_START for f in folder.glob("*.parquet"))


def summary(df: pl.DataFrame) -> dict[str, float]:
    """One row of a model table: the mean over regions, so small grids count as much as large."""
    s = scores(df)
    names = ("mape", "operator_mape", "pinball_pct", "cover90", "above95", "above99")
    return {c: float(s[c].mean()) for c in names} | {  # type: ignore[arg-type]
        "median_mape": float(s["mape"].median()),  # type: ignore[arg-type]
        "median_operator_mape": float(s["operator_mape"].median()),  # type: ignore[arg-type]
    }


def zero_shot(first: int, last: int, averaged: bool = False) -> pl.DataFrame:
    """All models on the days that scripts/zero_shot.py sampled, each as it came, uncalibrated.
    With `averaged`, also the pretrained model averaged with both of ours.

    Empty when that script has not been run: it needs a large download the rest does not.
    """
    files = sorted((lake_dir() / "zero_shot").glob("*.parquet"))
    files = [f for f in files if first <= int(f.stem) <= last]
    if not files:
        return pl.DataFrame()
    z = pl.concat([pl.read_parquet(f) for f in files]).sort("ba", "valid")
    ours = {
        m: stored(m, first, last).join(z.select("ba", "valid"), on=["ba", "valid"], how="semi")
        for m in (*ENSEMBLE, "ensemble")
    }
    rows = [{"model": "Chronos-2, pretrained, never fitted here"} | summary(z)]
    rows += [{"model": NAMES[m]} | summary(df) for m, df in ours.items()]
    if averaged:
        all_three = average([z, *(ours[m] for m in ENSEMBLE)])
        rows.append({"model": "All three averaged"} | summary(all_three))
    days = z.select("ba", "day").unique().height
    # The operators' errors say nothing here, and the sampled days break up PJM's shifted hours.
    table = pl.DataFrame(rows).drop("operator_mape", "median_operator_mape")
    return table.with_columns(region_days=pl.lit(days))


def design() -> pl.DataFrame:
    """Compare candidate designs on 2021 and 2022 only. The choices made from it are in
    docs/decisions.md; nothing from 2023 onwards is read here."""
    demand = pl.read_parquet(lake_dir() / "demand.parquet")
    lim = st.limits(demand.filter(pl.col("valid") < pl.datetime(2023, 1, 1)))
    rows = []
    for model in NAMES:
        raw = stored(model, FIRST_FOLD, 2022)
        for window in (182, 365, 730) if model == "ensemble" else (365,):
            cal = calibrate(raw, window)
            dev = cal.filter(pl.col("day").dt.year().is_in([2021, 2022]))
            year = st.run(st.prepare(cal, lim), [2022])
            arms = {a: v["share"] for a, v in st.totals(year).items()}
            kept = {k: arms[f"model_{k}"] for k in ("point", "flat", "margin")}
            kept |= {k: arms[k] for k in ("operator_margin", "combined_margin")}
            rows.append({"model": model, "window": window} | summary(dev) | kept)
            log.info("%s", rows[-1])
    return pl.DataFrame(rows)


def design_operators() -> pl.DataFrame:
    """Which correction makes the operators' forecasts strongest on 2021 and 2022, whether ours
    would gain from the same one, and what averaging the two gives. The average takes the operator's
    forecast corrected and ours as it is. Mean absolute error in percent, averaged over regions."""
    raw = stored("ensemble", FIRST_FOLD, 2022).filter(valid_operator())
    ways = [("none", 0, False)]
    ways += [(way, d, way == "by hour") for way in ("overall", "by hour") for d in WINDOWS]
    rows = []
    for way, days, hourly in ways:
        df = raw.with_columns(operators="operator_forecast", slackwatt="q50")
        if days:
            df = unbias(raw, "operator_forecast", "operators", days, hourly)
            df = unbias(df, "q50", "slackwatt", days, hourly)
        df = df.with_columns(averaged=(pl.col("operators") + pl.col("q50")) / 2)
        errors = [
            (100 * (pl.col(c) / pl.col("demand") - 1).abs().mean()).alias(c)
            for c in ("operators", "slackwatt", "averaged")
        ]
        dev = df.filter(pl.col("day").dt.year().is_in([2021, 2022]))
        mean = dev.group_by("ba").agg(errors).drop("ba").mean().row(0, named=True)
        rows.append({"correction": way, "days": days} | mean)
    return pl.DataFrame(rows)


def verdicts(region: pl.DataFrame) -> dict[str, int]:
    """On how many grids the first forecast of each pair is better or worse by more than chance."""
    return {
        f"{pair}_{word}": int(hit.sum())
        for pair in ("filed", "unbiased", "average", "squared")
        for word, hit in (
            ("better", region[f"dm_{pair}"] < -1.96),
            ("worse", region[f"dm_{pair}"] > 1.96),
        )
    }


def replicate(demand: pl.DataFrame) -> list[dict[str, float]]:
    """Total hindsight headroom under the published study's settings, next to its own figures."""
    total = dict.fromkeys(PUBLISHED_GW, 0.0)
    for code, r in REGIONS.items():
        local = pl.col("valid").dt.replace_time_zone("UTC").dt.convert_time_zone(r.tz)
        d = demand.filter(
            pl.col("ba") == code,
            pl.col("demand").is_not_null(),
            local.dt.year().is_between(2016, 2024),
        ).with_columns(local.dt.month().alias("m"))
        y = d["demand"].to_numpy()
        slack = seasonal_limit(y, d["m"].to_numpy()) - y
        for rho in total:
            total[rho] += headroom(slack, rho).load / 1e3
    return [{"budget": k, "ours": total[k], "published": PUBLISHED_GW[k]} for k in total]


def coverage(df: pl.DataFrame) -> pl.DataFrame:
    """Calibration by year, over all hours and over each region's highest-demand 1% of hours.

    The second set is picked by outcome, so a perfect forecaster would also score below nominal
    there: conditioning on demand having been high selects hours that beat their forecast.
    """
    d = df.filter(pl.col("demand").is_not_null()).with_columns(
        (pl.col("demand").rank("ordinal", descending=True) <= 0.01 * pl.len())
        .over("ba", pl.col("day").dt.year())
        .alias("tight"),
        # Picked by forecast instead: hours the model itself expected to be the highest.
        (pl.col("q50").rank("ordinal", descending=True) <= 0.01 * pl.len())
        .over("ba", pl.col("day").dt.year())
        .alias("expected"),
        pl.col("day").dt.year().alias("year"),
    )
    parts = []
    for name, mask in (
        ("all hours", pl.lit(True)),
        ("top 1% by forecast", pl.col("expected")),
        ("top 1% by outcome", pl.col("tight")),
    ):
        parts.append(
            d.filter(mask)
            .group_by("year")
            .agg(
                pl.lit(name).alias("hours"),
                (100 * pl.col("demand").is_between("q05", "q95").mean()).alias("inside_90"),
                (100 * (pl.col("demand") > pl.col("q95")).mean()).alias("above_95"),
                (100 * (pl.col("demand") > pl.col("q99")).mean()).alias("above_99"),
            )
            .sort("year")
        )
    return pl.concat(parts)


def worst_days(cal: pl.DataFrame, n: int = 10) -> pl.DataFrame:
    """The days that went worst for the median region, to show where the model fails.

    The median, because one region's faulty meter would otherwise fill the list.
    """

    def error(c: str) -> pl.Expr:
        return 100 * (pl.col(c) / pl.col("demand") - 1)

    kept = pl.col("demand").is_not_null() & valid_operator()
    one = (
        cal.filter(pl.col("day").dt.year() >= st.HISTORY_START, kept)
        .group_by("day", "ba")
        .agg(
            error("q50").abs().mean().alias("mape"),
            error("operator_unbiased").abs().mean().alias("unbiased_mape"),
            (error("q50").min() < -10).alias("far_low"),
            (error("operator_unbiased").min() < -10).alias("unbiased_far_low"),
        )
    )
    return (
        one.group_by("day")
        .agg(
            pl.col("mape", "unbiased_mape").median(),
            pl.col("far_low", "unbiased_far_low").sum(),
            pl.len().alias("regions"),
        )
        .filter(pl.col("regions") > len(REGIONS) // 2)
        .sort("mape", descending=True)
        .head(n)
        .with_columns(pl.col("day").dt.to_string("%a %Y-%m-%d"))
    )


def publish(out: Path, results: Path = Path("results"), docs: Path = Path("docs")) -> None:
    """Score the held-out years and write the website data, the CSVs, docs/results.md and the
    results table in the README."""
    demand = pl.read_parquet(lake_dir() / "demand.parquet")
    lim = st.limits(demand)
    cal = unbias(calibrate(stored("ensemble")))
    test = st.held_out(cal)
    data = st.prepare(cal, lim)
    years = sorted(test["day"].dt.year().unique().to_list())
    rows = st.run(data, years)
    arms = st.totals(rows)
    by_year = pl.concat(
        [
            pl.DataFrame({"year": y, "arm": a, "gw": v["gw"], "share": v["share"]})
            for y in years
            for a, v in st.totals(rows.filter(pl.col("year") == y)).items()
        ]
    )
    log.info("arms %s", arms)
    draws = st.bootstrap_gain(data, rows, years)
    region = st.against_operators(test)
    late = region.filter(pl.col("shared_miss") < st.LATE)["ba"].sort().to_list()
    models = pl.DataFrame(
        [{"model": m} | summary(st.held_out(calibrate(stored(m)))) for m in NAMES if tested(m)]
    )
    others = ((0.0025, V), (0.01, V), (RHO, 1e-4), (RHO, 5e-3))
    sens = pl.concat(
        [
            variant("whole period", rows),
            *(variant("whole period", st.run(data, years, *terms), *terms) for terms in others),
            variant("record so far", known_limit(demand, data, years)),
            *(
                variant(f"whole period, {which} of tied margins", st.run(data, years, tie=tie))
                for which, tie in TIES.items()
            ),
        ]
    )
    cover = coverage(test)
    pretrained = zero_shot(TEST_START, 9999)
    terms = choose_terms(data, lim)
    acc = summary(test)
    mean = rows.group_by("ba", "arm").agg(pl.col("load").mean())
    head: dict[str, dict[str, float]] = {}
    for r in mean.iter_rows(named=True):
        head.setdefault(r["ba"], {})[r["arm"]] = r["load"]
    first = rows.filter(pl.col("year") == TEST_START, pl.col("arm") == "model_margin")
    before = {b: (x, m) for b, x, m in first.select("ba", "commit_load", "margin").iter_rows()}
    days = test["day"]
    offered = {
        "set before each year": rows.filter(arm="model_margin").select(
            "ba", "year", "margin", load="commit_load"
        ),
        "live": pl.DataFrame(
            [
                {"ba": ba, "year": y, "margin": t.margin, "load": t.load}
                for ba, t in terms.items()
                for y in years
            ]
        ),
    }
    winters = pl.concat(
        trial.winters(test, t, lim).select(pl.lit(name).alias("loads"), pl.all())
        for name, t in offered.items()
    )
    study: dict[str, Any] = {
        "period": [str(days.min()), str(days.max())],
        "rho": RHO,
        "v": V,
        "hours": int(sum((d.year >= TEST_START).sum() for d in data)),
        "arms": arms,
        # What each adds to the operators' own corrected forecasts.
        "gain": st.gain(rows, draws),
        # The same without the operators whose forecasts do not look like the day before's.
        "timely": {"left_out": late, "gain": st.gain(rows, draws, late)}
        | verdicts(region.filter(~pl.col("ba").is_in(late))),
        "accuracy": {
            "mape": acc["median_mape"],
            "operator_mape": acc["median_operator_mape"],
            "cover90": acc["cover90"],
        }
        | {
            c: float(region[c].median())  # type: ignore[arg-type]
            for c in ("unbiased_mape", "average_mape")
        }
        | verdicts(region),
        "models": [
            {"name": NAMES[r["model"]], "mape": r["mape"], "pinball": r["pinball_pct"]}
            for r in models.iter_rows(named=True)
        ],
        "zero_shot": [
            {"name": r["model"], "mape": r["mape"], "pinball": r["pinball_pct"]}
            for r in pretrained.iter_rows(named=True)
        ],
        "records": {str(y): n for y, n in st.record_years(demand).items()},
        "replication": replicate(demand),
        "years": by_year.to_dicts(),
        "winters": winters.filter(loads="set before each year").drop("loads").to_dicts(),
        "regions": [
            {k: r[k] for k in ("ba", "mape", "operator_mape", "unbiased_mape", "cover90")}
            | {"headroom": head[r["ba"]]}
            # The simulator replays the test years, so it starts from terms fixed before them.
            | dict(zip(("load", "margin"), before[r["ba"]], strict=True))
            for r in region.iter_rows(named=True)
        ],
    }
    export.static(out, test, lim, study, terms)
    tables = {
        "arms": pl.DataFrame([{"arm": a} | v for a, v in arms.items()]),
        "arms_by_year": by_year,
        "region_arms": rows,
        "regions": region,
        "models": models,
        "sensitivity": sens,
        "coverage": cover,
        "worst_days": worst_days(cal),
        "winters": winters,
    }
    if pretrained.height:
        tables["zero_shot"] = pretrained
    results.mkdir(exist_ok=True)
    # Margins and ranges are learned from earlier years, so a recheck needs those as well.
    export.backtest(results / EARLIER, cal.filter(pl.col("day").dt.year() < TEST_START), lim)
    for name, t in tables.items():
        t.write_csv(results / f"{name}.csv", float_precision=6)
    docs.mkdir(exist_ok=True)
    (docs / "results.md").write_text(markdown(study, tables), encoding="utf-8", newline="\n")
    readme = Path("README.md")
    if readme.exists() and START in (text := readme.read_text(encoding="utf-8")):
        readme.write_text(fill(text, readme_block(study)), encoding="utf-8", newline="\n")


def variant(limit: str, rows: pl.DataFrame, rho: float = RHO, v: float = V) -> pl.DataFrame:
    """The experiment under other terms, as rows of the sensitivity table."""
    return pl.DataFrame(
        [
            {"rho": rho, "v": v, "limit": limit, "arm": a, "gw": t["gw"], "share": t["share"]}
            for a, t in st.totals(rows).items()
        ]
    )


def known_limit(demand: pl.DataFrame, data: list[st.RegionData], years: list[int]) -> pl.DataFrame:
    """The experiment again, with each year judged against the record as it stood on 1 January.

    The main results follow the published study and use the record of the whole period, which
    nobody knew at the time. Here demand can also pass the record without any new load.
    """
    parts = []
    for y in years:
        lim = st.limits(demand.filter(pl.col("valid") < pl.datetime(y, 1, 1)))
        parts.append(st.run([d.under(lim) for d in data], [y]))
    return pl.concat(parts)


def choose_terms(
    data: list[st.RegionData], lim: dict[str, tuple[float, float]]
) -> dict[str, Terms]:
    """Load and margin offered live, chosen on every scored year so far."""
    out = {}
    for d in data:
        trigger = Trigger(d.model.center, d.model.scale)
        margin, best = choose_margin(trigger, d.limit, d.demand)
        out[d.code] = Terms(best.load, margin, *lim[d.code])
    return out


def train_bundle(out: Path) -> str:
    """Fit the deployed model on everything known and package it with its calibration history."""
    data = pl.read_parquet(lake_dir() / "features.parquet")
    train = usable(data)
    model = bundle.Ensemble(Boosted(), Neural())
    model.fit(train)
    demand = pl.read_parquet(lake_dir() / "demand.parquet")
    lim = st.limits(demand)
    raw = stored("ensemble")
    terms = choose_terms(st.prepare(calibrate(raw), lim), lim)
    last: date = raw["day"].max()  # type: ignore[assignment]
    recent = raw.filter(pl.col("day") > last - history_needed() - timedelta(days=10))
    history = recent.select("ba", "day", "valid", *(pl.col(c).cast(pl.Float32) for c in QCOLS))
    return bundle.save(out, model, terms, history, str(train["day"].max()))


def _table(df: pl.DataFrame, formats: dict[str, str]) -> str:
    """A Markdown table; columns absent from `formats` print as they are."""
    head = "| " + " | ".join(c.replace("_", " ") for c in df.columns) + " |"
    rule = "|" + "|".join(" ---: " if t.is_numeric() else " --- " for t in df.dtypes) + "|"
    body = []
    for r in df.iter_rows(named=True):
        cells = []
        for c, v in r.items():
            cells.append("" if v is None else format(v, formats[c]) if c in formats else str(v))
        body.append("| " + " | ".join(cells) + " |")
    return "\n".join([head, rule, *body])


ARM_NAMES = {
    "hindsight": "Perfect hindsight",
    "operator_point": "Operator forecast, as filed",
    "operator_margin": "Operator forecast, corrected, with a tuned margin",
    "model_point": "Slackwatt median, as is",
    "model_flat": "Slackwatt median, with a tuned margin",
    "model_margin": "Slackwatt, with its own hourly margin",
    "combined_margin": "Both forecasts averaged, with a tuned margin",
}


START, END = "<!-- results:start -->", "<!-- results:end -->"


def readme_block(s: dict[str, Any]) -> str:
    """The results table in the README. tests/test_docs.py checks that it matches study.json."""
    rows = [
        f"| {name} | {s['arms'][arm]['gw']:.1f} | {s['arms'][arm]['share']:.0%} "
        f"| {s['arms'][arm]['commit_gw']:.1f} | {s['arms'][arm]['commit_hours_over']:.1f} "
        f"| {s['arms'][arm]['commit_curtailed']:.1%} |"
        for arm, name in ARM_NAMES.items()
    ]
    head = (
        "| The load steps aside based on | Largest load, GW | Of hindsight "
        "| Load set in advance, GW | Hours over the limit a year | Energy given up |"
    )
    return "\n".join([START, head, "| --- | ---: | ---: | ---: | ---: | ---: |", *rows, END])


def fill(text: str, block: str) -> str:
    """Replace the generated block inside a hand-written page."""
    before, _, rest = text.partition(START)
    _, found, after = rest.partition(END)
    if not found:
        raise ValueError(f"{START} ... {END} is missing")
    return before + block + after


def markdown(s: dict[str, Any], t: dict[str, pl.DataFrame]) -> str:
    arms = t["arms"].select(
        pl.col("arm").replace_strict(ARM_NAMES),
        "gw",
        pl.col("share") * 100,
        "commit_gw",
        "commit_hours_over",
        (pl.col("commit_curtailed") * 100).alias("commit_energy"),
    )
    years = (
        t["arms_by_year"]
        .with_columns(pl.col("arm").replace_strict(ARM_NAMES), pl.col("share") * 100)
        .pivot(on="year", index="arm", values="share")
    )
    sens = (
        t["sensitivity"]
        .filter(pl.col("arm") != "hindsight")
        .with_columns(
            pl.col("arm").replace_strict(ARM_NAMES),
            pl.format(
                "budget {}%, exceedance {}%, limit: {}",
                (pl.col("rho") * 100).round(2),
                (pl.col("v") * 100).round(2),
                "limit",
            ).alias("terms"),
            pl.col("share") * 100,
        )
        .pivot(on="arm", index="terms", values="share")
    )
    models = t["models"].select(
        pl.col("model").replace_strict(NAMES), "mape", "median_mape", "pinball_pct", "cover90"
    )
    rival = t["regions"].select(
        "ba",
        "mape",
        "operator_mape",
        "unbiased_mape",
        "average_mape",
        "dm_filed",
        "dm_unbiased",
        "dm_average",
        "shared_miss",
    )
    ranges = t["regions"].select("ba", "hours", "pinball_pct", "cover90", "above95", "above99")
    head = pl.DataFrame(
        [
            {"ba": r["ba"]} | {a: r["headroom"][a] for a in ARM_NAMES} | {"margin": r["margin"]}
            for r in s["regions"]
        ]
    ).sort("hindsight", descending=True)
    two = dict.fromkeys(
        [
            "mape",
            "operator_mape",
            "unbiased_mape",
            "average_mape",
            "median_mape",
            "dm_filed",
            "dm_unbiased",
            "dm_average",
            "pinball_pct",
            "above95",
            "above99",
            "margin",
            "commit_energy",
        ],
        ".2f",
    )
    one = dict.fromkeys(
        ("gw", "share", "commit_gw", "commit_hours_over", "cover90", *ARM_NAMES.values()), ".1f"
    )
    f = two | one | {"hours": ",", **{str(y): ".1f" for y in range(2020, 2040)}}
    f |= dict.fromkeys(ARM_NAMES, ",.0f") | {"shared_miss": ".1f"}
    cov = dict.fromkeys(("inside_90", "above_95", "above_99"), ".1f")
    pretrained = ""
    if "zero_shot" in t:
        z = t["zero_shot"]
        pretrained = f"""
## Against a pretrained model

[Chronos-2](https://huggingface.co/amazon/chronos-2) is a general time-series model that was never fitted to this problem. It got the same
demand history and the same weather forecasts, for every fifth day of the test years ({z["region_days"][0]:,} region-days).
All rows are scored on those days, before calibration. The model came out in October 2025, so its training data may include
some of these years; that would favor it.

{_table(z.select("model", "mape", "median_mape", "pinball_pct", "cover90"), f)}
"""
    g, both, acc = s["gain"]["model"], s["gain"]["combined"], s["accuracy"]
    rest, late = s["timely"], " and ".join(s["timely"]["left_out"])
    g_rest, both_rest = rest["gain"]["model"], rest["gain"]["combined"]
    tied = [
        dict(
            t["sensitivity"].filter(pl.col("limit").str.contains(w)).select("arm", "gw").iter_rows()
        )
        for w in TIES
    ]
    added = [x["combined_margin"] - x["operator_margin"] for x in tied]
    apart = [x["model_margin"] - x["operator_margin"] for x in tied]
    last = max(y["year"] for y in s["years"])
    hindsight = ", ".join(f"{y['gw']:.0f}" for y in s["years"] if y["arm"] == "hindsight")
    sized = t["region_arms"].filter(pl.col("arm") == "model_margin")
    too_often = (sized["commit_exceeded"] > s["v"]).mean()
    too_much = (sized["commit_curtailed"] > s["rho"]).mean()
    return f"""<!-- Generated by `slackwatt study`. Do not edit: change the code and run it again. -->

# Results

Held-out period {s["period"][0]} to {s["period"][1]}, {s["hours"]:,} region-hours where the demand,
our forecast and the operator's forecast all exist. How the numbers are made: [methods.md](methods.md).

## Headroom by arm

Terms: at most {s["rho"]:.1%} of the load's energy curtailed, and the limit exceeded in at most
{s["v"]:.1%} of hours. `gw` is the largest load that would have met them, and `share` its percentage of the hindsight
figure. `commit gw` is the load chosen beforehand from earlier years only. It then broke the limit in `commit hours
over` hours a year and gave up `commit energy` percent of its energy, in the average region. The terms allow {s["v"] * 8766:.1f} and {s["rho"] * 100:.1f}.

Every region and year is solved by itself. Loads are added up over the 22 regions, then averaged over the years. So a
total is 22 separate answers, not one load connected everywhere at once. {last} ends on {s["period"][1]}.

{_table(arms, f)}

PJM files its forecast [an hour early](data.md#what-operators-file). It is moved to the right hour in every row, "as filed" too.

Rows with a margin get the same calibration and the same margin search, so they can be read in pairs. "Corrected" means that the
operator's steady error at each hour of the day was removed first:

- Whose forecast is better? "{ARM_NAMES["operator_margin"]}" against "{ARM_NAMES["model_flat"]}".
- Does an hourly uncertainty estimate help? "{ARM_NAMES["model_flat"]}" against "{ARM_NAMES["model_margin"]}".
- What would an operator gain by adding this forecast to its own? "{ARM_NAMES["operator_margin"]}" against
  "{ARM_NAMES["combined_margin"]}".

Compared with the operator's corrected forecast, Slackwatt with its own hourly margin fits {g["gw"]:+.1f} GW (95% interval
{g["lo"]:.2f} to {g["hi"]:.2f}) and the average of both {both["gw"]:+.1f} GW ({both["lo"]:.2f} to {both["hi"]:.2f}). The intervals come
from a week-block bootstrap with {g["reps"]:,} draws and margins held fixed. The first is ahead of the operators in {g["ahead"]:.0%} of the draws, the
second in {both["ahead"]:.0%}. An earlier version of this page used 1,000 draws. They gave -6.18 to -0.01 for the first, which just leaves out
zero, but they are too few to settle a call this close.

The forecasts filed by {late} do not look as if they were made the day before (see `shared miss`
[below](#slackwatt-against-each-operators-own-day-ahead-forecast)). Without those regions, the two figures are
{g_rest["gw"]:+.1f} GW ({g_rest["lo"]:.2f} to {g_rest["hi"]:.2f}) and {both_rest["gw"]:+.1f} GW ({both_rest["lo"]:.2f} to {both_rest["hi"]:.2f}). This was
noticed only after the results were in, so it is a caution and not a planned test.

The load that Slackwatt sized beforehand broke the limit too often in {too_often:.0%} of region-years and gave up too much energy in
{too_much:.0%}. Hindsight itself allowed {hindsight} GW in {years.columns[1]} to {last}, so a load that fits earlier years can be
too large for the next.

### Share of hindsight headroom kept, by year (%)

{_table(years, f)}

The limit is the record of the whole period, which nobody knew at the time. Of the {sum(s["records"].values())} records (two seasons in each
region), {s["records"].get(str(last), 0)} were set in {last}, so that year's tightest hours sit at the limit itself, and part of its low share is built in.

### Under other terms (% of hindsight kept)

"Record so far" judges each year against the record as it stood that January.

{_table(sens, f)}

The last two rows are about ties. On the earlier years several margins often allow the same load, because one and the same hour limits
them all. The search is precise to 1 MW and lets smaller differences decide between them. If it always took the smallest, or the largest,
margin within 1 MW of the best, averaging both forecasts would add {added[0]:+.1f} or {added[1]:+.1f} GW to the operators' corrected forecast instead of {both["gw"]:+.1f}, and Slackwatt with its own
hourly margin would fit {apart[0]:+.1f} or {apart[1]:+.1f} GW instead of {g["gw"]:+.1f}. This was found after the results were in, so the rule was left as it was.

## Forecast accuracy by model

Mean over the 22 regions. Error columns are percentages; `median mape` is the median region.

{_table(models, f)}
{pretrained}
## Slackwatt against each operator's own day-ahead forecast

`operator mape` is the error of what the operator filed, with PJM's moved to the right hour. `unbiased mape` is the same forecast without
its steady error at each hour of the day, learned from the four weeks before, a correction any operator could make. `average mape` is the error of
the plain average of that and Slackwatt's median.

The `dm` columns are Diebold-Mariano statistics on daily mean absolute errors in MW. Beyond 1.96 in size, the difference is
larger than chance at the 5% level.

| Comparison | Column | First is better | First is worse |
| --- | --- | ---: | ---: |
| Slackwatt against the operator, as filed | `dm filed` | {acc["filed_better"]} | {acc["filed_worse"]} |
| Slackwatt against the operator, corrected | `dm unbiased` | {acc["unbiased_better"]} | {acc["unbiased_worse"]} |
| The average of both against the operator, corrected | `dm average` | {acc["average_better"]} | {acc["average_worse"]} |

Negative favors the first. The rest of the {len(REGIONS)} regions are too close to call. Without {late}, the last two rows are
{rest["unbiased_better"]} to {rest["unbiased_worse"]} and {rest["average_better"]} to {rest["average_worse"]}. With squared errors, which weigh the largest misses more,
the second row is {acc["squared_better"]} to {acc["squared_worse"]}.

{_table(rival, f)}

`shared miss` checks that an operator's forecast was made the day before, as Slackwatt's was. The same weather would then surprise
both. Take the tenth of days when Slackwatt's average error over the day was largest, too high or too low. `shared miss` is how far the
operator's corrected forecast was off in the same direction, as a percentage of Slackwatt's miss. Near zero suggests that the filing
holds something learned later. The line was drawn at {st.LATE:.0f} after seeing the values.

## Calibration

Percentage of outcomes inside the 5-95% range (target 90), above the 95th percentile (target 5) and
above the 99th (target 1). Hours picked by outcome are expected to miss high, because the picking
favors hours that beat their forecast; hours picked by forecast have no such excuse.

{_table(t["coverage"], cov)}

By region, over all hours of the period:

{_table(ranges, f)}

## Its worst days

The ten days since {st.HISTORY_START} with the largest error on the median grid. `far low` counts the grids where some hour was
forecast more than 10% too low. The `unbiased` columns are the operators' corrected forecasts. The days are picked by Slackwatt's
own error, which flatters the operators here.

{_table(t["worst_days"], f)}

## The same 100 days in past winters

From 22 December to 31 March, measured in the way that the
[first 100 live days](decisions.md#targets-for-the-first-100-live-days) will be. `cover90` is the percentage of hours inside the 90%
range, `mape` the error of the median grid, `over` the percentage of hours in which a load took its grid over the limit, and `energy` the
percentage that the loads gave up. The live loads are smaller, but were chosen on these same winters, which flatters them. The first
winter has no December, because the test years start in January.

{_table(t["winters"], {"cover90": ".1f", "mape": ".2f", "over": ".2f", "energy": ".2f"})}

## Headroom by region (MW, mean over years)

`margin` is the multiple chosen before {s["period"][0][:4]}. Later years choose again from all the years before them.

{_table(head, f)}

## Check against the published study

Hindsight headroom for 2016-2024 with this project's cleaning, next to Norris et al. (2025).

{_table(pl.DataFrame(s["replication"]).with_columns(pl.col("budget") * 100), {"budget": ".2f", "ours": ".1f"})}
"""
