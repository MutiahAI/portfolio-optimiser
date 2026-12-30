"""Kupiec, Christoffersen and the rolling backtest."""

import numpy as np
import pandas as pd
import pytest

from optimiser.risk.backtest import christoffersen, kupiec, rolling_var, summarise_backtest
from optimiser.risk.var import LEVELS, METHODS, compute_var


def series(n=400, seed=3):
    r = np.random.default_rng(seed).normal(0, 0.01, n)
    return pd.Series(r, index=pd.bdate_range("2020-01-01", periods=n))


@pytest.mark.parametrize(
    "x,t,p,lr,pval",
    [
        (0, 250, 0.01, 5.0252, 0.025),
        (5, 250, 0.01, 1.9568, 0.1619),
        (10, 250, 0.01, 12.9555, 0.0003),
        (20, 250, 0.05, 4.0395, 0.0444),
    ],
)
def test_kupiec_known_values(x, t, p, lr, pval):
    assert kupiec(x, t, p) == pytest.approx((lr, pval), abs=1e-4)


def test_kupiec_edges():
    assert kupiec(10, 200, 0.05)[0] == pytest.approx(0, abs=1e-9)  # exactly as expected
    assert np.isfinite(kupiec(250, 250, 0.01)[0])  # every day a breach


def test_christoffersen_hand_calc():
    # 0 0 1 1 0 0 0 1 0 0: pairs n00=4, n01=2, n10=2, n11=1, so both rates are exactly 1/3
    lr, p = christoffersen([0, 0, 1, 1, 0, 0, 0, 1, 0, 0])
    assert lr == pytest.approx(0, abs=1e-9)
    assert p == pytest.approx(1)


def test_christoffersen_rejects_clustered_breaches():
    clustered, spread = np.zeros(500, bool), np.zeros(500, bool)
    clustered[100:125] = True
    spread[::20] = True
    assert christoffersen(clustered)[1] < 0.001
    assert christoffersen(spread)[1] > 0.05
    assert np.isnan(christoffersen(np.zeros(100, bool))[1])


def test_forecast_equals_var_of_the_window_before():
    r = series()
    f = rolling_var(r, window=250)
    assert len(f) == len(r) - 250
    for i in (0, 70, len(f) - 1):
        past = r.iloc[i : i + 250]
        assert past.index.max() < f.index[i]
        for m in METHODS:
            for lv in LEVELS:
                got = f[f"{m}_{lv * 100:g}"].iloc[i]
                assert got == pytest.approx(compute_var(past, m, lv).var, abs=1e-12)


def test_no_look_ahead():
    """Changing day t's return must not change the VaR for day t or any earlier day."""
    r = series()
    changed = r.copy()
    changed.iloc[300] = -0.50
    a, b = rolling_var(r, 250), rolling_var(changed, 250)
    cols = [c for c in a.columns if c != "return"]
    pd.testing.assert_frame_equal(a[cols].loc[: r.index[300]], b[cols].loc[: r.index[300]])
    assert not np.allclose(a["parametric_95"].iloc[51:], b["parametric_95"].iloc[51:])


def test_correct_model_passes_and_too_low_var_fails():
    f = rolling_var(series(n=3000), 500)
    ok = summarise_backtest(f).set_index(["method", "level"])
    assert ok.loc[("parametric", 0.95), "kupiec"] == "pass"
    f["parametric_95"] /= 2
    bad = summarise_backtest(f).set_index(["method", "level"])
    assert bad.loc[("parametric", 0.95), "kupiec"] == "FAIL"


def test_too_little_history_gives_clear_error():
    with pytest.raises(ValueError, match="more than 500"):
        rolling_var(series(n=400), 500)
