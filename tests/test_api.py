from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from fastapi.testclient import TestClient

from slackwatt import api, ledger


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    hours = [1798178400 + 3600 * i for i in range(3)]
    region = {
        "hours": hours, "q05": [70, 80, 60], "q50": [80, 95, 70], "q95": [90, 99, 80],
        "limit": 100, "load": 20, "draw": [20, 5, 20], "raw": [[0] * 9] * 3,
    }  # fmt: skip
    ledger.append(
        tmp_path / "ledger",
        {
            "target_day": "2026-12-25",
            "issued_at": "2026-12-24T17:20:00Z",
            "model": "test",
            "regions": {"MISO": region},
            "left_out": {"PJM": "faulty", "SRP": "uncalibrated"},
        },
    )
    study = {"regions": [{"ba": "MISO", "margin": 1.0}]}
    (tmp_path / "study.json").write_text(json.dumps(study))
    rng = np.random.default_rng(0)
    demand = 60 + 30 * rng.random(2000)
    pl.DataFrame({"demand": demand, "q50": demand + rng.normal(0, 2, 2000)}).with_columns(
        pl.lit("MISO").alias("ba"),
        pl.lit(True).alias("compared"),
        (pl.col("q50") + 4).alias("q95"),
        (pl.col("q50") + 1).alias("operator"),
        pl.lit(100.0).alias("limit"),
    ).write_parquet(tmp_path / "backtest.parquet")
    monkeypatch.setenv("SLACKWATT_SITE", str(tmp_path))
    api._margins.cache_clear()
    api._hours.cache_clear()
    monkeypatch.setattr(api, "_now", lambda: datetime(2026, 12, 24, 20, tzinfo=UTC))
    return TestClient(api.app)


def test_outlook_gives_a_site_its_share(client: TestClient) -> None:
    r = client.get("/v1/outlook/miso", params={"site_mw": 4}).json()
    assert [h["may_draw_mw"] for h in r["hours"]] == [4, 1, 4]
    assert [h["curtailed"] for h in r["hours"]] == [False, True, False]
    assert len(r["ledger_hash"]) == 64


def test_a_region_left_out_says_why(client: TestClient) -> None:
    r = client.get("/v1/outlook/PJM")
    assert r.json()["detail"].endswith("its demand data is faulty")
    r = client.get("/v1/outlook/SRP")
    assert r.json()["detail"].endswith("it has too little recent history")


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("/v1/outlook/NOPE", 404),
        ("/v1/outlook/PJM", 404),  # real region, absent from this forecast
        ("/v1/outlook/MISO?site_mw=21", 422),
        ("/v1/outlook/MISO?site_mw=-1", 422),
    ],
)
def test_bad_requests(client: TestClient, path: str, status: int) -> None:
    assert client.get(path).status_code == status


def test_no_forecast_yet(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SLACKWATT_SITE", str(tmp_path / "empty"))
    assert client.get("/v1/outlook/MISO").status_code == 503


def test_an_expired_forecast_is_not_served(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api, "_now", lambda: datetime(2026, 12, 27, tzinfo=UTC))
    r = client.get("/v1/outlook/MISO")
    assert r.status_code == 503
    assert "2026-12-25" in r.json()["detail"]


def test_simulate(client: TestClient) -> None:
    def run(**kw: object) -> dict[str, float]:
        r = client.post("/v1/simulate", json={"region": "MISO", "load_mw": 15} | kw)
        assert r.status_code == 200
        return r.json()

    hindsight, ours = run(trigger="hindsight"), run()
    assert hindsight["hours_over_limit_per_year"] == 0
    assert ours["energy_kept"] < hindsight["energy_kept"]
    assert ours["largest_load_mw"] <= hindsight["largest_load_mw"]
    # More caution means fewer breaches, bought with more curtailment.
    careful = run(margin=5)
    assert careful["hours_over_limit_per_year"] <= ours["hours_over_limit_per_year"]
    assert careful["energy_kept"] < ours["energy_kept"]
    bad = client.post("/v1/simulate", json={"region": "MISO", "load_mw": 0})
    assert bad.status_code == 422


def test_metrics_use_route_templates(client: TestClient) -> None:
    client.get("/v1/outlook/MISO")
    client.get("/anything/at/all")
    text = client.get("/metrics").text
    assert 'route="/v1/outlook/{region}"' in text
    assert "/anything" not in text
    assert "slackwatt_forecast_age_seconds" in text
