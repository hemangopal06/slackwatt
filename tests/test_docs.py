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
