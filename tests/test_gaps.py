"""EIA's daily file can lack hours, or a whole day. Its other service fills them, within limits."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

import polars as pl
import pytest

from slackwatt import live
from tests.conftest import COLUMNS, as_filed, make_demand

TODAY = date(2024, 11, 9)


@pytest.fixture(scope="module")
def everything() -> pl.DataFrame:
    return make_demand(datetime(2024, 7, 1), datetime(2024, 11, 12)).select(COLUMNS)


def test_only_gaps_are_filled_and_only_up_to_midnight(everything: pl.DataFrame) -> None:
    whole = as_filed(everything, TODAY)
    empty = (pl.col("ba") == "PJM") & (pl.col("valid") == datetime(2024, 11, 5, 12))
    absent = (pl.col("ba") == "CISO") & (pl.col("valid") >= datetime(2024, 11, 7, 8))
    file = whole.with_columns(pl.when(~empty).then("demand_raw").alias("demand_raw"))
    file = file.filter(~absent)
    # A bit higher, to see which of the two a number came from.
    service = everything.with_columns(pl.col("demand_raw", "operator_forecast") * 1.001)

    got = live.fill_gaps(file, service, TODAY)
    known = file.join(got, on=["ba", "valid"], suffix="_now")
    kept = known.filter(pl.col("demand_raw").is_not_null())
    assert kept["demand_raw"].equals(kept["demand_raw_now"], check_names=False)
    assert not kept["backup"].any()

    new = got.filter("backup").join(service, on=["ba", "valid"], suffix="_service")
    assert (new["demand_raw"] == new["demand_raw_service"]).all()
    hours = {code: g["valid"].sort().to_list() for (code,), g in new.group_by("ba")}
    assert hours.pop("PJM") == [datetime(2024, 11, 5, 12)]
    ciso = hours.pop("CISO")
    # Two days, to the end of yesterday in California. The service already knows more.
    assert (ciso[0], ciso[-1], len(ciso)) == (
        datetime(2024, 11, 7, 8),
        datetime(2024, 11, 9, 7),
        48,
    )
    assert not hours
    filed = got.filter((pl.col("ba") == "CISO") & pl.col("operator_forecast").is_not_null())
    assert filed["valid"].max() == datetime(2024, 11, 10, 7)
    assert live.from_backup(got, TODAY) == {"CISO": 48, "PJM": 1}
    assert live.from_backup(got, TODAY + timedelta(25)) == {"CISO": 48}  # 28 days back, no more


def test_without_the_service_the_file_stands_as_it_is(everything: pl.DataFrame) -> None:
    file = as_filed(everything, TODAY)
    got = live.fill_gaps(file, file.clear(), TODAY)
    assert got.drop("backup").equals(file.sort("ba", "valid"))
    assert not got["backup"].any()


@pytest.mark.parametrize("fault", ["an hour late", "other units", "too little in common"])
def test_a_service_that_disagrees_fills_nothing(
    fault: str, everything: pl.DataFrame, caplog: pytest.LogCaptureFixture
) -> None:
    file = as_filed(everything, TODAY - timedelta(1))
    service = everything
    if fault == "an hour late":
        service = service.with_columns(pl.col("valid") + timedelta(hours=1))
    elif fault == "other units":
        service = service.with_columns(pl.col("demand_raw") / 1000)
    else:
        file = file.filter(pl.col("valid") >= datetime(2024, 11, 1, 12))  # less than a week
    with caplog.at_level(logging.WARNING):
        got = live.fill_gaps(file, service, TODAY)
    assert not got["backup"].any()
    assert got.filter(pl.col("demand_raw").is_not_null()).height == file["demand_raw"].count()
    assert "disagree" in caplog.text
