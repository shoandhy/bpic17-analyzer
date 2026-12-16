"""Panel Analisis Urutan Dua Aktivitas (Eventually Follows) & Distribusi Durasi Case.

Pengguna memilih sendiri pasangan aktivitas (A diikuti B, tidak harus bersebelahan),
cakupan pencocokan (seluruh trace atau pada nilai atribut yang sama), serta ambang
pembagian durasi case untuk analisis distribusi.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Optional

import matplotlib

matplotlib.use("QtAgg")

import numpy as np
import pandas as pd
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PySide6.QtCore import QModelIndex, QTimer, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTabWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from analyses.ex_11_7 import resolve_activity
from analyses import ex_11_22, optional
from app.panels.base import BasePanel
from app.panels.case_explorer import DataFrameModel
from app.worker import run_in_background
from core.loaded_log import LoadedLog
from core.result import AnalysisResult
from core.schema import CANONICAL_COLUMNS, DURATION_NAME


class _MetricCard(QFrame):
    """Kartu metrik ringkas."""

    def __init__(self, heading: str, parent=None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setProperty("card", True)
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

    def set_values(self, value: str, sub: str = "") -> None:
        self.lbl_value.setText(value)
        self.lbl_sub.setText(sub)

    def clear(self) -> None:
        self.lbl_value.setText("—")
        self.lbl_sub.setText("")


class Ex1122Panel(BasePanel):
    """Panel interaktif analisis urutan dua aktivitas (A → B) dan distribusi durasi case."""

    title = "Urutan & Durasi Case"

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._df: Optional[pd.DataFrame] = None
        self._durations: Optional[pd.Series] = None
        self._activities: list[str] = []
        self._extra_steps: list[tuple[QWidget, QLabel, QComboBox]] = []
        self._active_seq_result: Optional[AnalysisResult] = None
        self._results_opt: dict[str, AnalysisResult] = {}

        self._running_seq = False
        self._running_opt = False

        self._build_ui()

    # ======================================================================== UI =========
    def _build_ui(self) -> None:
        page_title = QLabel("Analisis Urutan Aktivitas & Distribusi Durasi")
        page_title.setStyleSheet("font-size: 20px; font-weight: 700; color: #1d1d1f;")

        self.lbl_file = QLabel("Belum ada log dimuat.")
        self.lbl_file.setStyleSheet("color: #707070; font-size: 12px;")

        top_bar = QHBoxLayout()
        top_bar.addWidget(page_title)
        top_bar.addStretch(1)
        top_bar.addWidget(self.lbl_file)

        self.tabs = QTabWidget()
        self.tab_seq = self._build_sequence_tab()
        self.tab_opt = self._build_duration_tab()

        self.tabs.addTab(self.tab_seq, "Rantai Urutan Aktivitas")
        self.tabs.addTab(self.tab_opt, "Distribusi & Kelompok Durasi")

        root = QVBoxLayout(self)
        root.setSpacing(10)
        root.addLayout(top_bar)
        root.addWidget(self.tabs, 1)

    def _build_sequence_tab(self) -> QWidget:
        page = QWidget()

        # Kartu konfigurasi 2 kolom: Kiri = Rantai Langkah (scrollable), Kanan = Opsi & Tombol
        config_card = QFrame()
        config_card.setProperty("card", True)
        config_cols = QHBoxLayout(config_card)
        config_cols.setContentsMargins(14, 12, 14, 12)
        config_cols.setSpacing(18)

        # --- Kolom kiri: daftar langkah dinamis di dalam scroll area rapi ---
        left_cfg = QVBoxLayout()
        left_cfg.setSpacing(6)
        steps_hdr = QHBoxLayout()
        lbl_steps_title = QLabel("Rantai Langkah Aktivitas")
        lbl_steps_title.setStyleSheet("font-weight: 600; font-size: 13px; color: #1d1d1f;")
        self.btn_add_step = QPushButton("+ Tambah Langkah")
        self.btn_add_step.clicked.connect(lambda _checked=False: self.add_step())
        steps_hdr.addWidget(lbl_steps_title)
        steps_hdr.addStretch(1)
        steps_hdr.addWidget(self.btn_add_step)
        left_cfg.addLayout(steps_hdr)

        steps_host = QWidget()
        self._steps_container = QVBoxLayout(steps_host)
        self._steps_container.setContentsMargins(0, 2, 4, 2)
        self._steps_container.setSpacing(6)

        self.cmb_first = QComboBox()
        self.cmb_first.setEditable(True)
        if self.cmb_first.lineEdit() is not None:
            self.cmb_first.lineEdit().setPlaceholderText("-- Pilih aktivitas langkah 1 --")

        self.cmb_then = QComboBox()
        self.cmb_then.setEditable(True)
        if self.cmb_then.lineEdit() is not None:
            self.cmb_then.lineEdit().setPlaceholderText("-- Pilih aktivitas langkah 2 --")

        for idx, cmb in ((1, self.cmb_first), (2, self.cmb_then)):
            row_w = QWidget()
            row_l = QHBoxLayout(row_w)
            row_l.setContentsMargins(0, 0, 0, 0)
            row_l.setSpacing(8)
            lbl = QLabel(f"Langkah {idx}:")
            lbl.setFixedWidth(78)
            row_l.addWidget(lbl)
            row_l.addWidget(cmb, 1)
            self._steps_container.addWidget(row_w)

        self._steps_container.addStretch(1)

        self._steps_scroll = QScrollArea()
        self._steps_scroll.setWidgetResizable(True)
        self._steps_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._steps_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._steps_scroll.setWidget(steps_host)
        self._steps_scroll.setMinimumHeight(112)
        self._steps_scroll.setMaximumHeight(140)
        left_cfg.addWidget(self._steps_scroll)

        # --- Kolom kanan: pengaturan hubungan urutan, cakupan, & aksi ---
        right_cfg = QVBoxLayout()
        right_cfg.setSpacing(8)
        lbl_opts_title = QLabel("Pengaturan & Eksekusi")
        lbl_opts_title.setStyleSheet("font-weight: 600; font-size: 13px; color: #1d1d1f;")
        right_cfg.addWidget(lbl_opts_title)

        opts_form = QFormLayout()
        opts_form.setContentsMargins(0, 0, 0, 0)
        opts_form.setSpacing(6)
        self.cmb_relation = QComboBox()
        self.cmb_relation.addItem("Eventually Follows (boleh diselingi event lain)", "eventually")
        self.cmb_relation.addItem("Directly Follows (harus bersebelahan langsung)", "directly")

        self.cmb_scope = QComboBox()
        self.cmb_scope.addItem("Seluruh Case (Level Trace)", None)

        opts_form.addRow("Jenis urutan:", self.cmb_relation)
        opts_form.addRow("Cakupan:", self.cmb_scope)
        right_cfg.addLayout(opts_form)

        self.btn_run = QPushButton("Jalankan Analisis Urutan")
        self.btn_run.setProperty("variant", "primary")
        self.btn_run.setEnabled(False)
        self.btn_run.clicked.connect(self.run_analysis)

        self.btn_clear = QPushButton("Clear")
        self.btn_clear.setEnabled(False)
        self.btn_clear.clicked.connect(self.clear_sequence_tab)

        self.lbl_status = QLabel("Belum ada log dimuat.")
        self.lbl_status.setStyleSheet("color: #707070; font-size: 12px;")
        self.lbl_status.setWordWrap(True)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addWidget(self.btn_run)
        btn_row.addWidget(self.btn_clear)
        btn_row.addWidget(self.lbl_status, 1)
        right_cfg.addLayout(btn_row)
        right_cfg.addStretch(1)

        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.VLine)
        divider.setStyleSheet("color: #e6e6e8;")

        config_cols.addLayout(left_cfg, 5)
        config_cols.addWidget(divider)
        config_cols.addLayout(right_cfg, 5)

        # --- Kartu metrik hasil ---
        self.card_count = _MetricCard("Jumlah Case Lolos")
        self.card_pct = _MetricCard("Persentase & Denominator")
        self.card_cycle = _MetricCard("Rata-rata Cycle Time")
        cards_row = QHBoxLayout()
        cards_row.setSpacing(10)
        cards_row.addWidget(self.card_count, 1)
        cards_row.addWidget(self.card_pct, 2)
        cards_row.addWidget(self.card_cycle, 1)

        self.lbl_rule = QLabel("Susun minimal 2 langkah aktivitas lalu klik 'Jalankan Analisis Urutan'.")
        self.lbl_rule.setWordWrap(True)
        self.lbl_rule.setStyleSheet("color: #707070; font-size: 11.5px;")

        # --- Splitter bawah: Kiri Kartu Tabel Case, Kanan Kartu Timeline ---
        self.case_model = DataFrameModel(
            headers={
                "case_id": "Case ID",
                DURATION_NAME: "Durasi (hari)",
                "offer_id": "Nilai Atribut Sama",
                "scope_value": "Nilai Atribut Sama",
                "matched_positions": "Posisi Rantai Event",
                "first_pos": "Pos Awal",
                "first_timestamp": "Timestamp Awal (UTC)",
                "then_pos": "Pos Akhir",
                "then_timestamp": "Timestamp Akhir (UTC)",
                "gap_events": "Event Sela",
            }
        )
        self.case_table = QTableView()
        self.case_table.setModel(self.case_model)
        self.case_table.setAlternatingRowColors(True)
        self.case_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.case_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.case_table.verticalHeader().setVisible(False)
        self.case_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.case_table.horizontalHeader().setStretchLastSection(True)
        self.case_table.setSortingEnabled(True)
        self.case_table.doubleClicked.connect(self._on_case_double_clicked)
        self.case_table.selectionModel().currentRowChanged.connect(self._on_case_row_changed)

        self.btn_open_case = QPushButton("Buka di Case Explorer")
        self.btn_open_case.setEnabled(False)
        self.btn_open_case.clicked.connect(self._open_selected_case)

        left_box = QFrame()
        left_box.setProperty("card", True)
        left_lay = QVBoxLayout(left_box)
        left_lay.setContentsMargins(12, 10, 12, 10)
        left_lay.setSpacing(8)
        left_bar = QHBoxLayout()
        lbl_tbl_title = QLabel("Daftar Case Lolos & Bukti Urutan")
        lbl_tbl_title.setStyleSheet("font-weight: 600; font-size: 13px; color: #1d1d1f;")
        left_bar.addWidget(lbl_tbl_title)
        left_bar.addStretch(1)
        left_bar.addWidget(self.btn_open_case)
        left_lay.addLayout(left_bar)
        left_lay.addWidget(self.case_table, 1)

        self.lbl_pair_summary = QLabel("Pilih satu case di tabel atas untuk melihat timeline event.")
        self.lbl_pair_summary.setWordWrap(True)
        self.lbl_pair_summary.setStyleSheet("color: #707070; font-size: 11.5px;")
        self.timeline_fig = Figure(figsize=(9.5, 2.6), dpi=96)
        self.timeline_fig.patch.set_facecolor("#ffffff")
        self.timeline_canvas = FigureCanvasQTAgg(self.timeline_fig)
        self.timeline_canvas.setMinimumHeight(220)

        right_box = QFrame()
        right_box.setProperty("card", True)
        right_lay = QVBoxLayout(right_box)
        right_lay.setContentsMargins(12, 8, 12, 8)
        right_lay.setSpacing(4)
        tl_hdr = QHBoxLayout()
        lbl_tl_title = QLabel("Timeline Event Case Terpilih")
        lbl_tl_title.setStyleSheet("font-weight: 600; font-size: 13px; color: #1d1d1f;")
        tl_hdr.addWidget(lbl_tl_title)
        tl_hdr.addSpacing(12)
        tl_hdr.addWidget(self.lbl_pair_summary, 1)
        right_lay.addLayout(tl_hdr)
        right_lay.addWidget(self.timeline_canvas, 1)

        left_box.setMinimumHeight(220)
        right_box.setMinimumHeight(255)

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setHandleWidth(8)
        splitter.addWidget(left_box)
        splitter.addWidget(right_box)
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 5)
        splitter.setSizes([250, 265])

        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)
        lay.addWidget(config_card)
        lay.addLayout(cards_row)
        lay.addWidget(self.lbl_rule)
        lay.addWidget(splitter, 1)

        page_scroll = QScrollArea()
        page_scroll.setWidgetResizable(True)
        page_scroll.setFrameShape(QFrame.Shape.NoFrame)
        page_scroll.setWidget(content)

        page_lay = QVBoxLayout(page)
        page_lay.setContentsMargins(0, 0, 0, 0)
        page_lay.addWidget(page_scroll)

        self._draw_empty_timeline("Jalankan analisis urutan lalu pilih case untuk melihat timeline.")
        return page

    def _build_duration_tab(self) -> QWidget:
        page = QWidget()

        # Kartu konfigurasi pembagian durasi yang rapi (2 kolom)
        cfg_card = QFrame()
        cfg_card.setProperty("card", True)
        cfg_lay = QHBoxLayout(cfg_card)
        cfg_lay.setContentsMargins(14, 12, 14, 12)
        cfg_lay.setSpacing(18)

        self.spin_threshold = QDoubleSpinBox()
        self.spin_threshold.setRange(0.01, 100000.0)
        self.spin_threshold.setDecimals(2)
        self.spin_threshold.setSingleStep(1.0)
        self.spin_threshold.setSuffix(" hari")
        self.spin_threshold.setValue(45.0)
        self.spin_threshold.setMinimumWidth(140)

        self.cmb_opt_act1 = QComboBox()
        self.cmb_opt_act1.setEditable(True)
        if self.cmb_opt_act1.lineEdit() is not None:
            self.cmb_opt_act1.lineEdit().setPlaceholderText("(Opsional) Aktivitas pembanding 1")

        self.cmb_opt_act2 = QComboBox()
        self.cmb_opt_act2.setEditable(True)
        if self.cmb_opt_act2.lineEdit() is not None:
            self.cmb_opt_act2.lineEdit().setPlaceholderText("(Opsional) Aktivitas pembanding 2")

        left_form = QFormLayout()
        left_form.setContentsMargins(0, 0, 0, 0)
        left_form.setSpacing(6)
        left_form.addRow("Ambang batas durasi:", self.spin_threshold)
        left_form.addRow("Proporsi aktivitas 1:", self.cmb_opt_act1)

        right_col = QVBoxLayout()
        right_col.setSpacing(8)
        right_form = QFormLayout()
        right_form.setContentsMargins(0, 0, 0, 0)
        right_form.setSpacing(6)
        right_form.addRow("Proporsi aktivitas 2:", self.cmb_opt_act2)
        right_col.addLayout(right_form)

        self.btn_run_opt = QPushButton("Hitung Distribusi Durasi")
        self.btn_run_opt.setProperty("variant", "primary")
        self.btn_run_opt.setEnabled(False)
        self.btn_run_opt.clicked.connect(self.run_optional_analysis)

        self.btn_clear_opt = QPushButton("Clear")
        self.btn_clear_opt.setEnabled(False)
        self.btn_clear_opt.clicked.connect(self.clear_duration_tab)

        self.lbl_opt_status = QLabel("Belum ada log dimuat.")
        self.lbl_opt_status.setStyleSheet("color: #707070; font-size: 12px;")
        self.lbl_opt_status.setWordWrap(True)

        opt_btns = QHBoxLayout()
        opt_btns.setSpacing(8)
        opt_btns.addWidget(self.btn_run_opt)
        opt_btns.addWidget(self.btn_clear_opt)
        opt_btns.addWidget(self.lbl_opt_status, 1)
        right_col.addLayout(opt_btns)

        cfg_div = QFrame()
        cfg_div.setFrameShape(QFrame.Shape.VLine)
        cfg_div.setStyleSheet("color: #e6e6e8;")

        cfg_lay.addLayout(left_form, 5)
        cfg_lay.addWidget(cfg_div)
        cfg_lay.addLayout(right_col, 5)

        self.card_fast = _MetricCard("Kelompok Durasi < Ambang")
        self.card_slow = _MetricCard("Kelompok Durasi ≥ Ambang")
        cards = QHBoxLayout()
        cards.setSpacing(10)
        cards.addWidget(self.card_fast, 1)
        cards.addWidget(self.card_slow, 1)

        self.compare_model = DataFrameModel(
            headers={
                "group": "Kelompok",
                "n_cases": "Jumlah case",
                "percentage": "Persentase (%)",
                "mean_duration_days": "Mean durasi (hari)",
                "median_duration_days": "Median durasi (hari)",
                "mean_events": "Mean event/case",
                "accepted_rate_pct": "Aktivitas 1 (%)",
                "refused_rate_pct": "Aktivitas 2 (%)",
            }
        )
        self.compare_table = QTableView()
        self.compare_table.setModel(self.compare_model)
        self.compare_table.verticalHeader().setVisible(False)
        self.compare_table.setFixedHeight(96)
        self.compare_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.compare_table.horizontalHeader().setStretchLastSection(True)

        self.hist_fig = Figure(figsize=(5.5, 3.2), dpi=96)
        self.hist_fig.patch.set_facecolor("#ffffff")
        self.hist_canvas = FigureCanvasQTAgg(self.hist_fig)

        left_hist_card = QFrame()
        left_hist_card.setProperty("card", True)
        left_hist_lay = QVBoxLayout(left_hist_card)
        left_hist_lay.setContentsMargins(12, 10, 12, 10)
        left_hist_lay.setSpacing(6)
        lbl_hist = QLabel("Histogram Distribusi Durasi Case")
        lbl_hist.setStyleSheet("font-weight: 600; font-size: 13px; color: #1d1d1f;")
        left_hist_lay.addWidget(lbl_hist)
        left_hist_lay.addWidget(self.hist_canvas, 1)

        self.cmb_opt_group = QComboBox()
        self.cmb_opt_group.addItem("Durasi < ambang", "OPT.fast")
        self.cmb_opt_group.addItem("Durasi ≥ ambang", "OPT.slow")
        self.cmb_opt_group.currentIndexChanged.connect(lambda _i: self._refresh_opt_case_table())

        self.btn_open_opt_case = QPushButton("Buka di Case Explorer")
        self.btn_open_opt_case.setEnabled(False)
        self.btn_open_opt_case.clicked.connect(self._open_selected_opt_case)

        self.opt_case_model = DataFrameModel(
            headers={
                "case_id": "Case ID",
                DURATION_NAME: "Durasi (hari)",
                "n_events": "Jumlah event",
            }
        )
        self.opt_case_table = QTableView()
        self.opt_case_table.setModel(self.opt_case_model)
        self.opt_case_table.setAlternatingRowColors(True)
        self.opt_case_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.opt_case_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.opt_case_table.verticalHeader().setVisible(False)
        self.opt_case_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.opt_case_table.horizontalHeader().setStretchLastSection(True)
        self.opt_case_table.setSortingEnabled(True)
        self.opt_case_table.doubleClicked.connect(self._on_opt_double_clicked)

        right_opt = QFrame()
        right_opt.setProperty("card", True)
        right_opt_lay = QVBoxLayout(right_opt)
        right_opt_lay.setContentsMargins(12, 10, 12, 10)
        right_opt_lay.setSpacing(8)
        opt_bar = QHBoxLayout()
        lbl_opt_list = QLabel("Daftar Case Kelompok:")
        lbl_opt_list.setStyleSheet("font-weight: 600; font-size: 13px; color: #1d1d1f;")
        opt_bar.addWidget(lbl_opt_list)
        opt_bar.addWidget(self.cmb_opt_group)
        opt_bar.addStretch(1)
        opt_bar.addWidget(self.btn_open_opt_case)
        right_opt_lay.addLayout(opt_bar)
        right_opt_lay.addWidget(self.opt_case_table, 1)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(10)
        splitter.addWidget(left_hist_card)
        splitter.addWidget(right_opt)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)

        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)
        lay.addWidget(cfg_card)
        lay.addLayout(cards)
        lay.addWidget(self.compare_table)
        lay.addWidget(splitter, 1)

        self._draw_empty_histogram("Klik 'Hitung Distribusi Durasi' untuk menampilkan histogram.")
        return page

    def add_step(self, initial_text: str = "") -> QComboBox:
        """Tambahkan langkah aktivitas baru (Langkah 3, 4, ...) ke rantai urutan."""
        text = initial_text if isinstance(initial_text, str) else ""
        step_num = 3 + len(self._extra_steps)
        row_w = QWidget()
        row_l = QHBoxLayout(row_w)
        row_l.setContentsMargins(0, 0, 0, 0)
        row_l.setSpacing(8)
        lbl = QLabel(f"Langkah {step_num}:")
        lbl.setFixedWidth(78)

        cmb = QComboBox()
        cmb.setEditable(True)
        if self._activities:
            cmb.addItems(self._activities)
        cmb.setCurrentIndex(-1)
        cmb.setCurrentText(text)
        if cmb.lineEdit() is not None:
            cmb.lineEdit().setPlaceholderText(f"-- Pilih aktivitas langkah {step_num} --")

        btn_del = QPushButton("×")
        btn_del.setToolTip("Hapus langkah ini")
        btn_del.setFixedSize(32, 32)
        btn_del.setStyleSheet("border-radius: 12px; padding: 0px; font-size: 15px; font-weight: 700;")
        btn_del.clicked.connect(lambda _checked=False, w=row_w: self._remove_step(w))

        row_l.addWidget(lbl)
        row_l.addWidget(cmb, 1)
        row_l.addWidget(btn_del)
        # Sisipkan tepat sebelum item stretch terakhir di _steps_container
        insert_pos = max(0, self._steps_container.count() - 1)
        self._steps_container.insertWidget(insert_pos, row_w)
        row_w.show()
        self._extra_steps.append((row_w, lbl, cmb))
        QTimer.singleShot(
            0,
            lambda: self._steps_scroll.verticalScrollBar().setValue(
                self._steps_scroll.verticalScrollBar().maximum()
            ),
        )
        return cmb

    def _remove_step(self, row_widget: QWidget) -> None:
        self._extra_steps = [
            entry for entry in self._extra_steps if entry[0] is not row_widget
        ]
        self._steps_container.removeWidget(row_widget)
        row_widget.deleteLater()
        for idx, (_w, lbl, cmb) in enumerate(self._extra_steps, start=3):
            lbl.setText(f"Langkah {idx}:")
            if cmb.lineEdit() is not None:
                cmb.lineEdit().setPlaceholderText(f"-- Pilih aktivitas langkah {idx} --")

    def _clear_extra_steps(self) -> None:
        for row_w, _lbl, _cmb in self._extra_steps:
            self._steps_container.removeWidget(row_w)
            row_w.deleteLater()
        self._extra_steps.clear()

    def _all_step_combos(self) -> list[QComboBox]:
        return [self.cmb_first, self.cmb_then, *(cmb for _w, _l, cmb in self._extra_steps)]

    # ================================================================ Kontrak BasePanel ===
    def set_log(self, df: pd.DataFrame, durations: pd.Series) -> None:
        self._df = df
        self._durations = durations
        has_data = df is not None and not df.empty
        activities = sorted({str(a) for a in df["activity"].dropna().unique()}) if has_data else []
        self._activities = activities

        for cmb in (*self._all_step_combos(), self.cmb_opt_act1, self.cmb_opt_act2):
            cmb.blockSignals(True)
            cmb.clear()
            if activities:
                cmb.addItems(activities)
            cmb.setCurrentIndex(-1)
            cmb.setCurrentText("")
            cmb.blockSignals(False)

        # Isi cakupan atribut secara dinamis dari kolom ekstra pada event log
        self.cmb_scope.blockSignals(True)
        self.cmb_scope.clear()
        self.cmb_scope.addItem("Seluruh Case (Level Trace)", None)
        if has_data:
            extra_cols = [
                c for c in df.columns
                if c not in CANONICAL_COLUMNS and not c.startswith("case:")
                and c != "tz_offset_min"
            ]
            for col in extra_cols:
                self.cmb_scope.addItem(f"Nilai atribut sama: {col}", col)
            if "resource" in df.columns and df["resource"].notna().any():
                self.cmb_scope.addItem("Nilai atribut sama: resource", "resource")
        self.cmb_scope.setCurrentIndex(0)
        self.cmb_scope.blockSignals(False)

        self.reset()

        self.btn_run.setEnabled(has_data)
        self.btn_clear.setEnabled(has_data)
        self.btn_run_opt.setEnabled(has_data)
        self.btn_clear_opt.setEnabled(has_data)

        n_cases = int(df["case_id"].nunique()) if has_data else 0
        self.lbl_file.setText(f"Log aktif: {n_cases:,} case · {len(df):,} event" if has_data else "Log kosong.")
        self.lbl_status.setText(
            f"Log siap ({n_cases:,} case). Pilih pasangan aktivitas A dan B." if has_data else "Log kosong."
        )
        self.lbl_opt_status.setText(f"Log siap ({n_cases:,} case)." if has_data else "Log kosong.")

    def set_loaded(self, loaded: LoadedLog) -> None:
        self.lbl_file.setText(
            f"File: <b>{Path(loaded.path).name}</b> · {loaded.n_cases:,} case · {loaded.n_events:,} event"
        )

    def reset(self) -> None:
        self._active_seq_result = None
        self._results_opt.clear()

        self.card_count.clear()
        self.card_pct.clear()
        self.card_cycle.clear()
        self.lbl_rule.setText("Pilih aktivitas A dan B lalu klik 'Jalankan Analisis Urutan'.")
        self.case_model.set_frame(pd.DataFrame())
        self.btn_open_case.setEnabled(False)
        self.lbl_pair_summary.setText("Pilih satu case di tabel atas untuk melihat timeline event.")
        self._draw_empty_timeline("Hasil dibersihkan. Jalankan analisis urutan untuk melihat timeline.")

        self.card_fast.clear()
        self.card_slow.clear()
        self.compare_model.set_frame(pd.DataFrame())
        self.opt_case_model.set_frame(pd.DataFrame())
        self.btn_open_opt_case.setEnabled(False)
        self._draw_empty_histogram("Hasil dibersihkan. Klik 'Hitung Distribusi Durasi' untuk melihat histogram.")

        if self._df is not None and not self._df.empty:
            self.lbl_status.setText("Hasil dibersihkan. Pilih aktivitas A & B lalu klik Jalankan.")
            self.lbl_opt_status.setText("Hasil dibersihkan. Klik Hitung Distribusi Durasi.")

    def clear_sequence_tab(self) -> None:
        self._clear_extra_steps()
        for cmb in (self.cmb_first, self.cmb_then):
            cmb.blockSignals(True)
            cmb.setCurrentIndex(-1)
            cmb.setCurrentText("")
            cmb.blockSignals(False)
        self.cmb_relation.setCurrentIndex(0)
        self.cmb_scope.setCurrentIndex(0)
        self._active_seq_result = None
        self.card_count.clear()
        self.card_pct.clear()
        self.card_cycle.clear()
        self.lbl_rule.setText("Susun langkah aktivitas lalu klik 'Jalankan Analisis Urutan'.")
        self.case_model.set_frame(pd.DataFrame())
        self.btn_open_case.setEnabled(False)
        self.lbl_pair_summary.setText("Pilih satu case di tabel atas untuk melihat timeline event.")
        self._draw_empty_timeline("Input dan hasil urutan dibersihkan.")
        if self._df is not None and not self._df.empty:
            self.lbl_status.setText("Input dan hasil dibersihkan.")

    def clear_duration_tab(self) -> None:
        self.spin_threshold.setValue(45.0)
        for cmb in (self.cmb_opt_act1, self.cmb_opt_act2):
            cmb.blockSignals(True)
            cmb.setCurrentIndex(-1)
            cmb.setCurrentText("")
            cmb.blockSignals(False)
        self._results_opt.clear()
        self.card_fast.clear()
        self.card_slow.clear()
        self.compare_model.set_frame(pd.DataFrame())
        self.opt_case_model.set_frame(pd.DataFrame())
        self.btn_open_opt_case.setEnabled(False)
        self._draw_empty_histogram("Input dan hasil distribusi durasi dibersihkan.")
        if self._df is not None and not self._df.empty:
            self.lbl_opt_status.setText("Input dan hasil dibersihkan.")

    # ======================================================= Eksekusi Urutan Dinamis ======
    def run_analysis(self) -> None:
        if self._df is None or self._durations is None or self._running_seq:
            return
        combos = self._all_step_combos()
        steps = [resolve_activity(self._df, c.currentText()) for c in combos]
        if any(not s.strip() for s in steps) or len(steps) < 2:
            QMessageBox.information(
                self,
                "Langkah belum lengkap",
                "Silakan isi seluruh langkah aktivitas pada rantai urutan (atau hapus langkah kosong).",
            )
            return
        relation = str(self.cmb_relation.currentData() or "eventually")
        scope_col = self.cmb_scope.currentData()
        arrow = " ⇒ " if relation == "directly" else " → "

        self._running_seq = True
        self.btn_run.setEnabled(False)
        self.lbl_status.setText(f"Menjalankan urutan {arrow.join(steps)}…")

        run_in_background(
            self._compute_sequence,
            self._df,
            self._durations,
            steps,
            relation,
            scope_col,
            on_finished=self._on_seq_finished,
            on_error=self._on_seq_error,
        )

    @staticmethod
    def _compute_sequence(
        df: pd.DataFrame,
        durations: pd.Series,
        steps: list[str],
        relation: str = "eventually",
        scope_col: Optional[str] = None,
    ) -> AnalysisResult:
        if len(steps) == 2 and relation == "eventually":
            first_act, then_act = steps[0], steps[1]
            if scope_col:
                res = ex_11_22.run_offer_level(
                    df,
                    durations,
                    offer_col=str(scope_col),
                    first_activity=first_act,
                    then_activity=then_act,
                )
                return replace(
                    res,
                    code=f"SEQ.{scope_col}:{first_act}->{then_act}",
                    title=f"Urutan '{first_act}' → '{then_act}' ({scope_col} sama)",
                    params={"steps": [first_act, then_act], "relation": relation, "scope_col": scope_col},
                )
            res = ex_11_22.run(
                df,
                durations,
                first_activity=first_act,
                then_activity=then_act,
            )
            return replace(
                res,
                code=f"SEQ:{first_act}->{then_act}",
                title=f"Urutan '{first_act}' → '{then_act}'",
                params={"steps": [first_act, then_act], "relation": relation, "scope_col": None},
            )
        return ex_11_22.run_sequence_chain(
            df,
            durations,
            steps=steps,
            relation=relation,
            scope_col=str(scope_col) if scope_col else None,
        )

    def _on_seq_finished(self, result: AnalysisResult) -> None:
        self._running_seq = False
        self.btn_run.setEnabled(self._df is not None and not self._df.empty)
        self._active_seq_result = result

        self.card_count.set_values(
            f"{result.n_cases:,} case",
            f"Dari total {result.denominator:,} case aktif",
        )
        pct_str = f"{result.percentage:.2f}%" if result.percentage is not None else "—"
        self.card_pct.set_values(
            pct_str,
            f"{result.n_cases:,} / {result.denominator:,} × 100%",
        )
        cyc_str = f"{result.mean_cycle_days:.3f} hari" if result.mean_cycle_days is not None else "—"
        self.card_cycle.set_values(cyc_str, "Rata-rata durasi penuh case terpilih")
        self.lbl_rule.setText(f"Aturan: {result.rule_text}")

        self.case_model.set_frame(result.per_case)
        has_rows = not result.per_case.empty
        self.btn_open_case.setEnabled(has_rows)

        if has_rows:
            first_idx = self.case_model.index(0, 0)
            self.case_table.setCurrentIndex(first_idx)
            self._render_case_timeline(str(self.case_model.raw(0, 0)))
        else:
            self.lbl_pair_summary.setText("Tidak ada case yang memenuhi pola urutan tersebut.")
            self._draw_empty_timeline("Tidak ada case yang lolos filter urutan ini.")

        self.lbl_status.setText("Selesai menjalankan analisis urutan.")
        self.results_ready.emit([result])

    def _on_seq_error(self, message: str, details: str) -> None:
        self._running_seq = False
        self.btn_run.setEnabled(self._df is not None and not self._df.empty)
        self.lbl_status.setText(f"Gagal: {message}")
        self._show_error("Gagal Menjalankan Analisis Urutan", message, details)

    def _on_case_row_changed(self, current: QModelIndex, _previous: QModelIndex) -> None:
        if not current.isValid():
            return
        case_id = str(self.case_model.raw(current.row(), 0))
        self._render_case_timeline(case_id)

    def _on_case_double_clicked(self, index: QModelIndex) -> None:
        if not index.isValid() or self._active_seq_result is None:
            return
        case_id = str(self.case_model.raw(index.row(), 0))
        self._emit_open_case(case_id, self._active_seq_result.code)

    def _open_selected_case(self) -> None:
        if self._active_seq_result is None:
            return
        sel = self.case_table.selectionModel().selectedRows()
        if sel:
            case_id = str(self.case_model.raw(sel[0].row(), 0))
        elif self.case_model.rowCount() > 0:
            case_id = str(self.case_model.raw(0, 0))
        else:
            return
        self._emit_open_case(case_id, self._active_seq_result.code)

    def _emit_open_case(self, case_id: str, code: str) -> None:
        self.open_case_for.emit(case_id, code)
        self.open_case.emit(case_id)

    def _show_error(self, title: str, message: str, details: str = "") -> None:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowTitle(title)
        box.setText(message)
        if details:
            box.setDetailedText(details)
        box.exec()

    # ======================================================= Timeline Matplotlib ==========
    def _draw_empty_timeline(self, message: str) -> None:
        self.timeline_fig.clear()
        ax = self.timeline_fig.add_subplot(111)
        ax.text(0.5, 0.5, message, ha="center", va="center", color="gray", wrap=True)
        ax.set_axis_off()
        self.timeline_canvas.draw_idle()

    def _render_case_timeline(self, case_id: str) -> None:
        if self._df is None or self._active_seq_result is None:
            return
        trace = (
            self._df.loc[self._df["case_id"].astype(str) == case_id]
            .sort_values(["event_pos", "orig_idx"], kind="stable")
            .reset_index(drop=True)
        )
        if trace.empty:
            self._draw_empty_timeline(f"Trace untuk case '{case_id}' kosong.")
            return

        ev = self._active_seq_result.evidence
        case_ev = (
            ev.loc[ev["case_id"].astype(str) == case_id]
            .sort_values(["event_pos", "orig_idx"], kind="stable")
            .reset_index(drop=True)
        )

        # Deduplikasi berdasarkan orig_idx dengan mempertahankan urutan kemunculan di trace
        ev_rows = []
        seen_origs: set[int] = set()
        for _, r in case_ev.iterrows():
            oid = int(r["orig_idx"])
            if oid not in seen_origs:
                seen_origs.add(oid)
                ev_rows.append(r)

        if len(ev_rows) >= 2:
            parts = [
                f"<b>#{idx + 1} {r['activity']}</b> [pos {int(r['event_pos'])}]"
                for idx, r in enumerate(ev_rows)
            ]
            self.lbl_pair_summary.setText(
                f"<b>Case {case_id}</b> ({len(trace)} event) · Rantai bukti: " + " → ".join(parts)
            )
        else:
            self.lbl_pair_summary.setText(f"<b>Case {case_id}</b> ({len(trace)} event)")

        self.timeline_fig.clear()
        ax = self.timeline_fig.add_subplot(111)

        t0 = trace["timestamp"].iloc[0]
        elapsed_days = (trace["timestamp"] - t0).dt.total_seconds().to_numpy() / 86400.0
        positions = trace["event_pos"].to_numpy(dtype="int64")
        origs = trace["orig_idx"].to_numpy(dtype="int64")

        ax.plot(positions, elapsed_days, color="#90a4ae", linewidth=1.4, zorder=1)

        step_index_by_orig = {int(r["orig_idx"]): i for i, r in enumerate(ev_rows)}
        n_ev = len(ev_rows)
        colors = []
        sizes = []
        for oid in origs:
            if oid in step_index_by_orig:
                s_idx = step_index_by_orig[oid]
                if s_idx == 0:
                    colors.append("#e53935")  # langkah awal
                elif s_idx == n_ev - 1:
                    colors.append("#2e7d32")  # langkah akhir
                else:
                    colors.append("#fb8c00")  # langkah perantara
                sizes.append(95)
            else:
                colors.append("#1e88e5")
                sizes.append(42)

        ax.scatter(positions, elapsed_days, c=colors, s=sizes, zorder=3, edgecolors="white")

        annotate_all = len(trace) <= 15
        for idx, row in trace.iterrows():
            oid = int(row["orig_idx"])
            pos = int(row["event_pos"])
            day = float(elapsed_days[idx])
            is_ev = oid in step_index_by_orig
            if annotate_all or is_ev:
                prefix = f"#{step_index_by_orig[oid] + 1} " if is_ev else ""
                label = f"{prefix}[{pos}] {row['activity']}"
                if is_ev:
                    s_idx = step_index_by_orig[oid]
                    txt_color = "#b71c1c" if s_idx == 0 else ("#1b5e20" if s_idx == n_ev - 1 else "#e65100")
                else:
                    txt_color = "#37474f"
                ax.annotate(
                    label,
                    (pos, day),
                    textcoords="offset points",
                    xytext=(0, 8 if idx % 2 == 0 else -14),
                    ha="center",
                    fontsize=7.5 if not is_ev else 8.5,
                    fontweight="bold" if is_ev else "normal",
                    color=txt_color,
                )

        # Panah berantai menghubungkan langkah #1 -> #2 -> ... -> #k
        for i in range(len(ev_rows) - 1):
            r1, r2 = ev_rows[i], ev_rows[i + 1]
            p1, p2 = int(r1["event_pos"]), int(r2["event_pos"])
            d1 = float((r1["timestamp"] - t0).total_seconds() / 86400.0)
            d2 = float((r2["timestamp"] - t0).total_seconds() / 86400.0)
            ax.annotate(
                "",
                xy=(p2, d2),
                xytext=(p1, d1),
                arrowprops=dict(arrowstyle="->", color="#ef6c00", lw=1.8, ls="--"),
                zorder=2,
            )

        ax.set_title(f"Timeline Event — Case {case_id}", fontsize=10)
        ax.set_xlabel("Posisi Event dalam Trace (event_pos)")
        ax.set_ylabel("Waktu sejak awal case (hari)")
        ax.grid(True, linestyle=":", alpha=0.5)
        self.timeline_fig.tight_layout()
        self.timeline_canvas.draw_idle()

    # ======================================================= Eksekusi Distribusi Durasi ===
    def run_optional_analysis(self) -> None:
        if self._df is None or self._durations is None or self._running_opt:
            return
        self._running_opt = True
        self.btn_run_opt.setEnabled(False)
        threshold = float(self.spin_threshold.value())
        act1 = resolve_activity(self._df, self.cmb_opt_act1.currentText()) if self.cmb_opt_act1.currentText().strip() else None
        act2 = resolve_activity(self._df, self.cmb_opt_act2.currentText()) if self.cmb_opt_act2.currentText().strip() else None
        if act1:
            self.compare_model._headers["accepted_rate_pct"] = f"{act1} (%)"
        if act2:
            self.compare_model._headers["refused_rate_pct"] = f"{act2} (%)"
        self.lbl_opt_status.setText(f"Menghitung distribusi durasi (ambang {threshold:g} hari)…")
        run_in_background(
            self._run_optional_bundle,
            self._df,
            self._durations,
            threshold,
            act1,
            act2,
            on_finished=self._on_opt_finished,
            on_error=self._on_opt_error,
        )

    @staticmethod
    def _run_optional_bundle(
        df: pd.DataFrame,
        durations: pd.Series,
        threshold_days: float,
        act1: Optional[str] = None,
        act2: Optional[str] = None,
    ) -> tuple[list[AnalysisResult], pd.DataFrame, dict]:
        results = optional.run(df, durations, threshold_days=threshold_days)
        compare_df = optional.compare_fast_slow(
            df,
            durations,
            threshold_days=threshold_days,
            accepted_activity=act1,
            refused_activity=act2,
        )
        drop_cols = []
        if not act1 and "accepted_rate_pct" in compare_df.columns:
            drop_cols.append("accepted_rate_pct")
        if not act2 and "refused_rate_pct" in compare_df.columns:
            drop_cols.append("refused_rate_pct")
        if drop_cols:
            compare_df = compare_df.drop(columns=drop_cols)
        hist_data = optional.duration_histogram(durations, bins=20, threshold_days=threshold_days)
        return results, compare_df, hist_data

    def _on_opt_finished(self, payload: tuple[list[AnalysisResult], pd.DataFrame, dict]) -> None:
        self._running_opt = False
        self.btn_run_opt.setEnabled(self._df is not None and not self._df.empty)
        results, compare_df, hist_data = payload
        self._results_opt = {r.code: r for r in results}

        fast = self._results_opt.get("OPT.fast")
        slow = self._results_opt.get("OPT.slow")
        if fast is not None:
            pct = f"{fast.percentage:.2f}%" if fast.percentage is not None else "—"
            cyc = f"{fast.mean_cycle_days:.2f} hari" if fast.mean_cycle_days is not None else "—"
            self.card_fast.set_values(
                f"{fast.n_cases:,} case ({pct})",
                f"{fast.n_cases:,} / {fast.denominator:,} × 100% · Mean: {cyc}",
            )
        if slow is not None:
            pct = f"{slow.percentage:.2f}%" if slow.percentage is not None else "—"
            cyc = f"{slow.mean_cycle_days:.2f} hari" if slow.mean_cycle_days is not None else "—"
            self.card_slow.set_values(
                f"{slow.n_cases:,} case ({pct})",
                f"{slow.n_cases:,} / {slow.denominator:,} × 100% · Mean: {cyc}",
            )

        self.compare_model.set_frame(compare_df)
        self._render_histogram(hist_data)
        self._refresh_opt_case_table()
        self.lbl_opt_status.setText("Distribusi durasi selesai dihitung.")
        self.results_ready.emit(results)

    def _on_opt_error(self, message: str, details: str) -> None:
        self._running_opt = False
        self.btn_run_opt.setEnabled(self._df is not None and not self._df.empty)
        self.lbl_opt_status.setText(f"Gagal: {message}")
        self._show_error("Gagal Menghitung Distribusi Durasi", message, details)

    def _refresh_opt_case_table(self) -> None:
        code = str(self.cmb_opt_group.currentData() or "OPT.fast")
        res = self._results_opt.get(code)
        if res is None:
            self.opt_case_model.set_frame(pd.DataFrame())
            self.btn_open_opt_case.setEnabled(False)
            return
        self.opt_case_model.set_frame(res.per_case)
        self.btn_open_opt_case.setEnabled(not res.per_case.empty)

    def _on_opt_double_clicked(self, index: QModelIndex) -> None:
        if not index.isValid():
            return
        code = str(self.cmb_opt_group.currentData() or "OPT.fast")
        case_id = str(self.opt_case_model.raw(index.row(), 0))
        self._emit_open_case(case_id, code)

    def _open_selected_opt_case(self) -> None:
        code = str(self.cmb_opt_group.currentData() or "OPT.fast")
        sel = self.opt_case_table.selectionModel().selectedRows()
        if sel:
            case_id = str(self.opt_case_model.raw(sel[0].row(), 0))
        elif self.opt_case_model.rowCount() > 0:
            case_id = str(self.opt_case_model.raw(0, 0))
        else:
            return
        self._emit_open_case(case_id, code)

    # ======================================================= Histogram Matplotlib =========
    def _draw_empty_histogram(self, message: str) -> None:
        self.hist_fig.clear()
        ax = self.hist_fig.add_subplot(111)
        ax.text(0.5, 0.5, message, ha="center", va="center", color="gray", wrap=True)
        ax.set_axis_off()
        self.hist_canvas.draw_idle()

    def _render_histogram(self, hist_data: dict) -> None:
        counts = hist_data["counts"]
        edges = hist_data["bin_edges"]
        threshold = hist_data["threshold_days"]

        self.hist_fig.clear()
        ax = self.hist_fig.add_subplot(111)

        if len(counts) == 0:
            ax.text(0.5, 0.5, "Tidak ada data durasi.", ha="center", va="center", color="gray")
            ax.set_axis_off()
            self.hist_canvas.draw_idle()
            return

        starts = edges[:-1]
        widths = np.diff(edges)
        midpoints = starts + widths / 2.0
        colors = ["#26a69a" if m < threshold else "#ef5350" for m in midpoints]

        ax.bar(starts, counts, width=widths, align="edge", color=colors, edgecolor="white", alpha=0.9)
        ax.axvline(
            threshold,
            color="#37474f",
            linestyle="--",
            linewidth=1.6,
            label=f"Ambang {threshold:g} hari",
        )
        ax.set_title(
            f"Distribusi Durasi Case — < {threshold:g}h: {hist_data['n_fast']} | ≥ {threshold:g}h: {hist_data['n_slow']}",
            fontsize=10,
        )
        ax.set_xlabel("Durasi Case (hari)")
        ax.set_ylabel("Jumlah Case")
        ax.grid(True, linestyle=":", alpha=0.5)
        self.hist_fig.tight_layout()
        self.hist_canvas.draw_idle()
