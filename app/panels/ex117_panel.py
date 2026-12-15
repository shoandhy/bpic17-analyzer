"""Panel Filter Kehadiran Aktivitas & Endpoint Trace (generik, level case).

Pengguna memilih sendiri kondisi filter (Contains, Endpoint Akhir, atau Endpoint Awal)
serta aktivitas target dari event log yang dimuat, lalu menjalankan filter untuk melihat
jumlah case, persentase, rata-rata cycle time, dan daftar bukti case.
"""

from __future__ import annotations

from typing import Optional

import pandas as pd
from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
)

from analyses import ex_11_7
from app.panels.base import BasePanel
from app.panels.case_explorer import DataFrameModel
from app.worker import run_in_background
from core.result import AnalysisResult


class _MetricCard(QFrame):
    """Kartu metrik ringkas."""

    def __init__(self, heading: str, parent=None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setProperty("card", True)

        self.lbl_heading = QLabel(heading)
        self.lbl_heading.setWordWrap(True)
        self.lbl_heading.setStyleSheet("color: #707070; font-size: 12px; font-weight: 600;")
        self.lbl_value = QLabel("—")
        self.lbl_value.setStyleSheet("font-size: 18px; font-weight: 700; color: #1d1d1f;")
        self.lbl_sub = QLabel("")
        self.lbl_sub.setWordWrap(True)
        self.lbl_sub.setStyleSheet("color: #707070; font-size: 11px;")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(3)
        lay.addWidget(self.lbl_heading)
        lay.addWidget(self.lbl_value)
        lay.addWidget(self.lbl_sub, 1)

    def set_values(self, value: str, sub: str = "") -> None:
        self.lbl_value.setText(value)
        self.lbl_sub.setText(sub)

    def clear(self) -> None:
        self.lbl_value.setText("—")
        self.lbl_sub.setText("")


class Ex117Panel(BasePanel):
    """Panel interaktif untuk filter kehadiran aktivitas (contains) dan endpoint trace."""

    title = "Filter Aktivitas & Endpoint"

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._df: Optional[pd.DataFrame] = None
        self._durations: Optional[pd.Series] = None
        self._results: dict[str, AnalysisResult] = {}
        self._active_code: Optional[str] = None
        self._running = False
        self._build_ui()

    def _build_ui(self) -> None:
        title_lbl = QLabel("Filter Kehadiran Aktivitas & Endpoint")
        title_lbl.setStyleSheet("font-size: 20px; font-weight: 700; color: #1d1d1f;")
        header = QLabel(
            "Pilih jenis kondisi dan aktivitas dari log yang dimuat untuk menghitung jumlah case, "
            "persentase terhadap total log, dan rata-rata cycle time (seluruh perhitungan di level case)."
        )
        header.setWordWrap(True)
        header.setStyleSheet("color: #707070; font-size: 13px;")

        # Metrik dasar log aktif (sebagai referensi umum)
        self.card_log_cases = _MetricCard("Total Case pada Log Aktif")
        self.card_log_cycle = _MetricCard("Rata-rata Cycle Time Seluruh Log")
        log_row = QHBoxLayout()
        log_row.addWidget(self.card_log_cases, 1)
        log_row.addWidget(self.card_log_cycle, 1)

        # Form input kueri filter interaktif
        param_box = QGroupBox("Konfigurasi Filter Case")
        form = QFormLayout(param_box)

        self.cmb_mode = QComboBox()
        self.cmb_mode.addItem("Memuat aktivitas minimal 1× (Contains)", "contains")
        self.cmb_mode.addItem("Tidak memuat aktivitas (Not Contains)", "not_contains")
        self.cmb_mode.addItem("Berakhir pada aktivitas (Endpoint Akhir)", "last")
        self.cmb_mode.addItem("Diawali oleh aktivitas (Endpoint Awal)", "first")

        self.cmb_activity = QComboBox()
        self.cmb_activity.setEditable(True)
        if self.cmb_activity.lineEdit() is not None:
            self.cmb_activity.lineEdit().setPlaceholderText("-- Pilih atau ketik nama aktivitas --")

        form.addRow("Jenis kondisi:", self.cmb_mode)
        form.addRow("Aktivitas target:", self.cmb_activity)

        self.btn_run = QPushButton("Jalankan Filter")
        self.btn_run.setProperty("variant", "primary")
        self.btn_run.setEnabled(False)
        self.btn_run.clicked.connect(self.run_analysis)

        self.btn_clear = QPushButton("Clear")
        self.btn_clear.setEnabled(False)
        self.btn_clear.clicked.connect(self.clear_inputs_and_results)

        self.lbl_status = QLabel("Belum ada log dimuat.")
        self.lbl_status.setStyleSheet("color: palette(mid);")

        btn_row = QHBoxLayout()
        btn_row.addWidget(self.btn_run)
        btn_row.addWidget(self.btn_clear)

        ctrl_row = QHBoxLayout()
        ctrl_row.addWidget(param_box, 1)
        btn_col = QVBoxLayout()
        btn_col.addLayout(btn_row)
        btn_col.addWidget(self.lbl_status)
        btn_col.addStretch(1)
        ctrl_row.addLayout(btn_col)

        # Kartu hasil filter
        self.card_count = _MetricCard("Jumlah Case Lolos Filter")
        self.card_pct = _MetricCard("Persentase terhadap Total Case")
        self.card_cycle = _MetricCard("Rata-rata Cycle Time Kelompok")
        cards_row = QHBoxLayout()
        cards_row.addWidget(self.card_count, 1)
        cards_row.addWidget(self.card_pct, 1)
        cards_row.addWidget(self.card_cycle, 1)

        self.lbl_rule = QLabel("Pilih kondisi serta aktivitas lalu klik 'Jalankan Filter'.")
        self.lbl_rule.setWordWrap(True)
        self.lbl_rule.setStyleSheet("color: #707070; font-size: 12px;")

        # Riwayat filter sesi ini + tabel daftar case
        self.cmb_result = QComboBox()
        self.cmb_result.setMinimumWidth(260)
        self.cmb_result.currentIndexChanged.connect(self._on_result_combo_changed)

        self.btn_open_case = QPushButton("Buka di Case Explorer")
        self.btn_open_case.setEnabled(False)
        self.btn_open_case.clicked.connect(self._open_selected_case)

        table_bar = QHBoxLayout()
        table_bar.addWidget(QLabel("Hasil filter:"))
        table_bar.addWidget(self.cmb_result)
        table_bar.addStretch(1)
        table_bar.addWidget(self.btn_open_case)

        self.case_model = DataFrameModel(
            headers={
                "case_id": "Case ID",
                "duration_days": "Durasi (hari)",
                "n_matching_events": "Jumlah event pemicu",
            }
        )
        self.case_table = QTableView()
        self.case_table.setModel(self.case_model)
        self.case_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.case_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.case_table.verticalHeader().setVisible(False)
        self.case_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.case_table.horizontalHeader().setStretchLastSection(True)
        self.case_table.setSortingEnabled(True)
        self.case_table.doubleClicked.connect(self._on_row_double_clicked)

        layout = QVBoxLayout(self)
        layout.addWidget(title_lbl)
        layout.addWidget(header)
        layout.addLayout(log_row)
        layout.addLayout(ctrl_row)
        layout.addLayout(cards_row)
        layout.addWidget(self.lbl_rule)
        layout.addLayout(table_bar)
        layout.addWidget(self.case_table, 1)

    # --- Kontrak BasePanel ---------------------------------------------------------------
    def set_log(self, df: pd.DataFrame, durations: pd.Series) -> None:
        self._df = df
        self._durations = durations
        has_data = df is not None and not df.empty
        activities = sorted({str(a) for a in df["activity"].dropna().unique()}) if has_data else []

        self.cmb_activity.blockSignals(True)
        self.cmb_activity.clear()
        if activities:
            self.cmb_activity.addItems(activities)
        self.cmb_activity.setCurrentIndex(-1)
        self.cmb_activity.setCurrentText("")
        self.cmb_activity.blockSignals(False)

        self.reset()

        if has_data:
            n_cases = int(df["case_id"].nunique())
            mean_days = float(durations.dropna().mean()) if not durations.dropna().empty else None
            self.card_log_cases.set_values(f"{n_cases:,} case", f"Total {len(df):,} event")
            self.card_log_cycle.set_values(
                f"{mean_days:.3f} hari" if mean_days is not None else "—",
                "Durasi = timestamp akhir − awal tiap case",
            )
            self.btn_run.setEnabled(True)
            self.btn_clear.setEnabled(True)
            self.lbl_status.setText(f"Log siap ({n_cases:,} case). Pilih aktivitas lalu klik Jalankan Filter.")
        else:
            self.card_log_cases.clear()
            self.card_log_cycle.clear()
            self.btn_run.setEnabled(False)
            self.btn_clear.setEnabled(False)
            self.lbl_status.setText("Log kosong.")

    def clear_inputs_and_results(self) -> None:
        self.cmb_mode.setCurrentIndex(0)
        self.cmb_activity.blockSignals(True)
        self.cmb_activity.setCurrentIndex(-1)
        self.cmb_activity.setCurrentText("")
        self.cmb_activity.blockSignals(False)
        self.reset()

    def reset(self) -> None:
        self._results.clear()
        self._active_code = None
        self.cmb_result.blockSignals(True)
        self.cmb_result.clear()
        self.cmb_result.blockSignals(False)
        self.card_count.clear()
        self.card_pct.clear()
        self.card_cycle.clear()
        self.lbl_rule.setText("Pilih kondisi serta aktivitas lalu klik 'Jalankan Filter'.")
        self.case_model.set_frame(pd.DataFrame())
        self.btn_open_case.setEnabled(False)
        if self._df is not None and not self._df.empty:
            self.lbl_status.setText("Hasil dibersihkan. Pilih aktivitas lalu klik Jalankan Filter.")

    # --- Eksekusi filter -----------------------------------------------------------------
    def run_analysis(self) -> None:
        if self._df is None or self._durations is None or self._running:
            return
        act = self.cmb_activity.currentText()  # jangan strip: nama di log bisa berspasi ujung
        if not act.strip():
            QMessageBox.information(
                self,
                "Aktivitas belum dipilih",
                "Silakan pilih atau ketik nama aktivitas target terlebih dahulu.",
            )
            return
        mode = str(self.cmb_mode.currentData() or "contains")

        self._running = True
        self.btn_run.setEnabled(False)
        self.lbl_status.setText(f"Menjalankan filter untuk '{act}'…")

        run_in_background(
            ex_11_7.run_single_filter,
            self._df,
            self._durations,
            mode=mode,
            activity=act,
            on_finished=self._on_finished,
            on_error=self._on_error,
        )

    def _on_finished(self, result: AnalysisResult) -> None:
        self._running = False
        self.btn_run.setEnabled(self._df is not None and not self._df.empty)
        self._results[result.code] = result

        # Tambahkan atau perbarui item riwayat di combobox
        existing_idx = self.cmb_result.findData(result.code)
        self.cmb_result.blockSignals(True)
        label = f"{result.title} ({result.n_cases} case)"
        if existing_idx >= 0:
            self.cmb_result.setItemText(existing_idx, label)
            self.cmb_result.setCurrentIndex(existing_idx)
        else:
            self.cmb_result.addItem(label, result.code)
            self.cmb_result.setCurrentIndex(self.cmb_result.count() - 1)
        self.cmb_result.blockSignals(False)

        self._select_code(result.code)
        self.lbl_status.setText("Filter selesai dijalankan.")
        self.results_ready.emit([result])

    def _on_error(self, message: str, details: str) -> None:
        self._running = False
        self.btn_run.setEnabled(self._df is not None and not self._df.empty)
        self.lbl_status.setText(f"Gagal: {message}")
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowTitle("Gagal Menjalankan Filter")
        box.setText(message)
        if details:
            box.setDetailedText(details)
        box.exec()

    # --- Pemilihan hasil & navigasi Case Explorer ---------------------------------------
    def _select_code(self, code: str) -> None:
        res = self._results.get(code)
        if res is None:
            return
        self._active_code = code

        self.card_count.set_values(f"{res.n_cases:,} case", f"Dari total {res.denominator:,} case")
        pct_str = f"{res.percentage:.2f}%" if res.percentage is not None else "—"
        self.card_pct.set_values(pct_str, f"{res.n_cases:,} / {res.denominator:,} × 100%")
        cyc_str = f"{res.mean_cycle_days:.3f} hari" if res.mean_cycle_days is not None else "—"
        self.card_cycle.set_values(cyc_str, "Rata-rata durasi penuh case terpilih")
        self.lbl_rule.setText(f"Aturan: {res.rule_text}")

        self.case_model.set_frame(res.per_case)
        self.btn_open_case.setEnabled(len(res.per_case) > 0)

    def _on_result_combo_changed(self, index: int) -> None:
        code = self.cmb_result.itemData(index)
        if code:
            self._select_code(str(code))

    def _on_row_double_clicked(self, index: QModelIndex) -> None:
        if not index.isValid() or not self._active_code:
            return
        case_id = str(self.case_model.raw(index.row(), 0))
        self.open_case_for.emit(case_id, self._active_code)
        self.open_case.emit(case_id)

    def _open_selected_case(self) -> None:
        if not self._active_code:
            return
        sel = self.case_table.selectionModel().selectedRows()
        if sel:
            case_id = str(self.case_model.raw(sel[0].row(), 0))
        elif self.case_model.rowCount() > 0:
            case_id = str(self.case_model.raw(0, 0))
        else:
            return
        self.open_case_for.emit(case_id, self._active_code)
        self.open_case.emit(case_id)
