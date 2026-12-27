"""Bad ticks must go; real events must stay. Cases modelled on real USD/NGN problems."""

import numpy as np
import pandas as pd
import pytest

from optimiser.clean import clean_series


def managed_rate(start="2010-01-01", end="2024-12-31", seed=0, level=150.0, vol=0.002):
    """A managed currency: small daily moves, with occasional devaluations added by tests."""
    idx = pd.bdate_range(start, end)
    rng = np.random.default_rng(seed)
    return pd.Series(level * np.exp(np.cumsum(rng.normal(0, vol, len(idx)))), index=idx)


def removed(s, kind="fx"):
    _, log = clean_series(s, "X", kind, {})
    return set(log["date"].dt.strftime("%Y-%m-%d"))


def test_decimal_error_one_day_is_removed():
    s = managed_rate()
    s.loc["2016-07-12"] /= 100  # 1.97 instead of 197
    assert removed(s) == {"2016-07-12"}


def test_decimal_error_two_days_is_removed():
    s = managed_rate()
    s.loc["2011-01-25":"2011-01-26"] /= 100
    assert removed(s) == {"2011-01-25", "2011-01-26"}


def test_multi_day_bad_plateau_is_removed():
    s = managed_rate()
    s.loc["2019-06-05":"2019-06-11"] *= 0.86  # -14% for 5 days, then back
    assert removed(s) == {f"2019-06-{d:02d}" for d in (5, 6, 7, 10, 11)}


def test_real_devaluation_is_kept():
    s = managed_rate()
    s.loc["2023-06-14":] *= 1.40  # level shift that stays
    s.loc["2024-01-30":] *= 1.33
    assert removed(s) == set()


def test_chf_floor_removal_is_kept():
    s = managed_rate(level=1.2, vol=0.004)
    s.loc["2015-01-15":] *= 0.84  # SNB drops the floor: -16% and stays
    assert removed(s) == set()


def test_spike_inside_pegged_period_is_removed():
    idx = pd.bdate_range("2015-01-01", "2016-12-31")
    s = pd.Series(197.0, index=idx)  # peg: no movement at all
    s.loc["2015-07-29"] = 1.0  # the -99.5% / +19780% pair in the real data
    assert removed(s) == {"2015-07-29"}


def test_non_positive_is_removed():
    s = managed_rate()
    s.iloc[500] = 0.0
    assert len(removed(s)) == 1


def test_clean_values_are_null_not_guessed():
    s = managed_rate()
    s.loc["2016-07-12"] /= 100
    clean, log = clean_series(s, "USDNGN", "fx", {})
    assert np.isnan(clean.loc["2016-07-12"])
    assert len(clean) == len(s)  # same dates, bad value emptied
    row = log.iloc[0]
    assert row.raw_value == pytest.approx(s.loc["2016-07-12"])
    assert row.deviation == pytest.approx(-0.99, abs=0.005)


def test_normal_equity_volatility_untouched():
    s = managed_rate(level=100, vol=0.015)  # ~24% annual vol, like a stock index
    assert removed(s, kind="price") == set()
