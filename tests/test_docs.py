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
    arm, acc, gain, both = s["arms"], s["accuracy"], s["gain"]["model"], s["gain"]["combined"]
    general, ours = s["zero_shot"][0]["mape"], s["zero_shot"][-1]["mape"]
    kept = [y for y in s["years"] if y["arm"] == "model_margin"]
    first, last = kept[0], kept[-1]
    newest = s["records"][str(last["year"])]
    sens = pl.read_csv(ROOT / "results/sensitivity.csv")
    trial = pl.read_csv(ROOT / "results/design_zero_shot.csv")["mape"]
    rest = s["timely"]["gain"]["model"]

    def under(arm: str, **terms: float | str) -> float:
        rows = sens.filter(pl.col("arm") == arm, **terms)
        return float(rows["share"].item())

    known = under("model_margin", limit="record so far")
    plain = next(y for y in s["years"] if (y["arm"], y["year"]) == ("model_point", last["year"]))
    text = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    for claim in (
        f"allows {arm['hindsight']['gw']:.0f} GW of flexible load on average",
        f"a day-ahead forecast leaves {arm['model_margin']['gw']:.0f}.",
        f"instead of the record of the whole period, {known:.0%} survives.",
        f"from {first['share']:.0%} in {first['year']} to {last['share']:.0%} in {last['year']}",
        f"{last['year']} set {newest} of the {sum(s['records'].values())} seasonal",
        f"the plain median forecast kept {plain['share']:.0%}.",
        f"more than chance on {acc['filed_better']} grids, and a lower one on "
        f"{acc['filed_worse']}.",
        f"Then theirs is lower on {acc['unbiased_worse']} grids and higher on "
        f"{acc['unbiased_better']}.",
        f"room for {-gain['gw']:.1f} GW more than Slackwatt does",
        f"beyond chance (95% interval {-gain['hi']:.1f} to {-gain['lo']:.1f})",
        f"the lead is {-rest['gw']:.1f} GW and could be chance "
        f"({-rest['hi']:.1f} to {-rest['lo']:.1f})",
        f"on {acc['average_better']} of 22 grids, and a higher one on {acc['average_worse']}.",
        f"The {both['gw']:.1f} GW it adds could be chance "
        f"(95% interval {both['lo']:.1f} to {both['hi']:.1f})",
        f"had {general:.1f}% average error. Slackwatt had {ours:.1f}% on the same days.",
        f"in {arm['model_margin']['commit_hours_over']:.0f} hours a year",
        f"gave up {arm['model_margin']['commit_curtailed']:.1%} of its energy",
        f"The terms allow {s['v'] * 8766:.1f} hours over the limit a year and {s['rho']:.1%} of",
        f"Adding Chronos-2 cut the error from {trial[-2]:.2f}% to {trial[-1]:.2f}% on",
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
