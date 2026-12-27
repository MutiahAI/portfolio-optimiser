"""Convert asset prices into the investor's home currency, then compute returns.

FX is stored as 'units of CCY per 1 USD'. For an asset priced in currency C and an
investor whose home currency is H:

    price_in_H(t) = price_in_C(t) * (H per C)(t)
    (H per C)(t)  = (H per USD)(t) / (C per USD)(t)

Returns are computed from the converted price, which is exactly the same as
(1 + r_asset) * (1 + r_fx) - 1, but harder to get wrong.

This runs live for each user request (cheap), so nothing here is stored.
Run `python -m copilot.returns NGN` to see a summary.
"""

import pandas as pd

# Sub-unit quotes: (real currency, multiplier to convert into it)
SUB_UNITS = {"GBp": ("GBP", 0.01), "GBX": ("GBP", 0.01), "ZAc": ("ZAR", 0.01)}

MAX_FX_STALENESS = pd.Timedelta(days=5)


def normalise_currency(ccy: str) -> tuple[str, float]:
    """'GBp' -> ('GBP', 0.01); 'USD' -> ('USD', 1.0)."""
    return SUB_UNITS.get(ccy, (ccy, 1.0))


def home_per_asset_ccy(fx_per_usd: pd.DataFrame, asset_ccy: str, home: str) -> pd.Series:
    """Daily series of 'units of home currency per 1 unit of asset currency'."""
    fx = fx_per_usd.copy()
    fx["USD"] = 1.0
    for c in (asset_ccy, home):
        if c not in fx.columns:
            raise KeyError(f"No FX history for {c}. Add it to config.yaml fx.currencies.")
    return (fx[home] / fx[asset_ccy]).dropna()


def align_fx(dates: pd.DatetimeIndex, fx: pd.Series) -> pd.Series:
    """FX rate to use on each asset trading date.

    Uses the most recent FX rate ON OR BEFORE that date (never a future one: no
    look-ahead), and only if it is at most MAX_FX_STALENESS old. Otherwise NaN.
    """
    left = pd.DataFrame({"date": dates})
    right = fx.rename("fx").rename_axis("date").reset_index().sort_values("date")
    merged = pd.merge_asof(left, right, on="date", direction="backward", tolerance=MAX_FX_STALENESS)
    return pd.Series(merged["fx"].to_numpy(), index=dates, name="fx")


def to_home_prices(
    close: pd.Series, asset_ccy: str, fx_per_usd: pd.DataFrame, home: str
) -> pd.Series:
    """One asset's price history converted into the home currency."""
    ccy, mult = normalise_currency(asset_ccy)
    close = close.dropna() * mult
    if ccy == home:
        return close
    fx = align_fx(close.index, home_per_asset_ccy(fx_per_usd, ccy, home))
    return (close * fx).dropna()  # dates with no usable FX are dropped, not guessed


def home_prices_wide(
    closes: pd.DataFrame, currencies: dict[str, str], fx_per_usd: pd.DataFrame, home: str
) -> pd.DataFrame:
    """All assets in home currency. Columns = tickers. Each asset keeps its own trading days."""
    return pd.DataFrame(
        {t: to_home_prices(closes[t], currencies[t], fx_per_usd, home) for t in closes.columns}
    )


def daily_returns(home_prices: pd.DataFrame) -> pd.DataFrame:
    """Simple daily returns per asset, each on its own calendar (NaN where it didn't trade)."""
    return pd.DataFrame({t: home_prices[t].dropna().pct_change() for t in home_prices.columns})


def monthly_returns(home_prices: pd.DataFrame) -> pd.DataFrame:
    """Month-end to month-end returns. This solves cross-market calendar differences:
    every market has a last trading day each month."""
    month_end = home_prices.resample("ME").last()
    return month_end.pct_change(fill_method=None).iloc[1:]


def load_home_returns(con, cfg: dict, home: str, freq: str = "M") -> pd.DataFrame:
    """Convenience: DB -> home-currency returns. freq 'D' (daily) or 'M' (monthly)."""
    from optimiser.storage import read_close_wide, read_fx_per_usd

    currencies = {a["ticker"]: a["currency"] for a in cfg["assets"]}
    closes = read_close_wide(con, list(currencies))
    prices = home_prices_wide(closes, currencies, read_fx_per_usd(con), home)
    return daily_returns(prices) if freq == "D" else monthly_returns(prices)


if __name__ == "__main__":
    import sys

    from optimiser.config import load_config
    from optimiser.storage import connect

    home = sys.argv[1] if len(sys.argv) > 1 else "USD"
    cfg = load_config()
    con = connect(cfg["db_path"], read_only=True)
    m = load_home_returns(con, cfg, home, "M")
    print(f"Monthly returns in {home}: {m.index.min():%Y-%m} to {m.index.max():%Y-%m}\n")
    summary = pd.DataFrame(
        {
            "months": m.count(),
            "mean_%": m.mean() * 100,
            "vol_ann_%": m.std() * (12**0.5) * 100,
            "worst_%": m.min() * 100,
        }
    ).round(2)
    print(summary)
