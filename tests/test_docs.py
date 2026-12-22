"""Published numbers must come from the study, not from memory."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType

import polars as pl
import pytest

ROOT = Path(__file__).parents[1]
STUDY = ROOT / "web/public/data/study.json"

pytest.importorskip("torch")  # report.py packages the model, so it needs the `model` extra
from slackwatt import trial  # noqa: E402
from slackwatt.report import END, START, fill, readme_block  # noqa: E402


def script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
def test_documents_quote_the_study() -> None:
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

    def under(arm: str, column: str = "share", **terms: float | str) -> float:
        rows = sens.filter(pl.col("arm") == arm, **terms)
        return float(rows[column].item())

    known = under("model_margin", limit="record so far")
    added = [
        under("combined_margin", limit=x, column="gw")
        - under("operator_margin", limit=x, column="gw")
        for x in (f"whole period, {which} of tied margins" for which in ("smallest", "largest"))
    ]
    # The words around these two depend on which side of zero they are.
    assert gain["lo"] < 0 < gain["hi"] < 0.5
    assert added[1] < 0 < added[0]
    plain = next(y for y in s["years"] if (y["arm"], y["year"]) == ("model_point", last["year"]))
    regions = pl.read_csv(ROOT / "results/regions.csv")
    cut = 1 - regions["unbiased_mape"] / regions["operator_mape"]
    assert cut.filter(cut < 0.2).max() < 0.05  # type: ignore[operator]
    by_arm = pl.read_csv(ROOT / "results/region_arms.csv").filter(ba="PJM").group_by("arm")
    pjm = dict(by_arm.agg(pl.col("load").mean() / 1e3).iter_rows())
    timely, few = s["timely"], ("no", "one", "two", "three", "four", "five", "six", "seven")
    mean = regions.select(pl.col("mape", "operator_mape", "unbiased_mape", "average_mape").mean())
    readme = (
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
        f"chance could just explain (95% interval {-gain['hi']:.1f} to {-gain['lo']:.1f})",
        f"the lead is {-rest['gw']:.1f} GW and could be chance "
        f"({-rest['hi']:.1f} to {-rest['lo']:.1f})",
        f"on {acc['average_better']} of 22 grids, and a higher one on {acc['average_worse']}.",
        f"The {both['gw']:.1f} GW it adds could be chance "
        f"(95% interval {both['lo']:.1f} to {both['hi']:.1f})",
        f"alone moves it between {added[1]:.1f} and {added[0]:.1f}",
        f"had {general:.1f}% average error. Slackwatt had {ours:.1f}% on the same days.",
        f"in {arm['model_margin']['commit_hours_over']:.0f} hours a year",
        f"gave up {arm['model_margin']['commit_curtailed']:.1%} of its energy",
        f"The terms allow {s['v'] * 8766:.1f} hours over the limit a year and {s['rho']:.1%} of",
        f"Adding Chronos-2 cut the error from {trial[-2]:.2f}% to {trial[-1]:.2f}% on",
    )
    decisions = (
        f"cuts the error of {(cut > 0.2).sum()} of the 22 by more than a fifth. "
        f"The other {few[(cut < 0.2).sum()]} hardly change.",
        f"lead of {-gain['gw']:.1f} GW rests on a few grids.** "
        f"PJM alone makes up {pjm['operator_margin'] - pjm['model_margin']:.1f} of it.",
        f"without those two it is {-rest['gw']:.1f} GW, which could be chance.",
        f"Its 95% interval is {-gain['hi']:.1f} to {-gain['lo']:.1f} GW.",
        f"so there are now {gain['reps']:,}.",
        f"would put the average {added[0]:.1f} GW ahead of the operators, and always the largest "
        f"{-added[1]:.1f} GW behind, instead of {both['gw']:.1f} ahead.",
        f"by more than chance | 8 and 6 | {acc['unbiased_better']} and {acc['unbiased_worse']} |",
        f"operators' forecasts, GW | 49.2 | {arm['operator_margin']['gw']:.1f} |",
        f"with Slackwatt's, GW | 51.4 | {arm['model_margin']['gw']:.1f} |",
        f"average of both, GW | 50.7 | {arm['combined_margin']['gw']:.1f} |",
        f"weather had {trial[0]:.2f}% error, against {trial[-2]:.2f}% for our average. "
        f"Averaging all three gave {trial[-1]:.2f}%",
    )
    methods = (
        f"better on {acc['squared_better']} regions and worse on {acc['squared_worse']} against "
        f"the corrected forecasts, instead of {acc['unbiased_better']} and "
        f"{acc['unbiased_worse']}.",
        f"{(regions['shared_miss'] >= 25).sum()} operators were off in the same direction, "
        "by at least a quarter as much.",
        f"the count against the corrected forecasts is {timely['unbiased_better']} to "
        f"{timely['unbiased_worse']},",
        f"In each of {gain['reps']:,} draws",
    )
    card = (
        f"| {acc['mape']:.2f}% | {acc['operator_mape']:.2f}% | {acc['unbiased_mape']:.2f}% "
        f"| {acc['average_mape']:.2f}% |",
        "mean over regions | " + " | ".join(f"{v:.2f}%" for v in mean.row(0)) + " |",
        f"better by more than chance | | {acc['filed_better']} of 22 "
        f"| {acc['unbiased_better']} of 22 |",
        f"worse by more than chance | | {acc['filed_worse']} of 22 "
        f"| {acc['unbiased_worse']} of 22 |",
        f"(target 90%) | {acc['cover90']:.1f}% |",
    )
    for name, claims in (
        ("README.md", readme),
        ("docs/decisions.md", decisions),
        ("docs/methods.md", methods),
        ("docs/model-card.md", card),
    ):
        text = " ".join((ROOT / name).read_text(encoding="utf-8").split())
        for claim in claims:
            assert claim in text, f"{name}: {claim}"


@pytest.mark.skipif(not STUDY.exists(), reason="the study has not been run")
def test_targets_quote_past_winters() -> None:
    winters = pl.read_csv(ROOT / "results/winters.csv")
    before, live = (winters.filter(loads=x) for x in ("set before each year", "live"))
    arms = pl.read_csv(ROOT / "results/region_arms.csv").filter(arm="model_margin")
    past = arms.group_by("year").agg(pl.col("commit_load").sum() / 1e3)["commit_load"]
    terms = json.loads((STUDY.parent / "terms.json").read_text(encoding="utf-8"))
    goal = trial.TARGETS

    def each(name: str, digits: int) -> str:
        return ", ".join(f"{x:.{digits}f}" for x in before[name]) + "%"

    text = " ".join((ROOT / "docs/decisions.md").read_text(encoding="utf-8").split())
    for claim in (
        f"| {goal['on_time'][0]:.0f} of 100 forecasts on record before their day begins |",
        f"| {goal['cover90'][0]:.0f} to {goal['cover90'][1]:.0f}% of hours with demand inside the "
        f"90% range | {each('cover90', 1)} |",
        f"| {goal['mape'][1]:.1f}% error or less on the median grid | {each('mape', 1)} |",
        f"over the limit in {goal['over'][1]:.1f}% of hours or less | {each('over', 2)} | Missed",
        f"| {goal['energy'][1]:.1f}% or less of the loads' energy given up | {each('energy', 1)} |",
        f"({sum(t['load'] for t in terms.values()) / 1e3:.0f} GW in total, against "
        f"{past.min():.0f} to {past.max():.0f})",
    ):
        assert claim in text, claim
    # The words: every winter tighter than the last, and which of the two the live loads miss.
    assert before["energy"].is_sorted()
    assert before["over"].is_sorted()
    both = (live["over"] > goal["over"][1]) & (live["energy"] > goal["energy"][1])
    assert live.filter(both)["winter"].to_list() == [2025, 2026]


@pytest.mark.skipif(not STUDY.exists(), reason="the study has not been run")
def test_recheck_passes_and_can_fail() -> None:
    recheck = script("recheck")
    study = json.loads(STUDY.read_text(encoding="utf-8"))
    ours = recheck.recompute(*recheck.load(ROOT))
    assert recheck.compare(ours, study) == 0

    study["arms"]["model_margin"]["gw"] += 0.1
    study["gain"]["model"]["hi"] -= 0.4
    study["accuracy"]["average_better"] -= 1
    study["winters"][0]["over"] += 0.02
    assert recheck.compare(ours, study) == 4
