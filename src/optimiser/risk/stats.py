"""Return statistics and max drawdown."""

import numpy as np
import pandas as pd
from scipy import stats as sps


def moments(x: np.ndarray, axis: int = -1):
    """Mean, standard deviation, skewness and excess kurtosis along one axis.

    Sample (bias-corrected) versions, the same as Excel's AVERAGE, STDEV.S, SKEW and KURT.
    """
    x = np.asarray(x, dtype=float)
    n = x.shape[axis]
    if n < 4:
        raise ValueError("Need at least 4 returns to estimate kurtosis.")
    mean = x.mean(axis=axis)
    dev = x - np.expand_dims(mean, axis)
    m2 = (dev**2).mean(axis=axis)
    with np.errstate(divide="ignore", invalid="ignore"):  # constant series -> NaN, not a crash
        g1 = (dev**3).mean(axis=axis) / m2**1.5
        g2 = (dev**4).mean(axis=axis) / m2**2 - 3
    sd = np.sqrt(m2 * n / (n - 1))
    skew = g1 * np.sqrt(n * (n - 1)) / (n - 2)
    kurt = (n - 1) / ((n - 2) * (n - 3)) * ((n + 1) * g2 + 6)
    return mean, sd, skew, kurt


def max_drawdown(returns) -> float:
    """Worst peak-to-trough fall, as a negative number (-0.20 = a 20% fall).

    Wealth starts at 1, so a loss in the very first period counts.
    """
    wealth = np.concatenate([[1.0], np.cumprod(1 + np.asarray(returns, dtype=float))])
    return float((wealth / np.maximum.accumulate(wealth) - 1).min())


def describe(returns: pd.Series) -> dict:
    """All the statistics for one return series."""
    r = pd.Series(returns).dropna().to_numpy(dtype=float)
    mean, sd, skew, kurt = moments(r)
    jb = sps.jarque_bera(r)  # uses the uncorrected moments, by definition
    return {
        "n_obs": len(r),
        "mean": float(mean),
        "vol": float(sd),
        "skew": float(skew),
        "excess_kurtosis": float(kurt),
        "jb_stat": float(jb.statistic),
        "jb_pvalue": float(jb.pvalue),
        "max_drawdown": max_drawdown(r),
    }
