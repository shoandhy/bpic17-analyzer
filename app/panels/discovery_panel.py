"""Panel F09 Process Discovery: pilih Alpha Miner / Inductive Miner, jalankan di background.

Pemilik: Anggota B (feat/t2-b-discovery).

* Discovery berjalan lewat ``app.worker.run_in_background`` (bukan di thread UI).
* Satu model pada satu waktu: menjalankan ulang langsung membuang hasil sebelumnya,
  dan hasil dari run yang sudah usang (mis. log diganti saat discovery berjalan) diabaikan.
* Jika gagal: pesan error informatif ditampilkan dan TIDAK ada hasil lama yang tampil.
* Sinyal ``model_ready(object)`` membawa ``DiscoveryResult`` (berisi net, im, fm) untuk
  panel lain (visualisasi C, evaluasi D lewat ``set_model(net, im, fm, model_name)``).
"""

from __future__ import annotations

from typing import Optional

import pandas as pd
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from analyses.discovery import ALGORITHM_LABELS, HEURISTIC, INDUCTIVE, DEFAULT_PARAMS, DiscoveryResult, discover
from app.panels.base import BasePanel
from app.worker import run_in_background

_EMPTY = "—"


def format_params(params: dict) -> str:
    return ", ".join(f"{k}={v}" for k, v in params.items()) if params else "default PM4Py"


class DiscoveryPanel(BasePanel):
    """Pemilik: Anggota B."""

    title = "Process Discovery"
    model_ready = Signal(object)  # DiscoveryResult

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._df: Optional[pd.DataFrame] = None
        self._result: Optional[DiscoveryResult] = None
        self._running = False
        self._token = 0  # menandai run terbaru; hasil run lama diabaikan
        self.last_error: str = ""
        self._build_ui()
        self._update_ready_state()

    # --- UI ------------------------------------------------------------------------------
    def _build_ui(self) -> None:
        title_lbl = QLabel("Process Discovery")
        title_lbl.setStyleSheet("font-size: 22px; font-weight: 700; color: #1d1d1f;")
        subtitle = QLabel(
            "Menemukan model Petri net dari event log aktif dengan Alpha Miner (parameter "
            "default), Inductive Miner (noise_threshold, baseline 0.0), atau Heuristic Miner "
            "(dependency_threshold, default 0.5) pada event log yang sama."
        )
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet("color: #707070; font-size: 13px;")

        self.cmb_algorithm = QComboBox()
        for key, label in ALGORITHM_LABELS.items():
            self.cmb_algorithm.addItem(f"{label} ({format_params(DEFAULT_PARAMS[key])})", key)

        self.spn_cases = QSpinBox()
        self.spn_cases.setRange(0, 10_000_000)
        self.spn_cases.setSpecialValueText("Semua case")
        self.spn_cases.setMinimumWidth(145)
        self.spn_cases.setToolTip(
            "0 = seluruh log. Isi angka hanya jika seluruh log gagal; subset diambil dari "
            "N case pertama (urut case_id) dan dilabeli jelas."
        )

        # Parameter yang bisa diubah: noise (Inductive) / dependency threshold (Heuristic).
        self.lbl_param = QLabel("Noise:")
        self.spn_param = QDoubleSpinBox()
        self.spn_param.setRange(0.0, 1.0)
        self.spn_param.setSingleStep(0.1)
        self.spn_param.setDecimals(2)
        self.spn_param.setToolTip(
            "Inductive: noise_threshold (0 = tidak ada perilaku dibuang). "
            "Heuristic: dependency_threshold (default 0.5). Alpha tidak punya parameter."
        )
        self.cmb_algorithm.currentIndexChanged.connect(self._on_algorithm_changed)

        self.btn_run = QPushButton("Jalankan Discovery")
        self.btn_run.setProperty("variant", "primary")
        self.btn_run.clicked.connect(self.run_discovery)

        ctrl_card = QFrame()
        ctrl_card.setProperty("card", True)
        controls = QHBoxLayout(ctrl_card)
        controls.setContentsMargins(14, 12, 14, 12)
        controls.setSpacing(10)
        controls.addWidget(QLabel("Algoritma:"))
        controls.addWidget(self.cmb_algorithm, 1)
        controls.addWidget(QLabel("Batas case:"))
        controls.addWidget(self.spn_cases)
        controls.addWidget(self.lbl_param)
        controls.addWidget(self.spn_param)
        controls.addWidget(self.btn_run)

        self.lbl_status = QLabel()
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet("color: #707070; font-size: 12.5px; padding-left: 2px;")

        meta_title = QLabel("Metadata Eksperimen")
        meta_title.setStyleSheet("font-size: 15px; font-weight: 600; color: #1d1d1f; margin-top: 6px;")

        meta_grid = QGridLayout()
        meta_grid.setSpacing(10)
        self.meta_labels: dict[str, QLabel] = {}
        meta_specs = [
            ("algorithm", "Algoritma"),
            ("parameters", "Parameter"),
            ("log", "Event Log"),
            ("n_cases", "Jumlah Case"),
            ("n_events", "Jumlah Event"),
            ("n_activities", "Jumlah Aktivitas"),
            ("pm4py_version", "Versi PM4Py"),
            ("discovery_seconds", "Waktu Discovery"),
            ("model_size", "Ukuran Petri Net"),
        ]
        for idx, (key, text) in enumerate(meta_specs):
            card = QFrame()
            card.setProperty("card", True)
            c_lay = QVBoxLayout(card)
            c_lay.setContentsMargins(14, 10, 14, 10)
            c_lay.setSpacing(4)
            cap = QLabel(text)
            cap.setStyleSheet("color: #707070; font-size: 11.5px; font-weight: 500;")
            lbl = QLabel(_EMPTY)
            lbl.setWordWrap(True)
            lbl.setStyleSheet("color: #1d1d1f; font-size: 14px; font-weight: 600;")
            self.meta_labels[key] = lbl
            c_lay.addWidget(cap)
            c_lay.addWidget(lbl)
            meta_grid.addWidget(card, idx // 3, idx % 3)

        note = QLabel(
            "Waktu discovery hanya mengukur pemanggilan fungsi discovery PM4Py "
            "(tidak termasuk impor file dan render)."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #707070; font-size: 11.5px;")

        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.addWidget(title_lbl)
        layout.addWidget(subtitle)
        layout.addWidget(ctrl_card)
        layout.addWidget(self.lbl_status)
        layout.addWidget(meta_title)
        layout.addLayout(meta_grid)
        layout.addWidget(note)
        layout.addStretch(1)
        self._on_algorithm_changed()

    def _param_key(self) -> Optional[str]:
        algo = self.selected_algorithm()
        if algo == INDUCTIVE:
            return "noise_threshold"
        if algo == HEURISTIC:
            return "dependency_threshold"
        return None

    def _on_algorithm_changed(self, *_args) -> None:
        key = self._param_key()
        self.spn_param.setEnabled(key is not None)
        self.lbl_param.setText("Dependency:" if key == "dependency_threshold" else "Noise:")
        if key is not None:
            self.spn_param.setValue(float(DEFAULT_PARAMS[self.selected_algorithm()][key]))

    # --- Kontrak BasePanel ---------------------------------------------------------------
    def set_log(self, df: pd.DataFrame, durations: pd.Series) -> None:
        self._df = df
        self._token += 1  # hasil discovery untuk log lama tidak boleh muncul
        self._running = False
        self.reset()
        self._update_ready_state()

    def reset(self) -> None:
        """Buang model & metadata yang tampil (log tetap dipegang)."""
        self._result = None
        self.last_error = ""
        for lbl in self.meta_labels.values():
            lbl.setText(_EMPTY)

    # --- API publik ----------------------------------------------------------------------
    def result(self) -> Optional[DiscoveryResult]:
        return self._result

    def selected_algorithm(self) -> str:
        return str(self.cmb_algorithm.currentData())

    def set_algorithm(self, algorithm: str) -> None:
        idx = self.cmb_algorithm.findData(algorithm)
        if idx < 0:
            raise ValueError(f"Algoritma tidak dikenal: {algorithm!r}")
        self.cmb_algorithm.setCurrentIndex(idx)

    def run_discovery(self) -> None:
        if self._df is None or self._running:
            return
        algorithm = self.selected_algorithm()
        case_limit = int(self.spn_cases.value()) or None
        key = self._param_key()
        algo_params = {key: float(self.spn_param.value())} if key else {}
        self._running = True
        self._token += 1
        token = self._token
        self.reset()  # jangan tampilkan hasil lama selama/setelah run baru
        self._set_status(f"Menjalankan {ALGORITHM_LABELS[algorithm]}…", error=False)
        self._update_ready_state()
        run_in_background(
            discover,
            self._df,
            algorithm,
            case_limit=case_limit,
            **algo_params,
            on_finished=lambda res, t=token: self._on_finished(t, res),
            on_error=lambda msg, det, t=token: self._on_error(t, msg, det),
        )

    # --- Callback worker -----------------------------------------------------------------
    def _on_finished(self, token: int, result: DiscoveryResult) -> None:
        if token != self._token:
            return  # hasil usang
        self._running = False
        self._result = result
        m = result.metadata()
        self.meta_labels["algorithm"].setText(m["algorithm"])
        self.meta_labels["parameters"].setText(format_params(m["parameters"]))
        self.meta_labels["log"].setText(m["log"])
        self.meta_labels["n_cases"].setText(f"{m['n_cases']:,}")
        self.meta_labels["n_events"].setText(f"{m['n_events']:,}")
        self.meta_labels["n_activities"].setText(f"{m['n_activities']:,}")
        self.meta_labels["pm4py_version"].setText(m["pm4py_version"])
        self.meta_labels["discovery_seconds"].setText(f"{m['discovery_seconds']:.3f} detik")
        self.meta_labels["model_size"].setText(
            f"{m['n_places']} place, {m['n_transitions']} transition, {m['n_arcs']} arc"
        )
        self._set_status(
            f"{result.algorithm_label} selesai dalam {result.discovery_seconds:.3f} detik.",
            error=False,
        )
        self._update_ready_state()
        self.model_ready.emit(result)

    def _on_error(self, token: int, message: str, details: str) -> None:
        if token != self._token:
            return
        self._running = False
        self.reset()
        self.last_error = message
        self._set_status(f"Discovery gagal: {message}", error=True)
        self._update_ready_state()
        self._show_error(message, details)

    def _show_error(self, message: str, details: str) -> None:
        """Dialog error (non-blocking). Dapat di-monkeypatch di test."""
        box = QMessageBox(QMessageBox.Icon.Critical, "Process Discovery gagal", message, parent=self)
        if details:
            box.setDetailedText(details)
        box.open()

    # --- Helper --------------------------------------------------------------------------
    def _set_status(self, text: str, error: bool) -> None:
        self.lbl_status.setText(text)
        self.lbl_status.setStyleSheet("color: #c62828;" if error else "")

    def _update_ready_state(self) -> None:
        has_log = self._df is not None and not self._df.empty
        self.btn_run.setEnabled(has_log and not self._running)
        if not has_log and not self._running:
            self._set_status("Muat event log terlebih dahulu (File → Buka XES…).", error=False)
