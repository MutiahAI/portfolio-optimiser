"""Covariance matrices: plain sample, and Ledoit-Wolf shrinkage."""

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class CovResult:
    method: str
    matrix: pd.DataFrame
    shrinkage: float  # 0 = pure sample covariance, 1 = pure target
    condition_number: float  # large = unstable when inverted by an optimiser
    n_obs: int


def covariance(returns: pd.DataFrame, method: str = "ledoit_wolf") -> CovResult:
    """Covariance per period (not annualised). Rows with any missing return are dropped."""
    r = returns.dropna()
    if len(r) < 2:
        raise ValueError("Need at least 2 complete rows of returns.")
    if method == "sample":
        values, shrinkage = np.atleast_2d(np.cov(r.to_numpy(), rowvar=False, ddof=1)), 0.0
    elif method == "ledoit_wolf":
        from sklearn.covariance import LedoitWolf

        fit = LedoitWolf().fit(r.to_numpy())
        # scikit-learn divides by n; rescale to n - 1 so both methods are comparable.
        values, shrinkage = fit.covariance_ * len(r) / (len(r) - 1), float(fit.shrinkage_)
    else:
        raise ValueError(f"Unknown method {method!r}. Use 'sample' or 'ledoit_wolf'.")
    matrix = pd.DataFrame(values, index=r.columns, columns=r.columns)
    return CovResult(method, matrix, shrinkage, float(np.linalg.cond(values)), len(r))
