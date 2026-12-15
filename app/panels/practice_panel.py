"""Panel Praktek & Sublog: info log/variant, filter tanggal mulai, sublog aktivitas,
dwelling time antar dua aktivitas dengan target hari, perbandingan kelompok, simpan XES.

Seluruh komputasi di ``analyses.practice_tools`` dan dijalankan lewat
``app.worker.run_in_background``.
"""

from __future__ import annotations

from typing import Callable, Optional

import pandas as pd
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableView,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from analyses import practice_tools as pt
from analyses.ex_11_7 import filter_contains, resolve_activity
from app.panels.base import BasePanel
from app.panels.case_explorer import DataFrameModel
from app.worker import run_in_background


def _fmt(v, nd: int = 3) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "—"
    return f"{float(v):,.{nd}f}"


def _table(model: DataFrameModel) -> QTableView:
    t = QTableView()
    t.setModel(model)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    t.verticalHeader().setVisible(False)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    t.horizontalHeader().setStretchLastSection(True)
    t.setSortingEnabled(True)
    return t


def _info_label() -> QLabel:
    lbl = QLabel("—")
    lbl.setWordWrap(True)
    lbl.setTextFormat(Qt.TextFormat.RichText)
    lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lbl


_CALENDAR_CSS = """
QCalendarWidget QWidget#qt_calendar_navigationbar { background: #f2f2f7; }
QCalendarWidget QToolButton {
    color: #1d1d1f; background: transparent; font-weight: 600;
    padding: 4px 8px; border: none;
}
QCalendarWidget QToolButton:hover { background: #e3e3ea; border-radius: 4px; }
QCalendarWidget QToolButton::menu-indicator { image: none; }
QCalendarWidget QSpinBox { color: #1d1d1f; background: white; }
QCalendarWidget QAbstractItemView:enabled {
    color: #1d1d1f; background: white;
    selection-background-color: #0071e3; selection-color: white;
}
"""


def _date_edit() -> QDateEdit:
    d = QDateEdit()
    d.setCalendarPopup(True)
    d.setDisplayFormat("yyyy-MM-dd")
    d.calendarWidget().setStyleSheet(_CALENDAR_CSS)
    d.calendarWidget().setMinimumWidth(300)
    return d


def _qdate(ts: pd.Timestamp) -> QDate:
    return QDate(ts.year, ts.month, ts.day)


class PracticePanel(BasePanel):
    title = "Praktek & Sublog"

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._df: Optional[pd.DataFrame] = None
        self._durations: Optional[pd.Series] = None
        self._sublogs: dict[str, list[str]] = {}  # nama kelompok -> case_ids untuk disimpan
        self._token = 0
        self._build_ui()

    # --- UI ------------------------------------------------------------------------------
    def _build_ui(self) -> None:
        title = QLabel("Praktek & Sublog")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        sub = QLabel(
            "Info log & jumlah variant, filter tanggal mulai, sublog memuat/tidak memuat "
            "aktivitas, dwelling time antar dua aktivitas dengan target hari, dan simpan "
            "sublog ke XES (impor ulang file itu untuk Discovery/Evaluasi pada sublog)."
        )
        sub.setWordWrap(True)
        sub.setStyleSheet("color: #707070;")
        self.tabs = QTabWidget()
        self.tabs.addTab(self._tab_info(), "Info && Variant")
        self.tabs.addTab(self._tab_date(), "Filter Tanggal Mulai")
        self.tabs.addTab(self._tab_sublog(), "Sublog Aktivitas")
        self.tabs.addTab(self._tab_dwell(), "Dwelling Time && Target")
        self.lbl_status = QLabel("Muat event log terlebih dahulu.")
        self.lbl_status.setStyleSheet("color: #707070;")
        lay = QVBoxLayout(self)
        lay.addWidget(title)
        lay.addWidget(sub)
        lay.addWidget(self.tabs, 1)
        lay.addWidget(self.lbl_status)

    def _tab_info(self) -> QWidget:
        w = QWidget()
        self.btn_info = QPushButton("Hitung Info Log")
        self.btn_info.setProperty("variant", "primary")
        self.btn_info.clicked.connect(self.run_info)
        self.lbl_info = _info_label()
        self.info_model = DataFrameModel(headers={
            "n_cases": "Case", "pct": "%", "n_events": "Event/trace", "variant": "Variant"})
        row = QHBoxLayout()
        row.addWidget(self.btn_info)
        row.addStretch(1)
        lay = QVBoxLayout(w)
        lay.addLayout(row)
        lay.addWidget(self.lbl_info)
        lay.addWidget(_table(self.info_model), 1)
        return w

    def _tab_date(self) -> QWidget:
        w = QWidget()
        self.dt_from = _date_edit()
        self.chk_to = QCheckBox("dan sebelum:")
        self.chk_to.toggled.connect(lambda on: self.dt_to.setEnabled(on))
        self.dt_to = _date_edit()
        self.btn_date = QPushButton("Filter")
        self.btn_date.setProperty("variant", "primary")
        self.btn_date.clicked.connect(self.run_date)
        self.btn_date_save = QPushButton("Simpan sublog XES…")
        self.btn_date_save.clicked.connect(lambda: self._save("tanggal"))
        self.lbl_date = _info_label()
        self.date_model = DataFrameModel(headers={
            "case_id": "Case ID", "start": "Mulai", "end": "Selesai",
            "n_events": "Event", "duration_days": "Durasi (hari)"})
        row = QHBoxLayout()
        row.addWidget(QLabel("Case mulai pada/setelah:"))
        row.addWidget(self.dt_from)
        row.addWidget(self.chk_to)
        row.addWidget(self.dt_to)
        self.dt_to.setEnabled(False)
        row.addWidget(self.btn_date)
        row.addWidget(self.btn_date_save)
        row.addStretch(1)
        lay = QVBoxLayout(w)
        lay.addLayout(row)
        lay.addWidget(self.lbl_date)
        lay.addWidget(_table(self.date_model), 1)
        return w

    def _tab_sublog(self) -> QWidget:
        w = QWidget()
        self.cmb_sub_act = self._activity_combo()
        self.btn_sub = QPushButton("Buat Sublog")
        self.btn_sub.setProperty("variant", "primary")
        self.btn_sub.clicked.connect(self.run_sublog)
        self.btn_sub_save_in = QPushButton("Simpan 'memuat' XES…")
        self.btn_sub_save_in.clicked.connect(lambda: self._save("memuat"))
        self.btn_sub_save_out = QPushButton("Simpan 'tidak memuat' XES…")
        self.btn_sub_save_out.clicked.connect(lambda: self._save("tidak memuat"))
        self.lbl_sub = _info_label()
        self.sub_model = DataFrameModel()
        row = QHBoxLayout()
        row.addWidget(QLabel("Aktivitas:"))
        row.addWidget(self.cmb_sub_act, 1)
        row.addWidget(self.btn_sub)
        row.addWidget(self.btn_sub_save_in)
        row.addWidget(self.btn_sub_save_out)
        lay = QVBoxLayout(w)
        lay.addLayout(row)
        lay.addWidget(self.lbl_sub)
        lay.addWidget(_table(self.sub_model), 1)
        return w

    def _tab_dwell(self) -> QWidget:
        w = QWidget()
        self.cmb_dw_a = self._activity_combo()
        self.cmb_dw_b = self._activity_combo()
        self.chk_prefix = QCheckBox("B sebagai awalan (mis. 'Release' = Release A–E)")
        self.spn_target = QDoubleSpinBox()
        self.spn_target.setRange(0.0, 100000.0)
        self.spn_target.setDecimals(3)
        self.spn_target.setValue(3.0)
        self.spn_target.setSuffix(" hari")
        self.btn_dw = QPushButton("Hitung Dwelling Time")
        self.btn_dw.setProperty("variant", "primary")
        self.btn_dw.clicked.connect(self.run_dwell)
        self.btn_dw_save_in = QPushButton("Simpan '≤ target' XES…")
        self.btn_dw_save_in.clicked.connect(lambda: self._save("≤ target"))
        self.btn_dw_save_out = QPushButton("Simpan '> target' XES…")
        self.btn_dw_save_out.clicked.connect(lambda: self._save("> target"))
        self.lbl_dw = _info_label()
        self.dw_group_model = DataFrameModel()
        self.dw_cmp_model = DataFrameModel()
        self.dw_case_model = DataFrameModel(headers={
            "case_id": "Case ID", "a_time": "Waktu A pertama", "b_activity": "B",
            "b_time": "Waktu B pertama sesudah A", "dwell_days": "Dwelling (hari)",
            "duration_days": "Durasi case (hari)"})
        r1 = QHBoxLayout()
        r1.addWidget(QLabel("A:"))
        r1.addWidget(self.cmb_dw_a, 1)
        r1.addWidget(QLabel("B:"))
        r1.addWidget(self.cmb_dw_b, 1)
        r1.addWidget(self.chk_prefix)
        r2 = QHBoxLayout()
        r2.addWidget(QLabel("Target:"))
        r2.addWidget(self.spn_target)
        r2.addWidget(self.btn_dw)
        r2.addWidget(self.btn_dw_save_in)
        r2.addWidget(self.btn_dw_save_out)
        r2.addStretch(1)
        inner = QTabWidget()
        inner.addTab(_table(self.dw_group_model), "Kelompok (≤ / > target)")
        inner.addTab(_table(self.dw_cmp_model), "Perbandingan aktivitas")
        inner.addTab(_table(self.dw_case_model), "Per case")
        lay = QVBoxLayout(w)
        lay.addLayout(r1)
        lay.addLayout(r2)
        lay.addWidget(self.lbl_dw)
        lay.addWidget(inner, 1)
        return w

    @staticmethod
    def _activity_combo() -> QComboBox:
        c = QComboBox()
        c.setEditable(True)
        c.setMinimumWidth(200)
        return c

    # --- Kontrak BasePanel ---------------------------------------------------------------
    def set_log(self, df: pd.DataFrame, durations: pd.Series) -> None:
        self._df = df
        self._durations = durations
        self._token += 1
        has = df is not None and not df.empty
        acts = sorted({str(a) for a in df["activity"].dropna().unique()}) if has else []
        for c in (self.cmb_sub_act, self.cmb_dw_a, self.cmb_dw_b):
            c.clear()
            c.addItems(acts)
            c.setCurrentIndex(-1)
        if has:
            first, last = df["timestamp"].min(), df["timestamp"].max()
            self.dt_from.setDate(_qdate(first))
            self.dt_to.setDate(_qdate(last).addDays(1))
        self.reset()
        self.lbl_status.setText("Log siap." if has else "Muat event log terlebih dahulu.")

    def reset(self) -> None:
        self._sublogs.clear()
        for lbl in (self.lbl_info, self.lbl_date, self.lbl_sub, self.lbl_dw):
            lbl.setText("—")
        for m in (self.info_model, self.date_model, self.sub_model,
                  self.dw_group_model, self.dw_cmp_model, self.dw_case_model):
            m.set_frame(pd.DataFrame())

    # --- Eksekusi ------------------------------------------------------------------------
    def _ready(self) -> bool:
        if self._df is None or self._df.empty:
            QMessageBox.information(self, "Belum ada log", "Muat event log terlebih dahulu.")
            return False
        return True

    def _go(self, fn: Callable, done: Callable, *args) -> None:
        token = self._token
        self.lbl_status.setText("Menghitung…")

        def _done(res, t=token):
            if t != self._token:
                return  # hasil untuk log lama
            self.lbl_status.setText("Selesai.")
            done(res)

        def _err(msg, det):
            self.lbl_status.setText(f"Gagal: {msg}")
            box = QMessageBox(QMessageBox.Icon.Critical, "Gagal", msg, parent=self)
            if det:
                box.setDetailedText(det)
            box.open()

        run_in_background(fn, *args, on_finished=_done, on_error=_err)

    # Info & variant
    def run_info(self) -> None:
        if self._ready():
            self._go(pt.log_info, self._show_info, self._df)

    def _show_info(self, info: dict) -> None:
        self.lbl_info.setText(
            f"<b>Event paling awal:</b> {info['first_event']} &nbsp;·&nbsp; "
            f"<b>Event paling akhir:</b> {info['last_event']}<br>"
            f"<b>{info['n_variants']:,} variant</b> dari {info['n_cases']:,} case · "
            f"{info['n_events']:,} event · {info['n_activities']} aktivitas"
        )
        self.info_model.set_frame(info["variants"])

    # Filter tanggal mulai
    def run_date(self) -> None:
        if not self._ready():
            return
        start = pd.Timestamp(self.dt_from.date().toString("yyyy-MM-dd"))
        end = (pd.Timestamp(self.dt_to.date().toString("yyyy-MM-dd"))
               if self.chk_to.isChecked() else None)

        def compute(df, dur):
            t = pt.cases_by_start(df, dur, start, end)
            n_var = int(pt.case_variants(df).reindex(t["case_id"]).nunique())
            return t, n_var

        self._go(compute, lambda r: self._show_date(*r, start, end), self._df, self._durations)

    def _show_date(self, t: pd.DataFrame, n_var: int, start, end) -> None:
        self._sublogs["tanggal"] = t["case_id"].tolist()
        rng = f"mulai ≥ {start.date()}" + (f" dan < {end.date()}" if end is not None else "")
        if t.empty:
            self.lbl_date.setText(f"Tidak ada case {rng}.")
        else:
            hi, lo = t.iloc[0], t.iloc[-1]
            lo_d = float(lo["duration_days"])
            self.lbl_date.setText(
                f"<b>{len(t):,} case</b> {rng} ({n_var:,} variant) · mean durasi "
                f"{_fmt(t['duration_days'].mean())} hari<br>"
                f"<b>Terlama:</b> {hi['case_id']} = {_fmt(hi['duration_days'])} hari · "
                f"<b>Tercepat:</b> {lo['case_id']} = {_fmt(lo_d, 4)} hari "
                f"({lo_d * 86400:,.0f} detik)"
            )
        self.date_model.set_frame(t)

    # Sublog memuat / tidak memuat
    def run_sublog(self) -> None:
        if not self._ready() or not self.cmb_sub_act.currentText().strip():
            return
        act = resolve_activity(self._df, self.cmb_sub_act.currentText())

        def compute(df, dur):
            has = filter_contains(df, act)
            all_ids = sorted({str(c) for c in df["case_id"].unique()})
            g = [pt.Group("memuat", [c for c in all_ids if c in has]),
                 pt.Group("tidak memuat", [c for c in all_ids if c not in has])]
            return g, pt.group_summary(df, dur, g)

        self._go(compute, lambda r: self._show_sublog(act, *r), self._df, self._durations)

    def _show_sublog(self, act: str, groups, summary: pd.DataFrame) -> None:
        for g in groups:
            self._sublogs[g.name] = g.case_ids
        a, b = summary.iloc[0], summary.iloc[1]
        self.lbl_sub.setText(
            f"Aktivitas <b>'{act}'</b>: memuat = <b>{a['n_cases']:,} case</b> "
            f"({a['n_variants']:,} variant) · tidak memuat = <b>{b['n_cases']:,} case</b> "
            f"({b['n_variants']:,} variant)"
        )
        self.sub_model.set_frame(summary)

    # Dwelling time & target
    def run_dwell(self) -> None:
        if not self._ready():
            return
        a, b = self.cmb_dw_a.currentText(), self.cmb_dw_b.currentText()
        if not a.strip() or not b.strip():
            QMessageBox.information(self, "Aktivitas belum lengkap", "Pilih aktivitas A dan B.")
            return
        prefix = self.chk_prefix.isChecked()
        target = float(self.spn_target.value())

        def compute(df, dur):
            dw = pt.dwelling_times(df, dur, a, b, b_prefix=prefix)
            v = dw.set_index("case_id")["dwell_days"].astype(float)
            g = [pt.Group("≤ target", list(v[v <= target].index)),
                 pt.Group("> target", list(v[v > target].index))]
            summ = pt.group_summary(df, dur, g, value=v, value_label="mean_dwell_days")
            cmp_ = pt.compare_activities(df, g) if len(v) else pd.DataFrame()
            return dw, g, summ, cmp_

        self._go(compute, lambda r: self._show_dwell(a, b, prefix, target, *r),
                 self._df, self._durations)

    def _show_dwell(self, a, b, prefix, target, dw, groups, summ, cmp_) -> None:
        for g in groups:
            self._sublogs[g.name] = g.case_ids
        total = int(self._df["case_id"].nunique())
        b_txt = f"aktivitas berawalan '{b.strip()}'" if prefix else f"'{b}'"
        if dw.empty:
            self.lbl_dw.setText(f"Tidak ada case dengan '{a}' lalu {b_txt} sesudahnya.")
        else:
            s = dw["dwell_days"]
            self.lbl_dw.setText(
                f"Dwelling time = waktu '{a}' pertama → {b_txt} pertama sesudahnya.<br>"
                f"<b>Rata-rata {_fmt(s.mean())} hari</b> (median {_fmt(s.median())}) "
                f"dari <b>{len(dw):,} case</b>; {total - len(dw):,} case tidak bisa dihitung.<br>"
                f"≤ {target:g} hari: <b>{summ.iloc[0]['n_cases']:,} case, "
                f"{summ.iloc[0]['n_variants']:,} variant</b> · &gt; {target:g} hari: "
                f"<b>{summ.iloc[1]['n_cases']:,} case, {summ.iloc[1]['n_variants']:,} variant</b>"
            )
        self.dw_group_model.set_frame(summ)
        self.dw_cmp_model.set_frame(cmp_.round(3) if not cmp_.empty else cmp_)
        self.dw_case_model.set_frame(dw)

    # Simpan sublog
    def _save(self, name: str) -> None:
        ids = self._sublogs.get(name)
        if not ids:
            QMessageBox.information(
                self, "Sublog kosong", "Jalankan perhitungannya dulu / sublog tidak berisi case.")
            return
        safe = name.replace(" ", "_").replace("≤", "le").replace(">", "gt")
        path, _ = QFileDialog.getSaveFileName(
            self, "Simpan sublog XES", f"sublog_{safe}.xes.gz", "XES (*.xes *.xes.gz)")
        if not path:
            return
        self._go(pt.write_sublog_xes,
                 lambda n: self.lbl_status.setText(f"Tersimpan {n:,} case ke {path}"),
                 self._df, ids, path)
