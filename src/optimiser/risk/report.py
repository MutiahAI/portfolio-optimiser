"""Risk report for one portfolio in one or more home currencies.

Run:  python -m optimiser.risk.report GBP NGN
      python -m optimiser.risk.report GBP --weights SPY=0.6,GLD=0.4

Writes reports/risk_report_<CCY>.md, plus CSVs of the VaR table, the backtest summary and
the daily backtest series.
"""

import argparse
from pathlib import Path

import pandas as pd

from optimiser.risk.backtest import WINDOW, breach_dates, rolling_var, summarise_backtest
from optimiser.risk.covariance import covariance
from optimiser.risk.data import load_components
from optimiser.risk.engine import PortfolioRisk, risk_from_components
from optimiser.risk.portfolio import check_weights, equal_weights, portfolio_returns
from optimiser.risk.stats import describe
from optimiser.risk.var import LEVELS, METHODS

NAMES = {
    "historical": "Historical",
    "parametric": "Parametric",
    "cornish_fisher": "Cornish-Fisher",
}
PERIOD = {"D": "1-day", "M": "1-month"}


def _pct(x: float, dp: int = 2) -> str:
    return "n/a" if pd.isna(x) else f"{x * 100:.{dp}f}%"


def _md(df: pd.DataFrame) -> str:
    cols = [str(c) for c in df.columns]
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    lines += ["| " + " | ".join(map(str, row)) + " |" for row in df.itertuples(index=False)]
    return "\n".join(lines) + "\n"


def _stats_table(returns: pd.DataFrame) -> str:
    rows = []
    for name in returns.columns:
        s = describe(returns[name])
        rows.append(
            {
                "series": name,
                "obs": s["n_obs"],
                "mean": _pct(s["mean"]),
                "volatility": _pct(s["vol"]),
                "skew": f"{s['skew']:.2f}",
                "excess kurtosis": f"{s['excess_kurtosis']:.2f}",
                "Jarque-Bera p": f"{s['jb_pvalue']:.3f}",
                "max drawdown": _pct(s["max_drawdown"], 1),
            }
        )
    return _md(pd.DataFrame(rows))


def _var_section(risk: PortfolioRisk) -> str:
    rows = []
    for t in risk.var_table.itertuples():
        note = ""
        if not t.valid:
            note = "INVALID: skew/kurtosis too extreme for this formula"
        elif t.low_confidence:
            note = "low confidence: too few tail observations"
        rows.append(
            {
                "method": NAMES[t.method],
                "level": f"{t.level:.0%}",
                "VaR": _pct(t.var),
                "CVaR": _pct(t.cvar),
                "note": note,
            }
        )
    return _md(pd.DataFrame(rows))


def _fx_section(risk: PortfolioRisk) -> str:
    fx = risk.fx
    comp = pd.DataFrame(
        {
            "method": fx.var_comparison.method.map(NAMES),
            "level": fx.var_comparison.level.map("{:.0%}".format),
            "VaR, local returns": fx.var_comparison.local_var.map(_pct),
            f"VaR in {risk.home}": fx.var_comparison.home_var.map(_pct),
            "FX effect": fx.var_comparison.fx_effect.map(_pct),
            "valid": fx.var_comparison.valid.map({True: "yes", False: "NO"}),
        }
    )
    return (
        f"Share of variance: **assets {_pct(fx.asset_share, 1)}**, "
        f"**FX {_pct(fx.fx_share, 1)}**, interaction {_pct(fx.interaction_share, 1)}. "
        "A negative share means that part reduces risk.\n\n" + _md(comp)
    )


def _cov_rows(home_returns: pd.DataFrame, label: str) -> pd.DataFrame:
    rows = []
    for m in ("sample", "ledoit_wolf"):
        c = covariance(home_returns, m)
        rows.append(
            {
                "returns": label,
                "method": m,
                "obs": c.n_obs,
                "shrinkage": f"{c.shrinkage:.3f}",
                "condition number": f"{c.condition_number:,.0f}",
            }
        )
    return pd.DataFrame(rows)


def _backtest_section(summary: pd.DataFrame) -> str:
    s = summary
    return _md(
        pd.DataFrame(
            {
                "method": s.method.map(NAMES),
                "level": s.level.map("{:.0%}".format),
                "days": s.days,
                "expected": s.expected.map("{:.1f}".format),
                "breaches": s.breaches,
                "Kupiec LR": s.kupiec_lr.map("{:.2f}".format),
                "Kupiec p": s.kupiec_p.map("{:.3f}".format),
                "Kupiec": s.kupiec,
                "independence p": s.christoffersen_p.map(
                    lambda p: "n/a" if pd.isna(p) else f"{p:.3f}"
                ),
                "independence": s.independence,
                "invalid days": s.invalid_days.map(lambda x: _pct(x, 1)),
            }
        )
    )


def _raw_check(clean: pd.DataFrame, raw: pd.DataFrame) -> str:
    rows = []
    for m in METHODS:
        for lv in LEVELS:
            a, b = set(breach_dates(clean, m, lv)), set(breach_dates(raw, m, lv))
            rows.append(
                {
                    "method": NAMES[m],
                    "level": f"{lv:.0%}",
                    "breaches, clean": len(a),
                    "breaches, raw": len(b),
                    "dates that differ": len(a ^ b),
                }
            )
    return _md(pd.DataFrame(rows))


def build_report(con, cfg: dict, weights, home: str, out_dir, window: int = WINDOW) -> Path:
    tickers = list(pd.Series(weights).index)
    parts = {h: load_components(con, cfg, tickers, home, h) for h in ("M", "D")}
    risks = {h: risk_from_components(weights, parts[h], home, h) for h in parts}
    w = risks["M"].weights

    forecasts = rolling_var(risks["D"].returns, window)
    summary = summarise_backtest(forecasts)
    raw_parts = load_components(con, cfg, tickers, home, "D", layer="raw")
    raw = rolling_var(portfolio_returns(w, raw_parts.home), window)

    d = risks["D"].returns
    md = [
        f"# Risk report in {home}\n",
        "Portfolio: " + ", ".join(f"{t} {x:.1%}" for t, x in w.items()) + ".\n",
        f"Daily data from {d.index.min():%Y-%m-%d} to {d.index.max():%Y-%m-%d}. VaR and CVaR "
        "are positive numbers meaning a loss. Weights are rebalanced every period.\n",
    ]
    if home == "NGN":
        md.append(
            "> The naira rate is the official one, so risk before mid-2023 is probably "
            "understated (D-003).\n"
        )
    for h in ("M", "D"):
        both = parts[h].home.assign(PORTFOLIO=risks[h].returns)
        md += [
            f"## {PERIOD[h]} risk\n",
            _stats_table(both),
            "### VaR and CVaR of the portfolio\n",
            _var_section(risks[h]),
            "### Where the risk comes from\n",
            _fx_section(risks[h]),
        ]
    cov = pd.concat([_cov_rows(parts[h].home, PERIOD[h]) for h in ("M", "D")])
    md += [
        "## Covariance estimates\n",
        "Lower condition number = more stable weights in the optimiser.\n",
        _md(cov),
        f"## VaR backtest (1-day, {window}-day rolling window)\n",
        "**Kupiec** checks the number of breaches. **Independence** (Christoffersen) checks "
        "whether they cluster. Both fail when p < 0.05. For Cornish-Fisher, `invalid days` "
        "is the share of days when the formula broke down; if it's high, don't rely on that "
        "row even when it passes.\n",
        _backtest_section(summary),
        "### Effect of data cleaning on the backtest\n",
        "Cleaning looks up to 7 observations ahead, which is a small look-ahead. This compares "
        "breaches on clean and raw data. Differences can also come from the bad ticks "
        "themselves.\n",
        _raw_check(forecasts, raw),
        "_For educational purposes only. Not financial advice._\n",
    ]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"risk_report_{home}.md"
    path.write_text("\n".join(md), encoding="utf-8")
    tables = pd.concat([risks[h].var_table.assign(horizon=h) for h in ("M", "D")])
    tables.to_csv(out / f"risk_var_{home}.csv", index=False)
    summary.to_csv(out / f"risk_backtest_{home}.csv", index=False)
    forecasts.to_csv(out / f"risk_backtest_daily_{home}.csv", index_label="date")
    return path


def parse_weights(text: str) -> pd.Series:
    """'SPY=0.6,GLD=0.4' -> Series."""
    try:
        pairs = [p.split("=") for p in text.split(",")]
        w = {t.strip(): float(x) for t, x in pairs}
    except ValueError:
        raise ValueError("Write weights like SPY=0.6,GLD=0.4") from None
    return check_weights(w, list(w))


def main(argv: list[str] | None = None) -> None:
    from optimiser.config import load_config
    from optimiser.storage import connect

    ap = argparse.ArgumentParser(description="Portfolio risk report")
    ap.add_argument("homes", nargs="*", default=["GBP", "NGN"], help="home currencies")
    ap.add_argument("--weights", help="e.g. SPY=0.6,GLD=0.4 (default: equal weight)")
    args = ap.parse_args(argv)

    cfg = load_config()
    weights = (
        parse_weights(args.weights)
        if args.weights
        else equal_weights([a["ticker"] for a in cfg["assets"]])
    )
    out_dir = cfg.get("quality", {}).get("report_dir", "reports")
    con = connect(cfg["db_path"], read_only=True)
    try:
        for home in args.homes:
            print(f"Written: {build_report(con, cfg, weights, home, out_dir)}")
    finally:
        con.close()


if __name__ == "__main__":
    main()
