from __future__ import annotations

import json
from pathlib import Path

import pytest

from slackwatt.ledger import append, verify


@pytest.fixture
def book(tmp_path: Path) -> Path:
    for d in ("2026-12-30", "2026-12-31", "2027-01-01"):
        append(tmp_path, {"target_day": d, "regions": {"MISO": [80123, 79000]}})
    return tmp_path


def edit(path: Path, **changes: object) -> None:
    e = json.loads(path.read_text())
    path.write_text(json.dumps(e | changes, sort_keys=True, separators=(",", ":")))


def test_verifies_across_a_year_end(book: Path) -> None:
    assert verify(book) == 3


def test_editing_a_forecast_is_caught(book: Path) -> None:
    edit(book / "2026/2026-12-31.json", regions={"MISO": [80124, 79000]})
    with pytest.raises(ValueError, match="do not match its hash"):
        verify(book)


def test_editing_and_rehashing_is_caught_by_the_next_link(book: Path) -> None:
    from slackwatt.ledger import digest

    p = book / "2026/2026-12-31.json"
    edit(p, regions={"MISO": [1, 2]})
    edit(p, hash=digest(json.loads(p.read_text())))
    with pytest.raises(ValueError, match="does not follow"):
        verify(book)


def test_deleting_an_entry_is_caught(book: Path) -> None:
    (book / "2026/2026-12-31.json").unlink()
    with pytest.raises(ValueError, match="does not follow"):
        verify(book)


@pytest.mark.parametrize("day", ["2027-01-01", "2026-12-29"])
def test_refuses_to_replace_or_backdate(book: Path, day: str) -> None:
    with pytest.raises(FileExistsError):
        append(book, {"target_day": day})


def test_refuses_floats(tmp_path: Path) -> None:
    with pytest.raises(TypeError):
        append(tmp_path, {"target_day": "2027-01-01", "x": [1.5]})
