"""Test GUI panel F09 Process Discovery (pytest-qt). Pemilik: Anggota B."""

from __future__ import annotations

import pytest

import app.panels.discovery_panel as dp
from analyses.discovery import ALPHA, INDUCTIVE, DiscoveryError
from app.panels.base import BasePanel
from app.panels.discovery_panel import DiscoveryPanel
from tests.fixtures.make_synthetic import make_synthetic_log, synthetic_durations


@pytest.fixture
def panel(qtbot, monkeypatch):
    p = DiscoveryPanel()
    qtbot.addWidget(p)
    p.dialogs = []
    monkeypatch.setattr(p, "_show_error", lambda m, d: p.dialogs.append(m))
    return p


@pytest.fixture(scope="module")
def synth():
    df = make_synthetic_log()
    return df, synthetic_durations(df)


def _run(qtbot, panel, algorithm):
    panel.set_algorithm(algorithm)
    with qtbot.waitSignal(panel.model_ready, timeout=30_000) as blocker:
        panel.btn_run.click()
    return blocker.args[0]


def test_panel_follows_base_contract():
    assert issubclass(DiscoveryPanel, BasePanel)
    assert "set_log" in DiscoveryPanel.__dict__


def test_run_disabled_without_log(panel):
    assert not panel.btn_run.isEnabled()
    panel.run_discovery()  # tidak melakukan apa-apa
    assert panel.result() is None


def test_alpha_then_inductive_alternately(qtbot, panel, synth):
    panel.set_log(*synth)
    assert panel.btn_run.isEnabled()

    alpha = _run(qtbot, panel, ALPHA)
    assert alpha.algorithm == ALPHA and panel.result() is alpha
    assert panel.meta_labels["algorithm"].text() == "Alpha Miner"
    assert panel.meta_labels["parameters"].text() == "default PM4Py"
    assert panel.meta_labels["n_cases"].text() == "12"
    assert "detik" in panel.meta_labels["discovery_seconds"].text()

    inductive = _run(qtbot, panel, INDUCTIVE)
    assert inductive.algorithm == INDUCTIVE and panel.result() is inductive
    assert panel.meta_labels["algorithm"].text() == "Inductive Miner"
    assert panel.meta_labels["parameters"].text() == "noise_threshold=0.0"
    assert panel.meta_labels["pm4py_version"].text() == inductive.pm4py_version
    assert panel.btn_run.isEnabled()


def test_error_clears_previous_result(qtbot, panel, synth, monkeypatch):
    panel.set_log(*synth)
    _run(qtbot, panel, ALPHA)
    assert panel.result() is not None

    def fail(*args, **kwargs):
        raise DiscoveryError("Inductive Miner gagal: uji error")

    monkeypatch.setattr(dp, "discover", fail)
    panel.set_algorithm(INDUCTIVE)
    panel.btn_run.click()
    qtbot.waitUntil(lambda: bool(panel.last_error), timeout=10_000)

    assert panel.result() is None  # hasil lama tidak ditampilkan
    assert panel.meta_labels["algorithm"].text() == "—"
    assert "uji error" in panel.lbl_status.text()
    assert panel.dialogs and "uji error" in panel.dialogs[0]
    assert panel.btn_run.isEnabled()


def test_stale_result_is_ignored(panel, synth):
    panel.set_log(*synth)
    old_token = panel._token
    panel.set_log(*synth)  # log diganti -> token baru
    panel._on_finished(old_token, object())
    assert panel.result() is None


def test_set_log_drops_model(qtbot, panel, synth):
    panel.set_log(*synth)
    _run(qtbot, panel, INDUCTIVE)
    panel.set_log(*synth)
    assert panel.result() is None
    assert panel.meta_labels["model_size"].text() == "—"
