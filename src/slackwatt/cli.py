"""Command line. Each command is one stage; `slackwatt --help` lists them in running order."""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated

import polars as pl
import typer

from slackwatt import ledger
from slackwatt.config import lake_dir, raw_dir
from slackwatt.regions import REGIONS

app = typer.Typer(no_args_is_help=True, add_completion=False, help=__doc__)
SITE = Path("web/public/data")
RECORD = Path("record")
BUNDLE = Path("bundle")


@app.callback()
def setup(verbose: bool = False) -> None:
    logging.basicConfig(
        level="DEBUG" if verbose else "INFO", format="%(asctime)s %(levelname)s %(message)s"
    )
    logging.getLogger("httpx").setLevel("WARNING")


@app.command()
def ingest(first_year: int = 2016, weather_from: int = 2018) -> None:
    """Download demand and archived weather forecasts, then clean demand (about an hour)."""
    from slackwatt.clean import clean_demand
    from slackwatt.ingest import eia930, mos
    from slackwatt.regions import STATIONS

    today = datetime.now(UTC).date()
    paths = eia930.download(raw_dir() / "eia930", eia930.periods(date(first_year, 1, 1), today))
    lake_dir().mkdir(parents=True, exist_ok=True)
    clean_demand(eia930.read(paths)).write_parquet(lake_dir() / "demand.parquet")
    mos.backfill(raw_dir() / "mos", STATIONS, range(today.year, weather_from - 1, -1))


@app.command()
def features(through: Annotated[datetime, typer.Argument(formats=["%Y-%m-%d"])]) -> None:
    """Build the point-in-time feature table."""
    from slackwatt.backtest import dataset

    print(dataset(through.date(), refresh=True).shape)


@app.command()
def backtest(model: str, years: str, threads: int = 8) -> None:
    """Forecast whole years with models trained only on earlier ones.

    MODEL is boosted, neural, vanilla, or an ablation: no_weather, no_operator.
    YEARS is comma-separated; run several processes to use more cores.
    """
    # Numpy reads this once, when it loads. The reference regression solves small systems, and
    # a thread per core made it the slowest model.
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
    from slackwatt.backtest import run_fold
    from slackwatt.features import NO_OPERATOR, NO_WEATHER
    from slackwatt.models import Boosted, Forecaster, Vanilla

    data = pl.read_parquet(lake_dir() / "features.parquet")
    for y in years.split(","):
        m: Forecaster
        if model == "boosted":
            m = Boosted(threads=threads)
        elif model == "no_weather":
            m = Boosted(threads=threads, features=NO_WEATHER)
        elif model == "no_operator":
            m = Boosted(threads=threads, features=NO_OPERATOR)
        elif model == "vanilla":
            m = Vanilla()
        elif model == "neural":
            import torch

            from slackwatt.neural import Neural

            torch.set_num_threads(threads)
            m = Neural()
        else:
            raise typer.BadParameter(f"unknown model {model!r}")
        run_fold(data, int(y), m, lake_dir() / "forecasts" / model)


@app.command()
def design(out: Path = Path("results/design.csv")) -> None:
    """Compare candidate designs on 2021-2022, before the held-out years are looked at."""
    from slackwatt import report

    out.parent.mkdir(exist_ok=True)
    report.design().write_csv(out, float_precision=4)
    report.design_operators().write_csv(out.with_stem(f"{out.stem}_operators"), float_precision=4)
    pretrained = report.zero_shot(2022, 2022, averaged=True)
    if pretrained.height:
        pretrained.write_csv(out.with_stem(f"{out.stem}_zero_shot"), float_precision=4)


@app.command()
def study(out: Path = SITE) -> None:
    """Score the backtest, run the headroom experiment, and write the website's static data."""
    from slackwatt.report import publish

    publish(out)


@app.command()
def train(out: Path = BUNDLE) -> None:
    """Fit the deployed model on all history and write a bundle."""
    from slackwatt.report import train_bundle

    print(train_bundle(out))


@app.command()
def issue(
    bundle: Path = BUNDLE, record: Path = RECORD, dry_run: bool = False, without_late: bool = False
) -> None:
    """Forecast tomorrow and append it to the ledger, unless it is there already.

    Waits for late regions unless --without-late, which leaves them out. Regions whose recent data
    are faulty are always left out. A run that should be tried again later exits with code 75.
    """
    import httpx

    from slackwatt import bundle as bundles
    from slackwatt import live
    from slackwatt.ingest import SourceError

    # Days are counted on the Eastern clock, the first of the 22 to reach midnight, so a run at any
    # hour of the evening still forecasts a day that has not started anywhere.
    now = live.eastern_now()
    today, day = now.date(), now.date() + timedelta(1)
    if not dry_run:
        newest = max((p.stem for p in ledger.files(record)), default="")
        if newest >= day.isoformat():
            print(f"The forecast for {day} is already on record.")
            return
        if now.hour < live.DATA_HOUR:  # last night's run, started after midnight
            print(f"Too early for {day}: its data arrive at about {live.DATA_HOUR} am Eastern.")
            if newest >= today.isoformat():
                return
            print(f"There is no forecast for {today}, and it is too late to make one.")
            raise typer.Exit(1)
    model, terms, history, ident = bundles.load(bundle)
    past = live.raw_from_ledger(list(ledger.entries(record)))
    seen = pl.concat([history, past.select(history.columns)]) if past.height else history
    try:
        demand = live.fetch_demand(raw_dir() / "eia930", today)
        weather = live.fetch_weather(today)
        need = live.MIN_REGIONS if without_late else len(REGIONS)
        left_out = live.check_inputs(demand, weather, today, need)
        fc, left_out = live.keep_ready(live.forecast(model, demand, weather, seen, day), left_out)
    except (SourceError, httpx.HTTPError) as e:
        print(f"{type(e).__name__}: {e}")
        raise typer.Exit(75) from e
    backup = live.from_backup(demand, today)
    body = live.entry(fc, terms, day, live.eastern_now().astimezone(UTC), ident, left_out, backup)
    ledger.verify(record)
    if dry_run:
        print(json.dumps(body)[:400])
        return
    path = ledger.append(record, body)
    print(f"issued {day} for {len(body['regions'])} regions: {path}; left out: {left_out}")
    print(f"Hours of demand that EIA's file lacked and its other service had: {body['backup']}")


@app.command()
def export(out: Path = SITE, record: Path = RECORD, outcomes: bool = True) -> None:
    """Score past forecasts and write the website's live data.

    --no-outcomes skips the download and the scoring, for building the site offline.
    """
    from slackwatt import export as site
    from slackwatt import live

    if outcomes:
        demand = live.fetch_demand(raw_dir() / "eia930", live.data_day())
    else:
        schema = {"ba": pl.String(), "valid": pl.Datetime("us")}
        schema |= {"demand": pl.Float64(), "operator_forecast": pl.Float64()}
        demand = pl.DataFrame(schema=schema)
    site.hours(out)
    site.live(out, record, demand)


@app.command()
def verify(record: Path = RECORD) -> None:
    """Check every link in the ledger."""
    print(f"Entries checked: {ledger.verify(record)}. The chain is intact.")


if __name__ == "__main__":
    app()
