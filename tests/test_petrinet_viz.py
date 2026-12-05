"""Unit test pytest-qt untuk F10 Visualisasi Petri Net (Anggota C, feat/t2-c-petrinet-viz)."""

from __future__ import annotations

import pytest
from pm4py.objects.petri_net.obj import Marking, PetriNet
from pm4py.objects.petri_net.utils import petri_utils
from PySide6.QtGui import QImage

from analyses.discovery import ALPHA, INDUCTIVE, discover
from app.panels.base import BasePanel
from app.panels.petrinet_viz_panel import PetriNetRenderError, PetriNetVizPanel
from tests.fixtures.make_synthetic import make_synthetic_log, synthetic_durations


@pytest.fixture
def panel(qtbot, monkeypatch):
    p = PetriNetVizPanel()
    qtbot.addWidget(p)
    p.resize(900, 620)
    p.dialogs = []
    monkeypatch.setattr(p, "_show_error", lambda t, m: p.dialogs.append((t, m)))
    return p


@pytest.fixture(scope="module")
def synth_data():
    df = make_synthetic_log()
    durs = synthetic_durations(df)
    alpha = discover(df, ALPHA)
    inductive = discover(df, INDUCTIVE)
    return df, durs, alpha, inductive


def _build_large_petri_net(n_steps: int = 50) -> tuple[PetriNet, Marking, Marking]:
    """Bangun Petri net sintetis besar (n_steps+1 place, n_steps transition) untuk uji skala."""
    net = PetriNet("large_test_net")
    places = [PetriNet.Place(f"p_{i}") for i in range(n_steps + 1)]
    for p in places:
        net.places.add(p)
    for i in range(n_steps):
        lbl = None if i % 5 == 0 else f"Aktivitas Langkah {i}"
        t = PetriNet.Transition(f"t_{i}", lbl)
        net.transitions.add(t)
        petri_utils.add_arc_from_to(places[i], t, net)
        petri_utils.add_arc_from_to(t, places[i + 1], net)
    # Tambah satu back-edge (loop) untuk menguji ketahanan layout terhadap siklus
    t_loop = PetriNet.Transition("t_loop", "Ulang Proses")
    net.transitions.add(t_loop)
    petri_utils.add_arc_from_to(places[n_steps - 1], t_loop, net)
    petri_utils.add_arc_from_to(t_loop, places[1], net)

    im = Marking({places[0]: 1})
    fm = Marking({places[-1]: 1})
    return net, im, fm


# --- Kontrak & state awal ----------------------------------------------------------------

def test_panel_follows_base_contract():
    assert issubclass(PetriNetVizPanel, BasePanel)
    assert "set_log" in PetriNetVizPanel.__dict__


def test_initial_empty_state_disables_controls(panel):
    assert not panel.has_diagram()
    assert not panel.btn_zoom_in.isEnabled()
    assert not panel.btn_zoom_out.isEnabled()
    assert not panel.btn_fit.isEnabled()
    assert not panel.btn_export_png.isEnabled()
    assert not panel.btn_export_svg.isEnabled()
    assert "belum ada model" in panel.lbl_model.text().lower()


# --- Render Alpha Miner & Inductive Miner ------------------------------------------------

def test_render_alpha_miner_petri_net(qtbot, panel, synth_data):
    _df, _durs, alpha, _inductive = synth_data
    with qtbot.waitSignal(panel.rendered, timeout=5000):
        ok = panel.set_model(alpha.net, alpha.initial_marking, alpha.final_marking, alpha.model_name)

    assert ok is True
    assert panel.has_diagram()
    assert len(panel.view.scene().items()) > 0
    assert panel.btn_zoom_in.isEnabled()
    assert panel.btn_fit.isEnabled()
    assert panel.btn_export_png.isEnabled()
    assert panel.btn_export_svg.isEnabled()

    summary = panel.summary()
    assert summary is not None
    assert summary.n_places == len(alpha.net.places)
    assert summary.n_transitions == len(alpha.net.transitions)
    assert summary.n_arcs == len(alpha.net.arcs)
    assert "start:1" in panel.lbl_markings.text()
    assert "end:1" in panel.lbl_markings.text()


def test_render_inductive_miner_via_discovery_result(qtbot, panel, synth_data):
    _df, _durs, _alpha, inductive = synth_data
    with qtbot.waitSignal(panel.rendered, timeout=5000):
        ok = panel.set_discovery_result(inductive)

    assert ok is True
    assert panel.has_diagram()
    summary = panel.summary()
    assert summary is not None
    assert summary.n_places == len(inductive.net.places)
    assert summary.n_transitions == len(inductive.net.transitions)
    assert summary.n_silent > 0  # Inductive Miner menghasilkan silent transition (tau)
    assert "silent" in panel.lbl_model.text().lower()
    assert "source:1" in panel.lbl_markings.text()
    assert "sink:1" in panel.lbl_markings.text()


# --- Kontrol Zoom & Fit-to-View ----------------------------------------------------------

def test_zoom_in_out_reset_and_fit_to_view(panel, synth_data):
    _df, _durs, _alpha, inductive = synth_data
    assert panel.set_discovery_result(inductive)

    panel.zoom_reset()
    assert panel.zoom_factor() == pytest.approx(1.0)
    assert panel.lbl_zoom.text() == "100%"

    panel.zoom_in()
    zoomed_in = panel.zoom_factor()
    assert zoomed_in > 1.0

    panel.zoom_out()
    assert panel.zoom_factor() == pytest.approx(1.0, rel=1e-3)

    panel.zoom_out()
    assert panel.zoom_factor() < 1.0

    panel.fit_to_view()
    assert panel.zoom_factor() > 0.0

    # Toggle nama place tetap merender ulang tanpa error
    panel.chk_place_names.setChecked(False)
    assert panel.has_diagram()
    panel.chk_place_names.setChecked(True)
    assert panel.has_diagram()


# --- Ekspor PNG & SVG --------------------------------------------------------------------

def test_export_png_and_svg_succeed(panel, synth_data, tmp_path):
    _df, _durs, _alpha, inductive = synth_data
    assert panel.set_discovery_result(inductive)

    png_path = panel.export_image(tmp_path / "inductive_net.png")
    assert png_path.exists() and png_path.stat().st_size > 0
    raw_png = png_path.read_bytes()
    assert raw_png[:8] == b"\x89PNG\r\n\x1a\n"
    img = QImage(str(png_path))
    assert not img.isNull() and img.width() > 0 and img.height() > 0

    svg_path = panel.export_image(tmp_path / "inductive_net.svg")
    assert svg_path.exists() and svg_path.stat().st_size > 0
    svg_text = svg_path.read_text(encoding="utf-8")
    assert "<svg" in svg_text and "</svg>" in svg_text


def test_export_without_diagram_raises_cleanly(panel, tmp_path):
    with pytest.raises(PetriNetRenderError):
        panel.export_image(tmp_path / "empty.png")


# --- Penanganan model kosong, gagal render, model besar, & ganti log ---------------------

def test_empty_or_none_model_shows_informative_message_without_crash(panel, synth_data):
    _df, _durs, alpha, _inductive = synth_data
    assert panel.set_discovery_result(alpha)
    assert panel.has_diagram()

    # None -> membersihkan diagram lama tanpa crash
    assert panel.set_model(None, None, None) is False
    assert not panel.has_diagram()
    assert not panel.btn_export_png.isEnabled()

    # PetriNet kosong (0 place, 0 transition) -> pesan informatif, tidak crash
    empty_net = PetriNet("kosong")
    assert panel.set_model(empty_net, Marking(), Marking(), "Model Kosong") is False
    assert not panel.has_diagram()
    assert "kosong" in panel.lbl_status.text().lower()
    assert panel.last_error


def test_invalid_model_clears_previous_diagram_and_emits_error(qtbot, panel, synth_data):
    _df, _durs, alpha, _inductive = synth_data
    assert panel.set_discovery_result(alpha)

    with qtbot.waitSignal(panel.render_failed, timeout=3000) as blocker:
        ok = panel.set_model(object(), {}, {}, "Model Rusak")

    assert ok is False
    assert not panel.has_diagram()  # hasil lama dibersihkan, tidak tersisa
    assert len(panel.view.scene().items()) == 0
    assert blocker.args[0] == panel.last_error
    assert "gagal" in panel.lbl_status.text().lower()


def test_large_model_with_loop_renders_and_exports(panel, tmp_path):
    net, im, fm = _build_large_petri_net(n_steps=50)
    assert panel.set_model(net, im, fm, "Model Besar Uji") is True
    assert panel.has_diagram()
    assert "besar" in panel.lbl_status.text().lower()

    png_path = panel.export_image(tmp_path / "large.png")
    svg_path = panel.export_image(tmp_path / "large.svg")
    assert png_path.exists() and png_path.stat().st_size > 0
    assert svg_path.exists() and svg_path.stat().st_size > 0


def test_set_log_clears_stale_model(panel, synth_data):
    df, durs, alpha, _inductive = synth_data
    assert panel.set_discovery_result(alpha)
    assert panel.has_diagram()

    panel.set_log(df, durs)
    assert not panel.has_diagram()
    assert not panel.btn_export_png.isEnabled()
