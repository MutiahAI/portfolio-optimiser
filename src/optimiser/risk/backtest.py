"""Does the VaR model work? Compare past VaR forecasts with what actually happened.

For each day t, VaR is estimated from the `window` returns BEFORE t, then checked against
the return on day t. A breach is a loss bigger than the VaR.
"""

import numpy as np
import pandas as pd
from scipy.special import xlogy
from scipy.stats import chi2

from optimiser.risk.stats import moments
from optimiser.risk.var import (
    LEVELS,
    METHODS,
    cornish_fisher_var,
    parametric_var,
)

WINDOW = 500
SIGNIFICANCE = 0.05


def kupiec(breaches: int, days: int, p: float) -> tuple[float, float]:
    """Kupiec proportion-of-failures test. Returns (LR statistic, p-value).

    Null hypothesis: the true breach rate is p. xlogy(0, 0) = 0, so x = 0 and x = T work.
    """
    if days <= 0 or not 0 <= breaches <= days:
        raise ValueError("Need 0 <= breaches <= days, and at least one day.")
    x, t = breaches, days

    def loglik(rate):
        return xlogy(t - x, 1 - rate) + xlogy(x, rate)

    lr = max(0.0, float(-2 * (loglik(p) - loglik(x / t))))
    return lr, float(chi2.sf(lr, df=1))


def christoffersen(breaches) -> tuple[float, float]:
    """Christoffersen independence test. Returns (LR statistic, p-value).

    Null hypothesis: a breach today doesn't change the chance of a breach tomorrow. A low
    p-value means breaches depend on the day before, usually because they cluster.
    NaN if there were no breaches (nothing to test).
    """
    b = np.asarray(breaches, dtype=bool)
    before, after = b[:-1], b[1:]
    n00, n01 = int((~before & ~after).sum()), int((~before & after).sum())
    n10, n11 = int((before & ~after).sum()), int((before & after).sum())
    if n01 + n11 == 0 or n10 + n11 == 0:
        return float("nan"), float("nan")
    pi0 = n01 / (n00 + n01) if n00 + n01 else 0.0
    pi1 = n11 / (n10 + n11)
    pi = (n01 + n11) / (n00 + n01 + n10 + n11)
    restricted = xlogy(n00 + n10, 1 - pi) + xlogy(n01 + n11, pi)
    free = xlogy(n00, 1 - pi0) + xlogy(n01, pi0) + xlogy(n10, 1 - pi1) + xlogy(n11, pi1)
    lr = max(0.0, float(-2 * (restricted - free)))
    return lr, float(chi2.sf(lr, df=1))


def rolling_var(returns: pd.Series, window: int = WINDOW, levels=LEVELS) -> pd.DataFrame:
    """VaR forecasts for each day, using only earlier days.

    Columns: 'return', then '<method>_<level>' (e.g. 'historical_99') and 'cf_valid'.
    """
    r = returns.dropna()
    if len(r) <= window:
        raise ValueError(f"Need more than {window} returns to backtest. Got {len(r)}.")
    # Row i holds returns i .. i+window-1, and forecasts day i+window. The last return is
    # left out because nothing comes after it.
    past = np.lib.stride_tricks.sliding_window_view(r.to_numpy(dtype=float)[:-1], window)
    mean, sd, skew, kurt = moments(past, axis=1)
    out = pd.DataFrame({"return": r.iloc[window:]})
    for lv in levels:
        tag = f"{lv * 100:g}"
        out[f"historical_{tag}"] = -np.quantile(past, 1 - lv, axis=1)
        out[f"parametric_{tag}"] = parametric_var(mean, sd, lv)[0]
        out[f"cornish_fisher_{tag}"], _, valid = cornish_fisher_var(mean, sd, skew, kurt, lv)
        out["cf_valid"] = valid
    return out


def summarise_backtest(forecasts: pd.DataFrame, levels=LEVELS) -> pd.DataFrame:
    """Pass/fail for each method and level."""
    rows = []
    for m in METHODS:
        for lv in levels:
            var = forecasts[f"{m}_{lv * 100:g}"]
            usable = var.notna()
            breach = (forecasts["return"] < -var)[usable]
            x, t = int(breach.sum()), int(usable.sum())
            lr, pval = kupiec(x, t, 1 - lv)
            _, ind_p = christoffersen(breach)
            invalid = float((~forecasts["cf_valid"]).mean()) if m == "cornish_fisher" else 0.0
            rows.append(
                {
                    "method": m,
                    "level": lv,
                    "days": t,
                    "expected": t * (1 - lv),
                    "breaches": x,
                    "kupiec_lr": lr,
                    "kupiec_p": pval,
                    "kupiec": "pass" if pval >= SIGNIFICANCE else "FAIL",
                    "christoffersen_p": ind_p,
                    "independence": "n/a"
                    if np.isnan(ind_p)
                    else ("pass" if ind_p >= SIGNIFICANCE else "FAIL"),
                    "invalid_days": invalid,
                }
            )
    return pd.DataFrame(rows)


def breach_dates(forecasts: pd.DataFrame, method: str, level: float) -> pd.DatetimeIndex:
    return forecasts.index[forecasts["return"] < -forecasts[f"{method}_{level * 100:g}"]]
