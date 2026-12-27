"""End-to-end: rows in DuckDB -> home-currency monthly returns."""

from datetime import date, datetime

import pandas as pd
import pytest

from optimiser.clean import build_clean
from optimiser.returns import load_home_returns
from optimiser.storage import connect, upsert_fx, upsert_prices


def test_load_home_returns_from_db(tmp_path):
    con = connect(tmp_path / "t.duckdb")
    days = [date(2024, 1, 31), date(2024, 2, 29)]
    ts = datetime(2024, 3, 1)
    upsert_prices(
        con,
        pd.DataFrame(
            {
                "ticker": "SPY",
                "date": days,
                "open": 0.0,
                "high": 0.0,
                "low": 0.0,
                "close": [100.0, 100.0],
                "volume": 0.0,
                "source": "t",
                "fetched_at": ts,
            }
        ),
    )
    upsert_fx(
        con,
        pd.DataFrame(
            {
                "pair": "USDNGN",
                "date": days,
                "rate": [1500.0, 1650.0],
                "source": "t",
                "fetched_at": ts,
            }
        ),
    )
    cfg = {"assets": [{"ticker": "SPY", "currency": "USD"}]}
    build_clean(con, cfg)
    m = load_home_returns(con, cfg, "NGN", "M")
    assert m.loc["2024-02-29", "SPY"] == pytest.approx(0.10)
