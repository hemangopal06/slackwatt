from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
import polars as pl
import pytest

from slackwatt.clean import clean_demand

N = 24 * 60


def series(edit: dict[int, float] | None = None, scale: np.ndarray | None = None) -> pl.DataFrame:
    h = np.arange(N)
    y = 1000 + 200 * np.sin((h % 24 - 9) / 24 * 2 * np.pi) + np.sin(h * 1.7) * 5
    y = y * (scale if scale is not None else 1)
    for i, v in (edit or {}).items():
        y[i] = v
    valid = [datetime(2024, 1, 1) + timedelta(hours=int(i)) for i in h]
    return pl.DataFrame({"ba": ["PJM"] * N, "valid": valid, "demand_raw": y})


def flags(df: pl.DataFrame, at: list[int]) -> list[str]:
    return clean_demand(df)["demand_flag"].gather(at).to_list()


@pytest.mark.parametrize(
    ("edit", "at", "flag"),
    [
        ({700: 0.0}, [700], "nonpositive"),
        ({700: 9000.0}, [700], "level"),
        ({700: 1500.0}, [700], "spike"),
        ({700: 1650.0, 701: 1650.5, 702: 1600.0, 703: 1580.0}, [701, 702], "burst"),
        ({i: 1003.0 for i in range(700, 710)}, [703, 705], "stuck"),
    ],
)
def test_each_error_is_caught(edit: dict[int, float], at: list[int], flag: str) -> None:
    out = flags(series(edit), at)
    assert all(f != "ok" for f in out)
    assert flag in out


def test_clean_data_is_untouched() -> None:
    out = clean_demand(series())
    assert (out["demand_flag"] == "ok").all()
    assert out["demand"].equals(out["demand_raw"], check_names=False)


def test_a_real_heat_wave_survives() -> None:
    """Three days ramping to 35% above normal is weather, not an error."""
    bump = 1 + 0.35 * np.exp(-(((np.arange(N) - 700) / 30) ** 2))
    assert (clean_demand(series(scale=bump))["demand_flag"] == "ok").all()


def test_short_gaps_are_filled_and_long_ones_are_not() -> None:
    df = (
        series()
        .with_row_index()
        .filter(~pl.col("index").is_between(700, 701), ~pl.col("index").is_between(900, 910))
    )
    out = clean_demand(df.drop("index"))
    assert out.height == N  # the hourly grid is restored
    assert out["demand"][700:702].null_count() == 0
    assert out["demand"][900:911].null_count() == 11
