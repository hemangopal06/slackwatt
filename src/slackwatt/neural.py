"""A small neural quantile forecaster, as a structurally different second opinion."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import numpy.typing as npt
import polars as pl
import torch
from torch import nn

from slackwatt.features import FEATURES
from slackwatt.models import CATEGORICAL, F32, QUANTILES, target
from slackwatt.regions import REGIONS

NUMERIC = tuple(f for f in FEATURES if f not in (*CATEGORICAL, "hour", "dow"))


class _Net(nn.Module):
    """Residual MLP with embeddings. Outputs the median and positive gaps, so quantiles
    cannot cross by construction."""

    def __init__(self, width: int = 256) -> None:
        super().__init__()
        self.region = nn.Embedding(len(REGIONS), 16)
        self.hour = nn.Embedding(24 * len(REGIONS), 12)
        self.dow = nn.Embedding(8, 4)
        self.holiday = nn.Embedding(12, 6)
        self.inp = nn.Linear(2 * len(NUMERIC) + 16 + 12 + 4 + 18, width)
        self.blocks = nn.ModuleList(
            nn.Sequential(
                nn.LayerNorm(width), nn.Linear(width, width), nn.GELU(), nn.Dropout(0.1),
                nn.Linear(width, width),
            )
            for _ in range(3)
        )  # fmt: skip
        self.out = nn.Linear(width, len(QUANTILES))

    def forward(self, num: torch.Tensor, cat: torch.Tensor) -> torch.Tensor:
        ba, hour, dow = cat[:, 0], cat[:, 1], cat[:, 2]
        h = self.inp(
            torch.cat(
                [num, self.region(ba), self.hour(ba * 24 + hour), self.dow(dow),
                 self.holiday(cat[:, 3:]).flatten(1)], dim=1,
            )
        )  # fmt: skip
        for b in self.blocks:
            h = h + b(h)
        z = self.out(h)
        m = QUANTILES.index(0.5)
        gap = nn.functional.softplus(z - 4)
        up = z[:, [m]] + gap[:, m + 1 :].cumsum(1)
        down = z[:, [m]] - gap[:, :m].flip(1).cumsum(1).flip(1)
        return torch.cat([down, z[:, [m]], up], dim=1)


class Neural:
    def __init__(self, epochs: int = 6, batch: int = 4096, seed: int = 7) -> None:
        self.epochs, self.batch, self.seed = epochs, batch, seed
        self.mean: npt.NDArray[np.float32]
        self.std: npt.NDArray[np.float32]
        self.net: _Net

    def _tensors(self, x: pl.DataFrame) -> tuple[torch.Tensor, torch.Tensor]:
        n = (x.select(NUMERIC).to_numpy().astype(np.float32) - self.mean) / self.std
        missing = np.isnan(n)
        num = np.hstack([np.where(missing, 0, n).clip(-6, 6), missing]).astype(np.float32)
        cat = x.select("ba_id", "hour", "dow", "holiday", "holiday_prev", "holiday_next")
        return torch.from_numpy(num), torch.from_numpy(cat.to_numpy().astype(np.int64))

    def fit(self, train: pl.DataFrame) -> None:
        torch.manual_seed(self.seed)
        n = train.select(NUMERIC).to_numpy().astype(np.float32)
        self.mean, self.std = np.nanmean(n, axis=0), np.nanstd(n, axis=0) + 1e-6
        num, cat = self._tensors(train)
        y = torch.from_numpy(target(train))[:, None]
        q = torch.tensor(QUANTILES)
        self.net = _Net()
        with torch.no_grad():
            self.net.out.bias[QUANTILES.index(0.5)] = 1.0
        steps = self.epochs * (len(y) // self.batch + 1)
        opt = torch.optim.AdamW(self.net.parameters(), lr=2e-3, weight_decay=1e-2)
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, 2e-3, total_steps=steps, pct_start=0.15)
        self.net.train()
        for _ in range(self.epochs):
            for i in torch.split(torch.randperm(len(y)), self.batch):
                e = y[i] - self.net(num[i], cat[i])
                loss = torch.maximum(q * e, (q - 1) * e).mean()
                opt.zero_grad(set_to_none=True)
                loss.backward()  # type: ignore[no-untyped-call]
                nn.utils.clip_grad_norm_(self.net.parameters(), 1.0)
                opt.step()
                sched.step()
        self.net.eval()

    @torch.no_grad()
    def predict(self, x: pl.DataFrame) -> F32:
        num, cat = self._tensors(x)
        parts = [
            self.net(n, c)
            for n, c in zip(torch.split(num, 65536), torch.split(cat, 65536), strict=True)
        ]
        return torch.cat(parts).numpy()

    def save(self, path: Path) -> None:
        state = {
            "net": self.net.state_dict(),
            "mean": torch.from_numpy(self.mean),
            "std": torch.from_numpy(self.std),
        }
        torch.save(state, path)

    @classmethod
    def load(cls, path: Path) -> Neural:
        # weights_only: a bundle may hold tensors, never code.
        state = torch.load(path, weights_only=True)
        n = cls()
        n.mean, n.std = state["mean"].numpy(), state["std"].numpy()
        n.net = _Net()
        n.net.load_state_dict(state["net"])
        n.net.eval()
        return n
