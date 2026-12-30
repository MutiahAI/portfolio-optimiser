"""Known values and sanity checks for statistics, VaR, covariance and portfolios."""

import numpy as np
import pandas as pd
import pytest

from optimiser.risk.covariance import covariance
from optimiser.risk.portfolio import portfolio_returns
from optimiser.risk.stats import max_drawdown, moments
from optimiser.risk.var import (
    LEVELS,
    METHODS,
    compute_var,
    cornish_fisher_valid,
    cornish_fisher_var,
    cornish_fisher_z,
    historical_var,
    parametric_var,
)


def fake_returns(n=600, cols=3, seed=1):
    rng = np.random.default_rng(seed)
    names = list("ABCDEFG")[:cols]
    index = pd.bdate_range("2020-01-01", periods=n)
    return pd.DataFrame(rng.normal(0.0005, 0.01, (n, cols)), index=index, columns=names)


def test_max_drawdown_hand_calc():
    # Wealth 1.00, 1.10, 0.88, 0.924, 1.1088: worst fall is 1.10 -> 0.88
    assert max_drawdown([0.10, -0.20, 0.05, 0.20]) == pytest.approx(-0.20)


def test_max_drawdown_counts_a_loss_in_the_first_period():
    assert max_drawdown([-0.10, 0.05]) == pytest.approx(-0.10)


def test_moments_match_pandas():
    s = fake_returns()["A"]
    assert moments(s.to_numpy()) == pytest.approx((s.mean(), s.std(), s.skew(), s.kurt()))


@pytest.mark.parametrize("level,var,cvar", [(0.95, 0.06079, 0.07751), (0.99, 0.08805, 0.10161)])
def test_parametric_known_values(level, var, cvar):
    assert parametric_var(0.005, 0.04, level) == pytest.approx((var, cvar), abs=1e-5)
    # Cornish-Fisher with no skew and no excess kurtosis is the same thing
    assert cornish_fisher_var(0.005, 0.04, 0, 0, level)[:2] == pytest.approx((var, cvar), abs=1e-5)


@pytest.mark.parametrize("level,var,cvar", [(0.95, 0.06508, 0.09509), (0.99, 0.11302, 0.14440)])
def test_cornish_fisher_known_values(level, var, cvar):
    v, c, valid = cornish_fisher_var(0.005, 0.04, -0.5, 1.5, level)
    assert (v, c) == pytest.approx((var, cvar), abs=1e-5)
    assert valid


def test_historical_known_values():
    r = [-0.06, -0.04, -0.03, -0.01, 0, 0.01, 0.02, 0.03, 0.04, 0.05]
    assert historical_var(r, 0.95) == pytest.approx((0.051, 0.06))


def test_cornish_fisher_validity_limit():
    assert cornish_fisher_valid(0.0, 7.9)
    assert not cornish_fisher_valid(0.0, 8.1)
    assert not cornish_fisher_valid(np.nan, np.nan)


def test_cornish_fisher_validity_agrees_with_a_grid_check():
    grid = np.linspace(-6, 6, 4001)
    for s in np.linspace(-3, 3, 13):
        for k in np.linspace(-1, 12.1, 14):
            rising = bool((np.diff(cornish_fisher_z(grid, s, k)) > 0).all())
            assert bool(cornish_fisher_valid(s, k)) == rising, (s, k)


def test_extreme_data_is_flagged_invalid():
    r = np.append(np.random.default_rng(0).normal(0, 0.001, 500), 0.40)  # calm, then a jump
    assert not compute_var(r, "cornish_fisher", 0.99).valid


def test_historical_99_is_low_confidence_on_monthly_data():
    r = fake_returns(n=200)["A"]
    assert compute_var(r, "historical", 0.99).low_confidence
    assert not compute_var(r, "historical", 0.95).low_confidence


def test_cvar_is_at_least_var_and_99_is_at_least_95():
    r = fake_returns()["A"]
    for m in METHODS:
        lo, hi = (compute_var(r, m, lv) for lv in LEVELS)
        assert lo.valid and hi.valid
        assert lo.cvar >= lo.var and hi.cvar >= hi.var
        assert hi.var >= lo.var and hi.cvar >= lo.cvar


def test_percent_style_level_is_rejected():
    with pytest.raises(ValueError, match="level"):
        compute_var(fake_returns()["A"], "historical", 95)


@pytest.mark.parametrize("method", ["sample", "ledoit_wolf"])
def test_covariance_is_symmetric_and_positive(method):
    c = covariance(fake_returns(n=60), method)
    m = c.matrix.to_numpy()
    np.testing.assert_allclose(m, m.T, atol=1e-15)
    assert np.linalg.eigvalsh(m).min() > 0
    assert 0 <= c.shrinkage <= 1


def test_ledoit_wolf_keeps_total_variance_and_is_better_conditioned():
    r = fake_returns(n=24, cols=6)
    s, lw = covariance(r, "sample"), covariance(r, "ledoit_wolf")
    assert np.trace(lw.matrix) == pytest.approx(np.trace(s.matrix))
    assert lw.shrinkage > 0 and lw.condition_number < s.condition_number


def test_single_asset_portfolio_equals_the_asset():
    r = fake_returns()
    p = portfolio_returns({"A": 1.0, "B": 0.0, "C": 0.0}, r)
    pd.testing.assert_series_equal(p, r["A"], check_names=False)


def test_weights_are_matched_by_ticker_not_position():
    r = fake_returns()
    a = portfolio_returns({"A": 0.7, "B": 0.2, "C": 0.1}, r)
    b = portfolio_returns({"C": 0.1, "A": 0.7, "B": 0.2}, r)
    pd.testing.assert_series_equal(a, b)


@pytest.mark.parametrize("w", [{"A": 0.5, "B": 0.4, "C": 0.0}, {"A": 0.5, "B": 0.5}])
def test_bad_weights_are_rejected(w):
    with pytest.raises(ValueError, match="[Ww]eights"):
        portfolio_returns(w, fake_returns())
