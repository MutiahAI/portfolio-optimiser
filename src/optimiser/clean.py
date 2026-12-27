"""Build the clean layer from raw data: remove bad ticks, log every removal.

Bad ticks in free data are usually SPIKES: one or a few days far away from the
values on both sides, which then snap back (e.g. USD/NGN printed as 1.97 instead
of 197). Real events, like a devaluation, are LEVEL SHIFTS: the new level stays.

Method (a Hampel filter on log values):
  1. For each day, take the median of a centred window (default 15 observations:
     7 before, the day itself, 7 after).
  2. If the day is further from that median than BOTH
       - `k` robust standard deviations (local MAD x 1.4826), and
       - a minimum move (`min_dev`, e.g. 8% for FX),
     it is a bad tick and set to empty (NULL). It is never replaced by a guess.

A level shift survives, because from the jump day onwards most of the window is
already at the new level. A spike lasting up to 7 observations is removed.

Note: the centred window looks at neighbours on both sides. That is fine for
repairing history, but the newest few days only have neighbours on one side, so
they're judged on less evidence. The clean layer is rebuilt from raw on every
refresh, so those days are re-judged as more data arrives.

Run:  python -m optimiser.clean            (rebuild clean tables)
      python -m optimiser.clean USDNGN     (also show what was removed for one series)
"""

from datetime import UTC, datetime

import numpy as np
import pandas as pd

DEFAULTS = {"window": 15, "k": 5.0, "min_dev": {"price": 0.20, "fx": 0.08}}


def hampel_flags(s: pd.Series, window: int, k: float, min_dev: float) -> pd.DataFrame:
    """Return a frame with reference (local median), deviation and is_bad per date."""
    s = s.sort_index()
    pos = s.where(s > 0)  # non-positive values are always bad; log needs > 0
    x = np.log(pos)
    min_periods = window // 2 + 1
    med = x.rolling(window, center=True, min_periods=min_periods).median()
    dev = (x - med).abs()
    mad = dev.rolling(window, center=True, min_periods=min_periods).median() * 1.4826
    thresh = np.maximum(k * mad, np.log1p(min_dev))
    is_bad = (dev > thresh) | (s <= 0)
    return pd.DataFrame(
        {
            "raw_value": s,
            "reference": np.exp(med),
            "deviation": np.expm1(x - med),
            "is_bad": is_bad.fillna(False),
        }
    )


def clean_series(s: pd.Series, name: str, kind: str, cfg: dict) -> tuple[pd.Series, pd.DataFrame]:
    """Clean one series. Returns (clean values with bad ticks set to NaN, log rows)."""
    q = {**DEFAULTS, **cfg}
    s = s.dropna()
    flags = hampel_flags(s, q["window"], q["k"], q["min_dev"][kind])
    bad = flags[flags.is_bad]
    log = pd.DataFrame(
        {
            "series": name,
            "kind": kind,
            "date": bad.index,
            "raw_value": bad.raw_value.to_numpy(),
            "reference": bad.reference.to_numpy(),
            "deviation": bad.deviation.to_numpy(),
            "action": "set_null",
            "reason": np.where(
                bad.raw_value.to_numpy() <= 0,
                "non-positive value",
                f"spike: off local median by more than max({q['k']} MAD, {q['min_dev'][kind]:.0%})",
            ),
        }
    )
    return s.where(~flags.is_bad), log


def build_clean(con, cfg: dict) -> pd.DataFrame:
    """Rebuild clean_prices, clean_fx and cleaning_log from raw. Returns the log."""
    from optimiser.storage import read_series_long, replace_clean_layer

    ccfg = cfg.get("cleaning", {})
    out, logs = {}, []
    for kind, key, val in [("price", "ticker", "close"), ("fx", "pair", "rate")]:
        long = read_series_long(con, kind, "raw")
        parts = []
        for name, g in long.groupby("series"):
            s = g.set_index(pd.to_datetime(g["date"]))["value"]
            clean, log = clean_series(s, name, kind, ccfg)
            parts.append(pd.DataFrame({key: name, "date": clean.index.date, val: clean.values}))
            logs.append(log)
        cols = [key, "date", val]
        out[kind] = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=cols)

    log_cols = ["series", "kind", "date", "raw_value", "reference", "deviation", "action", "reason"]
    logs = [lg for lg in logs if not lg.empty]
    log = pd.concat(logs, ignore_index=True) if logs else pd.DataFrame(columns=log_cols)
    log["date"] = pd.to_datetime(log["date"]).dt.date
    log["run_at"] = datetime.now(UTC).replace(tzinfo=None)
    replace_clean_layer(con, out["price"], out["fx"], log)
    return log


def main(argv: list[str]) -> None:
    from optimiser.config import load_config
    from optimiser.storage import connect

    cfg = load_config()
    con = connect(cfg["db_path"])
    log = build_clean(con, cfg)
    con.close()
    print(f"Clean layer rebuilt. {len(log)} values removed.")
    if not log.empty:
        print(log.groupby("series").size().rename("removed").to_string())
    for name in argv:
        rows = log[log.series == name]
        print(f"\n{name}: {len(rows)} removed")
        if not rows.empty:
            show = rows[["date", "raw_value", "reference", "deviation"]].copy()
            show["deviation"] = (show["deviation"] * 100).round(1).astype(str) + "%"
            print(show.to_string(index=False))


if __name__ == "__main__":
    import sys

    main(sys.argv[1:])
