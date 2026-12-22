"""Published numbers must come from the study, not from memory."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
from pathlib import Path

import polars as pl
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


def test_docs_avoid_what_github_cannot_draw() -> None:
    """Both of these left an error box on a published page."""
    for path in (ROOT / "README.md", *(ROOT / "docs").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        assert "\\operatorname" not in text, f"{path.name}: GitHub does not allow this command"
        for chart in re.findall(r"```mermaid\ngantt\n(.*?)```", text, re.DOTALL):
            for line in chart.splitlines():
                # Mermaid ends a label at its first colon, so a clock time in it breaks the chart.
                assert not re.search(r"\d:\d", line.split(" :")[0]), f"{path.name}: {line}"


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
    newest = s["records"][str(last["year"])]
    sens = pl.read_csv(ROOT / "results/sensitivity.csv")

    def under(arm: str, **terms: float | str) -> float:
        rows = sens.filter(pl.col("arm") == arm, **terms)
        return float(rows["share"].item())

    known = under("model_margin", limit="record so far")
    strict = [under(a, v=1e-4) for a in ("operator_margin", "model_margin")]
    plain = next(y for y in s["years"] if (y["arm"], y["year"]) == ("model_point", last["year"]))
    text = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    for claim in (
        f"allows {arm['hindsight']['gw']:.0f} GW of flexible load on average",
        f"a day-ahead forecast leaves {arm['model_margin']['gw']:.0f}.",
        f"instead of the record of the whole period, {known:.0%} survives.",
        f"keep more: {strict[0]:.0%} against {strict[1]:.0%}.",
        f"from {first['share']:.0%} in {first['year']} to {last['share']:.0%} in {last['year']}",
        f"{last['year']} set {newest} of the {sum(s['records'].values())} seasonal",
        f"the plain median forecast kept {plain['share']:.0%}.",
        f"by more than chance on {acc['better']} grids, and higher on {acc['worse']}.",
        f"and it is {both['model_better']} and {both['model_worse']}.",
        f"The {gain['gw']:.1f} GW it gained",
        f"(95% interval {gain['lo']:.1f} to {gain['hi']:.1f})",
        f"on {both['combined_better']} of 22 grids, and higher on {both['combined_worse']}.",
        f"had {general:.1f}% average error. Slackwatt had {ours:.1f}% on the same days.",
        f"in {arm['model_margin']['commit_hours_over']:.0f} hours a year",
        f"gave up {arm['model_margin']['commit_curtailed']:.1%} of its energy",
        f"The terms allow {s['v'] * 8766:.1f} hours over the limit a year and {s['rho']:.1%} of",
    ):
        assert claim in text, claim


@pytest.mark.skipif(not STUDY.exists(), reason="the study has not been run")
def test_recheck_passes_and_can_fail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = importlib.util.spec_from_file_location("recheck", ROOT / "scripts/recheck.py")
    assert spec is not None
    assert spec.loader is not None
    recheck = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(recheck)
    for name in ("study.json", "backtest.parquet"):
        shutil.copy(STUDY.parent / name, tmp_path)
    monkeypatch.setattr(recheck, "DATA", tmp_path)
    monkeypatch.setattr(recheck, "RESULTS", ROOT / "results")
    assert recheck.main() == 0

    study = json.loads(STUDY.read_text(encoding="utf-8"))
    study["arms"]["model_margin"]["gw"] += 0.1
    (tmp_path / "study.json").write_text(json.dumps(study))
    assert recheck.main() == 1
