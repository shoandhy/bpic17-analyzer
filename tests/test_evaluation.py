"""Unit test F11 (Soundness) & F12 (4 Dimensi Kualitas Model) — Anggota D."""

from __future__ import annotations

import pm4py
import pytest

from analyses import model_evaluation as me
from app.panels.evaluation_panel import EvaluationPanel


def _discover_inductive(tiny_log):
    pm_df = me.to_pm4py_dataframe(tiny_log)
    return pm4py.discover_petri_net_inductive(pm_df, noise_threshold=0.0)


# --- F11: parse_soundness_output (tuple vs bool vs error) -------------------------------

def test_parse_soundness_handles_tuple_false_correctly():
    # Tuple (False, diag) tidak boleh dibaca sebagai True!
    res = me.parse_soundness_output((False, {"deadlock": True}))
    assert res.is_sound is False
    assert res.status == "Not Sound"
    assert "deadlock" in res.diagnostics


def test_parse_soundness_handles_tuple_true_and_bool():
    res_t = me.parse_soundness_output((True, "OK"))
    assert res_t.is_sound is True
    assert res_t.status == "Sound"
    assert res_t.diagnostics == "OK"

    res_b = me.parse_soundness_output(False)
    assert res_b.is_sound is False
    assert res_b.status == "Not Sound"


def test_evaluate_soundness_returns_na_on_exception(monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("simulasi gagal soundness")

    monkeypatch.setattr(pm4py, "check_soundness", boom)
    res = me.evaluate_soundness(None, None, None)
    assert res.is_sound is None
    assert res.status == "N/A"
    assert "simulasi gagal soundness" in (res.error or "")


# --- F12: 4 dimensi kualitas model + fallback N/A ---------------------------------------

def test_evaluate_model_inductive_on_tiny_log(tiny_log):
    net, im, fm = _discover_inductive(tiny_log)
    result = me.evaluate_model(tiny_log, net, im, fm, model_name="Inductive Miner")

    assert result.model_name == "Inductive Miner"
    assert result.pm4py_version == str(pm4py.__version__)
    assert result.soundness.status in ("Sound", "Not Sound", "N/A")

    for metric in result.metrics():
        assert metric.error is None, f"{metric.name} gagal: {metric.error}"
        assert metric.value is not None
        assert 0.0 <= metric.value <= 1.0


def test_metric_failure_returns_na_not_zero(monkeypatch, tiny_log):
    net, im, fm = _discover_inductive(tiny_log)

    def fail_precision(*_args, **_kwargs):
        raise ValueError("simulasi gagal precision")

    monkeypatch.setattr(pm4py, "precision_token_based_replay", fail_precision)
    result = me.evaluate_model(tiny_log, net, im, fm, model_name="Test")

    assert result.precision.value is None
    assert result.precision.display_value == "N/A"
    assert "simulasi gagal precision" in (result.precision.error or "")
    # Metrik lain tetap terhitung
    assert result.fitness.value is not None
    assert result.simplicity.value is not None


# --- Panel GUI EvaluationPanel ----------------------------------------------------------

def test_evaluate_soundness_timeout_returns_na(tiny_log):
    net, im, fm = _discover_inductive(tiny_log)
    res = me.evaluate_soundness(net, im, fm, timeout=0.001)
    assert res.is_sound is None
    assert res.status == "N/A"
    assert "batas waktu" in (res.error or "").lower()


def test_evaluation_panel_runs_and_displays_results(qtbot, tiny_log, tiny_durs):
    net, im, fm = _discover_inductive(tiny_log)
    panel = EvaluationPanel()
    qtbot.addWidget(panel)

    panel.set_log(tiny_log, tiny_durs)
    assert not panel.btn_evaluate.isEnabled()

    panel.set_model(net, im, fm, model_name="Inductive Miner")
    assert panel.btn_evaluate.isEnabled()

    with qtbot.waitSignal(panel.evaluation_ready, timeout=10000) as blocker:
        panel.run_evaluation()

    res = blocker.args[0]
    assert res.model_name == "Inductive Miner"
    assert res.soundness.status in panel.lbl_soundness.text()
    assert panel.card_fitness.lbl_value.text() != "—"
    assert panel.card_simplicity.lbl_value.text() != "—"

    panel.reset()
    assert panel.last_result() is None
    assert panel.card_fitness.lbl_value.text() == "—"
