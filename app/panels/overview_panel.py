"""Panel Overview (F02): total case/event, frekuensi aktivitas, rentang waktu, mean cycle
time, tabel durasi per case yang bisa dicari.

Pemilik: Anggota A (feat/a-loader).
"""

from __future__ import annotations

from typing import Any, Optional

import pandas as pd
from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from app.panels.base import BasePanel
from app.panels.case_explorer import DataFrameModel
from app.theme import INK, SLATE
from core.durations import compute_overview


def _metric_card(label: QLabel) -> QFrame:
    card = QFrame()
    card.setProperty("card", True)
    card.setMinimumHeight(86)
    lay = QVBoxLayout(card)
    lay.setContentsMargins(14, 10, 14, 10)
    label.setWordWrap(True)
    label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
    lay.addWidget(label)
    return card


class OverviewPanel(BasePanel):
    """Menampilkan metrik ringkasan log, frekuensi aktivitas, dan tabel durasi per case."""

    title = "Overview"

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._overview: Optional[dict[str, Any]] = None
        self._case_table: pd.DataFrame = pd.DataFrame(
            columns=["case_id", "n_events", "duration_days"]
        )

        heading = QLabel("Ringkasan & Statistik Event Log")
        heading.setStyleSheet(f"color: {INK}; font-size: 20px; font-weight: 700;")
        subtitle = QLabel(
            "Metrik keseluruhan proses, distribusi frekuensi setiap aktivitas, serta daftar durasi "
            "penyelesaian (cycle time) per case."
        )
        subtitle.setStyleSheet(f"color: {SLATE}; font-size: 12.5px;")
        subtitle.setWordWrap(True)

        # --- Metrik ringkasan (4 kartu putih sejajar) ---
        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(10)
        self.lbl_cases = QLabel("Total Case\n—")
        self.lbl_events = QLabel("Total Event\n—")
        self.lbl_range = QLabel("Rentang Waktu (UTC)\n—")
        self.lbl_mean_cycle = QLabel("Mean Cycle Time\n—")
        for lbl in (self.lbl_cases, self.lbl_events, self.lbl_range, self.lbl_mean_cycle):
            metrics_row.addWidget(_metric_card(lbl), 1)

        # --- Kiri: Frekuensi Aktivitas ---
        act_widget = QFrame()
        act_widget.setProperty("card", True)
        act_layout = QVBoxLayout(act_widget)
        act_layout.setContentsMargins(14, 12, 14, 12)
        act_layout.setSpacing(8)

        act_header = QHBoxLayout()
        act_header.setSpacing(8)
        act_title = QLabel("Frekuensi Aktivitas")
        act_title.setStyleSheet(f"color: {INK}; font-size: 14px; font-weight: 700;")
        self.search_activity = QLineEdit()
        self.search_activity.setPlaceholderText("Cari aktivitas…")
        self.search_activity.setClearButtonEnabled(True)
        self.search_activity.textChanged.connect(lambda _t: self._refresh_activity_table())
        self.chk_lifecycle = QCheckBox("Sertakan lifecycle")
        self.chk_lifecycle.toggled.connect(self._refresh_activity_table)
        act_header.addWidget(act_title)
        act_header.addWidget(self.search_activity, 1)
        act_header.addWidget(self.chk_lifecycle)

        self.act_model = DataFrameModel(
            headers={
                "activity": "Aktivitas",
                "lifecycle": "Lifecycle",
                "count": "Jumlah Event",
                "percentage": "Persentase (%)",
            }
        )
        self.act_view = QTableView()
        self.act_view.setModel(self.act_model)
        self.act_view.setAlternatingRowColors(True)
        self.act_view.setSortingEnabled(True)
        self.act_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.act_view.verticalHeader().setVisible(False)
        self.act_view.horizontalHeader().setStretchLastSection(False)

        self.lbl_act_summary = QLabel("Klik header kolom untuk mengurutkan frekuensi aktivitas.")
        self.lbl_act_summary.setStyleSheet(f"color: {SLATE}; font-size: 12px;")

        act_layout.addLayout(act_header)
        act_layout.addWidget(self.act_view, 1)
        act_layout.addWidget(self.lbl_act_summary)

        # --- Kanan: Tabel Durasi per Case (bisa dicari) ---
        case_widget = QFrame()
        case_widget.setProperty("card", True)
        case_layout = QVBoxLayout(case_widget)
        case_layout.setContentsMargins(14, 12, 14, 12)
        case_layout.setSpacing(8)

        case_header = QHBoxLayout()
        case_header.setSpacing(8)
        case_title = QLabel("Durasi per Case")
        case_title.setStyleSheet(f"color: {INK}; font-size: 14px; font-weight: 700;")
        self.search_case = QLineEdit()
        self.search_case.setPlaceholderText("Cari Case ID…")
        self.search_case.setClearButtonEnabled(True)
        self.search_case.textChanged.connect(self._filter_cases)
        self.btn_open_case = QPushButton("Buka di Case Explorer")
        self.btn_open_case.setEnabled(False)
        self.btn_open_case.clicked.connect(self._open_selected_case)
        case_header.addWidget(case_title)
        case_header.addWidget(self.search_case, 1)
        case_header.addWidget(self.btn_open_case)

        self.case_model = DataFrameModel(
            headers={
                "case_id": "Case ID",
                "n_events": "Jumlah Event",
                "duration_days": "Durasi (hari)",
            }
        )
        self.case_view = QTableView()
        self.case_view.setModel(self.case_model)
        self.case_view.setAlternatingRowColors(True)
        self.case_view.setSortingEnabled(True)
        self.case_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.case_view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.case_view.verticalHeader().setVisible(False)
        self.case_view.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.case_view.horizontalHeader().setStretchLastSection(True)
        self.case_view.doubleClicked.connect(self._on_case_double_clicked)

        hint = QLabel("Klik dua kali baris case (atau tombol Buka) untuk menelusuri jejaknya di Case Explorer.")
        hint.setStyleSheet(f"color: {SLATE}; font-size: 12px;")

        case_layout.addLayout(case_header)
        case_layout.addWidget(self.case_view, 1)
        case_layout.addWidget(hint)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(10)
        splitter.addWidget(act_widget)
        splitter.addWidget(case_widget)
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 5)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)
        layout.addWidget(heading)
        layout.addWidget(subtitle)
        layout.addLayout(metrics_row)
        layout.addWidget(splitter, 1)

    def set_log(self, df: pd.DataFrame, durations: pd.Series) -> None:
        """Hitung dan tampilkan ringkasan overview dari DataFrame kanonik & durasi."""
        ov = compute_overview(df, durations)
        self._overview = ov
        self._case_table = ov["case_table"]

        self.lbl_cases.setText(
            f"<span style='color:{SLATE};font-size:12px;font-weight:600;'>Total Case</span><br>"
            f"<span style='font-size:20px;font-weight:700;'>{ov['total_cases']:,}</span><br>"
            f"<span style='color:{SLATE};font-size:11px;'>Case unik di dalam log</span>"
        )
        n_activities = len(ov["activity_freq"])
        self.lbl_events.setText(
            f"<span style='color:{SLATE};font-size:12px;font-weight:600;'>Total Event</span><br>"
            f"<span style='font-size:20px;font-weight:700;'>{ov['total_events']:,}</span><br>"
            f"<span style='color:{SLATE};font-size:11px;'>{n_activities:,} aktivitas unik</span>"
        )

        if ov["min_timestamp"] is not None and ov["max_timestamp"] is not None:
            t0 = ov["min_timestamp"].isoformat(sep=" ", timespec="seconds")
            t1 = ov["max_timestamp"].isoformat(sep=" ", timespec="seconds")
            self.lbl_range.setText(
                f"<span style='color:{SLATE};font-size:12px;font-weight:600;'>Rentang Waktu (UTC)</span><br>"
                f"<span style='font-size:12.5px;font-weight:600;'>{t0}<br>s/d {t1}</span>"
            )
        else:
            self.lbl_range.setText("Rentang Waktu:\n-")

        if ov["mean_cycle_days"] is not None:
            med = ov.get("median_cycle_days")
            mx = ov.get("max_cycle_days")
            sub = (
                f"<br><span style='color:{SLATE};font-size:11px;'>"
                f"Median: {med:.3f} · Maks: {mx:.3f} hari</span>"
                if med is not None and mx is not None
                else ""
            )
            self.lbl_mean_cycle.setText(
                f"<span style='color:{SLATE};font-size:12px;font-weight:600;'>Mean Cycle Time</span><br>"
                f"<span style='font-size:20px;font-weight:700;'>{ov['mean_cycle_days']:.3f} hari</span>"
                f"{sub}"
            )
        else:
            self.lbl_mean_cycle.setText("Mean Cycle Time:\n-")

        self._refresh_activity_table()
        self._filter_cases(self.search_case.text())

    def _refresh_activity_table(self) -> None:
        if self._overview is None:
            self.act_model.set_frame(pd.DataFrame())
            return
        base = (
            self._overview["activity_lifecycle_freq"]
            if self.chk_lifecycle.isChecked()
            else self._overview["activity_freq"]
        )
        q = self.search_activity.text().strip()
        if q and not base.empty:
            mask = base["activity"].astype(str).str.contains(q, case=False, regex=False)
            shown = base.loc[mask].reset_index(drop=True)
        else:
            shown = base
        self.act_model.set_frame(shown)
        hdr = self.act_view.horizontalHeader()
        for col in range(self.act_model.columnCount()):
            hdr.setSectionResizeMode(
                col,
                QHeaderView.ResizeMode.Stretch if col == 0 else QHeaderView.ResizeMode.ResizeToContents,
            )
        self.lbl_act_summary.setText(f"Menampilkan {len(shown):,} dari {len(base):,} baris aktivitas.")

    def _filter_cases(self, text: str) -> None:
        df = self._case_table
        query = text.strip()
        if query and not df.empty:
            mask = df["case_id"].astype(str).str.contains(query, case=False, regex=False)
            df = df.loc[mask]
        self.case_model.set_frame(df)
        self.btn_open_case.setEnabled(not df.empty)

    def _open_selected_case(self) -> None:
        sel = self.case_view.selectionModel().selectedRows()
        if sel:
            case_id = self.case_model.raw(sel[0].row(), 0)
        elif self.case_model.rowCount() > 0:
            case_id = self.case_model.raw(0, 0)
        else:
            return
        if case_id is not None:
            self.open_case.emit(str(case_id))

    def _on_case_double_clicked(self, index: QModelIndex) -> None:
        if not index.isValid():
            return
        case_id = self.case_model.raw(index.row(), 0)
        if case_id is not None:
            self.open_case.emit(str(case_id))

    def reset(self) -> None:
        """Bersihkan pencarian tabel aktivitas & case (data overview tetap mengikuti log aktif)."""
        self.search_activity.clear()
        self.search_case.clear()
