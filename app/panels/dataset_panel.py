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
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from app.panels.base import BasePanel
from app.theme import INK, SLATE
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

        heading = QLabel("Impor & Validasi Event Log XES")
        heading.setStyleSheet(f"color: {INK}; font-size: 20px; font-weight: 700;")
        subtitle = QLabel(
            "Muat berkas event log standar IEEE XES (.xes / .xes.gz), periksa kelengkapan skema wajib "
            "(Case ID, aktivitas, timestamp UTC), serta tinjau daftar atribut yang tersedia."
        )
        subtitle.setStyleSheet(f"color: {SLATE}; font-size: 12.5px;")
        subtitle.setWordWrap(True)

        # --- Kartu banner file aktif + tombol impor ---
        banner_card = QFrame()
        banner_card.setProperty("card", True)
        banner_lay = QHBoxLayout(banner_card)
        banner_lay.setContentsMargins(16, 14, 16, 14)
        banner_lay.setSpacing(16)

        file_info_col = QVBoxLayout()
        file_info_col.setSpacing(3)
        lbl_file_cap = QLabel("Berkas Event Log Aktif")
        lbl_file_cap.setStyleSheet(f"color: {SLATE}; font-size: 11.5px; font-weight: 600;")
        self.lbl_file = QLabel("Belum ada file XES dimuat")
        self.lbl_file.setStyleSheet(f"color: {INK}; font-size: 15px; font-weight: 700;")
        self.lbl_file.setWordWrap(True)
        self.lbl_status = QLabel("Klik 'Impor File XES…' atau menu File → Buka XES… (Ctrl+O) untuk memulai.")
        self.lbl_status.setStyleSheet(f"color: {SLATE}; font-size: 12px;")
        self.lbl_status.setWordWrap(True)
        file_info_col.addWidget(lbl_file_cap)
        file_info_col.addWidget(self.lbl_file)
        file_info_col.addWidget(self.lbl_status)

        self.btn_import = QPushButton("Impor File XES…")
        self.btn_import.setProperty("variant", "primary")
        self.btn_import.setMinimumWidth(155)
        self.btn_import.setMinimumHeight(34)
        self.btn_import.clicked.connect(self._on_import_clicked)

        banner_lay.addLayout(file_info_col, 1)
        banner_lay.addWidget(self.btn_import, 0, Qt.AlignmentFlag.AlignVCenter)

        # --- 3 Kartu KPI Utama (Jumlah Case, Jumlah Event, Aktivitas Unik) ---
        self.lbl_cases = QLabel("-")
        self.lbl_events = QLabel("-")
        self.lbl_activities = QLabel("-")
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(12)
        for title_txt, val_lbl, sub_txt in (
            ("Jumlah Case Unik", self.lbl_cases, "Instance proses (case:concept:name)"),
            ("Jumlah Total Event", self.lbl_events, "Seluruh baris kejadian di dalam log"),
            ("Aktivitas Unik", self.lbl_activities, "Variasi nama aktivitas (concept:name)"),
        ):
            kpi_card = QFrame()
            kpi_card.setProperty("card", True)
            k_lay = QVBoxLayout(kpi_card)
            k_lay.setContentsMargins(16, 12, 16, 12)
            k_lay.setSpacing(3)
            t_lbl = QLabel(title_txt)
            t_lbl.setStyleSheet(f"color: {SLATE}; font-size: 12px; font-weight: 600;")
            val_lbl.setStyleSheet(f"color: {INK}; font-size: 22px; font-weight: 700;")
            s_lbl = QLabel(sub_txt)
            s_lbl.setStyleSheet(f"color: {SLATE}; font-size: 11px;")
            k_lay.addWidget(t_lbl)
            k_lay.addWidget(val_lbl)
            k_lay.addWidget(s_lbl)
            kpi_row.addWidget(kpi_card, 1)

        # --- Baris bawah 2 kolom kartu sejajar: Kiri = Validasi & Peringatan, Kanan = Daftar Atribut ---
        self.lbl_validation = QLabel("-")
        self.lbl_validation.setWordWrap(True)
        self.lbl_validation.setStyleSheet(f"color: {INK}; font-weight: 600;")
        self.lbl_timerange = QLabel("-")
        self.lbl_timerange.setWordWrap(True)
        self.lbl_lifecycle = QLabel("-")
        self.lbl_lifecycle.setWordWrap(True)
        self.lbl_resource = QLabel("-")
        self.lbl_resource.setWordWrap(True)

        left_card = QFrame()
        left_card.setProperty("card", True)
        left_lay = QVBoxLayout(left_card)
        left_lay.setContentsMargins(16, 14, 16, 14)
        left_lay.setSpacing(10)

        lbl_val_heading = QLabel("Validasi Skema & Atribut Standar")
        lbl_val_heading.setStyleSheet(f"color: {INK}; font-size: 14px; font-weight: 700;")
        left_lay.addWidget(lbl_val_heading)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        form.setContentsMargins(0, 2, 0, 2)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(10)
        for row_title, widget in (
            ("Skema wajib:", self.lbl_validation),
            ("Rentang waktu (UTC):", self.lbl_timerange),
            ("Atribut lifecycle:", self.lbl_lifecycle),
            ("Atribut resource:", self.lbl_resource),
        ):
            r_lbl = QLabel(row_title)
            r_lbl.setStyleSheet(f"color: {SLATE}; font-weight: 600;")
            form.addRow(r_lbl, widget)
        left_lay.addLayout(form)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet("color: #e6e6e8;")
        left_lay.addWidget(sep)

        lbl_warn_heading = QLabel("Peringatan & Catatan Impor")
        lbl_warn_heading.setStyleSheet(f"color: {INK}; font-size: 13px; font-weight: 700;")
        self.lbl_warnings = QLabel("Tidak ada peringatan.")
        self.lbl_warnings.setStyleSheet(f"color: {SLATE}; font-size: 12px;")
        self.lbl_warnings.setWordWrap(True)
        left_lay.addWidget(lbl_warn_heading)
        left_lay.addWidget(self.lbl_warnings)
        left_lay.addStretch(1)

        right_card = QFrame()
        right_card.setProperty("card", True)
        right_lay = QVBoxLayout(right_card)
        right_lay.setContentsMargins(16, 14, 16, 14)
        right_lay.setSpacing(8)
        lbl_attr_heading = QLabel("Daftar Atribut Event Tersedia")
        lbl_attr_heading.setStyleSheet(f"color: {INK}; font-size: 14px; font-weight: 700;")
        lbl_attr_sub = QLabel("Seluruh kolom/atribut event yang terdeteksi pada berkas XES:")
        lbl_attr_sub.setStyleSheet(f"color: {SLATE}; font-size: 11.5px;")
        self.attr_list = QListWidget()
        self.attr_list.setAlternatingRowColors(True)
        right_lay.addWidget(lbl_attr_heading)
        right_lay.addWidget(lbl_attr_sub)
        right_lay.addWidget(self.attr_list, 1)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(12)
        bottom_row.addWidget(left_card, 6)
        bottom_row.addWidget(right_card, 5)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)
        layout.addWidget(heading)
        layout.addWidget(subtitle)
        layout.addWidget(banner_card)
        layout.addLayout(kpi_row)
        layout.addLayout(bottom_row, 1)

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
