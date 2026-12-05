"""Test F09 Process Discovery (modul analyses.discovery). Pemilik: Anggota B."""

from __future__ import annotations

import time

import pandas as pd
import pytest

import analyses.discovery as disc
from analyses.discovery import ALPHA, INDUCTIVE, DiscoveryError, discover
from tests.fixtures.make_synthetic import make_synthetic_log


@pytest.fixture(scope="module")
def synth() -> pd.DataFrame:
    return make_synthetic_log()


def _visible_labels(net) -> set[str]:
    return {t.label for t in net.transitions if t.label is not None}


@pytest.mark.parametrize("algorithm", [ALPHA, INDUCTIVE])
def test_discovery_returns_petri_net_with_markings(synth, algorithm):
    res = discover(synth, algorithm)
    net, im, fm = res.as_tuple()
    assert len(net.places) > 0 and len(net.transitions) > 0 and len(net.arcs) > 0
    assert len(im) > 0 and len(fm) > 0
    assert set(im) <= set(net.places) and set(fm) <= set(net.places)
    # Setiap aktivitas di log muncul sebagai transition berlabel.
    assert set(synth["activity"]) <= _visible_labels(net)
    assert (res.n_places, res.n_transitions, res.n_arcs) == (
        len(net.places), len(net.transitions), len(net.arcs)
    )


def test_baseline_parameters():
    assert disc.DEFAULT_PARAMS[ALPHA] == {}
    assert disc.DEFAULT_PARAMS[INDUCTIVE] == {"noise_threshold": 0.0}


@pytest.mark.parametrize("algorithm,params", [(ALPHA, {}), (INDUCTIVE, {"noise_threshold": 0.0})])
def test_metadata_recorded(synth, algorithm, params):
    import pm4py

    res = discover(synth, algorithm)
    assert res.parameters == params
    assert res.n_cases == synth["case_id"].nunique() == 12
    assert res.n_events == len(synth)
    assert res.n_activities == synth["activity"].nunique()
    assert res.pm4py_version == pm4py.__version__
    assert res.discovery_seconds >= 0.0
    assert res.log_label == "Seluruh log (12 case)"
    meta = res.metadata()
    assert {"algorithm", "parameters", "n_cases", "n_events", "pm4py_version",
            "discovery_seconds"} <= set(meta)
    assert "net" not in meta


def test_both_algorithms_receive_identical_log(synth, monkeypatch):
    seen: dict[str, pd.DataFrame] = {}
    real = disc._run_algorithm

    def spy(algorithm, log, params):
        seen[algorithm] = log.copy()
        return real(algorithm, log, params)

    monkeypatch.setattr(disc, "_run_algorithm", spy)
    discover(synth, ALPHA)
    discover(synth, INDUCTIVE)
    pd.testing.assert_frame_equal(seen[ALPHA], seen[INDUCTIVE])
    # Urutan event = urutan kanonik (tidak diurutkan ulang saat konversi).
    assert seen[ALPHA]["concept:name"].tolist() == synth["activity"].tolist()


def test_timing_excludes_conversion(synth, monkeypatch):
    real_convert = disc.to_pm4py_log

    def slow_convert(df):
        time.sleep(0.3)
        return real_convert(df)

    monkeypatch.setattr(disc, "to_pm4py_log", slow_convert)
    res = discover(synth, INDUCTIVE)
    assert res.discovery_seconds < 0.3


def test_discovery_does_not_modify_input(synth):
    before = synth.copy()
    discover(synth, ALPHA)
    discover(synth, INDUCTIVE)
    pd.testing.assert_frame_equal(synth, before)


def test_discovery_is_deterministic(synth):
    for algorithm in (ALPHA, INDUCTIVE):
        a, b = discover(synth, algorithm), discover(synth, algorithm)
        assert (a.n_places, a.n_transitions, a.n_arcs) == (b.n_places, b.n_transitions, b.n_arcs)
        assert _visible_labels(a.net) == _visible_labels(b.net)


def test_case_subset_is_labelled_and_identical_for_both(synth):
    a = discover(synth, ALPHA, case_limit=5)
    i = discover(synth, INDUCTIVE, case_limit=5)
    assert a.n_cases == i.n_cases == 5
    assert a.n_events == i.n_events
    assert a.log_label == i.log_label
    assert a.log_label.startswith("Subset: 5 case pertama")
    # Batas >= jumlah case = seluruh log.
    assert discover(synth, ALPHA, case_limit=999).log_label == "Seluruh log (12 case)"


def test_errors_are_informative(synth, tiny_log):
    with pytest.raises(DiscoveryError, match="Algoritma tidak dikenal"):
        discover(synth, "heuristic")
    with pytest.raises(DiscoveryError, match="kosong"):
        discover(synth.iloc[0:0], ALPHA)
    with pytest.raises(DiscoveryError, match="Kolom wajib"):
        discover(synth.drop(columns=["timestamp"]), INDUCTIVE)
    with pytest.raises(DiscoveryError, match="negatif"):
        discover(tiny_log, ALPHA, case_limit=-1)


def test_pm4py_failure_is_wrapped(synth, monkeypatch):
    def boom(algorithm, log, params):
        raise RuntimeError("meledak")

    monkeypatch.setattr(disc, "_run_algorithm", boom)
    with pytest.raises(DiscoveryError, match="Alpha Miner gagal: RuntimeError: meledak"):
        discover(synth, ALPHA)
