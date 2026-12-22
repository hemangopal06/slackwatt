from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.extra.numpy import arrays

from slackwatt.headroom import curtailment_rate, exceedance_rate, headroom, seasonal_limit

slacks = arrays(np.float64, st.integers(5, 200), elements=st.floats(-500, 5000))


def test_by_hand() -> None:
    # Slack 10, 10, 10, 0: a load of L <= 10 curtails L in one hour of four, i.e. 25% of itself.
    slack = np.array([10.0, 10, 10, 0])
    assert curtailment_rate(10, slack) == pytest.approx(0.25)
    assert curtailment_rate(20, slack) == pytest.approx((10 * 3 + 20) / 80)
    assert headroom(slack, 0.25, tol=1e-6).load == pytest.approx(10, abs=1e-4)
    assert headroom(slack, 0.2, tol=1e-6).load == pytest.approx(0, abs=1e-4)


def test_forecast_trigger_by_hand() -> None:
    slack = np.array([10.0, 10, 4, 10])
    told = np.array([10.0, 10, 8, 10])  # over-optimistic in the third hour
    assert exceedance_rate(4, told, slack) == 0
    assert exceedance_rate(5, told, slack) == pytest.approx(0.25)
    assert headroom(slack, 1.0, told, v=0.0, tol=1e-6).load == pytest.approx(4, abs=1e-4)


def test_negative_slack_only_counts_when_the_load_draws_power() -> None:
    slack = np.array([-5.0, 10])
    assert exceedance_rate(3, np.array([0.0, 10]), slack) == 0
    assert exceedance_rate(3, np.array([1.0, 10]), slack) == 0.5


@given(slacks, st.floats(1, 5000), st.floats(1, 5000))
def test_both_rates_rise_with_load(slack: np.ndarray, a: float, b: float) -> None:
    """Bisection is only valid because of this."""
    lo, hi = sorted((a, b))
    told = slack + np.linspace(-300, 300, len(slack))
    assert curtailment_rate(lo, slack) <= curtailment_rate(hi, slack) + 1e-9
    assert exceedance_rate(lo, told, slack) <= exceedance_rate(hi, told, slack)


@settings(max_examples=60)
@given(slacks, st.floats(0.001, 0.3), st.floats(0, 0.1), st.integers(0, 2**32 - 1))
def test_hindsight_is_an_upper_bound(slack: np.ndarray, rho: float, v: float, seed: int) -> None:
    """No trigger that never breaks the limit can beat perfect foresight."""
    told = slack + np.random.default_rng(seed).normal(0, 200, len(slack))
    best = headroom(slack, rho, tol=0.01)
    real = headroom(slack, rho, told, v=0.0, tol=0.01)
    assert real.load <= best.load + 0.02
    loose = headroom(slack, rho, told, v=v, tol=0.01)
    assert loose.load >= real.load - 0.02
    assert loose.exceeded <= v
    assert loose.curtailed <= rho + 1e-9


def test_rejects_bad_input() -> None:
    with pytest.raises(ValueError, match="missing"):
        headroom(np.array([1.0, np.nan]), 0.01)
    with pytest.raises(ValueError, match="length"):
        headroom(np.ones(3), 0.01, np.ones(2))


def test_seasonal_limit() -> None:
    demand = np.array([5.0, 9, 3, 4])
    assert seasonal_limit(demand, np.array([1, 7, 12, 4])).tolist() == [5, 9, 5, 9]
