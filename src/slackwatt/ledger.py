"""A public record of forecasts, in which an edit shows.

Each issued forecast is one JSON file holding the hash of the file before it, so changing one
past forecast breaks every later link. The chain alone cannot show that the newest entry was
changed or removed, or that everything was rebuilt. The public commits can, and they show when
each forecast was made, because their branch refuses force pushes. The owner could lift that, so
anyone relying on the record should keep a copy of a recent hash.

Entries store what was issued and never outcomes, because outcomes get revised by EIA and are
joined on afterwards.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

GENESIS = "0" * 64
Entry = dict[str, Any]


def canonical(body: Entry) -> bytes:
    """One byte string per value: sorted keys, no spaces, no NaN, ASCII only.

    Numbers are restricted to integers and strings because languages print floats differently,
    and the website re-checks these hashes in JavaScript.
    """
    _reject_floats(body)
    return json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _reject_floats(v: object) -> None:
    if isinstance(v, float):
        raise TypeError("ledger entries hold integers and strings only")
    children = v.values() if isinstance(v, dict) else v if isinstance(v, list) else ()
    for c in children:
        _reject_floats(c)


def digest(body: Entry) -> str:
    """Hash of an entry, ignoring any `hash` field it already carries."""
    return hashlib.sha256(canonical({k: v for k, v in body.items() if k != "hash"})).hexdigest()


def files(root: Path) -> list[Path]:
    return sorted(root.glob("[0-9]*/[0-9]*.json"))


def entries(root: Path) -> Iterator[Entry]:
    for p in files(root):
        yield json.loads(p.read_text(encoding="utf-8"))


def append(root: Path, body: Entry) -> Path:
    """Add the forecast for `body["target_day"]`. Refuses to replace or back-date one."""
    day = str(body["target_day"])
    past = files(root)
    if past and past[-1].stem >= day:
        raise FileExistsError(f"ledger already runs to {past[-1].stem}; will not write {day}")
    prev = json.loads(past[-1].read_text(encoding="utf-8"))["hash"] if past else GENESIS
    entry = {**body, "prev": prev}
    entry["hash"] = digest(entry)
    path = root / day[:4] / f"{day}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(canonical(entry))
    return path


def verify(root: Path) -> int:
    """Check every link; returns the number of entries or raises on the first bad one."""
    prev, n = GENESIS, 0
    for p in files(root):
        e = json.loads(p.read_text(encoding="utf-8"))
        if e["prev"] != prev:
            raise ValueError(f"{p.name}: does not follow the entry before it")
        if digest(e) != e["hash"]:
            raise ValueError(f"{p.name}: contents do not match its hash")
        if p.stem != e["target_day"]:
            raise ValueError(f"{p.name}: file name and target day disagree")
        prev, n = e["hash"], n + 1
    return n
