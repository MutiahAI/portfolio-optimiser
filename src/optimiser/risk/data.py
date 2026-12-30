"""Split home-currency returns into an asset part and an FX part, on the same dates.

`returns.py` gives the combined home-currency return. The FX risk breakdown needs the
pieces too, and all of them must satisfy (1 + local) * (1 + fx) - 1 = home exactly.
"""

from dataclasses import dataclass

import pandas as pd

from optimiser.returns import normalise_currency, to_home_prices


@dataclass(frozen=True)
class ReturnComponents:
    """Three tables with identical dates and tickers, and no missing values."""

    local: pd.DataFrame  # return in the asset's own currency
    fx: pd.DataFrame  # return of that currency against the home currency
    home: pd.DataFrame  # what the investor actually earns


def drop_incomplete_month(prices: pd.DataFrame) -> pd.DataFrame:
    """Remove the last month unless it has finished: a part-month is not a 1-month return."""
    last = prices.index.max()
    next_bday = last + pd.offsets.BDay(1)
    if next_bday.to_period("M") == last.to_period("M"):
        return prices[prices.index.to_period("M") < last.to_period("M")]
    return prices


def split_returns(
    closes: pd.DataFrame,
    currencies: dict[str, str],
    fx_per_usd: pd.DataFrame,
    home: str,
    horizon: str = "D",
) -> ReturnComponents:
    """horizon 'D' = daily, 'M' = month-end to month-end.

    Daily: PRICES are matched to dates when every asset traded, then returns are computed.
    Doing it in that order keeps the move over a holiday in one market (it lands in the
    next shared day) instead of losing it.
    """
    if horizon not in {"D", "M"}:
        raise ValueError(f"horizon must be 'D' or 'M'. Got {horizon!r}.")
    local, home_px = {}, {}
    for t in closes.columns:
        home_px[t] = to_home_prices(closes[t], currencies[t], fx_per_usd, home)
        _, mult = normalise_currency(currencies[t])
        local[t] = (closes[t].dropna() * mult).loc[home_px[t].index]
    local, home_px = pd.DataFrame(local), pd.DataFrame(home_px)

    if horizon == "M":
        local, home_px = drop_incomplete_month(local), drop_incomplete_month(home_px)
        local, home_px = local.resample("ME").last(), home_px.resample("ME").last()
    else:
        local, home_px = local.dropna(), home_px.dropna()

    r_local = local.pct_change(fill_method=None).iloc[1:].dropna()
    r_home = home_px.pct_change(fill_method=None).iloc[1:].dropna()
    r_fx = (home_px / local).pct_change(fill_method=None).iloc[1:].dropna()
    return ReturnComponents(r_local, r_fx, r_home)


def load_components(
    con, cfg: dict, tickers: list[str], home: str, horizon: str = "D", layer: str = "clean"
) -> ReturnComponents:
    """Database -> return components for the chosen tickers."""
    from optimiser.storage import read_close_wide, read_fx_per_usd

    currencies = {a["ticker"]: a["currency"] for a in cfg["assets"]}
    unknown = [t for t in tickers if t not in currencies]
    if unknown:
        raise KeyError(f"Not in config.yaml assets: {unknown}")
    closes = read_close_wide(con, tickers, layer)
    missing = [t for t in tickers if t not in closes.columns]
    if missing:
        raise ValueError(f"No prices stored for {missing}. Run python -m optimiser.refresh.")
    parts = split_returns(closes, currencies, read_fx_per_usd(con, layer), home, horizon)
    if parts.home.empty:
        raise ValueError(f"No dates on which all of {tickers} have prices and {home} FX.")
    return parts
