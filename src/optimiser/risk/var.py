"""VaR and CVaR: historical, parametric (normal) and Cornish-Fisher.

Sign: positive = a loss. VaR of 0.06 means "a 6% loss". A negative VaR means even that
bad quantile is a gain; it is not clipped to zero.

`level` is the confidence level (0.95 or 0.99); alpha = 1 - level is the tail probability.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.stats import norm

from optimiser.risk.stats import moments

METHODS = ("historical", "parametric", "cornish_fisher")
LEVELS = (0.95, 0.99)
MIN_TAIL_OBS = 5  # fewer expected tail observations than this = low confidence


@dataclass(frozen=True)
class VarResult:
    method: str
    level: float
    var: float
    cvar: float
    valid: bool = True  # False = the Cornish-Fisher formula breaks down for this data
    low_confidence: bool = False  # True = too few tail observations (historical only)


def _alpha(level: float) -> float:
    if not 0.5 < level < 1:
        raise ValueError(f"level must be between 0.5 and 1, e.g. 0.95. Got {level}.")
    return 1 - level


def historical_var(returns, level: float) -> tuple[float, float]:
    """VaR from the empirical quantile; CVaR is the average of the returns at or beyond it."""
    r = np.asarray(returns, dtype=float)
    q = np.quantile(r, _alpha(level))  # linear interpolation, same as Excel PERCENTILE.INC
    # The smallest return always counts: rounding in the quantile must not empty the tail.
    tail = r[r <= max(q, r.min())]
    return float(-q), float(-tail.mean())


def parametric_var(mean, sd, level: float):
    """Normal distribution. Works on numbers or arrays."""
    a = _alpha(level)
    z = norm.ppf(a)
    return -(mean + z * sd), -mean + sd * norm.pdf(z) / a


def cornish_fisher_z(z, skew, kurt):
    """Normal quantile z, adjusted for skewness and excess kurtosis."""
    return (
        z + (z**2 - 1) * skew / 6 + (z**3 - 3 * z) * kurt / 24 - (2 * z**3 - 5 * z) * skew**2 / 36
    )


def cornish_fisher_valid(skew, kurt, z_max: float = 6.0):
    """True where the adjusted quantile rises steadily with z, i.e. the formula makes sense.

    The slope of cornish_fisher_z is a quadratic in z: a*z^2 + b*z + c. Its minimum on
    [-z_max, z_max] is at one of the ends or at the turning point, so check those three.
    """
    skew, kurt = np.asarray(skew, dtype=float), np.asarray(kurt, dtype=float)
    a = kurt / 8 - skew**2 / 6
    b = skew / 3
    c = 1 - kurt / 8 + 5 * skew**2 / 36
    with np.errstate(divide="ignore", invalid="ignore"):
        turn = np.where(a != 0, -b / (2 * a), 0.0)
    turn = np.clip(turn, -z_max, z_max)
    lowest = np.minimum.reduce([a * z**2 + b * z + c for z in (-z_max, z_max, turn)])
    return lowest > 0  # NaN moments (constant series) give False


def cornish_fisher_var(mean, sd, skew, kurt, level: float):
    """Returns (VaR, CVaR, valid). Works on numbers or arrays."""
    a = _alpha(level)
    z = norm.ppf(a)
    # Average of cornish_fisher_z over the tail, integrated by hand.
    tail_mean = (
        -norm.pdf(z)
        / a
        * (1 + z * skew / 6 + (z**2 - 1) * kurt / 24 - (2 * z**2 - 1) * skew**2 / 36)
    )
    var = -(mean + sd * cornish_fisher_z(z, skew, kurt))
    return var, -(mean + sd * tail_mean), cornish_fisher_valid(skew, kurt)


def compute_var(returns, method: str, level: float) -> VarResult:
    r = pd.Series(returns).dropna().to_numpy(dtype=float)
    if method == "historical":
        var, cvar = historical_var(r, level)
        few = len(r) * _alpha(level) < MIN_TAIL_OBS - 1e-9
        return VarResult(method, level, var, cvar, low_confidence=few)
    mean, sd, skew, kurt = moments(r)
    if method == "parametric":
        var, cvar = parametric_var(mean, sd, level)
        return VarResult(method, level, float(var), float(cvar))
    if method == "cornish_fisher":
        var, cvar, valid = cornish_fisher_var(mean, sd, skew, kurt, level)
        return VarResult(method, level, float(var), float(cvar), valid=bool(valid))
    raise ValueError(f"Unknown method {method!r}. Use one of {METHODS}.")


def var_table(returns, levels=LEVELS, methods=METHODS) -> pd.DataFrame:
    """One row per method and level."""
    return pd.DataFrame([vars(compute_var(returns, m, lv)) for m in methods for lv in levels])
