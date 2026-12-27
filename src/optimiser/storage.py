"""All database access lives here. Nothing else in the project writes SQL."""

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

-- Clean layer: rebuilt from raw on every refresh (python -m copilot.clean).
CREATE TABLE IF NOT EXISTS clean_prices (ticker VARCHAR, date DATE, close DOUBLE);
CREATE TABLE IF NOT EXISTS clean_fx     (pair   VARCHAR, date DATE, rate  DOUBLE);

-- Every value the cleaning step removed, and why.
CREATE TABLE IF NOT EXISTS cleaning_log (
    series     VARCHAR,
    kind       VARCHAR,
    date       DATE,
    raw_value  DOUBLE,
    reference  DOUBLE,   -- local median the value was compared against
    deviation  DOUBLE,   -- raw_value / reference - 1
    action     VARCHAR,
    reason     VARCHAR,
    run_at     TIMESTAMP
);
"""

PRICE_COLS = ["ticker", "date", "open", "high", "low", "close", "volume", "source", "fetched_at"]
FX_COLS = ["pair", "date", "rate", "source", "fetched_at"]


def connect(db_path: str | Path, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    if not read_only:
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path), read_only=read_only)
    if not read_only:
        con.execute(SCHEMA)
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


def _layer(layer: str) -> str:
    assert layer in {"raw", "clean"}, "layer must be 'raw' or 'clean'"
    return layer


def read_fx_per_usd(con: duckdb.DuckDBPyConnection, layer: str = "clean") -> pd.DataFrame:
    """Wide table: index = date, one column per currency, value = units of CCY per 1 USD."""
    df = con.execute(
        f"SELECT date, substr(pair, 4) AS ccy, rate FROM {_layer(layer)}_fx "
        "WHERE pair LIKE 'USD%' AND rate IS NOT NULL ORDER BY date"
    ).df()
    wide = df.pivot(index="date", columns="ccy", values="rate")
    wide.index = pd.to_datetime(wide.index)
    wide.columns.name = None
    return wide


def read_close_wide(
    con: duckdb.DuckDBPyConnection, tickers: list[str], layer: str = "clean"
) -> pd.DataFrame:
    """Wide table: index = date, one column per ticker, value = adjusted close (local ccy)."""
    df = con.execute(
        f"SELECT date, ticker, close FROM {_layer(layer)}_prices "
        "WHERE ticker IN (SELECT unnest(?)) AND close IS NOT NULL ORDER BY date",
        [tickers],
    ).df()
    wide = df.pivot(index="date", columns="ticker", values="close")
    wide.index = pd.to_datetime(wide.index)
    wide.columns.name = None
    return wide[[t for t in tickers if t in wide.columns]]


def read_series_long(con: duckdb.DuckDBPyConnection, kind: str, layer: str) -> pd.DataFrame:
    """Long table with columns (series, date, value) for 'price' or 'fx'."""
    table, key, val = {"price": ("prices", "ticker", "close"), "fx": ("fx", "pair", "rate")}[kind]
    return con.execute(
        f"SELECT {key} AS series, date, {val} AS value FROM {_layer(layer)}_{table} "
        "ORDER BY series, date"
    ).df()


def replace_clean_layer(
    con: duckdb.DuckDBPyConnection, prices: pd.DataFrame, fx: pd.DataFrame, log: pd.DataFrame
) -> None:
    """Swap in a freshly built clean layer in one transaction (all or nothing)."""
    con.execute("BEGIN TRANSACTION")
    try:
        for table, df, cols in [
            ("clean_prices", prices, ["ticker", "date", "close"]),
            ("clean_fx", fx, ["pair", "date", "rate"]),
            ("cleaning_log", log, None),
        ]:
            con.execute(f"DELETE FROM {table}")
            if not df.empty:
                con.register("incoming", df[cols] if cols else df)
                con.execute(f"INSERT INTO {table} SELECT * FROM incoming")
                con.unregister("incoming")
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise


def read_cleaning_log(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    return con.execute("SELECT * FROM cleaning_log ORDER BY series, date").df()
