"""From forecasts to instructions: how much a flexible load may draw tomorrow.

The rule is one line. Each hour the load may use the slack left under a pessimistic demand
forecast, U = median + margin * (q95 - median). The margin is the only free parameter, and it is
chosen on past forecasts to give the most headroom while keeping the exceedance standard. That is
conformal risk control with "the limit was exceeded" as the loss.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from slackwatt.headroom import Headroom, fits, headroom

F64 = npt.NDArray[np.float64]
Tie = Callable[[list[float]], float] | None

RHO = 0.005  # curtailment budget: 0.5% of the load's annual energy
V = 1e-3  # exceedance standard: about nine hours a year
MARGINS: F64 = np.round(np.concatenate([np.arange(0, 3, 0.1), np.arange(3, 8.01, 0.25)]), 2)


@dataclass(frozen=True, slots=True)
class Trigger:
    """A demand forecast for each hour and the scale its safety margin is measured in."""

    center: F64
    scale: F64

    def upper(self, margin: float) -> F64:
        return self.center + margin * self.scale

    def take(self, mask: npt.NDArray[np.bool_]) -> Trigger:
        return Trigger(self.center[mask], self.scale[mask])


def standard_with_correction(v: float, n: int) -> float:
    """Conformal risk control: demand (n * risk + 1) / (n + 1) <= v rather than risk <= v."""
    return max((v * (n + 1) - 1) / n, 0.0)


def choose_margin(
    trigger: Trigger,
    limit: F64,
    demand: F64,
    rho: float = RHO,
    v: float = V,
    tie: Tie = None,
) -> tuple[float, Headroom]:
    """The margin that would have allowed the most load over this history.

    Often several margins allow the same load, because one and the same hour limits them all. The
    search is precise to 1 MW and lets smaller differences decide between them. With `tie` (min or
    max) it takes the smallest or the largest margin within 1 MW of the best instead.
    """
    slack = limit - demand
    strict = standard_with_correction(v, len(demand))

    def called(margin: float) -> F64:
        return limit - trigger.upper(float(margin))

    best_margin, best = float(MARGINS[-1]), Headroom(0.0, 0.0, 0.0, 0.0)
    for m in MARGINS:
        # Both rates only rise with the load, so a margin that fails at the best load so far
        # cannot beat it. Skipping those changes no result and saves most of the work.
        if best.load > 0 and not fits(best.load, slack, called(m), rho, strict):
            continue
        h = headroom(slack, rho, called(m), strict, tol=1.0)
        if h.load > best.load:
            best_margin, best = float(m), h
    if tie and best.load > 1:
        good = [float(m) for m in MARGINS if fits(best.load - 1, slack, called(m), rho, strict)]
        best_margin = tie(good)
        best = headroom(slack, rho, called(best_margin), strict, tol=1.0)
    return best_margin, best
