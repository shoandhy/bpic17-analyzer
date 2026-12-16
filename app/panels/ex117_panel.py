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
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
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
        header.setStyleSheet("color: #707070; font-size: 12.5px;")

        # Metrik dasar log aktif (sebagai referensi umum)
        self.card_log_cases = _MetricCard("Total Case pada Log Aktif")
        self.card_log_cycle = _MetricCard("Rata-rata Cycle Time Seluruh Log")
        log_row = QHBoxLayout()
        log_row.setSpacing(10)
        log_row.addWidget(self.card_log_cases, 1)
        log_row.addWidget(self.card_log_cycle, 1)

        # Kartu konfigurasi 2 kolom yang seimbang dan bebas ruang kosong
        config_card = QFrame()
        config_card.setProperty("card", True)
        cfg_cols = QHBoxLayout(config_card)
        cfg_cols.setContentsMargins(14, 12, 14, 12)
        cfg_cols.setSpacing(18)

        self.cmb_mode = QComboBox()
        self.cmb_mode.addItem("Memuat aktivitas minimal 1× (Contains)", "contains")
        self.cmb_mode.addItem("Tidak memuat aktivitas sama sekali (Not Contains)", "not_contains")
        self.cmb_mode.addItem("Berakhir pada aktivitas (Endpoint Akhir)", "last")
        self.cmb_mode.addItem("Diawali oleh aktivitas (Endpoint Awal)", "first")

        self.cmb_activity = QComboBox()
        self.cmb_activity.setEditable(True)
        if self.cmb_activity.lineEdit() is not None:
            self.cmb_activity.lineEdit().setPlaceholderText("-- Pilih atau ketik nama aktivitas --")

        left_form = QFormLayout()
        left_form.setContentsMargins(0, 0, 0, 0)
        left_form.setSpacing(8)
        left_form.addRow("Jenis kondisi:", self.cmb_mode)
        left_form.addRow("Aktivitas target:", self.cmb_activity)

        self.btn_run = QPushButton("Jalankan Filter")
        self.btn_run.setProperty("variant", "primary")
        self.btn_run.setEnabled(False)
        self.btn_run.clicked.connect(self.run_analysis)

        self.btn_clear = QPushButton("Clear")
        self.btn_clear.setEnabled(False)
        self.btn_clear.clicked.connect(self.clear_inputs_and_results)

        self.lbl_status = QLabel("Belum ada log dimuat.")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet("color: #707070; font-size: 12px;")

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addWidget(self.btn_run)
        btn_row.addWidget(self.btn_clear)
        btn_row.addStretch(1)

        right_col = QVBoxLayout()
        right_col.setSpacing(6)
        lbl_exec = QLabel("Eksekusi Filter")
        lbl_exec.setStyleSheet("font-weight: 600; font-size: 13px; color: #1d1d1f;")
        right_col.addWidget(lbl_exec)
        right_col.addLayout(btn_row)
        right_col.addWidget(self.lbl_status)
        right_col.addStretch(1)

        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.VLine)
        divider.setStyleSheet("color: #e6e6e8;")

        cfg_cols.addLayout(left_form, 6)
        cfg_cols.addWidget(divider)
        cfg_cols.addLayout(right_col, 4)

        # Kartu hasil filter
        self.card_count = _MetricCard("Jumlah Case Lolos Filter")
        self.card_pct = _MetricCard("Persentase terhadap Total Case")
        self.card_cycle = _MetricCard("Rata-rata Cycle Time Kelompok")
        cards_row = QHBoxLayout()
        cards_row.setSpacing(10)
        cards_row.addWidget(self.card_count, 1)
        cards_row.addWidget(self.card_pct, 1)
        cards_row.addWidget(self.card_cycle, 1)

        # Kartu putih tabel daftar case & riwayat filter sesi
        table_card = QFrame()
        table_card.setProperty("card", True)
        table_lay = QVBoxLayout(table_card)
        table_lay.setContentsMargins(12, 10, 12, 10)
        table_lay.setSpacing(8)

        self.cmb_result = QComboBox()
        self.cmb_result.setMinimumWidth(250)
        self.cmb_result.currentIndexChanged.connect(self._on_result_combo_changed)

        self.search_case_edit = QLineEdit()
        self.search_case_edit.setPlaceholderText("Cari Case ID pada hasil…")
        self.search_case_edit.setClearButtonEnabled(True)
        self.search_case_edit.setMaximumWidth(230)
        self.search_case_edit.textChanged.connect(self._apply_case_search)

        self.btn_open_case = QPushButton("Buka di Case Explorer")
        self.btn_open_case.setEnabled(False)
        self.btn_open_case.clicked.connect(self._open_selected_case)

        table_bar = QHBoxLayout()
        table_bar.setSpacing(8)
        lbl_hist = QLabel("Riwayat hasil:")
        lbl_hist.setStyleSheet("font-weight: 600; font-size: 12.5px; color: #1d1d1f;")
        table_bar.addWidget(lbl_hist)
        table_bar.addWidget(self.cmb_result)
        table_bar.addSpacing(8)
        table_bar.addWidget(self.search_case_edit)
        table_bar.addStretch(1)
        table_bar.addWidget(self.btn_open_case)

        self.lbl_rule = QLabel("Pilih kondisi serta aktivitas lalu klik 'Jalankan Filter'.")
        self.lbl_rule.setWordWrap(True)
        self.lbl_rule.setStyleSheet("color: #707070; font-size: 11.5px;")

        self.case_model = DataFrameModel(
            headers={
                "case_id": "Case ID",
                "duration_days": "Durasi (hari)",
                "n_matching_events": "Jumlah event pemicu",
            }
        )
        self.case_table = QTableView()
        self.case_table.setModel(self.case_model)
        self.case_table.setAlternatingRowColors(True)
        self.case_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.case_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.case_table.verticalHeader().setVisible(False)
        self.case_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.case_table.horizontalHeader().setStretchLastSection(True)
        self.case_table.setSortingEnabled(True)
        self.case_table.doubleClicked.connect(self._on_row_double_clicked)

        table_lay.addLayout(table_bar)
        table_lay.addWidget(self.lbl_rule)
        table_lay.addWidget(self.case_table, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)
        layout.addWidget(title_lbl)
        layout.addWidget(header)
        layout.addLayout(log_row)
        layout.addWidget(config_card)
        layout.addLayout(cards_row)
        layout.addWidget(table_card, 1)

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
        self.search_case_edit.blockSignals(True)
        self.search_case_edit.clear()
        self.search_case_edit.blockSignals(False)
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

        self._apply_case_search()

    def _apply_case_search(self, _text: str = "") -> None:
        if not self._active_code or self._active_code not in self._results:
            self.case_model.set_frame(pd.DataFrame())
            self.btn_open_case.setEnabled(False)
            return
        base = self._results[self._active_code].per_case
        q = self.search_case_edit.text().strip()
        if q and not base.empty:
            mask = base["case_id"].astype(str).str.contains(q, case=False, regex=False)
            shown = base.loc[mask].reset_index(drop=True)
        else:
            shown = base
        self.case_model.set_frame(shown)
        self.btn_open_case.setEnabled(len(shown) > 0)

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
