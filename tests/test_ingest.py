from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import httpx
import pytest

from slackwatt.ingest import eia930, mos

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
