"""How much of the portfolio's risk comes from the assets, and how much from FX.

For each asset, home return = local + fx + local * fx. So the portfolio return is the sum
of three parts, and each part's share of the variance is

    Cov(part, portfolio) / Var(portfolio)

The shares add up to exactly 1. A negative share means that part reduces risk (a hedge).
"""

from dataclasses import dataclass

import pandas as pd

from optimiser.risk.data import ReturnComponents
from optimiser.risk.portfolio import portfolio_returns
from optimiser.risk.var import LEVELS, METHODS, compute_var


@dataclass(frozen=True)
class FxBreakdown:
    asset_share: float
    fx_share: float
    interaction_share: float
    var_comparison: pd.DataFrame  # VaR in local terms vs home currency


def variance_shares(weights, parts: ReturnComponents) -> dict[str, float]:
    total = portfolio_returns(weights, parts.home)
    pieces = {
        "asset": portfolio_returns(weights, parts.local),
        "fx": portfolio_returns(weights, parts.fx),
        "interaction": portfolio_returns(weights, parts.local * parts.fx),
    }
    var = total.var(ddof=1)
    if not var > 0:
        raise ValueError("Portfolio variance is zero, so it can't be broken down.")
    return {k: float(p.cov(total) / var) for k, p in pieces.items()}


def fx_breakdown(weights, parts: ReturnComponents, levels=LEVELS) -> FxBreakdown:
    shares = variance_shares(weights, parts)
    local = portfolio_returns(weights, parts.local)
    home = portfolio_returns(weights, parts.home)
    rows = []
    for m in METHODS:
        for lv in levels:
            a, b = compute_var(local, m, lv), compute_var(home, m, lv)
            rows.append(
                {
                    "method": m,
                    "level": lv,
                    "local_var": a.var,
                    "home_var": b.var,
                    "fx_effect": b.var - a.var,  # negative = FX lowers the VaR
                    "valid": a.valid and b.valid,
                }
            )
    return FxBreakdown(shares["asset"], shares["fx"], shares["interaction"], pd.DataFrame(rows))
