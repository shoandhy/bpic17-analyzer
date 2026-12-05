"""Test MainWindow (Anggota E): placeholder panel, hasil, reset, re-run, dan jalur error."""

from __future__ import annotations

import pytest

import analyses.ex_11_22
from app.main_window import MainWindow, PlaceholderPanel, module_for_code


@pytest.fixture
def window(qtbot, monkeypatch):
    w = MainWindow()
    qtbot.addWidget(w)
    w.errors = []
    monkeypatch.setattr(w, "_show_error", lambda t, m, d="": w.errors.append(m))
    monkeypatch.setattr(w, "_show_info", lambda t, m: None)
    return w


def test_sidebar_order(window):
    titles = [window.sidebar.item(i).text() for i in range(window.sidebar.count())]
    assert titles == [
        "Impor Dataset",
        "Ringkasan Log",
        "11.7 · Status Aplikasi",
        "11.15 & 11.18 · Cek Fraud Berulang",
        "11.22 · Batal lalu Diterima",
        "Tahap 2 · Process Discovery",
        "Tahap 2 · Visualisasi Petri Net",
        "Tahap 2 · Evaluasi Model",
        "Case Explorer",
        "Hasil & Ekspor",
    ]


def test_opens_even_when_a_panel_is_stub_or_broken(qtbot, monkeypatch):
    """Panel yang masih NotImplementedError atau error lain diganti placeholder, app tetap terbuka."""
    import sys
    import types

    from app.panels.base import BasePanel

    class StubPanel(BasePanel):
        def __init__(self, parent=None):
            raise NotImplementedError("stub uji")

    class BrokenPanel(BasePanel):
        def __init__(self, parent=None):
            raise RuntimeError("rusak uji")

    fake = types.ModuleType("fake_panels_for_test")
    fake.StubPanel, fake.BrokenPanel = StubPanel, BrokenPanel
    monkeypatch.setitem(sys.modules, "fake_panels_for_test", fake)
    monkeypatch.setattr(
        "app.main_window.PANEL_SPECS",
        [
            ("fake_panels_for_test", "StubPanel", "Stub", "X"),
            ("fake_panels_for_test", "BrokenPanel", "Broken", "Y"),
        ],
    )
    w = MainWindow()
    qtbot.addWidget(w)
    assert [type(p) for p in w.panels[:2]] == [PlaceholderPanel, PlaceholderPanel]
    assert w.panels[-1] is w.explorer


def test_results_flow_and_reset(window, tiny_log, tiny_durs, dummy_results):
    window.set_log(tiny_log, tiny_durs, source="tiny")
    assert window.explorer.case_model.rowCount() == 6
    window.add_results(dummy_results)
    assert window.results_model.rowCount() == len(dummy_results)
    assert window.act_export_all.isEnabled()
    window.reset_results()
    assert window.results_model.rowCount() == 0
    assert window.explorer.results() == []
    assert window._df is tiny_log  # reset tidak membuang log


def test_rerun_replaces_result_by_code(window, qtbot, monkeypatch, tiny_log, tiny_durs, dummy_results):
    window.set_log(tiny_log, tiny_durs, source="tiny")
    window.add_results(dummy_results)
    old = next(r for r in dummy_results if r.code == "11.22")
    new = type(old)(**{**old.__dict__, "title": "Hasil re-run"})
    monkeypatch.setattr(analyses.ex_11_22, "run", lambda df, durations, **p: new)
    window.rerun_codes(["11.22"])
    qtbot.waitUntil(lambda: window._results["11.22"].title == "Hasil re-run", timeout=5000)
    assert window.results_model.rowCount() == len(dummy_results)


def test_loader_error_reaches_error_dialog(window, qtbot):
    window.load_xes_file("tidak_ada.xes")
    qtbot.waitUntil(lambda: bool(window.errors), timeout=5000)
    assert "NotImplementedError" in window.errors[0] or "Error" in window.errors[0]
    assert not window._loading and window.progress.isHidden()


def test_run_all_with_stub_modules_is_quiet(window, qtbot, tiny_log, tiny_durs):
    window.set_log(tiny_log, tiny_durs, source="tiny")
    window.run_all()
    qtbot.waitUntil(lambda: window._tasks == 0, timeout=5000)
    assert window.errors == []  # NotImplementedError hanya dilaporkan di status bar


def test_open_case_from_panel_focuses_panel_result(window, tiny_log, tiny_durs, dummy_results):
    window.set_log(tiny_log, tiny_durs, source="tiny")
    panel = window.panels[2]
    window._on_panel_results(panel, [r for r in dummy_results if r.code.startswith("11.7")])
    panel.open_case.emit("c6")
    assert window.stack.currentWidget() is window.explorer
    # Hasil paling spesifik (case paling sedikit) yang memuat c6: 11.7E (2 case),
    # bukan 11.7A yang memuat semua case.
    assert window.explorer._focus_code == "11.7E"


def test_export_all_to_folder(window, qtbot, tmp_path, tiny_log, tiny_durs, dummy_results):
    window.set_log(tiny_log, tiny_durs, source="tiny")
    window.add_results(dummy_results)
    window.export_all_to(tmp_path)
    qtbot.waitUntil(lambda: len(list(tmp_path.glob("*.csv"))) == 3, timeout=5000)


def test_open_case_for_highlights_exact_code(window, tiny_log, tiny_durs, dummy_results):
    window.set_log(tiny_log, tiny_durs, source="tiny")
    window.add_results(dummy_results)
    window.panels[3].open_case_for.emit("c6", "11.15")  # bukan 11.7E walau lebih spesifik
    assert window.stack.currentWidget() is window.explorer
    assert window.explorer._focus_code == "11.15"


def test_on_loaded_passes_loaded_log_to_panels(window, tiny_log, tiny_durs):
    from pathlib import Path

    from core.loaded_log import LoadedLog

    seen = []
    for p in window.panels:
        p.set_loaded = lambda loaded, p=p: seen.append((p.title, loaded))
    loaded = LoadedLog(path=Path("data/x.xes.gz"), n_cases=6, n_events=28, warnings=["catatan"])
    window._loading = True
    window._tasks = 1
    window._on_loaded(Path("data/x.xes.gz"), (tiny_log, loaded, tiny_durs))
    assert len(seen) == len(window.panels) and all(l is loaded for _, l in seen)
    assert window._loaded is loaded and window._df is tiny_log
    assert "x.xes.gz" in window.log_label.text()


def test_rerun_passes_result_params(window, qtbot, monkeypatch, tiny_log, tiny_durs, dummy_results):
    window.set_log(tiny_log, tiny_durs, source="tiny")
    old = next(r for r in dummy_results if r.code == "11.22")
    window.add_results(type(old)(**{**old.__dict__, "params": {"first_activity": "X"}}))
    calls = []

    def fake_run(df, durations, **params):
        calls.append(params)
        return type(old)(**{**old.__dict__, "params": params})

    monkeypatch.setattr(analyses.ex_11_22, "run", fake_run)
    window.rerun_codes(["11.22"])
    qtbot.waitUntil(lambda: bool(calls), timeout=5000)
    assert calls == [{"first_activity": "X"}]  # kontrak v2: run(df, durations, **result.params)


@pytest.mark.parametrize("code,module", [
    ("11.7A", "analyses.ex_11_7"), ("11.7E", "analyses.ex_11_7"),
    ("11.15", "analyses.ex_11_15_18"), ("11.18", "analyses.ex_11_15_18"),
    ("11.22", "analyses.ex_11_22"), ("11.22-offer", "analyses.ex_11_22"),
    ("OPT.fast", "analyses.optional"), ("lain", None),
])
def test_module_for_code(code, module):
    assert module_for_code(code) == module
