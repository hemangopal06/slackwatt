"""The deployable model: two forecasters, the terms offered to loads, and calibration history.

A bundle is a folder with a manifest of SHA-256 sums. The live job refuses a bundle whose files
do not match, and each ledger entry names the bundle that produced it.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from slackwatt.live import Terms, load_terms
from slackwatt.models import F32, Boosted
from slackwatt.neural import Neural

MANIFEST = "manifest.json"


class Ensemble:
    """Equal-weight quantile average of the boosted trees and the neural network."""

    def __init__(self, boosted: Boosted, neural: Neural) -> None:
        self.members = (boosted, neural)

    def fit(self, train: pl.DataFrame) -> None:
        for m in self.members:
            m.fit(train)

    def predict(self, x: pl.DataFrame) -> F32:
        out: F32 = np.mean([m.predict(x) for m in self.members], axis=0).astype(np.float32)
        return out


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(
    folder: Path, model: Ensemble, terms: dict[str, Terms], history: pl.DataFrame, trained_to: str
) -> str:
    """Write a bundle and return its id."""
    boosted, neural = model.members
    assert isinstance(boosted, Boosted)
    assert isinstance(neural, Neural)
    folder.mkdir(parents=True, exist_ok=True)
    boosted.save(folder / "boosted")
    neural.save(folder / "neural.pt")
    body = {k: asdict(v) for k, v in terms.items()}
    (folder / "terms.json").write_text(json.dumps(body, indent=1), encoding="utf-8")
    history.write_parquet(folder / "history.parquet", compression="zstd")
    files = sorted(p for p in folder.rglob("*") if p.is_file() and p.name != MANIFEST)
    sums = {p.relative_to(folder).as_posix(): _sha256(p) for p in files}
    ident = f"{trained_to}-{hashlib.sha256(json.dumps(sums).encode()).hexdigest()[:10]}"
    manifest = {"id": ident, "trained_to": trained_to, "files": sums}
    (folder / MANIFEST).write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return ident


def load(folder: Path) -> tuple[Ensemble, dict[str, Terms], pl.DataFrame, str]:
    """Read a bundle, checking every file against the manifest first."""
    manifest: dict[str, Any] = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    for name, want in manifest["files"].items():
        if _sha256(folder / name) != want:
            raise ValueError(f"model bundle: {name} does not match its manifest")
    model = Ensemble(Boosted.load(folder / "boosted"), Neural.load(folder / "neural.pt"))
    history = pl.read_parquet(folder / "history.parquet")
    return model, load_terms(folder / "terms.json"), history, manifest["id"]
