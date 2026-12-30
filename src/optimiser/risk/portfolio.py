"""Combine asset returns into portfolio returns."""

import numpy as np
import pandas as pd


def check_weights(weights, tickers) -> pd.Series:
    """Weights as a Series in the same order as `tickers`, or a clear error."""
    w = pd.Series(weights, dtype=float)
    if set(w.index) != set(tickers):
        raise ValueError(f"Weights are for {sorted(w.index)}, returns for {sorted(tickers)}.")
    if w.isna().any() or not np.isclose(w.sum(), 1.0, atol=1e-6):
        raise ValueError(f"Weights must sum to 1. They sum to {w.sum():.6f}.")
    return w.reindex(list(tickers))


def equal_weights(tickers) -> pd.Series:
    return pd.Series(1 / len(tickers), index=list(tickers))


def portfolio_returns(weights, returns: pd.DataFrame) -> pd.Series:
    """Constant weights, i.e. rebalanced back to target every period."""
    w = check_weights(weights, returns.columns)
    if returns.isna().any().any():
        raise ValueError("Returns contain missing values. Drop those dates first.")
    return (returns @ w).rename("portfolio")


def portfolio_vol(weights, cov: pd.DataFrame) -> float:
    w = check_weights(weights, cov.columns)
    return float(np.sqrt(w @ cov @ w))
