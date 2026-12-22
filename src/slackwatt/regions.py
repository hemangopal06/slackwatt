"""The 22 balancing authorities studied, their clocks, and their weather stations.

Station weights are rough shares of the population each airport stands in for. They are
fixed by hand before any model was fitted and are deliberately simple: see docs/data.md.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Region:
    """One balancing authority, keyed by the code EIA uses for it."""

    code: str
    name: str
    tz: str
    group: str
    stations: dict[str, float]
    lat: float
    lon: float


def _r(
    code: str, name: str, tz: str, group: str, lat: float, lon: float, **stations: float
) -> Region:
    total = sum(stations.values())
    return Region(code, name, tz, group, {k: v / total for k, v in stations.items()}, lat, lon)


_E, _C, _M, _P = "America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles"

REGIONS: dict[str, Region] = {
    r.code: r
    for r in (
        _r(
            "PJM",
            "PJM Interconnection",
            _E,
            "RTO/ISO",
            39.9,
            -78.9,
            KORD=9,
            KPHL=6,
            KEWR=9,
            KDCA=9,
            KCMH=6,
            KPIT=4,
            KRIC=5,
        ),
        _r(
            "MISO",
            "Midcontinent ISO",
            _E,
            "RTO/ISO",
            42.4,
            -91.3,
            KMSP=6,
            KDTW=9,
            KIND=6,
            KSTL=6,
            KMSY=5,
            KLIT=3,
        ),
        _r("ERCO", "ERCOT", _C, "RTO/ISO", 30.9, -98.3, KDFW=8, KIAH=7, KSAT=3, KAUS=3),
        _r(
            "SWPP",
            "Southwest Power Pool",
            _C,
            "RTO/ISO",
            38.6,
            -98.6,
            KOKC=5,
            KMCI=5,
            KOMA=4,
            KLBB=2,
        ),
        _r(
            "CISO",
            "California ISO",
            _P,
            "RTO/ISO",
            36.5,
            -119.6,
            KLAX=8,
            KONT=7,
            KSAC=4,
            KSJC=6,
            KFAT=4,
        ),
        _r("NYIS", "New York ISO", _E, "RTO/ISO", 42.8, -75.5, KLGA=12, KALB=3, KBUF=4),
        _r("ISNE", "ISO New England", _E, "RTO/ISO", 43.6, -71.7, KBOS=8, KBDL=5, KMHT=2),
        _r("SOCO", "Southern Company", _C, "Southeast", 32.7, -85.3, KATL=7, KBHM=4),
        _r(
            "TVA",
            "Tennessee Valley Authority",
            _C,
            "Southeast",
            35.6,
            -86.7,
            KBNA=4,
            KMEM=3,
            KTYS=3,
        ),
        _r("FPL", "Florida Power & Light", _E, "Southeast", 26.6, -80.8, KMIA=7, KPBI=4),
        _r("DUK", "Duke Energy Carolinas", _E, "Southeast", 35.5, -81.5, KCLT=6, KGSO=4),
        _r("CPLE", "Duke Energy Progress East", _E, "Southeast", 35.3, -78.3, KRDU=1),
        _r("FPC", "Duke Energy Florida", _E, "Southeast", 28.6, -82.1, KTPA=5, KMCO=5),
        _r("SC", "Santee Cooper", _E, "Southeast", 33.5, -79.6, KMYR=1, KCHS=1),
        _r("SCEG", "Dominion Energy South Carolina", _E, "Southeast", 33.9, -81.0, KCAE=1, KCHS=1),
        _r(
            "BPAT",
            "Bonneville Power Administration",
            _P,
            "West",
            45.9,
            -120.6,
            KPDX=3,
            KSEA=4,
            KGEG=3,
        ),
        _r("PACE", "PacifiCorp East", _M, "West", 41.1, -111.2, KSLC=1),
        _r("PACW", "PacifiCorp West", _P, "West", 43.4, -122.6, KPDX=3, KMFR=3, KYKM=3),
        _r("PGE", "Portland General Electric", _P, "West", 45.3, -122.9, KPDX=4, KSLE=1),
        _r("PSCO", "Public Service Co. of Colorado", _M, "West", 39.7, -104.9, KDEN=1),
        _r("AZPS", "Arizona Public Service", "America/Phoenix", "West", 34.3, -112.4, KPHX=1),
        _r("SRP", "Salt River Project", "America/Phoenix", "West", 33.3, -111.4, KPHX=1),
    )
}

STATIONS: tuple[str, ...] = tuple(sorted({s for r in REGIONS.values() for s in r.stations}))
