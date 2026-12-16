"""Panel Evaluasi Kualitas Model: F11 (Soundness) & F12 (4 Dimensi Kualitas).

Pemilik: Anggota D (feat/t2-d-evaluasi).
Menjalankan ``analyses.model_evaluation.evaluate_model`` di background lewat ``app.worker``.
"""

from __future__ import annotations

from typing import Any, Optional

import pandas as pd
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableView,
    QHeaderView,
    QTextEdit,
    QVBoxLayout,
)

from analyses.model_evaluation import ModelEvaluationResult, evaluate_model
from app.panels.base import BasePanel
from app.panels.case_explorer import DataFrameModel
from app.worker import run_in_background


class _MetricCard(QFrame):
    """Kartu tampilan satu metrik kualitas model (nilai atau N/A + penyebab)."""

    def __init__(self, title: str, parent=None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setProperty("card", True)

        self.lbl_title = QLabel(title)
        self.lbl_title.setStyleSheet("color: #707070; font-size: 12px; font-weight: 600;")
        self.lbl_value = QLabel("—")
        self.lbl_value.setStyleSheet("font-size: 22px; font-weight: 700; color: #1d1d1f;")
        self.lbl_note = QLabel("")
        self.lbl_note.setWordWrap(True)
        self.lbl_note.setStyleSheet("color: #707070; font-size: 11.5px;")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(4)
        lay.addWidget(self.lbl_title)
        lay.addWidget(self.lbl_value)
        lay.addWidget(self.lbl_note, 1)

    def set_value(self, text: str, note: str = "") -> None:
        self.lbl_value.setText(text)
        self.lbl_note.setText(note)


class EvaluationPanel(BasePanel):
    """Panel F11 (Correctness/Soundness) & F12 (4 Dimensi Kualitas Model). Pemilik: Anggota D."""

    title = "Evaluasi Model"

    #: Dipancarkan saat evaluasi selesai (membawa ``ModelEvaluationResult``).
    evaluation_ready = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._df: Optional[pd.DataFrame] = None
        self._durations: Optional[pd.Series] = None
        self._net: Any = None
        self._im: Any = None
        self._fm: Any = None
        self._model_name: str = ""
        self._saved_models: dict[str, tuple[Any, Any, Any]] = {}
        self._last_result: Optional[ModelEvaluationResult] = None
        self._running = False
        self._build_ui()

    def _build_ui(self) -> None:
        title_lbl = QLabel("Evaluasi Correctness & Kualitas Model")
        title_lbl.setStyleSheet("font-size: 20px; font-weight: 700; color: #1d1d1f;")
        header = QLabel(
            "Mengukur Soundness, Fitness (log_fitness), Precision, Generalization, "
            "dan Simplicity menggunakan fungsi bawaan PM4Py parameter default."
        )
        header.setWordWrap(True)
        header.setStyleSheet("color: #707070; font-size: 13px;")

        self.cmb_model = QComboBox()
        self.cmb_model.setMinimumWidth(260)
        self.cmb_model.setEnabled(False)
        self.cmb_model.currentIndexChanged.connect(self._on_model_selected)
        model_pick_row = QHBoxLayout()
        model_pick_row.addWidget(QLabel("Model tersimpan:"))
        model_pick_row.addWidget(self.cmb_model, 1)

        self.lbl_model_info = QLabel("Model aktif: belum ada model Petri net.")
        self.lbl_pm4py = QLabel("Versi PM4Py: —")
        self.lbl_pm4py.setStyleSheet("color: #707070;")

        self.btn_evaluate = QPushButton("Jalankan Evaluasi Model")
        self.btn_evaluate.setProperty("variant", "primary")
        self.btn_evaluate.setEnabled(False)
        self.btn_evaluate.clicked.connect(self.run_evaluation)

        self.lbl_status = QLabel("Muat event log dan model Petri net terlebih dahulu.")
        self.lbl_status.setStyleSheet("color: #707070;")

        top_bar = QHBoxLayout()
        info_col = QVBoxLayout()
        info_col.addLayout(model_pick_row)
        info_col.addWidget(self.lbl_model_info)
        info_col.addWidget(self.lbl_pm4py)
        top_bar.addLayout(info_col, 1)
        top_bar.addWidget(self.btn_evaluate)

        # Correctness (Soundness)
        sound_box = QGroupBox("Correctness (Soundness)")
        sound_lay = QVBoxLayout(sound_box)
        self.lbl_soundness = QLabel("Status: —")
        self.lbl_soundness.setStyleSheet("font-size: 15px; font-weight: 700; color: #1d1d1f;")
        self.txt_diagnostics = QTextEdit()
        self.txt_diagnostics.setReadOnly(True)
        self.txt_diagnostics.setMaximumHeight(110)
        self.txt_diagnostics.setPlaceholderText("Diagnostik soundness / penyebab N/A akan tampil di sini.")
        sound_lay.addWidget(self.lbl_soundness)
        sound_lay.addWidget(self.txt_diagnostics)

        # Empat Dimensi Kualitas Model (kartu langsung di atas kanvas, tidak nested)
        quality_lbl = QLabel("Empat Dimensi Kualitas Model")
        quality_lbl.setStyleSheet("font-size: 15px; font-weight: 600; color: #1d1d1f; margin-top: 6px;")
        grid = QGridLayout()
        grid.setSpacing(12)
        self.card_fitness = _MetricCard("Fitness (log_fitness)")
        self.card_precision = _MetricCard("Precision")
        self.card_generalization = _MetricCard("Generalization")
        self.card_simplicity = _MetricCard("Simplicity")
        grid.addWidget(self.card_fitness, 0, 0)
        grid.addWidget(self.card_precision, 0, 1)
        grid.addWidget(self.card_generalization, 1, 0)
        grid.addWidget(self.card_simplicity, 1, 1)

        layout = QVBoxLayout(self)
        layout.addWidget(title_lbl)
        layout.addWidget(header)
        layout.addLayout(top_bar)
        layout.addWidget(self.lbl_status)
        layout.addWidget(sound_box)
        layout.addWidget(quality_lbl)
        layout.addLayout(grid, 1)

        # Tabel perbandingan seluruh model yang sudah dievaluasi pada log aktif
        cmp_bar = QHBoxLayout()
        cmp_lbl = QLabel("Tabel Perbandingan Model (log evaluasi aktif)")
        cmp_lbl.setStyleSheet("font-size: 15px; font-weight: 600; color: #1d1d1f; margin-top: 6px;")
        self.btn_clear_cmp = QPushButton("Kosongkan Tabel")
        self.btn_clear_cmp.clicked.connect(self.clear_comparison)
        cmp_bar.addWidget(cmp_lbl)
        cmp_bar.addStretch(1)
        cmp_bar.addWidget(self.btn_clear_cmp)
        self._compared: dict[str, ModelEvaluationResult] = {}
        self.cmp_model = DataFrameModel()
        self.cmp_table = QTableView()
        self.cmp_table.setModel(self.cmp_model)
        self.cmp_table.verticalHeader().setVisible(False)
        self.cmp_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.cmp_table.setMinimumHeight(190)
        self.lbl_cmp_note = QLabel("")
        self.lbl_cmp_note.setWordWrap(True)
        self.lbl_cmp_note.setStyleSheet("color: #707070; font-size: 11.5px;")
        layout.addLayout(cmp_bar)
        layout.addWidget(self.cmp_table)
        layout.addWidget(self.lbl_cmp_note)

    # --- Kontrak BasePanel ---------------------------------------------------------------
    def set_log(self, df: pd.DataFrame, durations: pd.Series) -> None:
        self._df = df
        self._durations = durations
        # Model lama ditemukan dari log sebelumnya: buang agar tidak dievaluasi pada log baru.
        self._net = self._im = self._fm = None
        self._model_name = ""
        self._saved_models.clear()
        self.cmb_model.blockSignals(True)
        self.cmb_model.clear()
        self.cmb_model.setEnabled(False)
        self.cmb_model.blockSignals(False)
        self.lbl_model_info.setText("Model aktif: belum ada model Petri net.")
        self._compared.clear()
        self._refresh_comparison()
        self.reset()
        self._update_ready_state()

    def set_model(self, net: Any, im: Any, fm: Any, model_name: str = "") -> None:
        """Terima model Petri net hasil discovery (F09) untuk dievaluasi."""
        self._net = net
        self._im = im
        self._fm = fm
        self._model_name = model_name or "Petri Net"
        if net is not None:
            self._saved_models[self._model_name] = (net, im, fm)
            self.cmb_model.blockSignals(True)
            idx = self.cmb_model.findData(self._model_name)
            if idx < 0:
                self.cmb_model.addItem(self._model_name, self._model_name)
                idx = self.cmb_model.count() - 1
            self.cmb_model.setCurrentIndex(idx)
            self.cmb_model.setEnabled(True)
            self.cmb_model.blockSignals(False)
        self.lbl_model_info.setText(f"Model aktif: <b>{self._model_name}</b>")
        self.reset()
        self._update_ready_state()

    def _on_model_selected(self, index: int) -> None:
        if index < 0 or self._running:
            return
        name = self.cmb_model.itemData(index)
        if name and name in self._saved_models:
            net, im, fm = self._saved_models[name]
            self.set_model(net, im, fm, model_name=name)

    def reset(self) -> None:
        self._last_result = None
        self.lbl_soundness.setText("Status: —")
        self.txt_diagnostics.clear()
        self.lbl_pm4py.setText("Versi PM4Py: —")
        for card in (
            self.card_fitness,
            self.card_precision,
            self.card_generalization,
            self.card_simplicity,
        ):
            card.set_value("—", "")

    def clear_comparison(self) -> None:
        self._compared.clear()
        self._refresh_comparison()

    def comparison_frame(self) -> pd.DataFrame:
        """Tabel: baris Parameter (Soundness + 4 metrik), kolom tiap model."""
        if not self._compared:
            return pd.DataFrame()
        data: dict[str, list[str]] = {
            "Parameter": ["Soundness", "Fitness", "Precision", "Generalization", "Simplicity"]}
        for name, r in self._compared.items():
            data[name] = [r.soundness.status] + [m.display_value for m in r.metrics()]
        return pd.DataFrame(data)

    def _refresh_comparison(self) -> None:
        self.cmp_model.set_frame(self.comparison_frame())
        notes = []
        for name, r in self._compared.items():
            if r.soundness.error:
                notes.append(f"{name}: soundness N/A — {r.soundness.error}")
            elif r.soundness.is_sound is False:
                reasons = [ln.strip() for ln in (r.soundness.diagnostics or "").splitlines()
                           if ln.strip() and ln.strip() not in ("Input is ok.",)
                           and not ln.strip().startswith("Petri Net is a workflow net")]
                reason = reasons[0] if reasons else "lihat diagnostik WOFLAN"
                if len(reason) > 220:
                    reason = reason[:220] + "…"
                notes.append(f"{name}: Not Sound — {reason}")
            for m in r.metrics():
                if m.error:
                    notes.append(f"{name}: {m.name} N/A — {m.error}")
        self.lbl_cmp_note.setText("\n".join(notes))

    def last_result(self) -> Optional[ModelEvaluationResult]:
        return self._last_result

    def _update_ready_state(self) -> None:
        ready = (
            self._df is not None
            and not self._df.empty
            and self._net is not None
            and not self._running
        )
        self.btn_evaluate.setEnabled(ready)
        if ready:
            self.lbl_status.setText("Siap menjalankan evaluasi F11 & F12.")
        elif self._df is None or self._df.empty:
            self.lbl_status.setText("Belum ada event log dimuat.")
        elif self._net is None:
            self.lbl_status.setText("Belum ada model Petri net dari Process Discovery.")

    # --- Eksekusi background -------------------------------------------------------------
    def run_evaluation(self) -> None:
        if self._df is None or self._net is None or self._running:
            return
        self._running = True
        self.reset()  # jangan tampilkan hasil lama saat menjalankan evaluasi baru
        self.btn_evaluate.setEnabled(False)
        self.lbl_status.setText(f"Mengevaluasi model {self._model_name}…")
        run_in_background(
            evaluate_model,
            self._df,
            self._net,
            self._im,
            self._fm,
            self._model_name,
            on_progress=self._on_progress,
            on_finished=self._on_finished,
            on_error=self._on_error,
        )

    def _on_progress(self, percent: int, message: str) -> None:
        if self._running:
            self.lbl_status.setText(f"[{percent}%] {message}")

    def _on_finished(self, result: ModelEvaluationResult) -> None:
        self._running = False
        self._last_result = result
        self.lbl_pm4py.setText(f"Versi PM4Py: {result.pm4py_version}")

        snd = result.soundness
        self.lbl_soundness.setText(f"Status: {snd.status}")
        if snd.error:
            self.txt_diagnostics.setPlainText(f"Gagal memeriksa soundness:\n{snd.error}")
        elif snd.diagnostics:
            self.txt_diagnostics.setPlainText(snd.diagnostics)
        else:
            self.txt_diagnostics.setPlainText("Tidak ada catatan diagnostik tambahan.")

        self.card_fitness.set_value(
            result.fitness.display_value,
            result.fitness.error or "Token-based replay (log_fitness)",
        )
        self.card_precision.set_value(
            result.precision.display_value,
            result.precision.error or "Token-based replay precision",
        )
        self.card_generalization.set_value(
            result.generalization.display_value,
            result.generalization.error or "Token-based replay generalization",
        )
        self.card_simplicity.set_value(
            result.simplicity.display_value,
            result.simplicity.error or "Petri net simplicity (default)",
        )

        self._compared[result.model_name] = result
        self._refresh_comparison()
        self.lbl_status.setText(f"Evaluasi selesai untuk {result.model_name}.")
        self._update_ready_state()
        self.evaluation_ready.emit(result)

    def _on_error(self, message: str, details: str) -> None:
        self._running = False
        self.reset()
        self.lbl_status.setText(f"Evaluasi gagal: {message}")
        self._update_ready_state()
        box = QMessageBox(QMessageBox.Icon.Critical, "Error Evaluasi Model", message, parent=self)
        if details:
            box.setDetailedText(details)
        box.exec()
