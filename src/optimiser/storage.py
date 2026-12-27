"""All database access lives here."""

from pathlib import Path

import duckdb
import pandas as pd

SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_prices (
    ticker     VARCHAR NOT NULL,
    date       DATE    NOT NULL,
    open       DOUBLE,
    high       DOUBLE,
    low        DOUBLE,
    close      DOUBLE,
    volume     DOUBLE,
    source     VARCHAR NOT NULL,
    fetched_at TIMESTAMP NOT NULL,
    PRIMARY KEY (ticker, date)
);

CREATE TABLE IF NOT EXISTS raw_fx (
    pair       VARCHAR NOT NULL,   -- e.g. 'USDNGN' = NGN per 1 USD
    date       DATE    NOT NULL,
    rate       DOUBLE,
    source     VARCHAR NOT NULL,
    fetched_at TIMESTAMP NOT NULL,
    PRIMARY KEY (pair, date)
);
"""

PRICE_COLS = ["ticker", "date", "open", "high", "low", "close", "volume", "source", "fetched_at"]
FX_COLS = ["pair", "date", "rate", "source", "fetched_at"]


def connect(db_path: str | Path, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    """Opens and sets up a connection to duckdb database file"""
    if not read_only:
        Path(db_path).parent.mkdir(
            parents=True, exist_ok=True
        )  # Gets the folder where the database is contained.
    con = duckdb.connect(
        str(db_path), read_only=read_only
    )  # Opens a connection to the database and stores it in con
    if not read_only:
        con.execute(
            SCHEMA
        )  # If the connection is writable, executes a predefined SQL string stored in SCHEMA
    return con


def upsert_prices(con: duckdb.DuckDBPyConnection, df: pd.DataFrame) -> int:
    """Insert rows; if (ticker, date) already exists, overwrite it. Safe to re-run."""
    if df.empty:
        return 0
    con.register("incoming", df[PRICE_COLS])
    con.execute("INSERT OR REPLACE INTO raw_prices SELECT * FROM incoming")
    con.unregister("incoming")
    return len(df)


def upsert_fx(con: duckdb.DuckDBPyConnection, df: pd.DataFrame) -> int:
    if df.empty:
        return 0
    con.register("incoming", df[FX_COLS])
    con.execute("INSERT OR REPLACE INTO raw_fx SELECT * FROM incoming")
    con.unregister("incoming")
    return len(df)


def read_prices(con: duckdb.DuckDBPyConnection, ticker: str | None = None) -> pd.DataFrame:
    if ticker is None:
        return con.execute("SELECT * FROM raw_prices ORDER BY ticker, date").df()
    return con.execute("SELECT * FROM raw_prices WHERE ticker = ? ORDER BY date", [ticker]).df()


def last_date(con: duckdb.DuckDBPyConnection, table: str, key_col: str, key: str):
    """Most recent date stored for a ticker/pair, or None. Used for incremental refresh."""
    assert table in {"raw_prices", "raw_fx"} and key_col in {"ticker", "pair"}
    rows = con.execute(f"SELECT max(date) FROM {table} WHERE {key_col} = ?", [key]).fetchall()
    return rows[0][0]


def read_fx_per_usd(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Wide table: index = date, one column per currency, value = units of CCY per 1 USD."""
    df = con.execute(
        "SELECT date, substr(pair, 4) AS ccy, rate FROM raw_fx WHERE pair LIKE 'USD%' ORDER BY date"
    ).df()
    wide = df.pivot(index="date", columns="ccy", values="rate")
    wide.index = pd.to_datetime(wide.index)
    wide.columns.name = None
    return wide


def read_close_wide(con: duckdb.DuckDBPyConnection, tickers: list[str]) -> pd.DataFrame:
    """Wide table: index = date, one column per ticker, value = adjusted close (local ccy)."""
    df = con.execute(
        "SELECT date, ticker, close FROM raw_prices WHERE ticker IN (SELECT unnest(?)) "
        "ORDER BY date",
        [tickers],
    ).df()
    wide = df.pivot(index="date", columns="ticker", values="close")
    wide.index = pd.to_datetime(wide.index)
    wide.columns.name = None
    return wide[[t for t in tickers if t in wide.columns]]
