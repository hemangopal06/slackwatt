"""Published numbers must come from the study, not from memory."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
STUDY = ROOT / "web/public/data/study.json"

pytest.importorskip("torch")  # report.py packages the model, so it needs the `model` extra
from slackwatt.report import END, START, fill, readme_block  # noqa: E402


def test_fill_replaces_only_the_block() -> None:
    text = f"before {START} old {END} after"
    assert fill(text, f"{START}new{END}") == f"before {START}new{END} after"
    with pytest.raises(ValueError, match="missing"):
        fill(f"no end {START}", "x")


@pytest.mark.skipif(not STUDY.exists(), reason="the study has not been run")
def test_readme_matches_the_study() -> None:
    study = json.loads(STUDY.read_text(encoding="utf-8"))
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert readme_block(study) in readme


@pytest.mark.skipif(not STUDY.exists(), reason="the study has not been run")
def test_findings_quote_the_study() -> None:
    """The conclusions are written by hand. The numbers in them have to be the study's."""
    s = json.loads(STUDY.read_text(encoding="utf-8"))
    arm, gain, acc, both = s["arms"], s["gain"], s["accuracy"], s["combination"]
    general, ours = s["zero_shot"][0]["mape"], s["zero_shot"][-1]["mape"]
    kept = [y for y in s["years"] if y["arm"] == "model_margin"]
    first, last = kept[0], kept[-1]
    text = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    for claim in (
        f"allows {arm['hindsight']['gw']:.0f} GW of flexible load on average",
        f"a day-ahead forecast leaves {arm['model_margin']['gw']:.0f}.",
        f"from {first['share']:.0%} in {first['year']} to {last['share']:.0%} in {last['year']}",
        f"set {s['records'][str(last['year'])]} of the {sum(s['records'].values())} seasonal",
        f"on {acc['better']} grids and higher on {acc['worse']}.",
        f"it is lower on {both['model_better']} and higher on {both['model_worse']}.",
        f"The {gain['gw']:.1f} GW it gained",
        f"(95% interval {gain['lo']:.1f} to {gain['hi']:.1f})",
        f"on {both['combined_better']} of 22 grids. It is worse on {both['combined_worse']}.",
        f"had {general:.1f}% average error. Slackwatt had {ours:.1f}% on the same days.",
        f"in {arm['model_margin']['commit_hours_over']:.0f} hours a year",
        f"The terms allowed {s['v'] * 8766:.0f}.",
    ):
        assert claim in text, claim
