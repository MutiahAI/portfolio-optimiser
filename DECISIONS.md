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
- **Severity:** `error` (no data, non-positive, pence/pound switch in prices, misplaced decimal in FX) = must fix before use; the command exits with code 1. `warn` = look, then either fix or record why it's fine (as in D-003 for the 2023 devaluation).

## D-013: Tests never call the network
- **Date:** 2026-11-11 · **Status:** Accepted
- **Decision:** Tests use made-up or saved data only. `yfinance` is imported inside the fetch function so tests never load it.
- **Why:** CI stays reliable and fast; a Yahoo outage can't turn CI red.

## D-014: Bad ticks removed with a Hampel filter; removed values become empty, never guessed
- **Date:** 2026-12-27 · **Status:** Accepted
- **Context:** The first real quality report found many USD/NGN errors: values off by ×100 or ×0.01 for 1–2 days (misplaced decimal), one-day drops of 90–99% that reverse the next day, and short plateaus (e.g. about −14% for a week in June 2019) that snap back. Real events (June 2016 float, June 2023 unification, early 2024 devaluation, CHF in Jan 2015) are *level shifts* that stay.
- **Decision:** `python -m copilot.clean` rebuilds `clean_prices` and `clean_fx` from raw on every refresh. On log values, it compares each day with the median of a centred 15-observation window. A day is removed if it is further from that median than both 5 robust standard deviations (local MAD × 1.4826) and a minimum move (8% FX, 20% prices). Removed values are set to NULL and written to `cleaning_log` with the raw value, the reference median and the reason. All analysis reads the clean layer.
- **Why:** Spikes differ from the values on both sides; level shifts don't. A centred median removes spikes lasting up to 7 observations and keeps level shifts. NULL rather than interpolation means no invented prices; the FX alignment rule (D-009) then uses the last good rate.
- **Alternatives:** Hand-editing each bad date (doesn't scale and isn't reproducible); a fixed return threshold (removes real devaluations); interpolation (invents data).
- **Known limitations:** The newest ~7 days have neighbours on one side only, so they're judged on less evidence. They are re-judged on each refresh, because the clean layer is always rebuilt from raw. A genuine move that fully reverses within a week would also be removed; check `cleaning_log` for this.
- **Not handled automatically:** a *persistent* pence/pound switch in prices (it looks like a level shift). It remains an `error` in the quality report and needs a manual fix.

## D-015: Documented real events are marked "known" in the quality report
- **Date:** 2026-12-27 · **Status:** Accepted
- **Decision:** Real jumps are listed in `config.yaml` under `quality.known_events`. A jump within 3 days of a listed event is reported as `known` instead of `warn`, with the note attached.
- **Why:** Real events should stay in the data (they *are* the FX risk) and stay visible in the report, without hiding new problems among the same warnings every run.
- **Events listed:** USD/NGN 2016-06 (CBN float), 2023-06 (FX windows unified), 2024-01/02 (further devaluation); USD/CHF 2015-01-15 (SNB removes the floor).

---

## Open questions

- **O-001: Where does the database live once deployed?** (week 3) GitHub Actions runners start empty, so a scheduled refresh there can't keep the database between runs. Options: commit a small DuckDB/Parquet snapshot, use object storage (e.g. S3/R2), or a hosted Postgres.
- ~~**O-002: Which warnings get fixed, and how?**~~ Resolved by D-014 (bad ticks) and D-015 (real events). Still to review after the clean-layer report: USD/NGN stale run from 2020-03-18 (19 observations; the official rate was held, then adjusted around 20 March 2020) and USD/CNY stale run from 2025-05-23 (10 observations; probably a stale Yahoo feed). Both are kept for now; monthly returns are barely affected.
- **O-003: Nigerian equities.** Check whether Yahoo has usable NGX tickers. If not, NGN exposure comes only through the FX rate.


## D-016: Risk conventions
- **Date:** 2026-12-30 · **Status:** Accepted
- **Decision:** VaR and CVaR are positive numbers meaning a loss, and are not clipped at zero. Simple returns. Historical VaR uses linear interpolation (Excel `PERCENTILE.INC`); historical CVaR is the mean of all returns at or beyond it. The sample mean is kept in parametric and Cornish-Fisher VaR. Standard deviation uses n − 1; skewness and kurtosis are bias-corrected (Excel `SKEW`, `KURT`). Jarque-Bera uses uncorrected moments, as the test is defined. Weights are constant, i.e. rebalanced every period.
- **Why:** Small differences here are the usual reason two correct-looking VaR numbers disagree. Matching Excel lets the reference spreadsheet check the code exactly.

## D-017: Two horizons, no square-root-of-time scaling
- **Date:** 2026-12-30 · **Status:** Accepted
- **Decision:** 1-month risk from month-end returns is what the user's risk limit is compared with. 1-day risk is used for backtesting. An unfinished final month is dropped.
- **Why:** The limit is phrased as "a bad month", but only daily data has enough observations to backtest.
- **Alternatives:** Daily VaR × √21 (assumes independent returns with constant volatility).
- **Known limitation:** About 170 months contain fewer than 2 observations in the 1% tail. Historical VaR is marked low confidence below 5 expected tail observations, so use 95% for the user's limit.

## D-018: Daily portfolio returns use shared trading dates, matched on prices
- **Date:** 2026-12-30 · **Status:** Accepted
- **Decision:** Keep only dates when every asset has a price, then compute returns.
- **Why:** Computing returns first and then dropping incomplete dates would silently lose one market's move whenever the other had a holiday.
- **Trade-off:** A few "1-day" returns span a holiday. US and UK closes are also hours apart, so daily cross-market correlations are somewhat understated; monthly ones barely are.

## D-019: Cornish-Fisher is flagged when it stops being valid
- **Date:** 2026-12-30 · **Status:** Accepted
- **Decision:** The result carries `valid=False` when the adjusted quantile doesn't rise steadily for z between −6 and 6. It is still reported, but never as a headline number.
- **Why:** With no skew the formula fails once excess kurtosis passes 8. One devaluation in the window is enough, and the output can then be nonsense (e.g. 95% VaR below zero).

## D-020: FX share of risk from covariance shares
- **Date:** 2026-12-30 · **Status:** Accepted
- **Decision:** Portfolio return = asset part + FX part + interaction. Each part's share is Cov(part, portfolio) / Var(portfolio).
- **Why:** The shares add up to exactly 100%, and a hedge shows up naturally as a negative share.

## D-021: VaR backtest design
- **Date:** 2026-12-30 · **Status:** Accepted
- **Decision:** 500-day rolling window using only earlier days. Kupiec test for the number of breaches, Christoffersen for clustering, both at 5% significance.
- **Why:** 500 days gives 5 expected observations in the 1% tail; 250 would give 2.5.
- **Known limitation:** The cleaning step (D-014) uses a centred window, so it sees up to 7 observations ahead. The report compares breach dates on clean and raw data to show the effect.

## D-022: Reference spreadsheet as an independent check
- **Date:** 2026-12-30 · **Status:** Accepted
- **Decision:** `tests/fixtures/risk_reference.xlsx` calculates every result with cell formulas from a frozen 60-month CSV, and the tests compare the engine with it. Rebuild with `python tools/build_reference.py --from-db`, then open and save in Excel.
- **Why:** The clean layer is rebuilt on every refresh, so live data would make the expected values move.
