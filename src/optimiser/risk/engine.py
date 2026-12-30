"""The entry points for the optimiser and the Streamlit app (Week 3).

risk = portfolio_risk(con, cfg, {"SPY": 0.6, "GLD": 0.4}, home="NGN")
risk.var(level=0.95)     # headline 1-month VaR
cov = load_covariance(con, cfg, ["SPY", "GLD"], home="NGN").matrix
"""

from dataclasses import dataclass

import pandas as pd

from optimiser.risk.covariance import CovResult, covariance
from optimiser.risk.data import ReturnComponents, load_components
from optimiser.risk.fx_risk import FxBreakdown, fx_breakdown
from optimiser.risk.portfolio import check_weights, portfolio_returns
from optimiser.risk.stats import describe
from optimiser.risk.var import var_table


@dataclass(frozen=True)
class PortfolioRisk:
    home: str
    horizon: str  # 'D' or 'M'
    weights: pd.Series
    returns: pd.Series  # portfolio returns in the home currency
    stats: dict
    var_table: pd.DataFrame
    fx: FxBreakdown

    def var(self, level: float = 0.95, method: str = "historical", cvar: bool = False) -> float:
        t = self.var_table
        row = t[(t.method == method) & (t.level == level)]
        if row.empty:
            raise KeyError(f"No {method} result at level {level}.")
        return float(row.iloc[0]["cvar" if cvar else "var"])


def risk_from_components(
    weights, parts: ReturnComponents, home: str, horizon: str
) -> PortfolioRisk:
    w = check_weights(weights, parts.home.columns)
    r = portfolio_returns(w, parts.home)
    return PortfolioRisk(home, horizon, w, r, describe(r), var_table(r), fx_breakdown(w, parts))


def portfolio_risk(con, cfg: dict, weights, home: str, horizon: str = "M") -> PortfolioRisk:
    """Everything about one portfolio's risk. Monthly by default, to match the user's limit."""
    tickers = list(pd.Series(weights).index)
    parts = load_components(con, cfg, tickers, home, horizon)
    return risk_from_components(weights, parts, home, horizon)


def load_covariance(
    con, cfg: dict, tickers: list[str], home: str, horizon: str = "M", method: str = "ledoit_wolf"
) -> CovResult:
    """Home-currency covariance per period, for the optimiser."""
    return covariance(load_components(con, cfg, tickers, home, horizon).home, method)
