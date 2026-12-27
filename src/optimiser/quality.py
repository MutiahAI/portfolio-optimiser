"""Data-quality report: what's in the database, and what looks wrong.

This module only REPORTS problems; it never changes data. Fixing is a separate,
deliberate step, so every change to the data is visible and explainable.

Run:  python -m optimiser.quality          (checks the clean layer)
      python -m optimiser.quality --raw    (checks raw data, writes to reports/raw/)
Writes data_quality.md and data_quality_issues.csv.
"""

from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

DEFAULTS = {
    "min_history_years": 3,
    "max_gap_days": 7,
    "stale_run_days": 5,
    "jump_threshold": {"price": 0.25, "fx": 0.10},
    "robust_z": 10,
    "freshness_bdays": 5,
    "report_dir": "reports",
}


@dataclass
class Issue:
    series: str
    kind: str  # 'price' or 'fx'
    check: str
    severity: str  # 'error' = must fix before using; 'warn' = look at it
    date: str
    detail: str


def _longest_run(values: pd.Series) -> tuple[int, pd.Timestamp | None]:
    """Longest run of identical consecutive values: (length, start date)."""
    if values.empty:
        return 0, None
    new_run = values.ne(values.shift())
    run_id = new_run.cumsum()
    lengths = run_id.map(run_id.value_counts())
    best = lengths.idxmax()
    start = values.index[run_id == run_id[best]][0]
    return int(lengths.max()), start


def check_series(s: pd.Series, name: str, kind: str, cfg: dict, as_of: date) -> tuple[dict, list]:
    """Check one price or FX series (index = dates). Returns (summary row, issues)."""
    q = {**DEFAULTS, **cfg}
    issues: list[Issue] = []

    def flag(check, severity, when, detail):
        when = "" if when is None else pd.Timestamp(when).strftime("%Y-%m-%d")
        issues.append(Issue(name, kind, check, severity, when, detail))

    s = s.sort_index()
    s.index = pd.to_datetime(s.index)
    n_missing = int(s.isna().sum())
    s = s.dropna()

    if s.empty:
        flag("no_data", "error", None, "No observations stored.")
        return {"series": name, "kind": kind, "rows": 0}, issues

    first, last = s.index[0], s.index[-1]
    years = (last - first).days / 365.25
    expected = len(pd.bdate_range(first, last))
    coverage = len(s) / expected if expected else 1.0

    # 1. Impossible values
    bad = s[s <= 0]
    for d, v in bad.items():
        flag("non_positive", "error", d, f"Value {v} <= 0.")
    if n_missing:
        flag(
            "missing_values",
            "warn",
            None,
            f"{n_missing} empty values (in the clean layer: bad ticks removed by cleaning).",
        )

    # 2. History length
    if years < q["min_history_years"]:
        flag(
            "short_history",
            "warn",
            first,
            f"Only {years:.1f} years (min {q['min_history_years']}).",
        )

    # 3. Gaps between observations
    gaps = s.index.to_series().diff().dt.days
    for d, g in gaps[gaps > q["max_gap_days"]].items():
        flag("gap", "warn", d, f"{int(g)} calendar days since previous observation.")

    # 4. Stale values (same number repeated)
    run, run_start = _longest_run(s)
    if run >= q["stale_run_days"]:
        flag("stale", "warn", run_start, f"Same value for {run} observations in a row.")

    # 5. Jumps: big AND unusual for this series
    pos = s[s > 0]
    r = np.log(pos).diff().dropna()
    if len(r) > 20:
        scale = (r - r.median()).abs().median() * 1.4826
        if scale == 0:  # e.g. a pegged currency: most days don't move at all
            scale = r.std()
        z = (r - r.median()).abs() / scale if scale > 0 else r * 0
        jumps = r[(np.expm1(r).abs() > q["jump_threshold"][kind]) & (z > q["robust_z"])]
        for d, lr in jumps.items():
            ratio = float(np.exp(lr))
            if abs(ratio / 100 - 1) < 0.05 or abs(ratio * 100 - 1) < 0.05:
                if kind == "price":
                    flag("unit_switch", "error", d, f"Price x{ratio:.3g}: pence/pounds switch?")
                else:
                    flag("decimal_error", "error", d, f"Rate x{ratio:.3g}: misplaced decimal.")
            else:
                flag("jump", "warn", d, f"{np.expm1(lr):+.1%} in one step. Real event or bad tick?")

    # 6. Freshness
    stale_bdays = len(pd.bdate_range(last, pd.Timestamp(as_of))) - 1
    if stale_bdays > q["freshness_bdays"]:
        flag("not_fresh", "warn", last, f"Last observation is {stale_bdays} business days old.")

    summary = {
        "series": name,
        "kind": kind,
        "first": first.strftime("%Y-%m-%d"),
        "last": last.strftime("%Y-%m-%d"),
        "rows": len(s),
        "years": round(years, 1),
        "coverage_%": round(100 * min(coverage, 1.0), 1),
        "max_gap_days": int(gaps.max()) if len(gaps.dropna()) else 0,
        "issues": len(issues),
    }
    return summary, issues


def run_checks(
    con, cfg: dict, as_of: date | None = None, layer: str = "clean"
) -> tuple[pd.DataFrame, pd.DataFrame]:
    from optimiser.storage import read_series_long

    as_of = as_of or date.today()
    qcfg = cfg.get("quality", {})
    summaries, issues = [], []

    prices = read_series_long(con, "price", layer)
    for asset in cfg["assets"]:
        t = asset["ticker"]
        s = prices[prices.series == t].set_index("date")["value"]
        row, iss = check_series(s, t, "price", qcfg, as_of)
        summaries.append(row)
        issues += iss

    fx = read_series_long(con, "fx", layer)
    for ccy in cfg["fx"]["currencies"]:
        pair = cfg["fx"]["pivot"] + ccy
        s = fx[fx.series == pair].set_index("date")["value"]
        row, iss = check_series(s, pair, "fx", qcfg, as_of)
        summaries.append(row)
        issues += iss

    issues = mark_known_events(issues, qcfg.get("known_events", []))
    issue_cols = list(Issue.__dataclass_fields__)
    return pd.DataFrame(summaries), pd.DataFrame([asdict(i) for i in issues], columns=issue_cols)


def mark_known_events(issues: list[Issue], known: list[dict], tolerance_days: int = 3) -> list:
    """Jumps that match a documented real event (config quality.known_events) become 'known'.

    They stay in the report, so nothing is hidden, but they no longer count as warnings.
    """
    for i in issues:
        if i.check != "jump" or not i.date:
            continue
        for ev in known:
            close = abs((pd.Timestamp(i.date) - pd.Timestamp(str(ev["date"]))).days)
            if ev["series"] == i.series and close <= tolerance_days:
                i.severity = "known"
                i.detail += f" Known event: {ev['note']}"
    return issues


def _md_table(df: pd.DataFrame) -> str:
    if df.empty:
        return "_None._\n"
    cols = [str(c) for c in df.columns]
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for row in df.astype(str).itertuples(index=False):
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines) + "\n"


def write_report(
    summary: pd.DataFrame,
    issues: pd.DataFrame,
    out_dir: str | Path,
    as_of,
    layer: str = "clean",
    cleaning_log: pd.DataFrame | None = None,
) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    issues.to_csv(out / "data_quality_issues.csv", index=False)

    n_err = int((issues.severity == "error").sum()) if not issues.empty else 0
    n_warn = int((issues.severity == "warn").sum()) if not issues.empty else 0
    counts = (
        issues.groupby(["check", "severity"]).size().reset_index(name="count")
        if not issues.empty
        else issues
    )
    removed = (
        cleaning_log.groupby("series").size().reset_index(name="values_removed")
        if cleaning_log is not None and not cleaning_log.empty
        else pd.DataFrame()
    )
    md = [
        f"# Data-quality report ({as_of}, {layer} data)\n",
        f"**{len(summary)} series checked: {n_err} errors, {n_warn} warnings.**\n",
        "Errors must be fixed before the data is used. Warnings need a look. A real event "
        "(e.g. a devaluation) goes in `config.yaml` under `quality.known_events`, which "
        "marks it `known` instead of `warn`.\n",
        "## Removed by cleaning\n",
        "Bad ticks set to empty by `python -m optimiser.clean` (full list in the "
        "`cleaning_log` table).\n",
        _md_table(removed) if layer == "clean" else "_Raw data: no cleaning applied._\n",
        "## Coverage\n",
        "`coverage_%` = rows / weekdays in range. About 95-97% is normal (public holidays).\n",
        _md_table(summary),
        "## Issues by type\n",
        _md_table(counts),
        "## All issues\n",
        _md_table(issues.drop(columns="kind") if not issues.empty else issues),
    ]
    path = out / "data_quality.md"
    path.write_text("\n".join(md))
    return path


def main(config_path: str = "config.yaml", layer: str = "clean") -> int:
    from optimiser.config import load_config
    from optimiser.storage import connect, read_cleaning_log

    cfg = load_config(config_path)
    con = connect(cfg["db_path"], read_only=True)
    as_of = date.today()
    summary, issues = run_checks(con, cfg, as_of, layer)
    log = read_cleaning_log(con)
    con.close()
    out_dir = Path(cfg.get("quality", {}).get("report_dir", "reports"))
    if layer == "raw":
        out_dir = out_dir / "raw"
    path = write_report(summary, issues, out_dir, as_of, layer, log)
    n_err = int((issues.severity == "error").sum()) if not issues.empty else 0
    print(f"{len(summary)} series checked, {len(issues)} issues ({n_err} errors). Report: {path}")
    return 1 if n_err else 0  # non-zero exit code lets CI fail on errors later


if __name__ == "__main__":
    import sys

    raise SystemExit(main(layer="raw" if "--raw" in sys.argv else "clean"))
