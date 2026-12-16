"""Test filter event log (soal UAS bagian A), Heuristics Miner, relasi aktivitas, dan
panel Filter Event Log."""

import pandas as pd
import pytest

from analyses import log_filters as lf
from analyses.discovery import HEURISTIC, INDUCTIVE, activity_relations, discover
from core.loader import load_xes
from tests.fixtures.make_synthetic import make_synthetic_log


@pytest.fixture(scope="module")
def synth() -> pd.DataFrame:
    return make_synthetic_log()


def _with_extras(df: pd.DataFrame) -> pd.DataFrame:
    """tiny_log + atribut case numerik dan offset zona waktu (+60 menit)."""
    out = df.copy()
    codes = {c: i * 5000 for i, c in enumerate(sorted(out["case_id"].unique()), start=1)}
    out["case:AMOUNT"] = out["case_id"].map(codes).astype(str)
    out["tz_offset_min"] = 60
    return out


def test_activity_filter_is_event_level(tiny_log):
    pref = tiny_log["activity"].iloc[0][:2]
    res = lf.filter_activity(tiny_log, pref)
    assert res.df["activity"].str.startswith(pref).all()
    assert len(res.df) == tiny_log["activity"].str.startswith(pref).sum()
    assert (res.df.groupby("case_id")["event_pos"].min() == 0).all()
    assert set(res.info["removed_activities"]) == (
        set(tiny_log["activity"]) - set(res.df["activity"]))


def test_lifecycle_filter(tiny_log):
    lc = tiny_log["lifecycle"].dropna().iloc[0]
    res = lf.filter_lifecycle(tiny_log, [lc.upper()])
    assert len(res.df) > 0
    assert (res.df["lifecycle"].str.lower() == lc.lower()).all()

    res_drop = lf.filter_lifecycle(tiny_log, [lc.upper()], keep=False)
    assert len(res.df) + len(res_drop.df) == len(tiny_log)
    if not res_drop.df.empty:
        assert not (res_drop.df["lifecycle"].astype(str).str.lower() == lc.lower()).any()


def test_case_attribute_range_inclusive_keeps_all_events(tiny_log):
    df = _with_extras(tiny_log)
    res = lf.filter_case_attribute_range(df, "case:AMOUNT", 5000, 10000)
    kept = set(res.df["case_id"])
    assert len(kept) == 2  # nilai 5000 dan 10000 (inklusif)
    for c in kept:
        assert (res.df["case_id"] == c).sum() == (df["case_id"] == c).sum()


def test_contains_and_cases_with(tiny_log):
    act = tiny_log["activity"].iloc[-1]
    res = lf.filter_case_contains(tiny_log, act)
    assert set(res.df["case_id"]) == set(lf.cases_with(tiny_log, act, True))
    assert not set(lf.cases_with(tiny_log, act, False)) & set(res.df["case_id"])


def test_start_end_matches_trace_ends(tiny_log):
    o = tiny_log.sort_values(["case_id", "event_pos"])
    first = o.groupby("case_id")["activity"].first()
    last = o.groupby("case_id")["activity"].last()
    s, e = first.iloc[0], last.iloc[0]
    res = lf.filter_start_end(tiny_log, s, e)
    assert set(res.df["case_id"]) == set(first[(first == s) & (last == e)].index)


def test_time_filter_uses_original_timezone(tiny_log):
    df = _with_extras(tiny_log)
    local = lf.local_timestamps(df)
    first = local.groupby(df["case_id"]).min()
    last = local.groupby(df["case_id"]).max()
    start = first.min().normalize()
    end = start + pd.Timedelta(days=1)
    res = lf.filter_case_start_time(df, start, end)
    assert set(res.df["case_id"]) == set(first[(first >= start) & (first < end)].index)
    assert res.info["n_cases_after_end"] == sum(
        last[c] >= end for c in res.df["case_id"].unique())


def test_top_variants(tiny_log):
    res = lf.filter_top_variants(tiny_log, 1)
    stats = lf.log_stats(res.df)
    assert stats["n_variants"] == 1
    assert res.info["variants"]["n_cases"].iloc[0] == stats["n_cases"]


def test_write_xes_roundtrip_keeps_case_attribute(tmp_path, tiny_log):
    df = _with_extras(tiny_log)
    res = lf.filter_activity(df, df["activity"].iloc[0][:2])
    path = tmp_path / "A.xes"
    lf.write_xes(res.df, str(path))
    back, _ = load_xes(str(path))
    assert lf.log_stats(back) == lf.log_stats(res.df)
    assert "case:AMOUNT" in back.columns


def test_heuristics_and_relations(synth):
    res = discover(synth, HEURISTIC)
    assert res.parameters == {}
    assert res.n_visible_transitions + res.n_silent_transitions == res.n_transitions
    acts = sorted(synth["activity"].unique())[:3]
    rel = activity_relations(discover(synth, INDUCTIVE), acts)
    assert len(rel["pairs"]) == 3
    assert rel["structure"]


def test_log_filter_panel_smoke(qtbot, tiny_log, tiny_durs):
    from app.panels.log_filter_panel import LogFilterPanel

    p = LogFilterPanel()
    qtbot.addWidget(p)
    p.set_log(tiny_log, tiny_durs)
    p.txt_act_pattern.setCurrentText(tiny_log["activity"].iloc[0][:2])
    p.run_filter()
    qtbot.waitUntil(lambda: p._current is not None, timeout=5000)
    assert p.cmb_source.count() == 2  # log asli + hasil F1
    # Tab Variant harus terisi untuk semua jenis filter (bukan hanya top-k variant)
    expected_vars = lf.log_stats(p._current.df)["n_variants"]
    assert p.var_model.rowCount() == expected_vars > 0
    assert list(p.var_model.frame().columns) == ["rank", "n_cases", "pct", "variant"]
    p.cmb_an_act.setCurrentText(str(p._current.df["activity"].iloc[0]))
    p.analyze_activity(False)
    assert "TIDAK mengandung" in p.txt_an.toPlainText()


def test_variant_table_and_empty_top_variants(tiny_log):
    vt = lf.variant_table(tiny_log)
    stats = lf.log_stats(tiny_log)
    assert len(vt) == stats["n_variants"]
    assert vt["n_cases"].sum() == stats["n_cases"]
    assert vt["pct"].sum() == pytest.approx(100.0)

    empty = tiny_log.iloc[0:0].copy()
    assert lf.variant_table(empty).empty
    res_empty = lf.filter_top_variants(empty, 5)
    assert res_empty.df.empty
    assert res_empty.info["variants"].empty
