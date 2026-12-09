"""Download prices and FX from Yahoo and store them unchanged in raw_* tables.

Run:  python -m optimiser.ingest
"""

import logging
from datetime import UTC, datetime, timedelta

import pandas as pd

from optimiser.config import load_config
from optimiser.storage import connect, last_date, upsert_fx, upsert_prices

log = logging.getLogger(__name__)


def fetch_yahoo(ticker: str, start: str) -> pd.DataFrame:
    """Daily OHLCV from Yahoo, split- and dividend-adjusted. Returns tidy columns."""
    import yfinance as yf  # imported here so tests never need the network

    df = yf.Ticker(ticker).history(start=start, auto_adjust=True, actions=False)
    if df.empty:
        return pd.DataFrame()
    df.index = df.index.tz_localize(None).normalize()  # keep exchange-local date, drop tz
    df = df.rename(columns=str.lower).reset_index().rename(columns={"Date": "date"})
    df["date"] = df["date"].dt.date
    return df


def tidy_prices(raw: pd.DataFrame, ticker: str) -> pd.DataFrame:
    out = raw[["date", "open", "high", "low", "close", "volume"]].copy()
    out.insert(0, "ticker", ticker)
    out["source"] = "yahoo"
    out["fetched_at"] = datetime.now(UTC).replace(tzinfo=None)
    return out


def tidy_fx(raw: pd.DataFrame, pair: str) -> pd.DataFrame:
    out = raw[["date", "close"]].rename(columns={"close": "rate"})
    out.insert(0, "pair", pair)
    out["source"] = "yahoo"
    out["fetched_at"] = datetime.now(UTC).replace(tzinfo=None)
    return out


def start_for(con, table, key_col, key, default_start) -> str:
    """Incremental refresh: re-fetch the last ~10 days (Yahoo sometimes revises them)."""
    last = last_date(con, table, key_col, key)
    if last is None:
        return default_start
    return str(last - timedelta(days=10))


def run(config_path: str = "config.yaml") -> None:
    cfg = load_config(config_path)
    con = connect(cfg["db_path"])
    failures = []

    for asset in cfg["assets"]:
        t = asset["ticker"]
        start = start_for(con, "raw_prices", "ticker", t, cfg["start_date"])
        try:
            raw = fetch_yahoo(t, start)
            n = upsert_prices(con, tidy_prices(raw, t)) if not raw.empty else 0
            log.info("%-10s %5d rows (from %s)", t, n, start)
            if n == 0:
                failures.append(t)
        except Exception as e:  # one bad ticker must not kill the whole run
            log.error("%s failed: %s", t, e)
            failures.append(t)

    pivot, currencies = cfg["fx"]["pivot"], cfg["fx"]["currencies"]
    assert pivot == "USD", "Yahoo tickers below assume a USD pivot"

    # History from Yahoo. Ticker 'NGN=X' = NGN per 1 USD (same convention for every ccy).
    for ccy in currencies:
        pair = pivot + ccy
        start = start_for(con, "raw_fx", "pair", pair, cfg["start_date"])
        try:
            raw = fetch_yahoo(f"{ccy}=X", start)
            n = upsert_fx(con, tidy_fx(raw, pair)) if not raw.empty else 0
            log.info("%-10s %5d rows (from %s)", pair, n, start)
            if n == 0:
                failures.append(pair)
        except Exception as e:
            log.error("%s failed: %s", pair, e)
            failures.append(pair)

    con.close()
    if failures:
        log.warning("Finished with failures: %s", failures)
    else:
        log.info("All series refreshed.")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run()
