"""Do the tests notice when the code is wrong? Break one line at a time and see.

Each mutation is a plausible mistake. It is applied to a copy of the package, and the named test
files must then fail. A surviving mutation means a claim nobody is checking.

    uv run python scripts/mutate.py             # all of them
    uv run python scripts/mutate.py study.py    # only mistakes in this file
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).parents[1]
MUTATIONS = [
    # file, original, broken, tests that should object
    ("headroom.py", "np.clip(load - np.maximum(slack, 0.0), 0.0, None)", "np.abs(load - slack)", "headroom"),
    ("headroom.py", "drawn > np.maximum(slack, 0.0) + 1e-9", "drawn > slack + 1e-9", "headroom"),
    ("headroom.py", "(month >= 4) & (month <= 10)", "(month >= 5) & (month <= 10)", "headroom study"),
    ("features.py", '(pl.col("day") + pl.duration(days=days))', '(pl.col("day") + pl.duration(days=days - 1))', "leakage"),
    ("features.py", '(pl.col("day") + pl.duration(days=2))', '(pl.col("day") + pl.duration(days=1))', "leakage"),
    ("features.py", '(pl.col("day") - pl.duration(days=1)).alias("issue")', 'pl.col("day").alias("issue")', "leakage"),
    ("calibrate.py", "KNOWN_LAG_DAYS = 2", "KNOWN_LAG_DAYS = 0", "calibrate"),
    ("calibrate.py", "np.ceil((n + 1) * q)", "np.floor(n * q * 0.98)", "calibrate"),
    ("clean.py", "SPIKE = 0.20", "SPIKE = 0.90", "clean"),
    ("clean.py", "STUCK_HOURS = 6", "STUCK_HOURS = 60", "clean"),
    ("evaluate.py", "np.maximum(p * e, (p - 1) * e)", "np.maximum(p * e, (1 - p) * e)", "study"),
    ("evaluate.py", "np.sqrt(max(float(var), 1e-30) / n)", "np.sqrt(max(float(var), 1e-30))", "study"),
    ("study.py", "kept = [c for c in draws if c not in leave_out]", "kept = list(draws)", "study"),
    ("report.py", 'pl.col("shared_miss") < st.LATE', 'pl.col("shared_miss") > st.LATE', "report"),
    ("report.py", "files = [f for f in files if first <= int(f.stem) <= last]", "files = list(files)", "report"),
    ("study.py", "past, now = d.year < year, d.year == year", "past, now = d.year <= year, d.year == year", "study"),
    ("study.py", "diebold_mariano(daily[a].to_numpy(), daily[b].to_numpy())", "diebold_mariano(daily[b].to_numpy(), daily[a].to_numpy())", "study"),
    ("study.py", "base = unbias(forecasts).filter(valid_operator())", "base = unbias(forecasts)", "study"),
    ("study.py", '("operator", "operator_unbiased"),', '("operator", "operator_forecast"),', "report"),
    ("study.py", 'pl.col("operator_unbiased") * pl.col("q50").sign()', 'pl.col("operator_unbiased").abs()', "study"),
    ("study.py", ".pow(2).mean()", ".pow(1).mean()", "study"),
    ("study.py", "weeks[:, week[starts]]", "weeks[:, : len(starts)]", "study"),
    ("study.py", "ok = total > 0", "ok = total >= 0", "study"),
    ("study.py", "total = weeks @ np.diff(np.r_[starts, len(week)])", "total = np.full(len(weeks), len(week))", "study"),
    ("operators.py", 'pl.col("valid") + pl.duration(hours=1)', 'pl.col("valid") + pl.duration(hours=0)', "operators"),
    ("operators.py", 'pl.when(pl.col("ba").is_in(FILED_EARLY))', "pl.when(True)", "operators"),
    ("operators.py", "pl.duration(days=KNOWN_LAG_DAYS)", "pl.duration(days=1)", "operators"),
    ("operators.py", '["ba", "hour"] if hourly', '["ba"] if hourly', "operators"),
    ("operators.py", "ratio.is_between(1 / 3, 3)", "ratio.is_not_null()", "operators"),
    ("live.py", "filed = line_up(", "filed = (", "pipeline"),
    ("trial.py", "issued.timestamp() < begins", "issued.timestamp() < begins + 3600", "trial"),
    ("trial.py", 'START <= date.fromisoformat(e["target_day"]) <= END', 'START <= date.fromisoformat(e["target_day"])', "trial"),
    ("trial.py", 'agg(pl.col("mape").median())', 'agg(pl.col("mape").mean())', "trial"),
    ("trial.py", 'given_up.filter(pl.col("load") > 0).mean()', "given_up.mean()", "trial"),
    ("trial.py", 'pl.col("day").is_between(START, END)', 'pl.col("day") >= START', "trial"),
    ("trial.py", 'join(terms, on=["ba", "year"])', 'join(terms.filter(pl.col("year") == pl.col("year").max()).drop("year"), on="ba")', "trial"),
    ("study.py", "pl.mean_horizontal(\"operator_mid\", \"flat_mid\"", "pl.mean_horizontal(\"operator_mid\", \"operator_mid\"", "report"),
    ("policy.py", "limit - trigger.upper(float(margin))", "limit - trigger.upper(float(margin) / 2)", "study"),
    ("policy.py", "if best.load > 0 and not fits(", "if best.load > 0 and fits(", "study"),
    ("policy.py", "best_margin = tie(good)", "best_margin = min(good)", "study"),
    ("report.py", 'pl.col("valid") < pl.datetime(y, 1, 1)', 'pl.col("valid") < pl.datetime(y + 1, 1, 1)', "report"),
    ("ledger.py", 'if e["prev"] != prev:', "if False:", "ledger"),
    ("ledger.py", 'past[-1].stem >= day', 'past[-1].stem == day', "ledger"),
    ("live.py", "MAX_MISSING = 3", "MAX_MISSING = 12", "pipeline"),
    ("live.py", "time(0), ZoneInfo(r.tz)", "time(0), UTC", "pipeline"),
    ("live.py", '(not missing or n["before"] < enough)', "not missing", "pipeline"),
    ("live.py", "if missing or code in dark:", "if missing:", "pipeline"),
    ("live.py", 'good = pl.col("demand_flag") == "ok"', 'good = pl.col("demand").is_not_null()', "pipeline"),
    ("live.py", "if clock.monotonic() > stop:", "if False:", "pipeline"),
    ("live.py", 'set(fc.filter("calibrated")["ba"])', 'set(fc["ba"])', "pipeline"),
    ("cli.py", "typer.Exit(75)", "typer.Exit(1)", "pipeline"),
    ("cli.py", "live.MIN_REGIONS if without_late else len(REGIONS)", "live.MIN_REGIONS", "pipeline"),
    ("cli.py", "newest >= day.isoformat()", "newest > day.isoformat()", "pipeline"),
    ("cli.py", "newest >= today.isoformat()", "True", "pipeline"),
    ("cli.py", "now.hour < live.DATA_HOUR", "now.hour <= live.DATA_HOUR", "pipeline"),
    ("live.py", "issued >= datetime.combine(day, time(0), EASTERN)", "issued > datetime.combine(day, time(0), EASTERN)", "pipeline"),
    ("live.py", "attempts=3, urls=urls", "attempts=3, urls=deque(urls)", "pipeline"),
    ("ingest/mos.py", "urls.rotate()", "urls.rotate(0)", "ingest"),
    ("ingest/mos.py", "deque(URLS) if urls is None else urls", "deque(URLS)", "ingest"),
    ("ingest/eia930.py", 'if "html" in r.headers.get("content-type", ""):', "if False:", "ingest"),
    ("ingest/eia930.py", "name in names[-2:]", "name in names[-1:]", "ingest"),
    ("live.py", "MAX_REJECTED = 0.1", "MAX_REJECTED = 0.5", "pipeline"),
    ("live.py", "np.floor(limit - upper)", "np.floor(limit - g[\"q50\"].to_numpy())", "pipeline"),
    ("live.py", 'pl.when(pl.col("valid") < pl.col("midnight")).then("demand_raw")', 'pl.col("demand_raw")', "gaps"),
    ("live.py", "pl.coalesce(mw, use.then(other))", "pl.coalesce(use.then(other), mw)", "gaps"),
    ("live.py", "TRUST = 0.8", "TRUST = 0.0", "gaps"),
    ("live.py", '(same.count() >= WEEK).over("ba") & ', "", "gaps"),
    ("live.py", "mw.is_null() & other.is_not_null()", "other.is_not_null()", "gaps"),
    ("live.py", "- timedelta(days=28)", "- timedelta(days=GAP_DAYS)", "gaps"),
    ("live.py", "GAP_DAYS = 35", "GAP_DAYS = 5", "pipeline"),
    ("live.py", "except (SourceError, httpx.HTTPError) as e:", "except SourceError as e:", "pipeline"),
    ("cli.py", "live.data_day()", "live.eastern_now().date()", "pipeline"),
    ("ingest/eia930.py", '"%m/%d/%Y %H:%M:%S") - hour', '"%m/%d/%Y %H:%M:%S")', "ingest"),
    ("bundle.py", "if _sha256(folder / name) != want:", "if False:", "pipeline"),
    ("ingest/eia930.py", "- interval 1 hour as valid", "- interval 0 hour as valid", "ingest"),
    ("api.py", "round(site * d / pool, 3)", "round(min(site, d), 3)", "api"),
    ("export.py", "if e is book[-1]:", "if True:", "pipeline"),
    ("export.py", '[q[i] for q in r["raw"]]', '[q[0] for q in r["raw"]]', "pipeline"),
    ("daily.yml", "$utc -lt 1850", "$utc -lt 2350", "schedule"),
    ("daily.yml", "$utc -ge 0130", "$utc -ge 0330", "schedule"),
    ("daily.yml", '[ $code = 75 ] && [ "$LAST" != true ]', "[ $code = 75 ]", "schedule"),
    ("daily.yml", """[ -n "$(unfinished '<')" ]""", """[ -z "$(unfinished '<')" ]""", "schedule"),
    ("timer.yml", "$utc -lt 1720", "$utc -lt 1820", "schedule"),
    ("timer.yml", "$utc -ge 0400", "$utc -ge 0200", "schedule"),
    ("timer.yml", "TZ=America/New_York", "TZ=UTC", "schedule"),
    ("timer.yml", "now + 86400", "now", "schedule"),
    ("timer.yml", "curl -sfL", "curl -sf", "schedule"),
    ("timer.yml", '"$wait" -lt 60', '"$wait" -lt 0', "schedule"),
    ("timer.yml", "environment: { name: timer, deployment: false }", "environment: github-pages", "schedule"),
    ("timer.yml", "if: ${{ !cancelled() }}", "if: success()", "schedule"),
]  # fmt: skip


def place(root: Path, file: str) -> Path:
    return root / (".github/workflows" if file.endswith(".yml") else "src/slackwatt") / file


def survives(m: tuple[str, str, str, str]) -> bool:
    file, old, new, tests = m
    with tempfile.TemporaryDirectory() as tmp:
        for part in ("src", "tests", ".github"):
            shutil.copytree(ROOT / part, Path(tmp, part))
        # The tests also read the browser's fixture and the manual.
        for part in ("web/src/test/parity.json", "docs/operations.md"):
            Path(tmp, part).parent.mkdir(parents=True)
            shutil.copy(ROOT / part, Path(tmp, part))
        path = place(Path(tmp), file)
        path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
        cmd = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"]
        cmd += [f"tests/test_{t}.py" for t in tests.split()]
        env = os.environ | {"PYTHONPATH": f"{Path(tmp, 'src')}{os.pathsep}{tmp}"}
        r = subprocess.run(cmd, cwd=tmp, env=env, capture_output=True, text=True, check=False)
        if r.returncode not in (0, 1):  # 1 is "tests failed"; anything else is a broken setup
            raise RuntimeError(r.stdout + r.stderr)
        return r.returncode == 0


def main(files: list[str]) -> int:
    chosen = [m for m in MUTATIONS if not files or m[0] in files]
    for file, old, *_ in chosen:
        found = place(ROOT, file).read_text(encoding="utf-8").count(old)
        if found != 1:
            raise SystemExit(f"{file}: expected exactly one {old!r}, found {found}")
    with ThreadPoolExecutor(int(os.environ.get("JOBS", "4"))) as pool:
        # Control: with nothing broken, every one of these test files has to pass in the copy.
        names = " ".join(sorted({t for m in chosen for t in m[3].split()}))
        if not pool.submit(survives, ("ledger.py", "GENESIS", "GENESIS", names)).result():
            raise SystemExit("the tests fail in the copy even without a mutation")
        alive = list(pool.map(survives, chosen))
    for m, s in zip(chosen, alive, strict=True):
        print("SURVIVED" if s else "caught  ", m[0], "|", m[2])
    print(f"{alive.count(False)} of {len(alive)} caught")
    return int(any(alive))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
