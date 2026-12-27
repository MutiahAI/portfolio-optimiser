"""Hand-calculated checks for home-currency conversion. Work these out on paper too."""

import pandas as pd
import pytest

from optimiser.fx import convert_to_home_currency
from optimiser.returns import (
    align_fx,
    daily_returns,
    home_prices_wide,
    monthly_returns,
    to_home_prices,
)

D = pd.to_datetime


def fx_table(rows):
    """rows: {date: {ccy: units per USD}}"""
    return pd.DataFrame.from_dict(rows, orient="index").set_axis(D(list(rows)))


def test_gbp_pence_asset_for_ngn_investor_hand_calc():
    # ISF.L: 1000p -> 1100p (+10% in GBP).
    # GBP per USD 0.80 -> 0.75, NGN per USD 1500 -> 1500.
    # NGN per GBP: 1500/0.80 = 1875 -> 1500/0.75 = 2000  (+6.667%)
    # In NGN: 10 GBP * 1875 = 18,750 -> 11 GBP * 2000 = 22,000  (+17.333%)
    close = pd.Series([1000.0, 1100.0], index=D(["2024-01-02", "2024-01-03"]))
    fx = fx_table(
        {"2024-01-02": {"GBP": 0.80, "NGN": 1500.0}, "2024-01-03": {"GBP": 0.75, "NGN": 1500.0}}
    )
    p = to_home_prices(close, "GBp", fx, "NGN")
    assert p.tolist() == pytest.approx([18_750.0, 22_000.0])

    r = p.pct_change().iloc[-1]
    assert r == pytest.approx(0.173333, abs=1e-6)
    assert r == pytest.approx(
        convert_to_home_currency(0.10, 2000 / 1875 - 1)
    )  # same as the formula


def test_same_currency_is_unchanged():
    close = pd.Series([100.0, 105.0], index=D(["2024-01-02", "2024-01-03"]))
    fx = fx_table({"2024-01-02": {"NGN": 1500.0}, "2024-01-03": {"NGN": 1600.0}})
    assert to_home_prices(close, "USD", fx, "USD").tolist() == [100.0, 105.0]


def test_usd_asset_for_ngn_investor_gains_from_naira_weakness():
    # Asset flat in USD; naira weakens 1500 -> 1650 (+10% NGN per USD) => +10% in NGN.
    close = pd.Series([100.0, 100.0], index=D(["2024-01-02", "2024-01-03"]))
    fx = fx_table({"2024-01-02": {"NGN": 1500.0}, "2024-01-03": {"NGN": 1650.0}})
    p = to_home_prices(close, "USD", fx, "NGN")
    assert p.pct_change().iloc[-1] == pytest.approx(0.10)


def test_align_fx_uses_previous_rate_never_future():
    fx = pd.Series([1.0, 3.0], index=D(["2024-01-01", "2024-01-05"]))
    out = align_fx(pd.DatetimeIndex(D(["2024-01-03"])), fx)
    assert out.iloc[0] == 1.0  # Jan 3 uses Jan 1's rate, not Jan 5's


def test_align_fx_refuses_stale_rates():
    fx = pd.Series([1.0], index=D(["2024-01-01"]))
    out = align_fx(pd.DatetimeIndex(D(["2024-01-20"])), fx)
    assert out.isna().all()  # 19 days old: too stale, dropped rather than guessed


def test_monthly_returns_handle_different_calendars():
    # US asset trades Jan 31; UK asset's last January day is Jan 30. Both still get a Feb return.
    fx = fx_table(
        {d: {"GBP": 1.0} for d in ["2024-01-29", "2024-01-30", "2024-01-31", "2024-02-29"]}
    )
    closes = pd.DataFrame(
        {"US": [100.0, None, 100.0, 110.0], "UK": [None, 200.0, None, 220.0]},
        index=D(["2024-01-29", "2024-01-30", "2024-01-31", "2024-02-29"]),
    )
    prices = home_prices_wide(closes, {"US": "USD", "UK": "GBP"}, fx, "USD")
    m = monthly_returns(prices)
    assert m.loc["2024-02-29", "US"] == pytest.approx(0.10)
    assert m.loc["2024-02-29", "UK"] == pytest.approx(0.10)


def test_daily_returns_keep_each_assets_own_calendar():
    prices = pd.DataFrame(
        {"A": [100.0, 110.0, None], "B": [50.0, None, 55.0]},
        index=D(["2024-01-02", "2024-01-03", "2024-01-04"]),
    )
    r = daily_returns(prices)
    assert r.loc["2024-01-03", "A"] == pytest.approx(0.10)
    assert r.loc["2024-01-04", "B"] == pytest.approx(0.10)  # 50 -> 55 across the gap


def test_missing_currency_gives_clear_error():
    close = pd.Series([1.0], index=D(["2024-01-02"]))
    fx = fx_table({"2024-01-02": {"GBP": 0.8}})
    with pytest.raises(KeyError, match="KES"):
        to_home_prices(close, "USD", fx, "KES")
