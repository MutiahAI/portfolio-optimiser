# Decisions

A log of design choices and why they were made. Newest at the bottom.
Each entry: what was decided, why, what else was considered, and when to revisit.
Status is **Accepted**, **Open** (not decided yet) or **Superseded by D-xxx**.

---

## D-001: DuckDB for storage, behind one module
- **Date:** 2026-11-11 · **Status:** Accepted
- **Decision:** Store all data in a single DuckDB file (`data/portfolio.duckdb`). Only `storage.py` talks to the database.
- **Why:** No server to install or host; the file ships with the app. Fast for analytical queries (time series, group-bys). SQL is close to Postgres.
- **Alternatives:** Postgres (familiar, but needs a hosted server at deployment).
- **Revisit if:** several processes need to write at the same time, or the app needs multi-user writes. Swapping means rewriting `storage.py` only.

## D-002: Yahoo Finance (yfinance) for prices and FX history
- **Date:** 2026-11-16 · **Status:** Accepted
- **Decision:** Prices and daily FX history both come from Yahoo via `yfinance`.
- **Why:** Free, no API key, goes back well over 10 years, covers US and UK listings and the currencies needed. FRED has no daily NGN series (only an annual Penn World Table one). ExchangeRate-API's free plan has no historical data.
- **Alternatives:** FRED (no daily NGN), ExchangeRate-API (history needs a paid plan, one request per day of history), Stooq.
- **Risks:** yfinance is unofficial and can break. Mitigated by storing everything locally (the app never calls Yahoo live), pinning the version, and the data-quality report.

## D-003: USD/NGN uses Yahoo `NGN=X` (official/market rate), not the parallel rate
- **Date:** 2026-11-16 · **Status:** Accepted
- **Decision:** Naira conversion uses Yahoo's `NGN=X` series.
- **Why:** Consistent free daily history from one source. Since the June 2023 FX unification, the official and parallel rates are much closer than before.
- **Known limitation:** Before mid-2023, the official rate understated what investors could actually get, so NGN returns and risk before then are likely **understated**. Expect a large one-day jump around June 2023 (a real devaluation, not a data error).
- **Revisit if:** a reliable free daily parallel-rate history is found. A "parallel rate" sensitivity check would be a good extension.

## D-004: All FX stored against a USD pivot
- **Date:** 2026-11-16 · **Status:** Accepted
- **Decision:** Every FX rate is stored as "units of CCY per 1 USD" (Yahoo `CCY=X` tickers). Any other pair is derived: `H per C = (H per USD) / (C per USD)`.
- **Why:** The user chooses their home currency in the frontend. With a pivot, every supported currency works without extra downloads, and N currencies need N series instead of N×N.
- **Alternatives:** Store each pair directly (grows quickly, and needs downloads per user choice).
- **Trade-off:** Cross rates such as NGN/GBP are synthetic (via USD), so small timing differences between the two USD rates carry over.

## D-005: Split- and dividend-adjusted prices
- **Date:** 2026-11-11 · **Status:** Accepted
- **Decision:** Use `auto_adjust=True` (set explicitly, not relied on as a default).
- **Why:** Returns then include dividends and are not broken by splits. This is total return, which is what an investor actually earns.
- **Note:** Adjusted past prices change whenever a new dividend is paid. This is one reason the refresh re-fetches recent data with upserts.

## D-006: Raw data is stored unchanged; checks and fixes are separate steps
- **Date:** 2026-11-11 · **Status:** Accepted
- **Decision:** `raw_prices` and `raw_fx` hold exactly what the source returned, plus `source` and `fetched_at`. The quality report only flags problems. Any fix will be a separate, logged step.
- **Why:** If cleaning rules change, re-run them without re-downloading. Every change to the data stays visible and explainable.

## D-007: Incremental, idempotent refresh
- **Date:** 2026-11-11 · **Status:** Accepted
- **Decision:** Each refresh re-fetches from 10 days before the last stored date and upserts on (ticker, date) / (pair, date).
- **Why:** Running twice never duplicates rows; recent revisions from Yahoo are picked up; one failing ticker doesn't stop the run.

## D-008: Sub-unit quotes converted at use time
- **Date:** 2026-12-09 · **Status:** Accepted
- **Decision:** Each asset's quote currency is recorded in `config.yaml` (e.g. `ISF.L` = `GBp`, pence). Conversion multiplies by 0.01 before FX conversion. Raw prices are not changed.
- **Why:** Returns are unaffected by pence vs pounds, but values are 100× wrong without it. Yahoo occasionally switches units mid-series; the quality report flags this as an error.

## D-009: FX alignment rule
- **Date:** 2026-12-09 · **Status:** Accepted
- **Decision:** For each asset trading date, use the most recent FX rate **on or before** that date, at most **5 calendar days** old. Otherwise drop the day.
- **Why:** Never using a later rate avoids look-ahead bias. The staleness limit stops long FX outages being silently filled.
- **Known limitation:** Yahoo's daily FX close is not at the same time as the London or New York close, so daily home-currency returns carry a small timing mismatch. Monthly returns are mostly unaffected.

## D-010: Monthly returns from month-end prices
- **Date:** 2026-12-09 · **Status:** Accepted
- **Decision:** Models and most risk work use monthly returns: each asset's last home-currency price in each month.
- **Why:** Matches the 1-month forecast horizon in the spec, and removes most cross-market calendar problems, since every market has a last trading day each month.

## D-011: Home-currency returns computed live, not stored
- **Date:** 2026-12-09 · **Status:** Accepted
- **Decision:** `load_home_returns()` converts on each request.
- **Why:** It's cheap, and the result depends on the user's choice. Storing every currency's version would multiply storage with no benefit.

## D-012: Data-quality checks and thresholds
- **Date:** 2026-12-27 · **Status:** Accepted
- **Decision:** `python -m copilot.quality` checks every series for: no data, non-positive values, history under 3 years, gaps over 7 calendar days, the same value 5+ times in a row, one-step moves over 25% (prices) or 10% (FX) that are also extreme against the series' own history (robust z > 10), likely pence/pound switches (about ×100 or ×0.01), and last observation over 5 business days old. Thresholds live in `config.yaml`.
- **Why:** These are the common ways free data goes wrong. Two-part jump rule: big *and* unusual, so a normally volatile asset isn't flagged every week.
- **Severity:** `error` (no data, non-positive, unit switch) = must fix before use; the command exits with code 1. `warn` = look, then either fix or record why it's fine (as in D-003 for the 2023 devaluation).

## D-013: Tests never call the network
- **Date:** 2026-11-11 · **Status:** Accepted
- **Decision:** Tests use made-up or saved data only. `yfinance` is imported inside the fetch function so tests never load it.
- **Why:** CI stays reliable and fast; a Yahoo outage can't turn CI red.

---

## Open questions

- **O-001: Where does the database live once deployed?** (week 3) GitHub Actions runners start empty, so a scheduled refresh there can't keep the database between runs. Options: commit a small DuckDB/Parquet snapshot, use object storage (e.g. S3/R2), or a hosted Postgres.
- **O-002: Which warnings get fixed, and how?** For example, forward-fill a short gap, drop a bad tick, or keep a real devaluation. Decide after the first real quality report; each fix gets its own entry here.
- **O-003: Nigerian equities.** Check whether Yahoo has usable NGX tickers. If not, NGN exposure comes only through the FX rate.
