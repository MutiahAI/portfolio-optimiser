from datetime import date

import numpy as np
import pandas as pd

from optimiser.quality import check_series, write_report

AS_OF = date(2024, 12, 31)


def clean_series(start="2015-01-01", end="2024-12-31", seed=0):
    idx = pd.bdate_range(start, end)
    rng = np.random.default_rng(seed)
    return pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, len(idx)))), index=idx)


def checks(s, kind="price"):
    _, issues = check_series(s, "X", kind, {}, AS_OF)
    return [i.check for i in issues]


def test_clean_series_has_no_issues():
    summary, issues = check_series(clean_series(), "X", "price", {}, AS_OF)
    assert issues == []
    assert summary["coverage_%"] == 100.0


def test_detects_gap():
    s = clean_series()
    s = s.drop(s.loc["2020-03-01":"2020-03-20"].index)
    assert "gap" in checks(s)


def test_detects_stale_run():
    s = clean_series()
    s.loc["2021-06-01":"2021-06-14"] = 123.0
    assert "stale" in checks(s)


def test_detects_jump_but_not_normal_volatility():
    s = clean_series()
    s.loc["2022-01-03":] *= 0.5  # -50% overnight
    assert checks(s) == ["jump"]


def test_detects_pence_pound_switch_as_error():
    s = clean_series()
    s.loc["2023-05-01":] *= 100  # Yahoo switched GBp -> GBP mid-series
    _, issues = check_series(s, "ISF.L", "price", {}, AS_OF)
    assert [(i.check, i.severity) for i in issues] == [("unit_switch", "error")]


def test_detects_non_positive_price():
    s = clean_series()
    s.iloc[100] = 0.0
    assert "non_positive" in checks(s)


def test_detects_short_history_and_not_fresh():
    s = clean_series("2023-01-01", "2024-11-01")
    found = checks(s)
    assert "short_history" in found and "not_fresh" in found


def test_fx_devaluation_flagged_for_review():
    s = clean_series(seed=1) * 4
    s.loc["2023-06-14":] *= 1.4  # naira-style one-day devaluation (+40% NGN per USD)
    assert "jump" in checks(s, kind="fx")


def test_empty_series_is_error():
    _, issues = check_series(pd.Series(dtype=float), "X", "price", {}, AS_OF)
    assert issues[0].check == "no_data" and issues[0].severity == "error"


def test_report_files_written(tmp_path):
    summary, issues = check_series(clean_series(), "X", "price", {}, AS_OF)
    import pandas as pd

    path = write_report(pd.DataFrame([summary]), pd.DataFrame(issues), tmp_path, AS_OF)
    assert path.exists() and (tmp_path / "data_quality_issues.csv").exists()
    assert "0 errors, 0 warnings" in path.read_text()


def test_jump_detected_even_in_pegged_currency():
    idx = pd.bdate_range("2015-01-01", "2024-12-31")
    s = pd.Series(197.0, index=idx)  # pegged: never moves...
    s.loc["2016-06-20":] = 280.0  # ...until a devaluation
    assert "jump" in checks(s, kind="fx")


def test_known_event_is_marked_known_not_warn():
    from optimiser.quality import mark_known_events

    s = clean_series(seed=1) * 4
    s.loc["2023-06-14":] *= 1.4
    _, issues = check_series(s, "USDNGN", "fx", {}, AS_OF)
    known = [{"series": "USDNGN", "date": "2023-06-15", "note": "unification"}]
    out = mark_known_events(issues, known)
    assert [(i.check, i.severity) for i in out] == [("jump", "known")]
