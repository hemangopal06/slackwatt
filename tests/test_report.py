"""The whole study on a small made-up grid: every number the project publishes has a path here."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import numpy as np
import polars as pl
import pytest

from slackwatt.backtest import KEYS, QCOLS
from slackwatt.models import QUANTILES
from slackwatt.regions import REGIONS
from tests.conftest import make_demand
from tests.test_study import region

pytest.importorskip("torch")
from slackwatt import report

Z = np.array([-2.326, -1.645, -1.2816, -0.6745, 0, 0.6745, 1.2816, 1.645, 2.326])
ERROR = {"vanilla": 0.05, "no_weather": 0.04, "boosted": 0.02, "neural": 0.02}


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("study")
    lake = root / "data/lake"
    lake.mkdir(parents=True)
    # Winter 2022-23 straddles the line between history and the first held-out year.
    demand = make_demand(datetime(2022, 9, 20), datetime(2023, 2, 20))
    demand.write_parquet(lake / "demand.parquet")
    parts = [
        demand.filter(pl.col("ba") == c)
        .with_columns(
            pl.col("valid").dt.replace_time_zone("UTC").dt.convert_time_zone(r.tz).alias("l")
        )
        .with_columns(pl.col("l").dt.date().alias("day"), pl.col("l").dt.hour().alias("hour"))
        for c, r in REGIONS.items()
    ]
    x = pl.concat(p.drop("l") for p in parts).with_columns(
        pl.col("demand").mean().over("ba").alias("level")
    )
    rng = np.random.default_rng(0)
    for model, size in ERROR.items():
        center = x["demand"].to_numpy() * (1 + rng.normal(0, size, x.height))
        q = center[:, None] * (1 + size * Z)
        df = x.select(KEYS).with_columns(
            pl.Series(c, q[:, i], pl.Float32) for i, c in enumerate(QCOLS)
        )
        for y in (2022, 2023):
            out = lake / "forecasts" / model
            out.mkdir(parents=True, exist_ok=True)
            df.filter(pl.col("day").dt.year() == y).write_parquet(out / f"{y}.parquet")
    # The pretrained model forecasts only every fifth day.
    (lake / "zero_shot").mkdir()
    pretrained = x["demand"].to_numpy() * (1 + rng.normal(0, 0.02, x.height))
    df = x.select(KEYS).with_columns(pl.Series(c, pretrained, pl.Float32) for c in QCOLS)
    df = df.filter(pl.col("day").dt.ordinal_day() % 5 == 0).sample(fraction=1, shuffle=True, seed=1)
    for y in (2022, 2023):
        df.filter(pl.col("day").dt.year() == y).write_parquet(lake / f"zero_shot/{y}.parquet")
    (root / "README.md").write_text(f"top\n{report.START}\nold\n{report.END}\nbottom\n")
    with pytest.MonkeyPatch.context() as m:
        m.chdir(root)
        m.setenv("SLACKWATT_DATA", str(root / "data"))
        report.publish(root / "site")
    return root


def test_the_ranking_the_data_was_built_with(site: Path) -> None:
    s = json.loads((site / "site/study.json").read_text())
    errors = {m["name"]: m["mape"] for m in s["models"]}
    assert errors[report.NAMES["ensemble"]] < errors[report.NAMES["boosted"]]
    assert errors[report.NAMES["boosted"]] < errors[report.NAMES["no_weather"]]
    assert report.NAMES["no_operator"] not in errors  # never run on the held-out years
    # The made-up operator is 1% off, always in the same direction at the same hour. Without
    # that it is perfect.
    acc = s["accuracy"]
    assert acc["operator_mape"] == pytest.approx(1.0, abs=0.01)
    assert acc["unbiased_mape"] < 0.05
    assert (acc["filed_better"], acc["filed_worse"]) == (0, len(REGIONS))
    assert (acc["unbiased_better"], acc["unbiased_worse"]) == (0, len(REGIONS))
    # Averaging our forecast with a perfect one leaves half of our error.
    assert acc["average_mape"] == pytest.approx(acc["mape"] / 2, rel=0.1)
    assert acc["average_better"] == 0
    share = {name: arm["share"] for name, arm in s["arms"].items()}
    assert share["operator_margin"] > 0.97 > share["combined_margin"] > share["model_margin"]


def test_operators_that_share_no_miss_are_set_aside(site: Path) -> None:
    """A forecast without error shares none of our misses, so here that is every operator."""
    s = json.loads((site / "site/study.json").read_text())
    assert s["timely"]["left_out"] == sorted(REGIONS)
    assert s["timely"]["unbiased_worse"] == 0 < s["accuracy"]["unbiased_worse"]
    assert s["timely"]["gain"]["model"]["gw"] == 0 > s["gain"]["model"]["gw"]


def test_the_pretrained_model_is_compared_on_its_own_days(
    site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tested = pl.read_csv(site / "results/zero_shot.csv")
    days = pl.date_range(datetime(2023, 1, 1), datetime(2023, 2, 19), eager=True)
    sampled = int((days.dt.ordinal_day() % 5 == 0).sum())
    assert set(tested["region_days"]) == {sampled * len(REGIONS)}  # the design year stays out
    assert "All three averaged" not in tested["model"].to_list()
    monkeypatch.setenv("SLACKWATT_DATA", str(site / "data"))
    error = dict(report.zero_shot(2022, 2022, averaged=True).select("model", "mape").iter_rows())
    # Three unrelated errors of the same size partly cancel, more than two of them do.
    assert error["All three averaged"] < 0.9 * error[report.NAMES["ensemble"]]


def test_files_the_site_and_the_docs_need(site: Path) -> None:
    s = json.loads((site / "site/study.json").read_text())
    assert {r["ba"] for r in s["regions"]} == set(REGIONS)
    assert set(json.loads((site / "site/terms.json").read_text())) == set(REGIONS)
    hours = pl.read_parquet(site / "site/backtest.parquet")
    assert hours["day"].min().year == 2023  # held-out years only
    assert hours.null_count().sum_horizontal().item() == 0
    assert (hours["q05"] <= hours["q95"]).all()
    earlier = pl.read_parquet(site / "results" / report.EARLIER)
    assert earlier.schema == hours.schema
    assert earlier["day"].max() < hours["day"].min()
    readme = (site / "README.md").read_text()
    assert readme.startswith("top\n")
    assert readme.endswith("\nbottom\n")
    assert report.readme_block(s) in readme
    page = (site / "docs/results.md").read_text()
    for name in report.ARM_NAMES.values():
        assert name in page
    assert "nan" not in page.lower()
    limits = pl.read_csv(site / "results/sensitivity.csv")["limit"].unique()
    assert sum("tied margins" in x for x in limits) == 2
    arms = pl.read_csv(site / "results/arms.csv")
    assert dict(arms.select("arm", "gw").iter_rows())["hindsight"] == pytest.approx(
        s["arms"]["hindsight"]["gw"], abs=1e-5
    )


def test_worst_days_ignore_one_faulty_region() -> None:
    days = pl.date_range(datetime(2023, 1, 1), datetime(2023, 1, 5), eager=True)
    grids = pl.DataFrame({"ba": ["A", *list(REGIONS)[:14]]})
    df = grids.join(pl.DataFrame({"day": days}), how="cross").with_columns(
        demand=pl.lit(100.0),
        level=pl.lit(100.0),
        operator_forecast=pl.lit(70.0),
        operator_unbiased=pl.lit(101.0),
    )
    storm, meter = pl.col("day") == days[3], (pl.col("ba") == "A") & (pl.col("day") == days[1])
    miss = pl.when(meter).then(200.0).when(storm).then(85.0).otherwise(98.0)
    t = report.worst_days(df.with_columns(miss.alias("q50")), 2)
    assert t["day"][0] == "Wed 2023-01-04"
    assert t.row(0)[1:] == pytest.approx((15.0, 1.0, 15, 0, 15))
    assert t["mape"][1] == pytest.approx(2.0)


def test_the_known_limit_comes_from_earlier_years(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[datetime] = []

    def limits(demand: pl.DataFrame) -> dict[str, tuple[float, float]]:
        seen.append(demand["valid"].max())  # type: ignore[arg-type]
        return {"MISO": (1500.0, 1500.0)}

    monkeypatch.setattr(report.st, "limits", limits)
    days = pl.datetime_range(datetime(2021, 1, 1), datetime(2024, 12, 31), "1d", eager=True)
    data = [region(0.02, (2021, 2022, 2023, 2024))]
    t = report.known_limit(pl.DataFrame({"valid": days}), data, [2023, 2024])
    assert seen == [datetime(2022, 12, 31), datetime(2023, 12, 31)]
    assert set(t["year"]) == {2023, 2024}


def test_quantile_layout() -> None:
    assert len(Z) == len(QUANTILES)
