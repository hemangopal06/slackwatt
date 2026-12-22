"""Writes the files the website reads. The site is static: these files are its whole backend."""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from slackwatt import ledger, trial
from slackwatt.backtest import QCOLS
from slackwatt.evaluate import valid_operator
from slackwatt.live import PUBLISHED, Terms, score
from slackwatt.regions import REGIONS

SHOWN_DAYS = 8


def _dump(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, separators=(",", ":"), allow_nan=False), encoding="utf-8")


def backtest(path: Path, forecasts: pl.DataFrame, lim: dict[str, tuple[float, float]]) -> None:
    """The backtest hour by hour, in whole megawatts. docs/methods.md explains the columns."""
    warm = pl.col("day").dt.month().is_between(4, 10)
    table = pl.DataFrame([(k, *v) for k, v in lim.items()], schema=["ba", "_w", "_c"], orient="row")
    df = (
        forecasts.join(table, on="ba")
        .filter(pl.col("demand").is_not_null())
        .select(
            "ba",
            "day",
            "hour",
            "valid",
            pl.col("demand").round().cast(pl.Int32),
            *(pl.col(c).round().cast(pl.Int32) for c in PUBLISHED),
            pl.col("operator_forecast").round().cast(pl.Int32).alias("operator"),
            pl.col("operator_unbiased").round().cast(pl.Int32),
            pl.when(warm).then("_w").otherwise("_c").round().cast(pl.Int32).alias("limit"),
            valid_operator().alias("compared"),
        )
        .sort("ba", "valid")
    )
    df.write_parquet(path, compression="zstd", compression_level=15)


def static(
    out: Path,
    forecasts: pl.DataFrame,
    lim: dict[str, tuple[float, float]],
    study: dict[str, Any],
    terms: dict[str, Terms],
) -> None:
    """Study results and the hourly backtest. Changes only when the study is re-run."""
    _dump(out / "study.json", study)
    _dump(out / "terms.json", {k: asdict(v) for k, v in terms.items()})
    _dump(
        out / "regions.json",
        [{"code": r.code, "name": r.name, "tz": r.tz, "group": r.group} for r in REGIONS.values()],
    )
    backtest(out / "backtest.parquet", forecasts, lim)


def hours(out: Path) -> None:
    """Per-region binary columns for the in-browser simulator, derived from backtest.parquet."""
    (out / "hours").mkdir(parents=True, exist_ok=True)
    both = pl.read_parquet(out / "backtest.parquet").filter("compared")
    for code in REGIONS:
        g = both.filter(pl.col("ba") == code)
        cols = [(g["valid"].dt.epoch("s") // 3600).to_numpy()]
        cols += [g[c].to_numpy() for c in ("demand", "q50", "q95", "operator", "limit")]
        np.stack(cols).astype("<i4").tofile(out / "hours" / f"{code}.bin")


def _ape(column: str) -> pl.Expr:
    return 100 * ((pl.col(column) - pl.col("demand")).abs() / pl.col("demand")).mean()


def live(out: Path, record: Path, demand: pl.DataFrame) -> None:
    """The ledger, the latest forecasts with outcomes, and running scores."""
    book = list(ledger.entries(record))
    if not book:
        raise ValueError("the ledger is empty")
    ledger.verify(record)
    shutil.rmtree(out / "ledger", ignore_errors=True)
    names = [p.relative_to(record) for p in ledger.files(record)]
    # File by file: `record` is a git checkout whose .git folder can hold an access token.
    for name in names:
        (out / "ledger" / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(record / name, out / "ledger" / name)
    s = score(book, demand)

    actual = {
        (r["ba"], r["valid"]): round(r["demand"]) for r in s.iter_rows(named=True)
    }  # fmt: skip
    issues = []
    for e in reversed(book[-SHOWN_DAYS:]):
        regions = {}
        for code, r in e["regions"].items():
            seen = [
                actual.get((code, datetime.fromtimestamp(h, UTC).replace(tzinfo=None)))
                for h in r["hours"]
            ]
            regions[code] = {k: v for k, v in r.items() if k != "raw"}
            if e is book[-1]:
                # Before calibration. The site shows what it changed in the newest forecast.
                level = {c: QCOLS.index(c) for c in PUBLISHED}
                regions[code]["before"] = {c: [q[i] for q in r["raw"]] for c, i in level.items()}
            if any(x is not None for x in seen):
                regions[code]["demand"] = seen
        shown = ("target_day", "issued_at", "hash", "left_out")
        issues.append({k: e[k] for k in shown} | {"regions": regions})

    fair = s.filter(pl.col("operator_forecast").is_between(0.3 * pl.col("q50"), 3 * pl.col("q50")))
    days = (
        fair.group_by("target_day", "ba")
        .agg(
            _ape("q50").alias("mape"),
            _ape("operator_forecast").alias("operator_mape"),
            _ape("operator_unbiased").alias("operator_unbiased_mape"),
            pl.col("demand").is_between("q05", "q95").sum().alias("inside"),
            pl.len().alias("hours"),
            pl.col("over_limit").sum().alias("hours_over"),
        )
        .group_by("target_day")
        .agg(
            pl.len().alias("regions"),
            # The median grid, as in the study. One operator publishes forecasts that are off by
            # 23%, and in a mean that one grid would make all of them look bad.
            pl.col("mape", "operator_mape", "operator_unbiased_mape").median(),
            (100 * pl.col("inside").sum() / pl.col("hours").sum()).alias("cover90"),
            pl.col("hours", "hours_over").sum(),
        )
        .sort("target_day", descending=True)
        .rename({"target_day": "day"})
    )
    _dump(
        out / "live.json",
        {
            "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "issues": issues,
            "scores": days.to_dicts(),
            "trial": trial.progress(book, s),
            "ledger": [n.as_posix() for n in names],
        },
    )
