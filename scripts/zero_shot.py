# /// script
# requires-python = ">=3.11"
# dependencies = ["chronos-forecasting==3.0.0", "torch>=2.7,<3", "polars", "numpy"]
# ///
"""A pretrained time-series model, given the same information, as an outside yardstick.

Chronos-2 (Amazon, Apache-2.0) has never been fitted to this problem. It gets each region's last
2,048 known hours of demand, the weather forecasts issued for those hours, and the forecast for
the target day. Every fifth day is forecast, which visits all weekdays equally and keeps the run
under an hour on a laptop. `slackwatt study` then compares all models on those days only.

Chronos-2 was released in October 2025. Its training data may include some of the test years, so
any error in this comparison favors it.

    uv run scripts/zero_shot.py 2023,2024,2025,2026
"""

import os
import sys
import time
from datetime import timedelta
from pathlib import Path

import numpy as np
import polars as pl
import torch
from chronos import Chronos2Pipeline

MODEL, REVISION = "amazon/chronos-2", "915ec4364a8c2ad819c5cbfaf17fb092943969b0"
CONTEXT, EVERY = 2048, 5
QUANTILES = [0.01, 0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95, 0.99]
KEYS = ["ba", "day", "valid", "hour", "level", "demand", "operator_forecast"]


def tasks(region: pl.DataFrame, year: int) -> tuple[list[dict], list[pl.DataFrame]]:
    """One input per sampled day: everything before the cutoff, plus the weather to come."""
    hours = pl.DataFrame({"valid": pl.datetime_range(
        region["valid"].min(), region["valid"].max(), "1h", eager=True)})  # fmt: skip
    grid = hours.join(region, on="valid", how="left").sort("valid")
    y, tmp = (grid[c].cast(pl.Float32).fill_null(np.nan).to_numpy() for c in ("demand", "tmp"))
    at = {v: i for i, v in enumerate(grid["valid"])}
    inputs, rows = [], []
    days = region.filter(pl.col("day").dt.year() == year)
    for (day,), g in days.group_by("day", maintain_order=True):
        if day.toordinal() % EVERY:
            continue
        cut, last = at[g["cutoff"][0]], at[g["valid"][-1]]
        past, ahead = slice(max(cut - CONTEXT, 0), cut), slice(cut, cut + 49)
        future = tmp[ahead]
        if cut < CONTEXT or len(future) < 49 or last - cut >= 49:
            continue
        inputs.append({
            "target": y[past],
            "past_covariates": {"temperature": tmp[past]},
            "future_covariates": {"temperature": future},
        })  # fmt: skip
        rows.append(g.with_columns(step=pl.Series([at[v] - cut for v in g["valid"]])))
    return inputs, rows


def main(years: list[int]) -> None:
    lake = Path(os.environ.get("SLACKWATT_DATA", "data")) / "lake"
    data = pl.read_parquet(lake / "features.parquet", columns=[*KEYS, "tmp", "cutoff"])
    data = data.filter(pl.col("day") >= pl.date(min(years), 1, 1) - timedelta(days=100))
    model = Chronos2Pipeline.from_pretrained(MODEL, revision=REVISION, device_map="cpu")
    out = lake / "zero_shot"
    out.mkdir(exist_ok=True)
    for year in years:
        t, parts = time.perf_counter(), []
        for _, region in data.sort("ba", "valid").group_by("ba", maintain_order=True):
            inputs, rows = tasks(region, year)
            with torch.inference_mode():
                q, _ = model.predict_quantiles(
                    inputs, prediction_length=49, quantile_levels=QUANTILES, batch_size=64
                )
            for g, pred in zip(rows, q, strict=True):
                mw = pred[0].numpy()[g["step"].to_numpy()]
                names = {f"q{round(p * 100):02d}": mw[:, i] for i, p in enumerate(QUANTILES)}
                parts.append(g.select(KEYS).with_columns(**names))
        pl.concat(parts).write_parquet(out / f"{year}.parquet")
        print(f"{year}: {len(parts)} region-days, {time.perf_counter() - t:.0f} s", flush=True)


if __name__ == "__main__":
    main([int(y) for y in sys.argv[1].split(",")])
