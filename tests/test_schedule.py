"""The daily job's start times. GitHub runs what the file says, so a slip shows up as a lost day."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

pytest.importorskip("torch")  # live.py needs the `model` extra
from slackwatt import live

ROOT = Path(__file__).parents[1]
WORKFLOW = (ROOT / ".github/workflows/daily.yml").read_text(encoding="utf-8")
STARTS = re.findall(r'cron: "(\d+) (\d+) \* \* \*"', WORKFLOW)


@pytest.mark.parametrize("month", [1, 7])
def test_every_start_is_after_the_data_and_well_before_midnight(month: int) -> None:
    """In the East, in winter and in summer time."""
    hours = [
        datetime(2027, month, 15, int(h), int(m), tzinfo=UTC).astimezone(live.EASTERN).hour
        for m, h in STARTS
    ]
    assert len(hours) == 5
    assert hours == sorted(hours)
    assert hours[0] >= live.DATA_HOUR
    assert hours[-1] < 23


def test_the_first_start_waits_and_the_last_raises_the_alarm() -> None:
    first, *_, last = (f"{m} {h} * * *" for m, h in STARTS)
    option, alarm, site = (
        next(line for line in WORKFLOW.splitlines() if line.strip().startswith(key))
        for key in ("OPTION:", "LAST:", "if: always() && (")
    )
    assert f"schedule != '{first}'" in option
    assert f"schedule == '{last}'" in alarm
    assert f"schedule == '{first}'" in site


def test_the_manual_gives_the_same_times() -> None:
    manual = (ROOT / "docs/operations.md").read_text(encoding="utf-8")
    assert [t for m, h in STARTS if (t := f"{int(h):02}:{m}") not in manual] == []
