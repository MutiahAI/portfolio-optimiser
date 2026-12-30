"""Splitting returns into asset and FX parts, and the full database -> report run."""

from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from optimiser.clean import build_clean
from optimiser.returns import home_prices_wide, monthly_returns
from optimiser.risk.data import ReturnComponents, split_returns
from optimiser.risk.engine import load_covariance, portfolio_risk
from optimiser.risk.fx_risk import variance_shares
from optimiser.risk.report import build_report, parse_weights
from optimiser.storage import connect, upsert_fx, upsert_prices

D = pd.to_datetime
CCY = {"US": "USD", "UK": "GBp"}


def market(n=900, seed=5):
    """Made-up prices and FX with different holidays in each market."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2020-01-01", periods=n)
    path = lambda start, vol: start * np.exp(np.cumsum(rng.normal(0.0002, vol, n)))  # noqa: E731
    closes = pd.DataFrame({"US": path(100, 0.01), "UK": path(700, 0.009)}, index=days)
    closes.loc[days[50], "US"] = np.nan
    closes.loc[days[80], "UK"] = np.nan
    fx = pd.DataFrame({"GBP": path(0.8, 0.005), "NGN": path(400, 0.004)}, index=days)
    fx.loc[days[600] :, "NGN"] *= 1.4  # a devaluation
    return closes, fx


@pytest.mark.parametrize("horizon", ["D", "M"])
@pytest.mark.parametrize("home", ["GBP", "NGN", "USD"])
def test_parts_multiply_back_to_the_home_return(home, horizon):
    closes, fx = market()
    p = split_returns(closes, CCY, fx, home, horizon)
    assert p.local.index.equals(p.home.index) and p.fx.index.equals(p.home.index)
    rebuilt = (1 + p.local) * (1 + p.fx) - 1
    np.testing.assert_allclose(rebuilt, p.home, atol=1e-12)


def test_monthly_home_returns_match_module_1():
    closes, fx = market()
    p = split_returns(closes, CCY, fx, "NGN", "M")
    module_1 = monthly_returns(home_prices_wide(closes, CCY, fx, "NGN"))
    pd.testing.assert_frame_equal(p.home, module_1.loc[p.home.index], check_freq=False)


def test_holiday_in_one_market_does_not_lose_the_other_markets_move():
    closes, fx = market()
    p = split_returns(closes, CCY, fx, "USD", "D")
    whole_period = closes["US"].iloc[-1] / closes["US"].iloc[0] - 1
    assert (1 + p.home["US"]).prod() - 1 == pytest.approx(whole_period)


def test_unfinished_month_is_dropped():
    days = D(["2024-01-31", "2024-02-29", "2024-03-28", "2024-04-30", "2024-05-15"])
    closes = pd.DataFrame({"US": [100.0, 110, 121, 133.1, 50]}, index=days)
    fx = pd.DataFrame({"GBP": 0.8}, index=days)
    p = split_returns(closes, {"US": "USD"}, fx, "USD", "M")
    assert p.home.index.max() == pd.Timestamp("2024-04-30")
    assert p.home["US"].tolist() == pytest.approx([0.1, 0.1, 0.1])


def test_variance_shares_hand_calc():
    a, f = (
        pd.DataFrame({"X": [0.02, -0.03, 0.01, 0.04]}),
        pd.DataFrame({"X": [-0.01, 0.02, 0, 0.01]}),
    )
    s = variance_shares({"X": 1.0}, ReturnComponents(a, f, (1 + a) * (1 + f) - 1))
    assert s["asset"] == pytest.approx(1.0375, abs=1e-4)
    assert s["fx"] == pytest.approx(-0.0530, abs=1e-4)  # negative: FX is a hedge here
    assert sum(s.values()) == pytest.approx(1)


def test_home_currency_portfolio_has_exactly_zero_fx_share():
    closes, fx = market()
    p = split_returns(closes[["UK"]], CCY, fx, "GBP", "D")
    s = variance_shares({"UK": 1.0}, p)
    assert s["fx"] == 0 and s["interaction"] == 0 and s["asset"] == pytest.approx(1)


@pytest.fixture
def db(tmp_path):
    closes, fx = market()
    fx.iloc[700, fx.columns.get_loc("NGN")] *= 0.01  # a misplaced decimal, for cleaning to fix
    con = connect(tmp_path / "t.duckdb")
    now = {"source": "t", "fetched_at": datetime(2024, 1, 1)}
    for t in closes:
        s = closes[t].dropna()
        ohlc = {"open": 0.0, "high": 0.0, "low": 0.0, "close": s.values, "volume": 0.0}
        upsert_prices(con, pd.DataFrame({"ticker": t, "date": s.index.date, **ohlc, **now}))
    for c in fx:
        rows = {"pair": f"USD{c}", "date": fx.index.date, "rate": fx[c].values}
        upsert_fx(con, pd.DataFrame({**rows, **now}))
    cfg = {"assets": [{"ticker": t, "currency": c} for t, c in CCY.items()]}
    build_clean(con, cfg)
    yield con, cfg
    con.close()


def test_engine_entry_points(db):
    con, cfg = db
    risk = portfolio_risk(con, cfg, {"UK": 0.4, "US": 0.6}, "NGN")
    assert risk.horizon == "M" and risk.stats["n_obs"] == len(risk.returns)
    assert risk.var(0.95, cvar=True) >= risk.var(0.95)
    cov = load_covariance(con, cfg, ["US", "UK"], "NGN")
    assert list(cov.matrix.columns) == ["US", "UK"]
    with pytest.raises(KeyError, match="config.yaml"):
        portfolio_risk(con, cfg, {"NOPE": 1.0}, "NGN")


@pytest.mark.parametrize("home", ["GBP", "NGN"])
def test_report_runs_end_to_end(db, tmp_path, home):
    con, cfg = db
    path = build_report(con, cfg, {"US": 0.5, "UK": 0.5}, home, tmp_path / "out")
    text = path.read_text(encoding="utf-8")
    for section in ("1-month risk", "1-day risk", "Covariance", "VaR backtest", "Not financial"):
        assert section in text
    assert "| nan" not in text and "nan%" not in text
    summary = pd.read_csv(tmp_path / "out" / f"risk_backtest_{home}.csv")
    assert len(summary) == 6 and set(summary.kupiec) <= {"pass", "FAIL"}


def test_parse_weights():
    assert parse_weights("SPY=0.6, GLD=0.4").to_dict() == {"SPY": 0.6, "GLD": 0.4}
    with pytest.raises(ValueError, match="sum to 1"):
        parse_weights("SPY=0.6,GLD=0.6")
    with pytest.raises(ValueError, match="like"):
        parse_weights("SPY")
