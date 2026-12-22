"""Writes the fixture that keeps the browser's solver and ledger equal to Python's."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import numpy as np

from slackwatt.headroom import headroom
from slackwatt.ledger import append, entries

OUT = Path(__file__).parents[1] / "web/src/test/parity.json"


def cases() -> list[dict[str, object]]:
    rng = np.random.default_rng(11)
    out = []
    for rho, v in [(0.0025, 0.0), (0.005, 0.001), (0.01, 0.002), (0.05, 0.02), (0.2, 0.1)]:
        slack = np.round(rng.gamma(4, 900, 600) - 400)
        called = np.round(slack + rng.normal(-300, 250, 600))
        for told in (None, called):
            h = headroom(slack, rho, told, v)
            out.append(
                {
                    "slack": slack.astype(int).tolist(),
                    "called": None if told is None else told.astype(int).tolist(),
                    "rho": rho,
                    "v": v,
                    "want": [h.load, h.curtailed, h.exceeded, h.hours_called],
                }
            )
    return out


def ledger() -> list[dict[str, object]]:
    with tempfile.TemporaryDirectory() as tmp:
        for day, x in (("2026-12-31", 5), ("2027-01-01", -7)):
            append(Path(tmp), {"target_day": day, "b": {"z": [1, x], "a": 'x"y/\\z'}, "A": None})
        return list(entries(Path(tmp)))


def render() -> str:
    return json.dumps({"headroom": cases(), "ledger": ledger()}) + "\n"


if __name__ == "__main__":
    OUT.write_text(render(), encoding="utf-8", newline="\n")
