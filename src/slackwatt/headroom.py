"""How much flexible load fits under a limit, and what a forecast costs you.

A constant new load of L MW joins a system whose demand must stay under a limit. The spare
capacity in each hour is the slack, S = limit - demand. Whatever part of L does not fit must be
curtailed. Headroom is the largest L whose curtailment stays within an energy budget.

With hindsight the load curtails exactly max(0, L - S). In practice it must commit ahead of
time from a forecast, and it then breaks the limit whenever realized slack is below what it was
told. So a forecast-triggered headroom has two constraints: the energy budget `rho`, and the
share of hours `v` in which the limit may be exceeded. Definitions follow Norris et al. (2025)
for the hindsight case and Zhang (2026) for the non-anticipative one.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

Array = npt.NDArray[np.float64]


def curtailment_rate(load: float, slack: Array) -> float:
    """Share of the new load's energy curtailed when `slack` is what it is allowed to use."""
    if load <= 0:
        return 0.0
    return float(np.mean(np.clip(load - np.maximum(slack, 0.0), 0.0, None)) / load)


def exceedance_rate(load: float, called: Array, slack: Array) -> float:
    """Share of hours in which the load, following `called`, draws more than the real slack.

    Hours already over the limit without the new load only count if the load draws power then.
    """
    drawn = np.minimum(load, np.maximum(called, 0.0))
    return float(np.mean(drawn > np.maximum(slack, 0.0) + 1e-9))


def fits(load: float, slack: Array, called: Array, rho: float, v: float) -> bool:
    """Whether a load that follows `called` meets the budget `rho` and the standard `v`."""
    return curtailment_rate(load, called) <= rho and exceedance_rate(load, called, slack) <= v


@dataclass(frozen=True, slots=True)
class Headroom:
    """The largest connectable load and what it experiences."""

    load: float
    curtailed: float
    exceeded: float
    hours_called: float


def _largest(ok: object, hi: float, tol: float) -> float:
    """Largest load in [0, hi] satisfying a condition that, once broken, stays broken."""
    assert callable(ok)
    lo = 0.0
    if ok(hi):
        return hi
    while hi - lo > tol:
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if ok(mid) else (lo, mid)
    return lo


def headroom(
    slack: Array, rho: float, called: Array | None = None, v: float = 0.0, tol: float = 0.5
) -> Headroom:
    """Largest load meeting the budget `rho` and, if committing to `called`, the standard `v`.

    Both rates only rise with the load (a larger load curtails a larger share of itself, and
    exceeds the limit in a superset of hours), which is what makes bisection valid here.
    """
    slack = np.asarray(slack, dtype=np.float64)
    use = slack if called is None else np.asarray(called, dtype=np.float64)
    if use.shape != slack.shape or slack.size == 0:
        raise ValueError("slack and called must be non-empty and the same length")
    if np.isnan(slack).any() or np.isnan(use).any():
        raise ValueError("slack and called must not contain missing values")

    top = max(float(use.max()), 1.0) * 2
    load = _largest(lambda x: fits(x, slack, use, rho, v), top, tol)
    return Headroom(
        load=load,
        curtailed=curtailment_rate(load, use),
        exceeded=exceedance_rate(load, use, slack),
        hours_called=float(np.mean(use < load)) if load > 0 else 0.0,
    )


def seasonal_limit(demand: Array, month: npt.NDArray[np.integer]) -> Array:
    """Highest demand seen in each half of the year, repeated for every hour.

    April-October uses the summer peak and November-March the winter peak, as in Norris et al.
    """
    warm = (month >= 4) & (month <= 10)
    out = np.empty(demand.shape, dtype=np.float64)
    for half in (warm, ~warm):
        if half.any():
            out[half] = np.nanmax(demand[half])
    return out
