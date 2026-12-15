"""Panel Analisis Pengulangan Aktivitas & Konsistensi Resource (generik, level case).

Pengguna memilih sendiri aktivitas target, filter lifecycle (opsional), batas minimum
kemunculan (N kali), serta mode agregasi resource (lintas resource vs resource identik),
lalu menjalankan analisis untuk melihat jumlah case, rata-rata durasi, dan bukti event.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Optional

import pandas as pd
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from analyses.ex_11_15_18 import run as run_ex_11_15_18
from app.panels.base import BasePanel
from app.worker import run_in_background
from core.result import AnalysisResult


class _SummaryCard(QFrame):
    """Kartu ringkasan metrik (bisa diklik untuk berpindah tab)."""

    def __init__(self, heading: str, on_click=None, parent=None) -> None:
        super().__init__(parent)
        self._on_click = on_click
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setProperty("card", True)
        if on_click is not None:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lbl_heading = QLabel(heading)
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

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", bool(selected))
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event) -> None:
        if self._on_click is not None:
            self._on_click()
        super().mousePressEvent(event)

    def set_values(self, value: str, sub: str = "") -> None:
        self.lbl_value.setText(value)
        self.lbl_sub.setText(sub)

    def clear(self) -> None:
        self.lbl_value.setText("—")
        self.lbl_sub.setText("")


class Ex1115_1118Panel(BasePanel):
    """Panel interaktif analisis pengulangan aktivitas dan resource yang sama."""

    title = "Pengulangan & Resource"

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._df: Optional[pd.DataFrame] = None
        self._durations: Optional[pd.Series] = None
        self._results: dict[str, AnalysisResult] = {}
        self._code_any: Optional[str] = None
        self._code_same: Optional[str] = None
        self._request_seq: int = 0
        self._build_ui()

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(10, 10, 10, 10)
        root_layout.setSpacing(10)

        title_lbl = QLabel("Analisis Pengulangan Aktivitas & Konsistensi Resource")
        title_lbl.setStyleSheet("font-size: 20px; font-weight: 700; color: #1d1d1f;")
        subtitle_lbl = QLabel(
            "Pilih aktivitas, filter status lifecycle (opsional), dan batas minimal pengulangan "
            "untuk menemukan case dengan pengerjaan berulang (lintas resource maupun oleh resource identik)."
        )
        subtitle_lbl.setWordWrap(True)
        subtitle_lbl.setStyleSheet("color: #707070; font-size: 12.5px;")
        root_layout.addWidget(title_lbl)
        root_layout.addWidget(subtitle_lbl)

        # Kartu konfigurasi 2 kolom yang seimbang dan bebas ruang kosong
        config_card = QFrame()
        config_card.setProperty("card", True)
        cfg_cols = QHBoxLayout(config_card)
        cfg_cols.setContentsMargins(14, 12, 14, 12)
        cfg_cols.setSpacing(18)

        self._activity_input = QComboBox()
        self._activity_input.setEditable(True)
        self._activity_input.setMinimumWidth(220)
        if self._activity_input.lineEdit() is not None:
            self._activity_input.lineEdit().setPlaceholderText("-- Pilih atau ketik nama aktivitas --")

        self._lifecycle_combo = QComboBox()
        self._lifecycle_combo.addItem("Semua status (tanpa filter lifecycle)", "*")

        self._min_count_spin = QSpinBox()
        self._min_count_spin.setRange(1, 999)
        self._min_count_spin.setSuffix(" kali")
        self._min_count_spin.setValue(2)
        self._min_count_spin.setMinimumWidth(120)

        self._resource_mode_combo = QComboBox()
        self._resource_mode_combo.addItem("Bandingkan keduanya sekaligus", "both")
        self._resource_mode_combo.addItem("Semua resource (total pengulangan di case)", "any")
        self._resource_mode_combo.addItem("Resource identik dalam satu case (abaikan kosong)", "same")

        left_form = QFormLayout()
        left_form.setContentsMargins(0, 0, 0, 0)
        left_form.setSpacing(8)
        left_form.addRow("Aktivitas target:", self._activity_input)
        left_form.addRow("Filter lifecycle:", self._lifecycle_combo)
        left_form.addRow("Minimal kemunculan (≥):", self._min_count_spin)

        right_col = QVBoxLayout()
        right_col.setSpacing(8)
        right_form = QFormLayout()
        right_form.setContentsMargins(0, 0, 0, 0)
        right_form.setSpacing(8)
        right_form.addRow("Mode resource:", self._resource_mode_combo)
        right_col.addLayout(right_form)

        self._run_btn = QPushButton("Jalankan Analisis")
        self._run_btn.setProperty("variant", "primary")
        self._run_btn.setEnabled(False)
        self._run_btn.clicked.connect(self._trigger_run)

        self._clear_btn = QPushButton("Clear")
        self._clear_btn.setEnabled(False)
        self._clear_btn.clicked.connect(self.clear_inputs_and_results)

        self._status_label = QLabel("Belum ada log dimuat.")
        self._status_label.setWordWrap(True)
        self._status_label.setStyleSheet("color: #707070; font-size: 12px;")

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addWidget(self._run_btn)
        btn_row.addWidget(self._clear_btn)
        btn_row.addStretch(1)
        right_col.addLayout(btn_row)
        right_col.addWidget(self._status_label)
        right_col.addStretch(1)

        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.VLine)
        divider.setStyleSheet("color: #e6e6e8;")

        cfg_cols.addLayout(left_form, 5)
        cfg_cols.addWidget(divider)
        cfg_cols.addLayout(right_col, 5)
        root_layout.addWidget(config_card)

        # Kartu ringkasan hasil (klik untuk pindah tab terkait)
        self._card_any = _SummaryCard(
            "Pengulangan per Case (Lintas Resource)",
            on_click=lambda: self._tabs.setCurrentIndex(0),
        )
        self._card_same = _SummaryCard(
            "Pengulangan oleh Resource Sama",
            on_click=lambda: self._tabs.setCurrentIndex(1),
        )
        cards_row = QHBoxLayout()
        cards_row.setSpacing(10)
        cards_row.addWidget(self._card_any, 1)
        cards_row.addWidget(self._card_same, 1)
        root_layout.addLayout(cards_row)

        # Bar aksi tabel + Tab hasil (QTabWidget::pane sudah berupa kartu putih)
        self._case_filter_edit = QLineEdit()
        self._case_filter_edit.setPlaceholderText("Cari Case ID pada tabel hasil…")
        self._case_filter_edit.setClearButtonEnabled(True)
        self._case_filter_edit.setMinimumWidth(240)
        self._case_filter_edit.setMaximumWidth(300)
        self._case_filter_edit.textChanged.connect(self._apply_table_filter)

        self._open_case_btn = QPushButton("Buka di Case Explorer")
        self._open_case_btn.setEnabled(False)
        self._open_case_btn.clicked.connect(self._emit_open_selected_case)

        self._tabs = QTabWidget()
        self._tab_any, self._table_any, self._rule_any = self._create_result_tab()
        self._tab_same, self._table_same, self._rule_same = self._create_result_tab()
        self._tabs.addTab(self._tab_any, "Lintas Resource (Level Case)")
        self._tabs.addTab(self._tab_same, "Oleh Resource Sama")
        self._tabs.currentChanged.connect(self._on_tab_changed)

        toolbar_row = QHBoxLayout()
        toolbar_row.setSpacing(8)
        toolbar_row.addWidget(QLabel("Filter hasil:"))
        toolbar_row.addWidget(self._case_filter_edit)
        toolbar_row.addStretch(1)
        toolbar_row.addWidget(self._open_case_btn)

        root_layout.addLayout(toolbar_row)
        root_layout.addWidget(self._tabs, stretch=1)
        self._sync_card_selection()

    def _create_result_tab(self) -> tuple[QWidget, QTableWidget, QLabel]:
        tab = QWidget()
        tab.setStyleSheet("background-color: #ffffff;")
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        rule_lbl = QLabel("Pilih parameter di atas lalu klik 'Jalankan Analisis'.")
        rule_lbl.setWordWrap(True)
        rule_lbl.setStyleSheet("color: #707070; font-size: 11.5px;")
        layout.addWidget(rule_lbl)

        table = QTableWidget(0, 0)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setStretchLastSection(True)
        table.itemSelectionChanged.connect(self._update_open_case_button)
        table.cellDoubleClicked.connect(lambda _r, _c: self._emit_open_selected_case())
        layout.addWidget(table, stretch=1)

        return tab, table, rule_lbl

    def _on_tab_changed(self, _index: int) -> None:
        self._sync_card_selection()
        self._apply_table_filter(self._case_filter_edit.text())
        self._update_open_case_button()

    def _sync_card_selection(self) -> None:
        idx = self._tabs.currentIndex()
        self._card_any.set_selected(idx == 0)
        self._card_same.set_selected(idx == 1)

    def _apply_table_filter(self, query: str) -> None:
        q = query.strip().lower()
        for tbl in (self._table_any, self._table_same):
            for r in range(tbl.rowCount()):
                if not q:
                    tbl.setRowHidden(r, False)
                else:
                    item = tbl.item(r, 0)
                    txt = (item.text() if item is not None else "").lower()
                    tbl.setRowHidden(r, q not in txt)

    def _populate_lifecycle_combo(self, df: pd.DataFrame) -> None:
        lifecycles: list[str] = []
        if not df.empty and "lifecycle" in df.columns:
            lifecycles = sorted(
                {str(v).strip().lower() for v in df["lifecycle"].dropna().unique() if str(v).strip()}
            )
        self._lifecycle_combo.blockSignals(True)
        self._lifecycle_combo.clear()
        self._lifecycle_combo.addItem("Semua status (tanpa filter lifecycle)", "*")
        for lc in lifecycles:
            self._lifecycle_combo.addItem(f"Hanya status '{lc}'", lc)
        # Default ke Semua status agar pengguna memilih sendiri bila ingin membatasi lifecycle
        self._lifecycle_combo.setCurrentIndex(0)
        self._lifecycle_combo.blockSignals(False)

    def set_log(self, df: pd.DataFrame, durations: pd.Series) -> None:
        """Terima DataFrame kanonik dan durasi per case tanpa menjalankan kueri otomatis."""
        self._df = df
        self._durations = durations
        has_data = df is not None and not df.empty
        activities = sorted({str(a) for a in df["activity"].dropna().unique()}) if has_data else []

        self._activity_input.blockSignals(True)
        self._activity_input.clear()
        if activities:
            self._activity_input.addItems(activities)
        self._activity_input.setCurrentIndex(-1)
        self._activity_input.setCurrentText("")
        self._activity_input.blockSignals(False)

        if df is not None:
            self._populate_lifecycle_combo(df)

        self.reset()
        self._run_btn.setEnabled(has_data)
        self._clear_btn.setEnabled(has_data)
        if has_data:
            n_cases = int(df["case_id"].nunique())
            self._status_label.setText(
                f"Log siap ({n_cases:,} case). Pilih aktivitas & parameter lalu klik Jalankan Analisis."
            )
        else:
            self._status_label.setText("Log kosong.")

    def clear_inputs_and_results(self) -> None:
        self._activity_input.blockSignals(True)
        self._activity_input.setCurrentIndex(-1)
        self._activity_input.setCurrentText("")
        self._activity_input.blockSignals(False)
        self._lifecycle_combo.setCurrentIndex(0)
        self._min_count_spin.setValue(2)
        self._resource_mode_combo.setCurrentIndex(0)
        self.reset()

    def reset(self) -> None:
        """Kosongkan hasil analisis tanpa menghapus log yang sudah dimuat."""
        self._request_seq += 1
        self._results.clear()
        self._code_any = None
        self._code_same = None
        self._case_filter_edit.blockSignals(True)
        self._case_filter_edit.clear()
        self._case_filter_edit.blockSignals(False)
        self._card_any.clear()
        self._card_same.clear()
        for tbl in (self._table_any, self._table_same):
            tbl.clear()
            tbl.setRowCount(0)
            tbl.setColumnCount(0)
        self._rule_any.setText("Pilih parameter di atas lalu klik 'Jalankan Analisis'.")
        self._rule_same.setText("Pilih parameter di atas lalu klik 'Jalankan Analisis'.")
        self._open_case_btn.setEnabled(False)
        if self._df is not None and not self._df.empty:
            self._status_label.setText("Hasil dibersihkan. Klik Jalankan Analisis untuk menghitung.")

    def _current_params(self) -> dict[str, object]:
        act_text = self._activity_input.currentText().strip()
        lc_val = str(self._lifecycle_combo.currentData() or "*")
        return {
            "target_activity": act_text,
            "complete_lifecycle": lc_val,
            "min_count": int(self._min_count_spin.value()),
        }

    def _trigger_run(self) -> None:
        if self._df is None or self._durations is None:
            return
        params = self._current_params()
        act = str(params["target_activity"])
        if not act:
            QMessageBox.information(
                self,
                "Aktivitas belum dipilih",
                "Silakan pilih atau ketik nama aktivitas target terlebih dahulu.",
            )
            return

        self._request_seq += 1
        seq = self._request_seq
        res_mode = str(self._resource_mode_combo.currentData() or "both")
        self._run_btn.setEnabled(False)
        self._status_label.setText(f"Menjalankan analisis pengulangan untuk '{act}'…")

        run_in_background(
            self._compute,
            self._df,
            self._durations,
            params,
            res_mode,
            on_finished=lambda out, s=seq: self._on_finished(s, out),
            on_error=lambda msg, tb, s=seq: self._on_error(s, msg, tb),
        )

    @staticmethod
    def _compute(
        df: pd.DataFrame,
        durations: pd.Series,
        params: dict[str, object],
        res_mode: str,
    ) -> tuple[Optional[AnalysisResult], Optional[AnalysisResult], str]:
        raw_results = run_ex_11_15_18(df, durations, **params)
        by_code = {r.code: r for r in raw_results}
        act = str(params["target_activity"])
        min_c = int(params["min_count"])
        lc = str(params["complete_lifecycle"])
        lc_tag = "all" if lc == "*" else lc

        r_any = by_code.get("11.15")
        r_same = by_code.get("11.18")
        if r_any is not None:
            pct = (r_any.n_cases / r_any.denominator * 100.0) if r_any.denominator > 0 else None
            r_any = replace(
                r_any,
                code=f"REP.case:{act}:{lc_tag}:{min_c}",
                title=f"Pengulangan '{act}' ≥ {min_c}× (per case)",
                percentage=pct,
            )
        if r_same is not None:
            pct = (r_same.n_cases / r_same.denominator * 100.0) if r_same.denominator > 0 else None
            r_same = replace(
                r_same,
                code=f"REP.res:{act}:{lc_tag}:{min_c}",
                title=f"Pengulangan '{act}' ≥ {min_c}× oleh resource sama",
                percentage=pct,
            )
        return r_any, r_same, res_mode

    def _on_finished(
        self,
        seq: int,
        payload: tuple[Optional[AnalysisResult], Optional[AnalysisResult], str],
    ) -> None:
        if seq != self._request_seq:
            return
        self._run_btn.setEnabled(self._df is not None and not self._df.empty)
        r_any, r_same, res_mode = payload
        emitted: list[AnalysisResult] = []

        if r_any is not None and res_mode in ("any", "both"):
            self._code_any = r_any.code
            self._results[r_any.code] = r_any
            self._populate_table(self._table_any, r_any.per_case)
            self._rule_any.setText(f"Aturan: {r_any.rule_text}")
            pct = f"{r_any.percentage:.2f}%" if r_any.percentage is not None else "—"
            dur = f"{r_any.mean_cycle_days:.3f} hari" if r_any.mean_cycle_days is not None else "—"
            self._card_any.set_values(
                f"{r_any.n_cases:,} case ({pct})",
                f"Dari {r_any.denominator:,} case · Rata-rata cycle time: {dur}",
            )
            emitted.append(r_any)
        else:
            self._code_any = None
            self._card_any.set_values("—", "Tidak dipilih pada mode resource saat ini")
            self._populate_table(self._table_any, pd.DataFrame())
            self._rule_any.setText("Mode ini tidak dijalankan.")

        if r_same is not None and res_mode in ("same", "both"):
            self._code_same = r_same.code
            self._results[r_same.code] = r_same
            self._populate_table(self._table_same, r_same.per_case)
            self._rule_same.setText(f"Aturan: {r_same.rule_text}")
            pct = f"{r_same.percentage:.2f}%" if r_same.percentage is not None else "—"
            dur = f"{r_same.mean_cycle_days:.3f} hari" if r_same.mean_cycle_days is not None else "—"
            self._card_same.set_values(
                f"{r_same.n_cases:,} case ({pct})",
                f"Dari {r_same.denominator:,} case · Rata-rata cycle time: {dur}",
            )
            emitted.append(r_same)
        else:
            self._code_same = None
            self._card_same.set_values("—", "Tidak dipilih pada mode resource saat ini")
            self._populate_table(self._table_same, pd.DataFrame())
            self._rule_same.setText("Mode ini tidak dijalankan.")

        if res_mode == "same":
            self._tabs.setCurrentIndex(1)
        elif res_mode == "any":
            self._tabs.setCurrentIndex(0)

        self._apply_table_filter(self._case_filter_edit.text())
        self._status_label.setText("Analisis selesai dijalankan.")
        self._update_open_case_button()
        if emitted:
            self.results_ready.emit(emitted)

    def _on_error(self, seq: int, message: str, _traceback_text: str) -> None:
        if seq != self._request_seq:
            return
        self._run_btn.setEnabled(self._df is not None and not self._df.empty)
        self._status_label.setText(f"Gagal menjalankan analisis: {message}")

    def _populate_table(self, table: QTableWidget, df_rows: pd.DataFrame) -> None:
        table.clear()
        if df_rows is None or df_rows.empty:
            table.setRowCount(0)
            table.setColumnCount(0)
            return

        header_map = {
            "case_id": "Case ID",
            "duration_days": "Durasi (hari)",
            "n_complete": "Jumlah Kemunculan",
            "resource": "Resource",
            "n_complete_by_resource": "Kemunculan oleh Resource",
        }
        cols = list(df_rows.columns)
        table.setColumnCount(len(cols))
        table.setHorizontalHeaderLabels([header_map.get(c, c) for c in cols])
        table.setRowCount(len(df_rows))

        for row_idx, (_, row) in enumerate(df_rows.iterrows()):
            for col_idx, col in enumerate(cols):
                val = row[col]
                if pd.isna(val):
                    text = ""
                elif isinstance(val, float):
                    text = f"{val:.3f}"
                else:
                    text = str(val)
                item = QTableWidgetItem(text)
                if col == "case_id":
                    item.setData(Qt.ItemDataRole.UserRole, str(val))
                table.setItem(row_idx, col_idx, item)

    def _active_code_and_table(self) -> tuple[Optional[str], QTableWidget]:
        if self._tabs.currentIndex() == 1:
            return self._code_same, self._table_same
        return self._code_any, self._table_any

    def _selected_case_id(self) -> Optional[str]:
        _, table = self._active_code_and_table()
        row = table.currentRow()
        if row < 0:
            return None
        item = table.item(row, 0)
        if item is None:
            return None
        raw = item.data(Qt.ItemDataRole.UserRole)
        return str(raw) if raw is not None else item.text()

    def _update_open_case_button(self) -> None:
        code, _ = self._active_code_and_table()
        self._open_case_btn.setEnabled(bool(code) and self._selected_case_id() is not None)

    def _emit_open_selected_case(self) -> None:
        code, _ = self._active_code_and_table()
        cid = self._selected_case_id()
        if not cid or not code:
            return
        self.open_case_for.emit(cid, code)
        self.open_case.emit(cid)
