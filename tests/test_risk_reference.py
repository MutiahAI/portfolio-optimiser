"""The risk engine must match the spreadsheet, which calculates everything by formula."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from openpyxl import load_workbook

from optimiser.risk.backtest import kupiec
from optimiser.risk.covariance import covariance
from optimiser.risk.data import ReturnComponents
from optimiser.risk.fx_risk import fx_breakdown, variance_shares
from optimiser.risk.portfolio import equal_weights, portfolio_returns, portfolio_vol
from optimiser.risk.stats import describe
from optimiser.risk.var import LEVELS, METHODS, compute_var

FIXTURES = Path(__file__).parent / "fixtures"
TICKERS = ["SPY", "GLD", "VUKE.L"]
SERIES = [*TICKERS, "PORTFOLIO"]
W = equal_weights(TICKERS)


@pytest.fixture(scope="module")
def ref() -> dict[str, tuple]:
    ws = load_workbook(FIXTURES / "risk_reference.xlsx", data_only=True)["Results"]
    rows = {r[0]: r[2:6] for r in ws.iter_rows(min_row=4, values_only=True) if r[0]}
    if rows["mean"][0] is None:
        pytest.fail("Open tests/fixtures/risk_reference.xlsx in Excel and save it, then re-run.")
    return rows


@pytest.fixture(scope="module")
def parts() -> ReturnComponents:
    df = pd.read_csv(FIXTURES / "risk_reference.csv", index_col="date", parse_dates=True)
    local = pd.DataFrame({t: df[f"{t}_local"] for t in TICKERS})
    fx = pd.DataFrame({t: df[f"{t}_fx"] for t in TICKERS})
    return ReturnComponents(local, fx, (1 + local) * (1 + fx) - 1)


@pytest.fixture(scope="module")
def series(parts) -> pd.DataFrame:
    return parts.home.assign(PORTFOLIO=portfolio_returns(W, parts.home))


@pytest.mark.parametrize("i,name", list(enumerate(SERIES)))
def test_statistics(ref, series, i, name):
    got = describe(series[name])
    for key in got:
        assert got[key] == pytest.approx(ref[key][i], abs=1e-9), key


@pytest.mark.parametrize("i,name", list(enumerate(SERIES)))
@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("level", LEVELS)
def test_var_and_cvar(ref, series, i, name, method, level):
    got = compute_var(series[name], method, level)
    tag = f"{level * 100:g}"
    assert got.var == pytest.approx(ref[f"{method}_var_{tag}"][i], abs=1e-9)
    assert got.cvar == pytest.approx(ref[f"{method}_cvar_{tag}"][i], abs=1e-9)


def test_sample_covariance_and_portfolio_volatility(ref, parts, series):
    cov = covariance(parts.home, "sample").matrix
    want = np.array([ref[f"cov_{t}"][:3] for t in TICKERS])
    np.testing.assert_allclose(cov.to_numpy(), want, atol=1e-12)
    assert portfolio_vol(W, cov) == pytest.approx(ref["port_vol"][0], abs=1e-10)
    assert portfolio_vol(W, cov) == pytest.approx(series["PORTFOLIO"].std(), abs=1e-12)


def test_fx_breakdown(ref, parts):
    for part, share in variance_shares(W, parts).items():
        assert share == pytest.approx(ref[f"share_{part}"][0], abs=1e-9), part
    comp = fx_breakdown(W, parts).var_comparison
    row = comp[(comp.method == "historical") & (comp.level == 0.95)].iloc[0]
    assert row.local_var == pytest.approx(ref["local_var_95"][0], abs=1e-9)
    assert row.fx_effect == pytest.approx(row.home_var - row.local_var)


def test_kupiec(ref):
    lr, p = kupiec(ref["kupiec_x"][0], ref["kupiec_t"][0], ref["kupiec_rate"][0])
    assert lr == pytest.approx(ref["kupiec_lr"][0], abs=1e-9)
    assert p == pytest.approx(ref["kupiec_p"][0], abs=1e-9)
