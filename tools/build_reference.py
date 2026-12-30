"""Build the reference spreadsheet that the risk engine is tested against.

The workbook holds formulas only: every result is calculated by the spreadsheet, not by
Python, so it is an independent check of src/optimiser/risk.

Run:  python tools/build_reference.py             (same frozen CSV, fresh workbook)
      python tools/build_reference.py --from-db   (last 60 months from your database)

Then open tests/fixtures/risk_reference.xlsx in Excel and SAVE it. Excel calculates the
formulas when it opens the file; the tests read the saved results.
"""

import sys
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter as col

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
CSV, XLSX = FIXTURES / "risk_reference.csv", FIXTURES / "risk_reference.xlsx"
TICKERS, HOME, MONTHS = ["SPY", "GLD", "VUKE.L"], "GBP", 60
SERIES = [*TICKERS, "PORTFOLIO"]

BASE = Font(name="Arial", size=10)
INPUT = Font(name="Arial", size=10, color="0000FF")
BOLD = Font(name="Arial", size=10, bold=True)
TITLE = Font(name="Arial", size=14, bold=True)
SHADE = PatternFill("solid", fgColor="DDE6F0")
PCT, NUM, SMALL = "0.0000%", "0.0000", "0.00000000"

HEAD, START, FIRST = 4, 5, 6  # Data sheet: header row, starting-wealth row, first month


def export_from_db() -> None:
    from optimiser.config import load_config
    from optimiser.risk.data import load_components
    from optimiser.storage import connect

    cfg = load_config()
    con = connect(cfg["db_path"], read_only=True)
    parts = load_components(con, cfg, TICKERS, HOME, "M")
    con.close()
    out = pd.DataFrame(index=parts.home.index)
    for t in TICKERS:
        out[f"{t}_local"], out[f"{t}_fx"] = parts.local[t], parts.fx[t]
    if len(out) < MONTHS:
        raise SystemExit(f"Only {len(out)} complete months available; need {MONTHS}.")
    out.tail(MONTHS).round(10).to_csv(CSV, index_label="date", date_format="%Y-%m-%d")
    (FIXTURES / "risk_reference_source.txt").write_text(
        f"Real data exported from the clean layer, home currency {HOME}.\n"
    )


def style_header(ws, row: int, n_cols: int) -> None:
    for c in range(1, n_cols + 1):
        cell = ws.cell(row, c)
        cell.font, cell.fill = BOLD, SHADE
        cell.alignment = Alignment(wrap_text=True, vertical="center")


def build_data(ws, df: pd.DataFrame) -> dict[str, str]:
    """Fill the Data sheet. Returns {column name: absolute cell range on that sheet}."""
    last = FIRST + len(df) - 1
    headers = ["date"]
    for t in TICKERS:
        headers += [f"{t} local", f"{t} fx", f"{t} home"]
    headers += [f"PORTFOLIO {p}" for p in ("local", "fx", "interaction", "home")]
    headers += [f"{s} wealth" for s in SERIES] + [f"{s} drawdown" for s in SERIES]
    at = {h: col(i + 1) for i, h in enumerate(headers)}

    ws["A1"], ws["A1"].font = f"Monthly returns, home currency {HOME}", TITLE
    ws["A2"] = "Blue = input. Everything else is a formula. Wealth starts at 1 in row 5."
    ws["A2"].font = BASE
    for i, h in enumerate(headers, start=1):
        ws.cell(HEAD, i, h)
    style_header(ws, HEAD, len(headers))
    for s in SERIES:
        ws[f"{at[f'{s} wealth']}{START}"] = 1

    for i, (date, row) in enumerate(df.iterrows()):
        r = FIRST + i
        ws[f"A{r}"], ws[f"A{r}"].number_format = date.to_pydatetime(), "yyyy-mm-dd"
        for t in TICKERS:
            lo, fx = f"{at[f'{t} local']}{r}", f"{at[f'{t} fx']}{r}"
            ws[lo], ws[fx] = float(row[f"{t}_local"]), float(row[f"{t}_fx"])
            ws[f"{at[f'{t} home']}{r}"] = f"=(1+{lo})*(1+{fx})-1"

        def weighted(part, r=r):
            terms = [
                f"Results!${col(3 + k)}$5*{at[f'{t} {part}']}{r}" for k, t in enumerate(TICKERS)
            ]
            return "=" + "+".join(terms)

        for part in ("local", "fx", "home"):
            ws[f"{at[f'PORTFOLIO {part}']}{r}"] = weighted(part)
        ws[f"{at['PORTFOLIO interaction']}{r}"] = "=" + "+".join(
            f"Results!${col(3 + k)}$5*{at[f'{t} local']}{r}*{at[f'{t} fx']}{r}"
            for k, t in enumerate(TICKERS)
        )
        for s in SERIES:
            w = at[f"{s} wealth"]
            ws[f"{w}{r}"] = f"={w}{r - 1}*(1+{at[f'{s} home']}{r})"
            ws[f"{at[f'{s} drawdown']}{r}"] = f"={w}{r}/MAX({w}${START}:{w}{r})-1"

    for row in ws.iter_rows(min_row=START, max_row=last, min_col=1, max_col=len(headers)):
        for c in row:
            is_input = ws.cell(HEAD, c.column).value in {
                f"{t} {p}" for t in TICKERS for p in ("local", "fx")
            }
            c.font = INPUT if is_input else BASE
            if c.column > 1:
                c.number_format = "0.0000" if "wealth" in headers[c.column - 1] else PCT
    ws.freeze_panes = f"B{START}"
    ws.row_dimensions[HEAD].height = 30
    for i in range(1, len(headers) + 1):
        ws.column_dimensions[col(i)].width = 13
    return {h: f"Data!${c}${FIRST}:${c}${last}" for h, c in at.items()}


def build_results(ws, rng: dict[str, str]) -> None:
    """Results sheet. Column A is the key the tests look up; C:F are the four series."""
    cols = dict(zip(SERIES, "CDEF", strict=True))
    ws["A1"], ws["A1"].font = "Risk engine reference results", TITLE
    ws["A2"] = "Column A is the lookup key used by tests/test_risk_reference.py. Don't rename it."
    rows: dict[str, int] = {}
    r = 4

    def header(title: str, names=SERIES) -> None:
        nonlocal r
        ws.cell(r, 1, "key"), ws.cell(r, 2, title)
        for k, n in enumerate(names):
            ws.cell(r, 3 + k, n)
        style_header(ws, r, 6)
        r += 1

    def line(key: str, label: str, make, fmt: str, names=SERIES) -> None:
        nonlocal r
        rows[key] = r
        ws.cell(r, 1, key), ws.cell(r, 2, label)
        for k, s in enumerate(names):
            c = ws.cell(r, 3 + k, make(s))
            c.number_format = fmt
        r += 1

    def at(key: str, s: str) -> str:
        return f"{cols[s]}{rows[key]}"

    header("Portfolio weights (input)", TICKERS)
    line("weight", "Weight (equal)", lambda s: "=1/3", PCT, TICKERS)
    r += 1

    def x(s):
        return rng[f"{s} home"]

    header("Statistics")
    line("n_obs", "Observations", lambda s: f"=COUNT({x(s)})", "0")
    line("mean", "Mean", lambda s: f"=AVERAGE({x(s)})", PCT)
    line("vol", "Standard deviation (n - 1)", lambda s: f"=STDEV({x(s)})", PCT)
    line("skew", "Skewness (corrected)", lambda s: f"=SKEW({x(s)})", NUM)
    line("excess_kurtosis", "Excess kurtosis (corrected)", lambda s: f"=KURT({x(s)})", NUM)
    for p, name in [(2, "2nd"), (3, "3rd"), (4, "4th")]:
        line(
            f"m{p}",
            f"{name} central moment",
            lambda s, p=p: f"=SUMPRODUCT(({x(s)}-{at('mean', s)})^{p})/{at('n_obs', s)}",
            "0.000E+00",
        )
    line(
        "jb_stat",
        "Jarque-Bera = n/6 x (S^2 + K^2/4), uncorrected S and K",
        lambda s: (
            f"={at('n_obs', s)}/6*(({at('m3', s)}/{at('m2', s)}^1.5)^2"
            f"+({at('m4', s)}/{at('m2', s)}^2-3)^2/4)"
        ),
        NUM,
    )
    line("jb_pvalue", "Jarque-Bera p-value", lambda s: f"=CHIDIST({at('jb_stat', s)},2)", NUM)
    line("max_drawdown", "Max drawdown", lambda s: f"=MIN(0,{rng[f'{s} drawdown']})", PCT)
    r += 1

    for lv in (95, 99):

        def g(key, s, lv=lv):
            return at(f"{key}_{lv}", s)

        header(f"VaR and CVaR at {lv}%")
        line(f"alpha_{lv}", "Tail probability", lambda s, a=(100 - lv): f"={a}/100", "0%")
        line(f"z_{lv}", "Normal quantile z", lambda s: f"=NORMSINV({g('alpha', s)})", NUM)
        line(
            f"pdf_{lv}",
            "Normal density at z",
            lambda s: f"=NORMDIST({g('z', s)},0,1,FALSE)",
            NUM,
        )

        line(
            f"historical_var_{lv}",
            "Historical VaR",
            lambda s: f"=-PERCENTILE({x(s)},{g('alpha', s)})",
            PCT,
        )
        line(
            f"historical_cvar_{lv}",
            "Historical CVaR",
            lambda s: (
                f"=-SUMPRODUCT(({x(s)}<=-{g('historical_var', s)})*{x(s)})"
                f"/SUMPRODUCT(--({x(s)}<=-{g('historical_var', s)}))"
            ),
            PCT,
        )
        line(
            f"parametric_var_{lv}",
            "Parametric VaR",
            lambda s: f"=-({at('mean', s)}+{g('z', s)}*{at('vol', s)})",
            PCT,
        )
        line(
            f"parametric_cvar_{lv}",
            "Parametric CVaR",
            lambda s: f"=-{at('mean', s)}+{at('vol', s)}*{g('pdf', s)}/{g('alpha', s)}",
            PCT,
        )
        line(
            f"z_cf_{lv}",
            "Cornish-Fisher quantile",
            lambda s: (
                f"={g('z', s)}+({g('z', s)}^2-1)*{at('skew', s)}/6"
                f"+({g('z', s)}^3-3*{g('z', s)})*{at('excess_kurtosis', s)}/24"
                f"-(2*{g('z', s)}^3-5*{g('z', s)})*{at('skew', s)}^2/36"
            ),
            NUM,
        )
        line(
            f"cornish_fisher_var_{lv}",
            "Cornish-Fisher VaR",
            lambda s: f"=-({at('mean', s)}+{g('z_cf', s)}*{at('vol', s)})",
            PCT,
        )
        line(
            f"cornish_fisher_cvar_{lv}",
            "Cornish-Fisher CVaR",
            lambda s: (
                f"=-{at('mean', s)}+{at('vol', s)}*{g('pdf', s)}/{g('alpha', s)}"
                f"*(1+{g('z', s)}*{at('skew', s)}/6"
                f"+({g('z', s)}^2-1)*{at('excess_kurtosis', s)}/24"
                f"-(2*{g('z', s)}^2-1)*{at('skew', s)}^2/36)"
            ),
            PCT,
        )
        r += 1

    header("Sample covariance (n - 1)", TICKERS)
    for t in TICKERS:
        line(
            f"cov_{t}",
            t,
            lambda s, t=t: f"=COVAR({x(t)},{x(s)})*{at('n_obs', t)}/({at('n_obs', t)}-1)",
            SMALL,
            TICKERS,
        )
    top, end = rows[f"cov_{TICKERS[0]}"], rows[f"cov_{TICKERS[-1]}"]
    terms = [
        f"{cols[a]}${rows['weight']}*{cols[b]}${rows['weight']}*{cols[b]}{rows[f'cov_{a}']}"
        for a in TICKERS
        for b in TICKERS
    ]
    assert end - top == len(TICKERS) - 1
    line(
        "port_vol",
        "Portfolio volatility from covariance",
        lambda s: "=SQRT(" + "+".join(terms) + ")",
        PCT,
        ["PORTFOLIO"],
    )
    r += 1

    header("FX breakdown of portfolio variance", ["Share"])
    total = rng["PORTFOLIO home"]
    for part, key, label in [
        ("local", "asset", "Asset"),
        ("fx", "fx", "FX"),
        ("interaction", "interaction", "Interaction"),
    ]:
        line(
            f"share_{key}",
            f"{label} share",
            lambda s, part=part: f"=COVAR({rng[f'PORTFOLIO {part}']},{total})/VARP({total})",
            PCT,
            ["Share"],
        )
    line(
        "local_var_95",
        "Historical 95% VaR on local returns",
        lambda s: f"=-PERCENTILE({rng['PORTFOLIO local']},0.05)",
        PCT,
        ["Share"],
    )
    r += 1

    header("Kupiec test, worked example", ["Value"])
    line("kupiec_x", "Breaches (input)", lambda s: 5, "0", ["Value"])
    line("kupiec_t", "Days (input)", lambda s: 250, "0", ["Value"])
    line("kupiec_rate", "Expected breach rate (input)", lambda s: 0.01, "0%", ["Value"])
    x_, t_, p_ = (f"C{rows[k]}" for k in ("kupiec_x", "kupiec_t", "kupiec_rate"))
    line(
        "kupiec_lr",
        "LR statistic",
        lambda s: (
            f"=-2*(({t_}-{x_})*LN(1-{p_})+{x_}*LN({p_})"
            f"-({t_}-{x_})*LN(1-{x_}/{t_})-{x_}*LN({x_}/{t_}))"
        ),
        NUM,
        ["Value"],
    )
    line("kupiec_p", "p-value", lambda s: f"=CHIDIST(C{rows['kupiec_lr']},1)", NUM, ["Value"])

    inputs = {rows["weight"], rows["kupiec_x"], rows["kupiec_t"], rows["kupiec_rate"]}
    for row in ws.iter_rows(min_row=2, max_row=r):
        for c in row:
            if c.font != BOLD:
                c.font = INPUT if c.row in inputs and c.column > 2 else BASE
    ws.column_dimensions["A"].width = 24
    ws.column_dimensions["B"].width = 52
    for c in "CDEF":
        ws.column_dimensions[c].width = 14
    ws.freeze_panes = "C4"


def main() -> None:
    if "--from-db" in sys.argv:
        export_from_db()
    df = pd.read_csv(CSV, index_col="date", parse_dates=True)
    wb = Workbook()
    results, data = wb.active, wb.create_sheet("Data")
    results.title = "Results"
    build_results(results, build_data(data, df))
    source = FIXTURES / "risk_reference_source.txt"
    results["B3"] = "Source: " + source.read_text().strip()
    results["B3"].font = BASE
    wb.save(XLSX)
    print(f"Written {XLSX}. Now open it in Excel and save it, then run pytest.")


if __name__ == "__main__":
    main()
