"""The whole live path on a synthetic grid: train, package, forecast, record, score, export."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import polars as pl
import pytest
from typer.testing import CliRunner

from slackwatt import bundle, cli, export, ledger, live, trial
from slackwatt.backtest import QCOLS, to_frame
from slackwatt.calibrate import MIN_DAYS
from slackwatt.features import build, weather_paths
from slackwatt.ingest import SourceError, eia930, mos
from slackwatt.models import Boosted, Vanilla, usable
from slackwatt.neural import Neural
from slackwatt.regions import REGIONS, STATIONS
from tests.conftest import COLUMNS, as_filed, make_demand, make_mos

DAY = date(2024, 11, 10)
TERMS = {c: live.Terms(200.0, 1.0, 1e5, 9e4) for c in REGIONS}


@pytest.fixture(scope="module")
def packed(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, str]:
    demand = make_demand(datetime(2024, 7, 1), datetime(2024, 11, 12))
    paths = weather_paths(make_mos(datetime(2024, 7, 20), datetime(2024, 11, 12)))
    x = build(demand, paths, date(2024, 8, 20), DAY - timedelta(2))
    model = bundle.Ensemble(Boosted(rounds=8, threads=2), Neural(epochs=2))
    model.fit(usable(x))
    history = to_frame(x, model.predict(x)).select("ba", "day", "valid", *QCOLS)
    assert history["day"].n_unique() > MIN_DAYS
    out = tmp_path_factory.mktemp("bundle")
    return out, bundle.save(out, model, TERMS, history, "2024-11-08")


def test_the_whole_live_path(
    packed: tuple[Path, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, ident = packed
    model, terms, history, loaded = bundle.load(folder)
    assert loaded == ident
    demand = make_demand(datetime(2024, 7, 1), datetime(2024, 11, 12))
    known = demand.filter(pl.col("valid") < datetime(2024, 11, 9, 5))
    weather = make_mos(datetime(2024, 11, 1), datetime(2024, 11, 10))
    fc = live.forecast(model, known, weather, history, DAY)
    assert fc.height == 24 * len(REGIONS)
    assert fc["calibrated"].all()
    q = fc.select(QCOLS).to_numpy()
    assert (np.diff(q, axis=1) >= 0).all()

    issued = datetime(2024, 11, 9, 17, 20, tzinfo=UTC)
    body = live.entry(fc, terms, DAY, issued, ident, {"SRP": "faulty"})
    record = tmp_path / "record"
    ledger.append(record, body)
    (record / ".git").mkdir()
    (record / ".git/config").write_text("a token lives here")
    assert ledger.verify(record) == 1
    book = list(ledger.entries(record))

    # What calibration needs tomorrow survives the trip through the ledger, to the megawatt.
    raw = live.raw_from_ledger(book).join(fc, on=["ba", "valid"])
    gap = (raw["q50"] - raw["raw_q50"]).abs().max()
    assert isinstance(gap, float)
    assert gap <= 0.51

    s = live.score(book, demand)
    assert s.height == 24 * len(REGIONS)
    # The made-up operators are 1% off, PJM too once its hour is right.
    assert (s["operator_forecast"] / s["demand"] - 1).abs().max() == pytest.approx(0.01)
    out = tmp_path / "site"
    monkeypatch.setattr(trial, "START", DAY)
    monkeypatch.setattr(trial, "END", DAY)
    export.live(out, record, demand)
    page = json.loads((out / "live.json").read_text())
    assert page["scores"][0]["regions"] == len(REGIONS)
    # The targets are judged on the same hours as the scores by day.
    goals = page["trial"]["targets"]
    assert (page["trial"]["days"], page["trial"]["scored"]) == ([DAY.isoformat()], 1)
    for name in ("cover90", "mape"):
        assert goals[name]["now"] == pytest.approx(page["scores"][0][name])
    assert goals["over"]["now"] == pytest.approx(100 * page["scores"][0]["hours_over"] / s.height)
    # Their error repeats every day. Without it they are perfect.
    assert page["scores"][0]["operator_mape"] == pytest.approx(1.0, abs=0.01)
    assert page["scores"][0]["operator_unbiased_mape"] < 0.05
    assert len(page["issues"][0]["regions"]["PJM"]["demand"]) == 24
    assert page["issues"][0]["left_out"] == {"SRP": "faulty"}
    assert (out / "ledger/2024/2024-11-10.json").read_bytes() == ledger.files(record)[
        0
    ].read_bytes()

    assert not (out / "ledger/.git").exists()

    # One operator that publishes nonsense must not make the others look bad.
    wild = pl.when(pl.col("ba") == "FPC").then(1.8).otherwise(1.01) * pl.col("demand")
    export.live(out, record, demand.with_columns(wild.alias("operator_forecast")))
    page = json.loads((out / "live.json").read_text())
    assert page["scores"][0]["operator_mape"] == pytest.approx(1.0, abs=0.01)

    # Before anything has happened there is nothing to score, and the page must still build.
    export.live(out, record, known)
    page = json.loads((out / "live.json").read_text())
    assert page["scores"] == []
    assert "demand" not in page["issues"][0]["regions"]["PJM"]


def test_only_the_newest_forecast_shows_what_calibration_changed(tmp_path: Path) -> None:
    record, out = tmp_path / "record", tmp_path / "site"
    for day in (DAY, DAY + timedelta(1)):
        noon = datetime(day.year, day.month, day.day, 17)
        fc = pl.DataFrame(
            {"ba": "PJM", "valid": [noon, noon + timedelta(hours=1)], "extra": [0, 100]}
        )
        fc = fc.with_columns(
            *(pl.lit(500.0).alias(c) for c in QCOLS),
            *(
                pl.col("extra").add(int(c[1:])).alias(f"raw_{c}") for c in QCOLS
            ),  # raw_q05 is 5, 105
            calibrated=True,
        )
        issued = noon.replace(tzinfo=UTC) - timedelta(1)
        ledger.append(record, live.entry(fc, TERMS, day, issued, "m"))
    export.live(out, record, make_demand(datetime(2024, 10, 20), datetime(2024, 11, 9)))
    newest, older = json.loads((out / "live.json").read_text())["issues"]
    before = {"q05": [5, 105], "q50": [50, 150], "q95": [95, 195]}
    assert newest["regions"]["PJM"]["before"] == before
    assert "before" not in older["regions"]["PJM"]


def test_a_changed_bundle_is_refused(packed: tuple[Path, str], tmp_path: Path) -> None:
    folder, _ = packed
    for f in folder.rglob("*"):
        if f.is_file():
            to = tmp_path / f.relative_to(folder)
            to.parent.mkdir(parents=True, exist_ok=True)
            to.write_bytes(f.read_bytes())
    terms = tmp_path / "terms.json"
    terms.write_text(terms.read_text().replace("200.0", "900.0"))
    with pytest.raises(ValueError, match=r"terms\.json does not match"):
        bundle.load(tmp_path)


def test_draw_respects_limit_and_load() -> None:
    hours = pl.datetime_range(
        datetime(2024, 11, 10, 5), datetime(2024, 11, 10, 7), "1h", eager=True
    )
    fc = pl.DataFrame({"ba": ["PJM"] * 3, "valid": hours}).with_columns(
        *(pl.lit(100.0).alias(c) for c in QCOLS), *(pl.lit(1.0).alias(f"raw_{c}") for c in QCOLS)
    )
    fc = fc.with_columns(
        pl.Series("q50", [100.0, 100.0, 100.0]),
        pl.Series("q95", [110.0, 150.0, 400.0]),
        calibrated=True,
    )
    terms = {"PJM": live.Terms(load=60, margin=2.0, warm_limit=999, cold_limit=250.4)}
    body = live.entry(fc, terms, DAY, datetime(2024, 11, 9, 17, tzinfo=UTC), "m")
    r = body["regions"]["PJM"]
    assert r["limit"] == 250
    assert r["draw"] == [60, 50, 0]  # room for all of it, for part of it, for none
    raw = fc.with_columns(calibrated=False)
    with pytest.raises(ValueError, match="calibrate"):
        live.entry(raw, terms, DAY, datetime(2024, 11, 9, 17, tzinfo=UTC), "m")
    # A slow run can end after midnight in the East. What it made is no longer a forecast.
    assert live.entry(fc, terms, DAY, datetime(2024, 11, 10, 4, 59, 59, tzinfo=UTC), "m")
    with pytest.raises(ValueError, match="has begun"):
        live.entry(fc, terms, DAY, datetime(2024, 11, 10, 5, tzinfo=UTC), "m")


@pytest.fixture
def inputs() -> tuple[pl.DataFrame, pl.DataFrame]:
    demand = make_demand(datetime(2024, 11, 1), datetime(2024, 11, 9, 8))  # yesterday, everywhere
    return demand, make_mos(datetime(2024, 11, 5), datetime(2024, 11, 10))


def test_fresh_inputs_pass(inputs: tuple[pl.DataFrame, pl.DataFrame]) -> None:
    assert live.check_inputs(*inputs, date(2024, 11, 9), len(REGIONS)) == {}


def test_one_late_region_is_left_out(inputs: tuple[pl.DataFrame, pl.DataFrame]) -> None:
    demand, weather = inputs
    late = (pl.col("ba") == "TVA") & (pl.col("valid") > datetime(2024, 11, 8))
    assert live.check_inputs(demand.filter(~late), weather, date(2024, 11, 9)) == {"TVA": "late"}
    # The first run of the day waits for everyone.
    with pytest.raises(live.StaleInputsError, match="TVA"):
        live.check_inputs(demand.filter(~late), weather, date(2024, 11, 9), len(REGIONS))


def test_a_faulty_feed_is_left_out_without_waiting(
    inputs: tuple[pl.DataFrame, pl.DataFrame],
) -> None:
    demand, weather = inputs

    def rejected(hours: int, *codes: str) -> pl.DataFrame:
        end = datetime(2024, 11, 6)
        gap = pl.col("ba").is_in(codes) & (pl.col("valid") < end)
        gap &= pl.col("valid") >= end - timedelta(hours=hours)
        # Cleaning fills short gaps, so `demand` alone would look complete.
        flag = pl.when(gap).then(pl.lit("spike")).otherwise("demand_flag")
        return demand.with_columns(flag.alias("demand_flag"))

    today = date(2024, 11, 9)
    # A tenth of a week is 16.8 hours.
    assert live.check_inputs(rejected(16, "SRP"), weather, today, len(REGIONS)) == {}
    left = live.check_inputs(rejected(17, "SRP"), weather, today, len(REGIONS))
    assert left == {"SRP": "faulty"}
    with pytest.raises(live.StaleInputsError, match=r"AZPS \(faulty\)"):
        live.check_inputs(rejected(17, *sorted(REGIONS)[:5]), weather, today)


def test_stale_inputs_stop_the_run(inputs: tuple[pl.DataFrame, pl.DataFrame]) -> None:
    demand, weather = inputs
    with pytest.raises(live.StaleInputsError, match="weather"):
        live.check_inputs(demand, weather, date(2024, 11, 10))
    old = demand.filter(pl.col("valid") < datetime(2024, 11, 8))
    with pytest.raises(live.StaleInputsError, match="demand"):
        live.check_inputs(old, weather, date(2024, 11, 9))


def test_yesterday_ends_when_the_region_says_so(inputs: tuple[pl.DataFrame, pl.DataFrame]) -> None:
    """California's yesterday ends at 08Z. The East's data can be complete while its own is not."""
    demand, weather = inputs
    today = date(2024, 11, 9)

    def without_last(hours: int) -> pl.DataFrame:
        end = datetime(2024, 11, 9, 8) - timedelta(hours=hours)
        return demand.filter((pl.col("ba") != "CISO") | (pl.col("valid") < end))

    assert live.check_inputs(without_last(3), weather, today) == {}
    assert live.check_inputs(without_last(4), weather, today) == {"CISO": "late"}


def test_a_long_silent_region_is_not_waited_for(
    inputs: tuple[pl.DataFrame, pl.DataFrame],
) -> None:
    demand, weather = inputs
    gone = (pl.col("ba") == "SC") & (pl.col("valid") > datetime(2024, 11, 5))
    left = live.check_inputs(demand.filter(~gone), weather, date(2024, 11, 9), len(REGIONS))
    assert left == {"SC": "faulty"}


def test_a_silent_station_costs_at_most_its_own_region(
    inputs: tuple[pl.DataFrame, pl.DataFrame], monkeypatch: pytest.MonkeyPatch
) -> None:
    demand, weather = inputs
    today = date(2024, 11, 9)
    alone, one_of_many = (next(iter(REGIONS[c].stations)) for c in ("PSCO", "PJM"))
    silent = {alone, one_of_many}
    urls = []

    def fetch(_: object, station: str, *args: object, **kw: object) -> pl.DataFrame:
        urls.append(kw["urls"])
        if station in silent:
            raise SourceError(station)
        return weather.filter(pl.col("station") == station)

    monkeypatch.setattr(mos, "fetch", fetch)
    got = live.fetch_weather(today)
    assert set(STATIONS) - set(got["station"]) == silent
    assert all(u is urls[0] for u in urls)  # so they all remember which address answers
    assert live.check_inputs(demand, got, today) == {"PSCO": "late"}

    # Seven silent stations are an eighth of them all, yet every region still has enough.
    silent = {
        list(REGIONS[c].stations)[-1] for c in ("PJM", "MISO", "ERCO", "SWPP", "CISO", "BPAT")
    }
    silent.add(list(REGIONS["PJM"].stations)[-2])
    assert len(silent) == 7
    assert live.check_inputs(demand, live.fetch_weather(today), today, len(REGIONS)) == {}

    # An archive that hangs is given up on, and then nothing is issued.
    ticks = iter(range(0, 100_000, 200))
    monkeypatch.setattr(live.clock, "monotonic", lambda: next(ticks))
    few = live.fetch_weather(today)
    assert few["station"].n_unique() < 5
    with pytest.raises(live.StaleInputsError, match="weather"):
        live.check_inputs(demand, few, today)


def test_a_region_back_after_a_year_waits_for_the_next_bundle() -> None:
    fc = pl.DataFrame({"ba": list(REGIONS)}).with_columns(calibrated=pl.col("ba") != "SRP")
    kept, left = live.keep_ready(fc, {"SC": "faulty"})
    assert left == {"SC": "faulty", "SRP": "uncalibrated"}
    assert set(kept["ba"]) == set(REGIONS) - set(left)
    with pytest.raises(live.StaleInputsError, match="uncalibrated"):
        live.keep_ready(fc.with_columns(calibrated=pl.lit(False)), {})


def at(hour: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """Sets the clock to an Eastern hour of the day before DAY."""
    now = datetime(DAY.year, DAY.month, DAY.day - 1, hour, tzinfo=live.EASTERN)
    monkeypatch.setattr(live, "eastern_now", lambda: now)


def test_backup_runs_leave_out_late_regions_and_issue_a_day_once(
    packed: tuple[Path, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    demand = make_demand(datetime(2024, 7, 1), datetime(2024, 11, 9, 8))
    weather = make_mos(datetime(2024, 11, 1), datetime(2024, 11, 10))
    late = (pl.col("ba") == "CISO") & (pl.col("valid") >= datetime(2024, 11, 9, 2))
    monkeypatch.setattr(live, "fetch_demand", lambda *_: demand.filter(~late))
    monkeypatch.setattr(live, "fetch_weather", lambda _: weather)
    at(13, monkeypatch)
    args = ["issue", "--bundle", str(packed[0]), "--record", str(tmp_path)]

    first = CliRunner().invoke(cli.app, args)
    assert (first.exit_code, "demand for CISO" in first.output) == (75, True)
    assert ledger.files(tmp_path) == []

    backup = CliRunner().invoke(cli.app, [*args, "--without-late"])
    assert backup.exit_code == 0, backup.output
    (path,) = ledger.files(tmp_path)
    entry = json.loads(path.read_text(encoding="utf-8"))
    assert (path.stem, entry["left_out"]) == (DAY.isoformat(), {"CISO": "late"})
    assert entry["issued_at"] == "2024-11-09T18:00:00Z"

    issued = path.read_bytes()
    another = CliRunner().invoke(cli.app, [*args, "--without-late"])
    assert (another.exit_code, "already on record" in another.output) == (0, True)
    assert [p.read_bytes() for p in ledger.files(tmp_path)] == [issued]


def test_a_file_that_stops_a_day_short(
    packed: tuple[Path, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As on 23 December 2026, when nothing could be issued."""
    everything = make_demand(datetime(2024, 7, 1), datetime(2024, 11, 12)).select(COLUMNS)
    today = DAY - timedelta(1)
    source: dict[str, pl.DataFrame] = {}

    def recent(first: datetime, last: datetime) -> pl.DataFrame:
        if "service" not in source:
            raise httpx.ConnectError("down")
        return source["service"].filter(pl.col("valid").is_between(first, last))

    monkeypatch.setattr(eia930, "download", lambda *_, **__: [])
    monkeypatch.setattr(eia930, "read", lambda _: source["file"])
    monkeypatch.setattr(eia930, "recent", recent)
    weather = make_mos(datetime(2024, 11, 1), datetime(2024, 11, 10))
    monkeypatch.setattr(live, "fetch_weather", lambda _: weather)
    seen, forecast = [], live.forecast

    def watched(model: bundle.Ensemble, demand: pl.DataFrame, *rest: Any) -> pl.DataFrame:
        seen.append(demand.drop("backup"))
        return forecast(model, demand, *rest)

    monkeypatch.setattr(live, "forecast", watched)
    at(12, monkeypatch)

    def issue(name: str) -> tuple[int, str, list[ledger.Entry]]:
        record = tmp_path / name
        args = ["issue", "--bundle", str(packed[0]), "--record", str(record)]
        r = CliRunner().invoke(cli.app, args)
        return r.exit_code, r.output, list(ledger.entries(record))

    source["file"] = as_filed(everything, today)
    code, said, (normal,) = issue("a complete file, no service")
    assert (code, normal["left_out"], normal["backup"]) == (0, {}, {}), said

    source["file"] = as_filed(everything, today - timedelta(1))
    code, said, nothing = issue("a short file, no service")
    assert (code, "late: demand for" in said, nothing) == (75, True, [])

    source["service"] = everything
    code, said, (saved,) = issue("a short file and the service")
    assert (code, saved["backup"]) == (0, dict.fromkeys(sorted(REGIONS), 24)), said
    # The model gets the same demand to the last digit. Its forecasts can still differ a little, as
    # between any two runs: weather is averaged over stations, and the order of the sum varies.
    with_whole_file, with_service = seen
    assert with_service.equals(with_whole_file)
    assert saved["regions"].keys() == normal["regions"].keys()
    assert {k for k in normal if normal[k] != saved[k]} <= {"backup", "hash", "regions"}


@pytest.mark.parametrize(("hour", "day"), [(0, 8), (10, 8), (11, 9), (23, 9)])
def test_scores_wait_for_the_operators_corrections(
    hour: int, day: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The service shows a day at once, but operators correct it until the next morning."""
    asked = []
    monkeypatch.setattr(live, "fetch_demand", lambda _, today: asked.append(today))
    monkeypatch.setattr(export, "hours", lambda _: None)
    monkeypatch.setattr(export, "live", lambda *_: None)
    at(hour, monkeypatch)
    r = CliRunner().invoke(cli.app, ["export", "--out", str(tmp_path), "--record", str(tmp_path)])
    assert (r.exit_code, asked) == (0, [date(2024, 11, day)])


@pytest.mark.parametrize(("hour", "early"), [(0, True), (10, True), (11, False), (23, False)])
def test_a_run_that_starts_after_midnight_reports_a_missed_day(
    hour: int, early: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GitHub can start the evening's run hours late. By then the day it was for has begun."""

    def load(_: object) -> None:
        raise httpx.ConnectError("went ahead")

    monkeypatch.setattr(bundle, "load", load)
    at(hour, monkeypatch)
    args = ["issue", "--record", str(tmp_path), "--without-late"]
    r = CliRunner().invoke(cli.app, args)
    assert ("no forecast for 2024-11-09" in r.output) is early
    assert r.exit_code == 1
    assert isinstance(r.exception, SystemExit) is early

    (tmp_path / "2024").mkdir()
    (tmp_path / "2024/2024-11-09.json").touch()  # an earlier run had made it
    r = CliRunner().invoke(cli.app, args)
    assert r.exit_code == (0 if early else 1)


@pytest.mark.parametrize("option", [[], ["--without-late"]])
@pytest.mark.parametrize("error", [httpx.ConnectError("down"), SourceError("a web page")])
def test_a_source_that_is_down_is_tried_again(
    option: list[str], error: Exception, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(*_: object) -> pl.DataFrame:
        raise error

    at(13, monkeypatch)
    monkeypatch.setattr(bundle, "load", lambda _: (None, {}, pl.DataFrame(), "id"))
    monkeypatch.setattr(live, "fetch_demand", down)
    r = CliRunner().invoke(cli.app, ["issue", "--record", str(tmp_path), *option])
    assert r.exit_code == 75
    assert str(error) in r.output
    assert not list(tmp_path.iterdir())


def test_vanilla_learns_temperature() -> None:
    demand = make_demand(datetime(2024, 7, 1), datetime(2024, 11, 12))
    paths = weather_paths(make_mos(datetime(2024, 7, 20), datetime(2024, 11, 12)))
    x = build(demand, paths, date(2024, 8, 20), DAY)
    x = x.with_columns((pl.col("level") * (1 + (pl.col("tmp") - 60) / 200)).alias("demand"))
    m = Vanilla()
    m.fit(usable(x))
    p = m.predict(x)[:, 0]
    truth = (x["demand"] / x["level"]).to_numpy()
    assert float(np.mean(np.abs(p - truth))) < 0.01
