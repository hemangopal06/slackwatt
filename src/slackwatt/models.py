"""Forecasters. Each one learns demand divided by `level` and returns one column per quantile."""

from __future__ import annotations

import os
from pathlib import Path
from typing import ClassVar, Protocol

import lightgbm as lgb
import numpy as np
import numpy.typing as npt
import polars as pl

from slackwatt.features import FEATURES
from slackwatt.regions import REGIONS

F32 = npt.NDArray[np.float32]

QUANTILES: tuple[float, ...] = (0.01, 0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95, 0.99)
MEDIAN = QUANTILES.index(0.50)
CATEGORICAL = ("ba_id", "holiday", "holiday_prev", "holiday_next")


class Forecaster(Protocol):
    """Fit on past rows, predict (rows, quantiles) of demand / level."""

    def fit(self, train: pl.DataFrame) -> None: ...
    def predict(self, x: pl.DataFrame) -> F32: ...


def target(df: pl.DataFrame) -> F32:
    return (df["demand"] / df["level"]).to_numpy().astype(np.float32)


def usable(df: pl.DataFrame) -> pl.DataFrame:
    """Rows a model can train on."""
    return df.filter(pl.col("demand").is_not_null(), pl.col("level") > 0)


class Boosted:
    """One gradient-boosted tree ensemble per quantile, shared by all regions."""

    PARAMS: ClassVar[dict[str, object]] = {
        "objective": "quantile",
        "learning_rate": 0.06,
        "num_leaves": 63,
        "min_data_in_leaf": 200,
        "feature_fraction": 0.7,
        "bagging_fraction": 0.7,
        "bagging_freq": 1,
        "max_bin": 127,
        "cat_smooth": 50,
        "verbosity": -1,
        "seed": 7,
    }

    def __init__(
        self,
        rounds: int = 500,
        threads: int | None = None,
        features: tuple[str, ...] = FEATURES,
    ) -> None:
        self.rounds = rounds
        self.features = features
        self.threads = threads or os.cpu_count() or 1
        self.boosters: list[lgb.Booster] = []

    def fit(self, train: pl.DataFrame) -> None:
        x = train.select(self.features).to_numpy().astype(np.float32)
        data = lgb.Dataset(
            x,
            target(train),
            feature_name=list(self.features),
            categorical_feature=list(CATEGORICAL),
            free_raw_data=False,
            params={"max_bin": self.PARAMS["max_bin"], "verbosity": -1},
        )
        self.boosters = [
            lgb.train(self.PARAMS | {"alpha": q, "num_threads": self.threads}, data, self.rounds)
            for q in QUANTILES
        ]

    def predict(self, x: pl.DataFrame) -> F32:
        m = x.select(self.features).to_numpy().astype(np.float32)
        out = np.column_stack([b.predict(m, num_threads=self.threads) for b in self.boosters])
        return np.sort(out, axis=1).astype(np.float32)  # quantiles may not cross

    def save(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        for q, b in zip(QUANTILES, self.boosters, strict=True):
            b.save_model(folder / f"q{round(q * 100):02d}.txt")

    @classmethod
    def load(cls, folder: Path) -> Boosted:
        m = cls()
        m.boosters = [
            lgb.Booster(model_file=folder / f"q{round(q * 100):02d}.txt") for q in QUANTILES
        ]
        return m


class Vanilla:
    """Tao Hong's "vanilla" regression, the reference model of the GEFCom competitions.

    Demand on a cubic in temperature that varies by hour and month, plus hour-by-weekday
    effects, fitted per region. Included because it is the bar the load-forecasting
    literature uses, and because it is hard to beat by accident.
    """

    def __init__(self) -> None:
        self.coef: dict[str, npt.NDArray[np.float64]] = {}

    @staticmethod
    def _design(x: pl.DataFrame) -> npt.NDArray[np.float64]:
        hour = np.eye(24)[x["hour"].to_numpy()]
        dow = x["dow"].to_numpy() - 1
        month = np.eye(12)[x["day"].dt.month().to_numpy() - 1]
        t = x["tmp"].fill_null(60).to_numpy().astype(np.float64) / 50 - 1
        t24 = x["tmp_24"].fill_null(60).to_numpy().astype(np.float64) / 50 - 1
        poly = np.column_stack([t, t**2, t**3, t24, t24**2])
        week = np.eye(168)[x["hour"].to_numpy() + 24 * dow]
        inter = [poly[:, [j]] * block for j in range(5) for block in (hour, month)]
        return np.hstack([week, month, *inter])

    def fit(self, train: pl.DataFrame) -> None:
        for ba in REGIONS:
            part = train.filter(pl.col("ba") == ba)
            a = self._design(part)
            ridge = 1e-3 * len(a) * np.eye(a.shape[1]) / a.shape[1]
            self.coef[ba] = np.linalg.solve(a.T @ a + ridge, a.T @ target(part))

    def predict(self, x: pl.DataFrame) -> F32:
        out = np.empty(x.height, dtype=np.float32)
        codes = x["ba"].to_numpy()
        for ba, coef in self.coef.items():
            mask = codes == ba
            if mask.any():
                out[mask] = self._design(x.filter(pl.col("ba") == ba)) @ coef
        return np.repeat(out[:, None], len(QUANTILES), axis=1)
