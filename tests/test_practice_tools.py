"""Test alat praktek (variant, filter tanggal, dwelling, sublog XES) + perbaikan bug demo."""

from analyses import ex_11_7, ex_11_15_18
from analyses import practice_tools as pt
from core.loader import load_xes


def test_log_info_variants(tiny_log):
    info = pt.log_info(tiny_log)
    assert info["n_cases"] == tiny_log["case_id"].nunique()
    assert info["n_variants"] == pt.case_variants(tiny_log).nunique()
    assert info["variants"]["n_cases"].sum() == info["n_cases"]
    assert info["first_event"] == tiny_log["timestamp"].min()


def test_cases_by_start_sorted_and_filtered(tiny_log, tiny_durs):
    starts = tiny_log.groupby("case_id")["timestamp"].min()
    cut = starts.sort_values().iloc[len(starts) // 2]
    t = pt.cases_by_start(tiny_log, tiny_durs, cut)
    assert set(t["case_id"]) == {str(c) for c in starts[starts >= cut].index}
    assert t["duration_days"].is_monotonic_decreasing


def test_dwelling_non_negative(tiny_log, tiny_durs):
    acts = tiny_log.sort_values(["case_id", "event_pos"])
    a, b = acts["activity"].iloc[0], acts["activity"].iloc[1]
    dw = pt.dwelling_times(tiny_log, tiny_durs, a, b)
    assert len(dw) >= 1
    assert (dw["dwell_days"] >= 0).all()


def test_sublog_roundtrip(tmp_path, tiny_log):
    ids = sorted(tiny_log["case_id"].astype(str).unique())[:2]
    path = tmp_path / "sub.xes"
    assert pt.write_sublog_xes(tiny_log, ids, str(path)) == 2
    df, _ = load_xes(str(path))
    assert sorted(df["case_id"].unique()) == ids


def test_not_contains_is_complement(tiny_log, tiny_durs):
    act = tiny_log["activity"].iloc[-1]
    a = ex_11_7.run_single_filter(tiny_log, tiny_durs, "contains", act)
    b = ex_11_7.run_single_filter(tiny_log, tiny_durs, "not_contains", act)
    assert a.n_cases + b.n_cases == tiny_log["case_id"].nunique()
    assert not set(a.case_ids) & set(b.case_ids)


def test_activity_with_trailing_space_matches(tiny_log, tiny_durs):
    df = tiny_log.copy()
    df.loc[df.index[0], "activity"] = "X_trailing "
    assert ex_11_7.run_single_filter(df, tiny_durs, "contains", "X_trailing").n_cases == 1


def test_all_status_really_ignores_lifecycle(tiny_log, tiny_durs):
    act = tiny_log["activity"].value_counts().index[0]
    res = ex_11_15_18.run(tiny_log, tiny_durs, target_activity=act,
                          complete_lifecycle="*", min_count=1)[0]
    assert res.n_cases == tiny_log[tiny_log["activity"] == act]["case_id"].nunique()


def test_practice_panel_smoke(qtbot, tiny_log, tiny_durs):
    from app.panels.practice_panel import PracticePanel

    p = PracticePanel()
    qtbot.addWidget(p)
    p.set_log(tiny_log, tiny_durs)
    p.run_info()
    qtbot.waitUntil(lambda: "variant" in p.lbl_info.text(), timeout=5000)
    p.cmb_sub_act.setCurrentText(str(tiny_log["activity"].iloc[0]))
    p.run_sublog()
    qtbot.waitUntil(lambda: "memuat" in p.lbl_sub.text(), timeout=5000)
