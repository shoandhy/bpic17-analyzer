"""Panel Dataset & status (F01 & F08): impor XES umum, validasi atribut wajib, ringkasan log.

Pemilik: Anggota A (feat/a-loader & feat/t2-a-revisi-loader).
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

import pandas as pd
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from app.panels.base import BasePanel
from app.theme import INK, LAUNCH_ORANGE, SLATE
from app.worker import run_in_background
from core.durations import compute_case_durations
from core.loaded_log import LoadedLog
from core.loader import load_xes


def _import_pipeline(
    path: str | Path, progress: Callable[[int, str], None]
) -> tuple[pd.DataFrame, LoadedLog, pd.Series]:
    """Dijalankan di background worker: impor XES lalu hitung durasi per case."""
    df, loaded = load_xes(path, progress=progress)
    progress(95, "Menghitung durasi case…")
    durations = compute_case_durations(df)
    progress(100, "Selesai")
    return df, loaded, durations


class DatasetPanel(BasePanel):
    """Menampilkan kontrol impor XES, validasi atribut wajib, dan ringkasan dataset aktif."""

    title = "Dataset"

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._df: Optional[pd.DataFrame] = None
        self._loaded: Optional[LoadedLog] = None
        self._active_worker = None

        kicker = QLabel("F01 & F08 · IMPOR & VALIDASI EVENT LOG")
        kicker.setStyleSheet(f"color: {LAUNCH_ORANGE}; font-size: 11px; font-weight: 600;")
        heading = QLabel("Dataset & Status Impor XES")
        heading.setStyleSheet(f"color: {INK}; font-size: 22px; font-weight: 600;")
        subtitle = QLabel(
            "Impor event log XES (Sepsis Cases, BPIC17, atau log XES umum), "
            "validasi atribut wajib (case_id, activity, timestamp), dan ringkasan atribut."
        )
        subtitle.setStyleSheet(f"color: {SLATE}; font-size: 13px;")
        subtitle.setWordWrap(True)

        action_row = QHBoxLayout()
        self.btn_import = QPushButton("Impor File XES…")
        self.btn_import.setProperty("variant", "primary")
        self.btn_import.clicked.connect(self._on_import_clicked)
        action_row.addWidget(self.btn_import)
        action_row.addStretch(1)

        self.lbl_file = QLabel("Belum ada file XES dimuat")
        self.lbl_file.setWordWrap(True)
        self.lbl_status = QLabel("Menunggu impor file XES (tombol Impor atau File → Buka XES…)")
        self.lbl_status.setWordWrap(True)
        self.lbl_validation = QLabel("-")
        self.lbl_validation.setWordWrap(True)
        self.lbl_cases = QLabel("-")
        self.lbl_events = QLabel("-")
        self.lbl_activities = QLabel("-")
        self.lbl_timerange = QLabel("-")
        self.lbl_lifecycle = QLabel("-")
        self.lbl_resource = QLabel("-")

        info_box = QGroupBox("Informasi Dataset Aktif")
        form = QFormLayout(info_box)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        form.setVerticalSpacing(10)
        form.addRow("Nama file:", self.lbl_file)
        form.addRow("Status:", self.lbl_status)
        form.addRow("Validasi skema wajib:", self.lbl_validation)
        form.addRow("Jumlah case:", self.lbl_cases)
        form.addRow("Jumlah event:", self.lbl_events)
        form.addRow("Jumlah aktivitas unik:", self.lbl_activities)
        form.addRow("Rentang waktu (UTC):", self.lbl_timerange)
        form.addRow("Atribut lifecycle:transition:", self.lbl_lifecycle)
        form.addRow("Atribut org:resource:", self.lbl_resource)

        attr_box = QGroupBox("Atribut Event Tersedia")
        attr_layout = QVBoxLayout(attr_box)
        self.attr_list = QListWidget()
        attr_layout.addWidget(self.attr_list)

        warn_box = QGroupBox("Peringatan Impor")
        warn_layout = QVBoxLayout(warn_box)
        self.lbl_warnings = QLabel("Tidak ada peringatan.")
        self.lbl_warnings.setStyleSheet(f"color: {SLATE};")
        self.lbl_warnings.setWordWrap(True)
        warn_layout.addWidget(self.lbl_warnings)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(12)
        layout.addWidget(kicker)
        layout.addWidget(heading)
        layout.addWidget(subtitle)
        layout.addLayout(action_row)
        layout.addWidget(info_box)
        layout.addWidget(attr_box, 1)
        layout.addWidget(warn_box)

    def _on_import_clicked(self) -> None:
        win = self.window()
        if win is not self and hasattr(win, "open_xes_dialog"):
            win.open_xes_dialog()
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Impor File Event Log XES",
            "",
            "Event Log XES (*.xes *.xes.gz);;Semua file (*)",
        )
        if path:
            self.import_xes_path(path)

    def import_xes_path(self, path: str | Path) -> None:
        """Muat file XES di background worker untuk penggunaan panel mandiri."""
        p = Path(path)
        self.btn_import.setEnabled(False)
        self.lbl_status.setText(f"Memuat {p.name}…")
        self.lbl_validation.setText("Memvalidasi case_id, activity, dan timestamp…")

        worker = run_in_background(
            _import_pipeline,
            p,
            on_progress=self._on_import_progress,
            on_finished=self._on_import_finished,
            on_error=self._on_import_error,
        )
        self._active_worker = worker

    def _on_import_progress(self, percent: int, message: str) -> None:
        self.lbl_status.setText(f"{message} ({percent}%)")

    def _on_import_finished(self, payload: tuple[pd.DataFrame, LoadedLog, pd.Series]) -> None:
        self._active_worker = None
        self.btn_import.setEnabled(True)
        df, loaded, durations = payload
        self.set_log(df, durations)
        self.set_loaded(loaded)

    def _on_import_error(self, message: str, _traceback_text: str) -> None:
        self._active_worker = None
        self.btn_import.setEnabled(True)
        self.lbl_status.setText("Gagal memuat file XES")
        self.lbl_validation.setText(f"Tidak valid: {message}")
        QMessageBox.warning(self, "Gagal Impor XES", message)

    def set_log(self, df: pd.DataFrame, durations: pd.Series) -> None:
        """Perbarui ringkasan dataset dari DataFrame kanonik yang baru dimuat."""
        self._df = df
        n_cases = int(df["case_id"].nunique()) if len(df) else 0
        n_events = int(len(df))
        n_activities = int(df["activity"].nunique()) if n_events else 0

        self.lbl_cases.setText(f"{n_cases:,}")
        self.lbl_events.setText(f"{n_events:,}")
        self.lbl_activities.setText(f"{n_activities:,}")
        if n_events > 0:
            self.lbl_validation.setText(
                "Valid (case_id, activity, dan timestamp UTC tersedia)"
            )
        else:
            self.lbl_validation.setText("Log kosong (0 event)")

        if n_events > 0:
            t_min = df["timestamp"].min().isoformat(sep=" ", timespec="seconds")
            t_max = df["timestamp"].max().isoformat(sep=" ", timespec="seconds")
            self.lbl_timerange.setText(f"{t_min}  s/d  {t_max}")
        else:
            self.lbl_timerange.setText("-")

        has_lifecycle = bool(df["lifecycle"].notna().any()) if n_events else False
        if has_lifecycle:
            lc_vals = sorted(df["lifecycle"].dropna().astype(str).unique().tolist())
            self.lbl_lifecycle.setText(f"Tersedia ({', '.join(lc_vals)})")
        else:
            self.lbl_lifecycle.setText("Tidak tersedia / kosong")

        n_res = int(df["resource"].dropna().nunique()) if n_events else 0
        if n_res > 0:
            self.lbl_resource.setText(f"Tersedia ({n_res:,} resource unik)")
        else:
            self.lbl_resource.setText("Tidak tersedia / seluruhnya NA")

        if self._loaded is None:
            self.lbl_file.setText("(Log sintetis / memori)")
            self.lbl_status.setText("Log aktif dimuat")
            self.attr_list.clear()
            self.attr_list.addItems([str(c) for c in df.columns])

    def set_loaded(self, loaded: LoadedLog) -> None:
        """Perbarui nama file, status, daftar atribut asli XES, dan peringatan."""
        self._loaded = loaded
        self.lbl_file.setText(f"{loaded.path.name} ({loaded.path})")
        self.lbl_status.setText("Berhasil dimuat ke skema kanonik")
        self.lbl_validation.setText(
            "Valid (case:concept:name, concept:name, dan time:timestamp tersedia)"
        )
        self.lbl_cases.setText(f"{loaded.n_cases:,}")
        self.lbl_events.setText(f"{loaded.n_events:,}")

        self.attr_list.clear()
        if loaded.attributes:
            self.attr_list.addItems(loaded.attributes)

        if loaded.warnings:
            self.lbl_warnings.setText("\n".join(f"• {w}" for w in loaded.warnings))
        else:
            self.lbl_warnings.setText("Tidak ada peringatan.")

    def reset(self) -> None:
        """Kosongkan tampilan peringatan/status hasil tanpa menghapus log aktif."""
        if self._df is None:
            self.lbl_file.setText("Belum ada file XES dimuat")
            self.lbl_status.setText("Menunggu impor file XES (tombol Impor atau File → Buka XES…)")
            self.lbl_validation.setText("-")
            self.lbl_cases.setText("-")
            self.lbl_events.setText("-")
            self.lbl_activities.setText("-")
            self.lbl_timerange.setText("-")
            self.lbl_lifecycle.setText("-")
            self.lbl_resource.setText("-")
            self.attr_list.clear()
            self.lbl_warnings.setText("Tidak ada peringatan.")
