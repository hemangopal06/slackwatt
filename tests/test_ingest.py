from __future__ import annotations

from collections import deque
from datetime import date, datetime
from pathlib import Path

import httpx
import polars as pl
import pytest

from slackwatt.ingest import SourceError, eia930, mos
from slackwatt.regions import REGIONS

MOS = """station,model,runtime,ftime,n_x,tmp,dpt,cld,wdr,wsp
KMSP,GFS,2026-12-20 12:00:00,2026-12-20 18:00:00,,21,14,OV,180,9
KMSP,GFS,2026-12-20 12:00:00,2026-12-20 21:00:00,,24,,FW,180,7
KMSP,GFS,2026-12-20 12:00:00,2026-12-21 00:00:00,,999,14,OV,180,9
KMSP,GFS,2026-12-20 18:00:00,2026-12-21 00:00:00,,20,14,OV,180,9
"""


def test_mos_keeps_usable_rows_from_the_runs_we_use() -> None:
    df = mos.parse(MOS)
    assert df["valid"].to_list() == [datetime(2026, 12, 20, 18), datetime(2026, 12, 20, 21)]
    assert df["tmp"].to_list() == [21, 24]
    assert df["dpt"].to_list() == [14, None]
    assert df["cld"].to_list() == pytest.approx([1.0, 0.2])


@pytest.mark.parametrize("text", ["", "station,model,runtime,ftime,n_x,tmp,dpt,cld,wdr,wsp\n"])
def test_mos_with_no_rows(text: str) -> None:
    assert mos.parse(text).is_empty()


def test_mos_paces_itself_and_waits_when_asked_to(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []
    monkeypatch.setattr(mos.time, "sleep", waits.append)
    replies = iter([httpx.Response(429), httpx.Response(200, text=MOS)])
    with httpx.Client(transport=httpx.MockTransport(lambda _: next(replies))) as client:
        df = mos.fetch(client, "KMSP", datetime(2026, 12, 20), datetime(2026, 12, 21))
    assert df.height == 2
    assert waits == [mos.PAUSE, 5, mos.PAUSE]


def test_mos_turns_to_the_other_address_and_stays_with_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mos.time, "sleep", lambda _: None)
    first, second = (httpx.URL(u).host for u in mos.URLS)
    asked = []

    def reply(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.host)
        if request.url.host == first:
            raise httpx.ConnectTimeout("no answer")
        return httpx.Response(200, text=MOS)

    urls = deque(mos.URLS)
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        for station in ("KMSP", "KATL"):
            day = datetime(2026, 12, 20)
            assert mos.fetch(client, station, day, day, urls=urls).height == 2
    assert asked == [first, second, second]


def test_mos_gives_up_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mos.time, "sleep", lambda _: None)
    down = httpx.MockTransport(lambda _: httpx.Response(503))
    with httpx.Client(transport=down) as client, pytest.raises(RuntimeError, match="KMSP"):
        mos.fetch(client, "KMSP", datetime(2026, 12, 20), datetime(2026, 12, 21))


def test_eia_hours_are_stamped_by_their_start(tmp_path: Path) -> None:
    head = (
        "Balancing Authority,UTC Time at End of Hour,Demand (MW),"
        "Demand (MW) (Adjusted),Demand Forecast (MW)\n"
    )
    f = tmp_path / "a.csv"
    f.write_text(
        head
        + 'MISO,12/20/2026 1:00:00 AM,"80,123","80,200","81,000"\n'
        + "MISO,12/20/2026 12:00:00 PM,79000,,\n"
        + "NOPE,12/20/2026 1:00:00 AM,1,1,1\n"
    )
    df = eia930.read([f])
    assert df.rows() == [
        ("MISO", datetime(2026, 12, 20, 0), 80200.0, 81000.0),
        ("MISO", datetime(2026, 12, 20, 11), 79000.0, None),
    ]


def test_half_year_files() -> None:
    got = eia930.periods(date(2025, 11, 1), date(2026, 7, 1))
    assert got == ["2025_Jul_Dec", "2026_Jan_Jun", "2026_Jul_Dec"]
    assert eia930.periods(date(2026, 6, 30), date(2026, 6, 30)) == ["2026_Jan_Jun"]


def test_a_half_year_that_eia_has_not_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EIA answers a request for a missing file with a web page and status 200."""
    missing, asked = {"2027_Jan_Jun"}, []

    def answer(request: httpx.Request) -> httpx.Response:
        name = request.url.path.split("BALANCE_")[1].removesuffix(".csv")
        asked.append(name)
        if name in missing:
            return httpx.Response(200, html="<!doctype html>")
        return httpx.Response(200, content=b"new", headers={"content-type": "text/csv"})

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **_: httpx.MockTransport(answer))
    names = eia930.periods(date(2025, 11, 20), date(2027, 1, 1))
    for n in names[:-1]:
        (tmp_path / f"EIA930_BALANCE_{n}.csv").write_text("old")
    got = eia930.download(tmp_path, names, refresh=True)
    # December's file may have been saved before December was over, so it is fetched again.
    assert asked == ["2026_Jul_Dec", "2027_Jan_Jun"]
    assert [p.read_text() for p in got] == ["old", "old", "new"]

    missing.add("2026_Jul_Dec")
    with pytest.raises(SourceError, match="2026_Jul_Dec"):
        eia930.download(tmp_path, names, refresh=True)


def series(ba: str, kind: str, ends: list[str], mw: list[float | None]) -> dict[str, object]:
    return {"RESPONDENT_ID": ba, "TYPE_ID": kind, "VALUES": {"DATES": ends, "DATA": mw}}


def serve(monkeypatch: pytest.MonkeyPatch, reply: httpx.Response) -> list[httpx.Request]:
    asked: list[httpx.Request] = []
    transport = httpx.MockTransport(lambda request: asked.append(request) or reply)
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **_: transport)
    return asked


def test_the_other_eia_source_gives_the_same_columns(monkeypatch: pytest.MonkeyPatch) -> None:
    ends = ["12/23/2026 00:00:00", "12/23/2026 01:00:00"]
    data = [
        series("PJM", "D", ends, [98_000, None]),
        series("PJM", "DF", ends, [97_000, 96_000]),
        series("TVA", "D", ends[:1], [21_000]),
    ]
    asked = serve(monkeypatch, httpx.Response(200, json=[{"data": data}]))
    df = eia930.recent(datetime(2026, 12, 22, 23), datetime(2026, 12, 23, 0))
    assert df.rows() == [
        ("PJM", datetime(2026, 12, 22, 23), 98_000.0, 97_000.0),
        ("PJM", datetime(2026, 12, 23, 0), None, 96_000.0),
        ("TVA", datetime(2026, 12, 22, 23), 21_000.0, None),
    ]
    assert df.schema == {
        "ba": pl.String,
        "valid": pl.Datetime("us"),
        **dict.fromkeys(df.columns[2:], pl.Float64),
    }
    ask = asked[0].url.params
    assert (ask["start"], ask["end"]) == ("12232026 00:00:00", "12232026 01:00:00")
    assert (ask["timezone"], ask["frequency"]) == ("UTC", "hourly")
    assert [ask[f"respondent[{i}]"] for i in range(len(REGIONS))] == list(REGIONS)


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(200, html="<!doctype html>"),
        httpx.Response(200, json={"error": "moved"}),
        httpx.Response(200, json=[{"data": [{"RESPONDENT_ID": "PJM"}]}]),
        httpx.Response(200, json=[{"data": [series("PJM", "D", ["2026-12-23T00"], [1.0])]}]),
        httpx.Response(200, json=[{"data": [series("PJM", "D", [], [1.0])]}]),
    ],
)
def test_the_other_eia_source_in_a_new_form(
    reply: httpx.Response, monkeypatch: pytest.MonkeyPatch
) -> None:
    serve(monkeypatch, reply)
    with pytest.raises(SourceError, match="changed its answers"):
        eia930.recent(datetime(2026, 12, 22), datetime(2026, 12, 23))
