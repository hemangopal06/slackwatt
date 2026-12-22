"""When the daily job starts, and what it does at that hour. A slip here shows up as a lost day.

GitHub runs the shell text of the workflows. These tests run the same text, with a clock that stands
still and with stand-ins for the commands, which write down what they were asked to do.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import textwrap
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from itertools import takewhile
from pathlib import Path

import pytest

pytest.importorskip("torch")  # live.py needs the `model` extra
from slackwatt import live

ROOT = Path(__file__).parents[1]
DAILY, TIMER, MANUAL = (
    (ROOT / name).read_text(encoding="utf-8")
    for name in (".github/workflows/daily.yml", ".github/workflows/timer.yml", "docs/operations.md")
)
STARTS = re.findall(r'cron: "(\d+) (\d+) \* \* \*"', DAILY)
WAIT = 120  # minutes; a setting on GitHub, which the manual gives
# Git's bash on Windows knows only the old name of the zone, and Ubuntu 26.04 only the new one.
EASTERN = "EST5EDT" if sys.platform == "win32" else "America/New_York"
START, NEXT_WAIT = (f"gh workflow run {name}.yml --ref main" for name in ("daily", "timer"))


def bash() -> str:
    """On Windows the one that came with Git: the first on the path may want a Linux to run in."""
    git = Path(shutil.which("git") or ".")
    found = [str(p / "bin/bash.exe") for p in git.parents if (p / "bin/bash.exe").exists()]
    return next(iter(found), "") or shutil.which("bash") or pytest.skip("needs bash")


def step(workflow: str, name: str) -> str:
    """The shell text of one step."""
    lines = workflow.split(f"- name: {name}\n")[1].split("run: |\n")[1].split("\n")
    margin = lines[0][: -len(lines[0].lstrip())]
    return textwrap.dedent("\n".join(takewhile(lambda line: line.startswith(margin), lines)))


def run(text: str, stand_ins: str, times: Iterable[datetime]) -> list[tuple[int, list[str]]]:
    """The exit code at each of these times, and the commands that were given."""
    clocks = " ".join(str(int(t.timestamp())) for t in times)
    script = f"""
exec 3>&1
date() {{
  case "$*" in
    +%s) echo $NOW ;;
    "-u +%H%M") command date -u -d "@$NOW" +%H%M ;;
    *) TZ=${{TZ/America\\/New_York/{EASTERN}}} command date "$@" ;;
  esac
}}
{stand_ins}
for NOW in {clocks}; do
  ( set -e
{text}
  )
  echo "exit $?"
done"""
    r = subprocess.run([bash(), "-c", script], capture_output=True, text=True, check=True)  # noqa: S603
    parts = re.split(r"^exit (\d+)\n", r.stdout, flags=re.M)
    said = [[s[2:] for s in part.split("\n") if s.startswith("> ")] for part in parts[::2]]
    return list(zip(map(int, parts[1::2]), said, strict=False))


def utc(*times: str) -> list[datetime]:
    return [datetime.fromisoformat(t).replace(tzinfo=UTC) for t in times]


def issue(times: Iterable[datetime], ends_with: int, box: str = "") -> list[tuple[int, list[str]]]:
    """The daily job's main step, when `slackwatt issue` ends with this code."""
    uv = f'uv() {{ echo "> $*" >&3; return {ends_with}; }}; LAST={box}'
    return run(step(DAILY, "Issue tomorrow's forecast"), uv, times)


def tick(times: Iterable[datetime], on_website: bool) -> list[tuple[int, list[str]]]:
    """The timer's first step. Like the real one, `curl` takes a missing page for a success without
    `-f`, and a redirect, which a website with a domain of its own would send, without `-L`."""
    stand_ins = f"""
GH_REPO=owner/name
gh() {{ echo "> gh $*" >&3; }}
curl() {{
  echo "> ${{@: -1}}" >&3
  case "$1" in -*f*L*) return {0 if on_website else 22} ;; esac
}}"""
    name = "Start the daily job if the website lacks tomorrow's forecast"
    return run(step(TIMER, name), stand_ins, times)


@pytest.mark.parametrize("month", [1, 7])
def test_every_scheduled_start_is_after_the_data_and_well_before_midnight(month: int) -> None:
    """In the East, in winter and in summer time."""
    hours = [
        datetime(2027, month, 15, int(h), int(m), tzinfo=UTC).astimezone(live.EASTERN).hour
        for m, h in STARTS
    ]
    assert len(hours) == 5
    assert hours == sorted(hours)
    assert hours[0] >= live.DATA_HOUR
    assert hours[-1] < 23


def test_the_clock_decides_whether_to_wait_for_late_regions_and_when_to_raise_the_alarm() -> None:
    waits = "run --no-sync slackwatt issue"
    leaves_out = f"{waits} --without-late"
    expected = {
        "2026-12-23T17:20": (0, [waits]),
        "2026-12-23T18:49": (0, [waits]),
        "2026-12-23T18:50": (0, [leaves_out]),
        "2026-12-24T01:29": (0, [leaves_out]),
        "2026-12-24T01:30": (75, [leaves_out]),
        "2026-12-24T04:59": (75, [leaves_out]),
    }
    times = utc(*expected)
    assert issue(times, 75) == list(expected.values())
    assert issue(times[:1], 75, box="true") == [(75, [leaves_out])]
    assert issue(times[:1], 75, box="false") == [(0, [waits])]
    for other in (0, 1):  # it worked, or it failed in a way that trying again will not mend
        assert [code for code, _ in issue(times, other)] == [other] * len(times)


def test_the_timer_starts_the_daily_job_if_a_forecast_is_due_and_not_on_the_website() -> None:
    due = utc(
        *("2026-12-23T17:20", "2026-12-24T00:30", "2026-12-24T03:59", "2026-12-31T23:00"),
        # The nights around both clock changes.
        *("2027-03-14T03:59", "2027-03-14T17:20", "2027-03-15T03:59"),
        *("2027-11-07T03:59", "2027-11-07T17:20", "2027-11-08T03:59"),
    )
    tomorrow = [t.astimezone(live.EASTERN).date() + timedelta(1) for t in due]
    pages = [f"https://owner.github.io/name/data/ledger/{d.year}/{d}.json" for d in tomorrow]
    assert tick(due, on_website=False) == [(0, [page, START]) for page in pages]
    assert tick(due, on_website=True) == [(0, [page]) for page in pages]
    too_early = utc("2026-12-24T04:00", "2026-12-24T12:00", "2026-12-24T17:19")
    assert tick(too_early, on_website=False) == [(0, [])] * 3


def test_a_day_without_a_forecast_raises_the_alarm_whenever_the_timer_ticks() -> None:
    """Both workflows together. The minute at which the timer ticks drifts from day to day."""
    window = range(17 * 60 + 20, 28 * 60, 20)  # to 04:00 the next day, in minutes
    times = [datetime(2026, 12, 23, tzinfo=UTC) + timedelta(minutes=m) for m in window]
    assert all(START in said for _, said in tick(times, on_website=False))
    alarms = {m for m, (code, _) in zip(window, issue(times, 75), strict=True) if code}
    for gap in (WAIT, WAIT + 20):  # GitHub may be slow to begin
        for first in window[: gap // 20]:
            ticks = {m for m in window if (m - first) % gap == 0}
            assert alarms & ticks
            assert all(m + gap in ticks for m in ticks - alarms)  # "A later run tries again."


@pytest.mark.parametrize(
    ("minutes", "outage", "code", "naps"),
    [(WAIT, 0, 0, 0), (WAIT, 3, 0, 3), (WAIT, 99, 1, 36), (0, 0, 1, 0)],
)
def test_the_timer_sets_its_next_wait_through_an_outage_but_never_without_a_delay(
    minutes: int, outage: int, code: int, naps: int
) -> None:
    stand_ins = f"""
GH_REPO=owner/name
sleep() {{ echo "> sleep $*" >&3; }}
gh() {{
  if [ $try -le {outage} ]; then return 1; fi
  if [ "$1" = api ]; then echo {minutes}; else echo "> gh $*" >&3; fi
}}"""
    text = step(TIMER, "Start the next wait")
    ((ended, said),) = run(text, stand_ins, utc("2026-12-23T12:00"))
    assert (ended, said) == (code, ["sleep 300"] * naps + [NEXT_WAIT] * (code == 0))


def test_every_run_of_the_timer_waits_and_sets_the_next_wait() -> None:
    """Without the first line the runs would start each other without end."""
    assert "environment: { name: timer, deployment: false }" in TIMER
    assert "concurrency: { group: timer, cancel-in-progress: false }" in TIMER
    assert "- name: Start the next wait\n        if: ${{ !cancelled() }}\n" in TIMER
    assert "uses:" not in TIMER  # its token can cancel and start runs, so no other code gets it


@pytest.mark.parametrize(
    ("young", "old", "expected"),
    [
        ("7", "", []),
        ("", "", [NEXT_WAIT]),
        ("", "5 6", ["gh run cancel 5", "gh run cancel 6", NEXT_WAIT]),
    ],
)
def test_the_daily_job_starts_the_timer_again_if_it_has_stopped(
    young: str, old: str, expected: list[str]
) -> None:
    stand_ins = f"""
gh() {{
  case "$*" in
    *"< 21600"*) echo "{young}" ;;
    *">= 21600"*) echo "{old}" ;;
    *) echo "> gh $*" >&3; return 1 ;;
  esac
}}"""  # even if GitHub refuses, the daily job has not failed
    text = step(DAILY, "Start the timer again if it has stopped")
    assert run(text, stand_ins, utc("2026-12-23T12:00")) == [(0, expected)]


@pytest.mark.skipif(not shutil.which("jq"), reason="needs jq, which GitHub's machines have")
@pytest.mark.parametrize(
    ("runs", "expected"),
    [
        ([("completed", 1)], [NEXT_WAIT]),
        ([("completed", 1), ("waiting", 7)], ["gh run cancel 2", NEXT_WAIT]),
        ([("completed", 1), ("waiting", 5)], []),
        ([("in_progress", 2), ("pending", 0)], []),
    ],
)
def test_a_run_of_the_timer_that_is_six_hours_old_is_stuck(
    runs: list[tuple[str, int]], expected: list[str]
) -> None:
    """`runs` is GitHub's list of them: state and age in hours."""
    now = datetime.now(UTC)
    rows = [
        {"databaseId": n, "status": state, "createdAt": f"{now - timedelta(hours=age):%FT%TZ}"}
        for n, (state, age) in enumerate(runs, 1)
    ]
    stand_ins = f"""
gh() {{
  case "$*" in
    "run list"*) jq -r "${{@: -1}}" <<< '{json.dumps(rows)}' ;;
    *) echo "> gh $*" >&3 ;;
  esac
}}"""
    text = step(DAILY, "Start the timer again if it has stopped")
    assert run(text, stand_ins, [now]) == [(0, expected)]


def test_the_manual_gives_the_same_times() -> None:
    starts = [f"{int(h):02}:{m}" for m, h in STARTS]
    assert [
        t for t in (*starts, "18:50", "01:30", "04:00", f"wait_timer={WAIT}") if t not in MANUAL
    ] == []
