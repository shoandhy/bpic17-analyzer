"""Panel Filter Event Log: tujuh jenis filter sublog, ringkasan, data event, analisis, simpan XES.

Setiap filter dijalankan terhadap SUMBER yang dipilih (default: log asli yang dimuat),
sehingga filter-filter independen satu sama lain. Hasil filter tersimpan dalam riwayat
sesi dan dapat dipilih sebagai sumber filter berikutnya atau disimpan ke XES.
Komputasi di ``analyses.log_filters`` lewat ``app.worker.run_in_background``.
"""

from __future__ import annotations

import html
from typing import Callable, Optional

import pandas as pd
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QCompleter,
    QDateEdit,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTableView,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from analyses import log_filters as lf
from app.panels.base import BasePanel
from app.panels.case_explorer import DataFrameModel
from app.worker import run_in_background

_CALENDAR_CSS = """
QCalendarWidget QWidget#qt_calendar_navigationbar { background: #f2f2f7; }
QCalendarWidget QToolButton {
    color: #1d1d1f; background: transparent; font-weight: 600; padding: 4px 8px; border: none;
}
QCalendarWidget QToolButton:hover { background: #e3e3ea; border-radius: 4px; }
QCalendarWidget QToolButton::menu-indicator { image: none; }
QCalendarWidget QSpinBox { color: #1d1d1f; background: white; }
QCalendarWidget QAbstractItemView:enabled {
    color: #1d1d1f; background: white;
    selection-background-color: #0071e3; selection-color: white;
}
"""

FILTERS = [
    ("activity", "Activity filtering (level event)"),
    ("lifecycle", "Lifecycle filtering (level event)"),
    ("attribute", "Case attribute filtering (rentang numerik)"),
    ("contains", "Case activity filtering (pertahankan semua event)"),
    ("startend", "Start & end activity filtering"),
    ("time", "Time filtering (case dimulai dalam rentang)"),
    ("variant", "Variant filtering (top-k variant)"),
]

SOURCE_ORIGINAL = "__original__"


def _date_edit() -> QDateEdit:
    d = QDateEdit()
    d.setCalendarPopup(True)
    d.setDisplayFormat("yyyy-MM-dd")
    d.calendarWidget().setStyleSheet(_CALENDAR_CSS)
    d.calendarWidget().setMinimumWidth(300)
    return d


def _table(model: DataFrameModel) -> QTableView:
    t = QTableView()
    t.setModel(model)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.verticalHeader().setVisible(False)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    t.horizontalHeader().setStretchLastSection(True)
    # Jangan langsung urutkan kolom 0: pertahankan urutan bawaan sampai header diklik.
    t.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
    t.setSortingEnabled(True)
    return t


def _combo() -> QComboBox:
    c = QComboBox()
    c.setEditable(True)
    c.setMinimumWidth(220)
    return c


class _StatCard(QFrame):
    def __init__(self, heading: str) -> None:
        super().__init__()
        self.setProperty("card", True)
        self.lbl_h = QLabel(heading)
        self.lbl_h.setStyleSheet("color: #707070; font-size: 12px; font-weight: 600;")
        self.lbl_v = QLabel("—")
        self.lbl_v.setStyleSheet("font-size: 20px; font-weight: 700; color: #1d1d1f;")
        self.lbl_s = QLabel("")
        self.lbl_s.setStyleSheet("color: #707070; font-size: 11px;")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 8, 14, 8)
        lay.setSpacing(2)
        for w in (self.lbl_h, self.lbl_v, self.lbl_s):
            lay.addWidget(w)

    def set(self, value: Optional[int], before: Optional[int]) -> None:
        if value is None:
            self.lbl_v.setText("—")
            self.lbl_s.setText("")
            return
        self.lbl_v.setText(f"{value:,}")
        self.lbl_s.setText(f"dari {before:,} di sumber" if before is not None else "")


class LogFilterPanel(BasePanel):
    title = "Filter Event Log"

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._df: Optional[pd.DataFrame] = None
        self._history: dict[str, lf.FilterResult] = {}
        self._current: Optional[lf.FilterResult] = None
        self._current_key = ""
        self._token = 0
        self._running = False
        self._build_ui()

    # ==================================================================== UI ===========
    def _build_ui(self) -> None:
        title = QLabel("Filter Event Log")
        title.setStyleSheet("font-size: 20px; font-weight: 700; color: #1d1d1f;")
        sub = QLabel(
            "Pilih sumber (default: log asli) dan jenis filter. Setiap hasil menampilkan jumlah "
            "case, event, aktivitas unik, process variant, dan data event log hasil filtering. "
            "Hasil dapat dijadikan sumber filter berikutnya atau disimpan sebagai XES."
        )
        sub.setWordWrap(True)
        sub.setStyleSheet("color: #707070; font-size: 13px;")

        box = QGroupBox("Konfigurasi Filter")
        form = QFormLayout(box)
        self.cmb_source = QComboBox()
        self.cmb_type = QComboBox()
        for key, label in FILTERS:
            self.cmb_type.addItem(label, key)
        self.stack = QStackedWidget()
        self._build_param_pages()
        self.cmb_type.currentIndexChanged.connect(self.stack.setCurrentIndex)
        form.addRow("Sumber log:", self.cmb_source)
        form.addRow("Jenis filter:", self.cmb_type)
        form.addRow("Parameter:", self.stack)

        self.btn_run = QPushButton("Terapkan Filter")
        self.btn_run.setProperty("variant", "primary")
        self.btn_run.clicked.connect(self.run_filter)
        self.btn_save = QPushButton("Simpan Hasil sebagai XES…")
        self.btn_save.clicked.connect(self.save_xes)
        self.lbl_status = QLabel("Muat event log terlebih dahulu.")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setMaximumWidth(260)
        self.lbl_status.setStyleSheet("color: #707070;")
        btn_col = QVBoxLayout()
        btn_col.addWidget(self.btn_run)
        btn_col.addWidget(self.btn_save)
        btn_col.addWidget(self.lbl_status)
        btn_col.addStretch(1)
        top = QHBoxLayout()
        top.addWidget(box, 1)
        top.addLayout(btn_col)

        self.card_cases = _StatCard("Case")
        self.card_events = _StatCard("Event")
        self.card_acts = _StatCard("Aktivitas unik")
        self.card_vars = _StatCard("Process variant")
        cards = QHBoxLayout()
        for c in (self.card_cases, self.card_events, self.card_acts, self.card_vars):
            cards.addWidget(c, 1)

        self.lbl_rule = QLabel("")
        self.lbl_rule.setWordWrap(True)
        self.lbl_rule.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_rule.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.tabs = QTabWidget()
        self.act_model = DataFrameModel(headers={
            "activity": "Aktivitas", "n_events": "Event", "n_cases": "Case",
            "pct_cases": "% case"})
        self.ev_model = DataFrameModel()
        self.var_model = DataFrameModel(headers={
            "rank": "Peringkat", "n_cases": "Case", "pct": "%", "variant": "Variant"})
        self.tabs.addTab(_table(self.act_model), "Aktivitas di hasil")
        self.tabs.addTab(_table(self.ev_model), "Data event log hasil filtering")
        self.tabs.addTab(_table(self.var_model), "Variant")
        self.tabs.addTab(self._build_analysis_tab(), "Analisis")

        lay = QVBoxLayout(self)
        lay.addWidget(title)
        lay.addWidget(sub)
        lay.addLayout(top)
        lay.addLayout(cards)
        lay.addWidget(self.lbl_rule)
        lay.addWidget(self.tabs, 1)
        self._update_enabled()

    @staticmethod
    def _page(*rows: tuple[str, QWidget]) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        f.setContentsMargins(0, 0, 0, 0)
        for label, widget in rows:
            f.addRow(label, widget)
        return w

    def _build_param_pages(self) -> None:
        # 1 activity
        self.cmb_act_match = QComboBox()
        self.cmb_act_match.addItem("Berawalan (prefix)", "prefix")
        self.cmb_act_match.addItem("Sama persis", "equals")
        self.txt_act_pattern = _combo()
        # Saran nama aktivitas hanya untuk "Sama persis"; untuk prefix dimatikan agar
        # mengetik "A_" tidak berubah jadi nama aktivitas.
        self._act_completer = QCompleter(self.txt_act_pattern.model(), self)
        self._act_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._act_completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.cmb_act_match.currentIndexChanged.connect(self._sync_act_completer)
        self._sync_act_completer()
        self.cmb_act_keep = QComboBox()
        self.cmb_act_keep.addItem("Pertahankan event yang cocok", True)
        self.cmb_act_keep.addItem("Buang event yang cocok", False)
        self.stack.addWidget(self._page(("Cara cocok:", self.cmb_act_match),
                                        ("Aktivitas / awalan:", self.txt_act_pattern),
                                        ("Aksi:", self.cmb_act_keep)))
        # 2 lifecycle
        self.cmb_lc = QComboBox()
        self.cmb_lc_keep = QComboBox()
        self.cmb_lc_keep.addItem("Pertahankan event yang cocok", True)
        self.cmb_lc_keep.addItem("Buang event yang cocok", False)
        self.stack.addWidget(self._page(("Lifecycle transition:", self.cmb_lc),
                                        ("Aksi:", self.cmb_lc_keep)))
        # 3 attribute
        self.cmb_attr = QComboBox()
        self.spn_lo = QDoubleSpinBox()
        self.spn_hi = QDoubleSpinBox()
        for s in (self.spn_lo, self.spn_hi):
            s.setRange(-1e15, 1e15)
            s.setDecimals(2)
            s.setGroupSeparatorShown(True)
        rng = QWidget()
        rl = QHBoxLayout(rng)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(self.spn_lo)
        rl.addWidget(QLabel("s.d."))
        rl.addWidget(self.spn_hi)
        rl.addWidget(QLabel("(inklusif)"))
        self.stack.addWidget(self._page(("Atribut case:", self.cmb_attr), ("Rentang:", rng)))
        # 4 contains
        self.cmb_contains_act = _combo()
        self.cmb_contains_mode = QComboBox()
        self.cmb_contains_mode.addItem("Mengandung aktivitas", True)
        self.cmb_contains_mode.addItem("Tidak mengandung aktivitas", False)
        self.stack.addWidget(self._page(("Kondisi:", self.cmb_contains_mode),
                                        ("Aktivitas:", self.cmb_contains_act)))
        # 5 start/end
        self.cmb_start = _combo()
        self.cmb_end = _combo()
        self.stack.addWidget(self._page(("Start activity (kosong = bebas):", self.cmb_start),
                                        ("End activity (kosong = bebas):", self.cmb_end)))
        # 6 time
        self.dt_from = _date_edit()
        self.dt_to = _date_edit()
        tz_note = QLabel("Berdasarkan timestamp event PERTAMA dalam zona waktu asli file; "
                         "batas akhir eksklusif (2011-11-01 s.d. 2011-12-01 = November 2011).")
        tz_note.setWordWrap(True)
        tz_note.setStyleSheet("color: #707070; font-size: 11px;")
        self.stack.addWidget(self._page(("Mulai pada/setelah:", self.dt_from),
                                        ("Sebelum:", self.dt_to), ("", tz_note)))
        # 7 variant
        self.spn_k = QSpinBox()
        self.spn_k.setRange(1, 100000)
        self.spn_k.setValue(5)
        self.stack.addWidget(self._page(("Jumlah variant teratas (k):", self.spn_k)))

    def _sync_act_completer(self, *_args) -> None:
        exact = self.cmb_act_match.currentData() == "equals"
        self.txt_act_pattern.setCompleter(self._act_completer if exact else None)

    def _build_analysis_tab(self) -> QWidget:
        w = QWidget()
        self.cmb_an_act = _combo()
        self.btn_an_has = QPushButton("Case mengandung")
        self.btn_an_has.clicked.connect(lambda: self.analyze_activity(True))
        self.btn_an_not = QPushButton("Case TIDAK mengandung")
        self.btn_an_not.clicked.connect(lambda: self.analyze_activity(False))
        row = QHBoxLayout()
        row.addWidget(QLabel("Aktivitas:"))
        row.addWidget(self.cmb_an_act, 1)
        row.addWidget(self.btn_an_has)
        row.addWidget(self.btn_an_not)
        self.txt_an = QTextEdit()
        self.txt_an.setReadOnly(True)
        self.txt_an.setPlaceholderText(
            "Hasil analisis pada sublog aktif: jumlah case, persentase, dan daftar case ID.")
        lay = QVBoxLayout(w)
        lay.addLayout(row)
        lay.addWidget(self.txt_an, 1)
        return w

    # ============================================================ Kontrak BasePanel ====
    def set_log(self, df: pd.DataFrame, durations: pd.Series) -> None:
        self._df = df
        self._token += 1
        self._running = False
        self._history.clear()
        has = df is not None and not df.empty
        acts = sorted({str(a) for a in df["activity"].dropna().unique()}) if has else []
        for c in (self.txt_act_pattern, self.cmb_contains_act, self.cmb_start, self.cmb_end,
                  self.cmb_an_act):
            c.clear()
            c.addItems(acts)
            c.setCurrentIndex(-1)
        self.cmb_lc.clear()
        self.cmb_attr.clear()
        if has:
            for v in sorted({str(x) for x in df["lifecycle"].dropna().unique()}):
                self.cmb_lc.addItem(v.upper(), v)
            for col in lf.case_attribute_columns(df):
                if pd.to_numeric(df[col], errors="coerce").notna().any():
                    self.cmb_attr.addItem(col, col)
            first = lf.local_timestamps(df).min()
            self.dt_from.setDate(QDate(first.year, first.month, 1))
            self.dt_to.setDate(QDate(first.year, first.month, 1).addMonths(1))
        self._refresh_sources()
        self.reset()
        self.lbl_status.setText(
            f"Log siap: {df['case_id'].nunique():,} case. Pilih filter lalu Terapkan." if has
            else "Muat event log terlebih dahulu.")

    def reset(self) -> None:
        self._current = None
        self._current_key = ""
        for c in (self.card_cases, self.card_events, self.card_acts, self.card_vars):
            c.set(None, None)
        self.lbl_rule.setText("")
        for m in (self.act_model, self.ev_model, self.var_model):
            m.set_frame(pd.DataFrame())
        self.txt_an.clear()
        self._update_enabled()

    # ================================================================ Helpers ==========
    def _update_enabled(self) -> None:
        has = self._df is not None and not self._df.empty
        self.btn_run.setEnabled(has and not self._running)
        has_res = self._current is not None and not self._current.df.empty
        for b in (self.btn_save, self.btn_an_has, self.btn_an_not):
            b.setEnabled(has_res)

    def _refresh_sources(self) -> None:
        current = self.cmb_source.currentData()
        self.cmb_source.blockSignals(True)
        self.cmb_source.clear()
        self.cmb_source.addItem("Log asli (yang dimuat)", SOURCE_ORIGINAL)
        for key in self._history:
            self.cmb_source.addItem(f"Hasil {key}", key)
        idx = self.cmb_source.findData(current)
        self.cmb_source.setCurrentIndex(idx if idx >= 0 else 0)
        self.cmb_source.blockSignals(False)

    def _source(self) -> tuple[pd.DataFrame, str]:
        key = self.cmb_source.currentData()
        if key and key != SOURCE_ORIGINAL and key in self._history:
            return self._history[key].df, f"hasil {key}"
        return self._df, "log asli"

    def _error(self, msg: str, det: str = "") -> None:
        self._running = False
        self.lbl_status.setText(f"Gagal: {msg}")
        self._update_enabled()
        box = QMessageBox(QMessageBox.Icon.Critical, "Filter gagal", msg, parent=self)
        if det:
            box.setDetailedText(det)
        box.open()

    # =============================================================== Eksekusi ==========
    def _build_call(self, src: pd.DataFrame, src_name: str) -> tuple[Callable, tuple, dict]:
        kind = self.cmb_type.currentData()
        kw = {"source_name": src_name}
        if kind == "activity":
            pat = self.txt_act_pattern.currentText()
            if not pat.strip():
                raise ValueError("Isi aktivitas atau awalan (mis. A_).")
            return lf.filter_activity, (src, pat), {
                **kw, "match": self.cmb_act_match.currentData(),
                "keep": bool(self.cmb_act_keep.currentData())}
        if kind == "lifecycle":
            if self.cmb_lc.count() == 0:
                raise ValueError("Log tidak memiliki atribut lifecycle:transition.")
            return lf.filter_lifecycle, (src, [self.cmb_lc.currentData()]), {
                **kw, "keep": bool(self.cmb_lc_keep.currentData())}
        if kind == "attribute":
            if self.cmb_attr.count() == 0:
                raise ValueError("Log tidak memiliki atribut case numerik.")
            lo, hi = float(self.spn_lo.value()), float(self.spn_hi.value())
            if lo > hi:
                raise ValueError("Batas bawah lebih besar dari batas atas.")
            return lf.filter_case_attribute_range, (src, self.cmb_attr.currentData(), lo, hi), kw
        if kind == "contains":
            act = self.cmb_contains_act.currentText()
            if not act.strip():
                raise ValueError("Pilih aktivitas.")
            return lf.filter_case_contains, (src, act), {
                **kw, "contains": bool(self.cmb_contains_mode.currentData())}
        if kind == "startend":
            s, e = self.cmb_start.currentText(), self.cmb_end.currentText()
            if not s.strip() and not e.strip():
                raise ValueError("Isi start activity dan/atau end activity.")
            return lf.filter_start_end, (src, s if s.strip() else None,
                                         e if e.strip() else None), kw
        if kind == "time":
            a = pd.Timestamp(self.dt_from.date().toString("yyyy-MM-dd"))
            b = pd.Timestamp(self.dt_to.date().toString("yyyy-MM-dd"))
            if a >= b:
                raise ValueError("Tanggal 'Sebelum' harus setelah tanggal mulai.")
            return lf.filter_case_start_time, (src, a, b), kw
        return lf.filter_top_variants, (src, int(self.spn_k.value())), kw

    def run_filter(self) -> None:
        if self._df is None or self._df.empty or self._running:
            return
        src, src_name = self._source()
        try:
            fn, args, kw = self._build_call(src, src_name)
        except ValueError as exc:
            QMessageBox.information(self, "Parameter belum lengkap", str(exc))
            return
        self._running = True
        self._update_enabled()
        self.lbl_status.setText("Menerapkan filter…")
        token = self._token

        def compute():
            res = fn(*args, **kw)
            variants = res.info.get("variants")
            if not isinstance(variants, pd.DataFrame):
                variants = lf.variant_table(res.df)
            return res, lf.log_stats(src), lf.log_stats(res.df), lf.activity_table(res.df), variants

        def failed(msg: str, det: str, t: int = token) -> None:
            if t == self._token:
                self._error(msg, det)

        run_in_background(
            compute,
            on_finished=lambda r, t=token: self._on_done(t, *r),
            on_error=failed,
        )

    def _on_done(self, token: int, res: lf.FilterResult, before: dict, after: dict,
                 acts: pd.DataFrame, variants: pd.DataFrame) -> None:
        if token != self._token:
            return
        self._running = False
        key = f"F{len(self._history) + 1}: {res.name}"
        self._history[key] = res
        self._current = res
        self._current_key = key
        self._refresh_sources()

        self.card_cases.set(after["n_cases"], before["n_cases"])
        self.card_events.set(after["n_events"], before["n_events"])
        self.card_acts.set(after["n_activities"], before["n_activities"])
        self.card_vars.set(after["n_variants"], before["n_variants"])

        esc = html.escape
        lines = [f"<b>{esc(res.name)}</b> (sumber: {esc(res.source_name)})", esc(res.rule_text)]
        info = res.info
        if "removed_activities" in info:
            rem = info["removed_activities"]
            lines.append("<b>Aktivitas yang tidak muncul lagi:</b> "
                         + (esc(", ".join(rem)) if rem else "tidak ada"))
        if "n_cases_after_end" in info:
            lines.append(f"<b>Case yang memiliki event pada/setelah {info['end'].date()}:</b> "
                         f"{info['n_cases_after_end']:,} dari {after['n_cases']:,} case")
        if info.get("n_non_numeric"):
            lines.append(f"{info['n_non_numeric']:,} case bernilai non-numerik diabaikan.")
        if info.get("tie_note"):
            lines.append(esc(info["tie_note"]))
        self.lbl_rule.setText("<br>".join(lines))

        self.act_model.set_frame(acts.round({"pct_cases": 2}))
        self.ev_model.set_frame(res.df)
        self.var_model.set_frame(
            variants.round({"pct": 2}) if isinstance(variants, pd.DataFrame) and not variants.empty
            else pd.DataFrame(columns=["rank", "n_cases", "pct", "variant"])
        )
        self.txt_an.clear()
        self.lbl_status.setText("Filter selesai. Lihat tab hasil di bawah.")
        self._update_enabled()

    # =============================================================== Analisis ==========
    def analyze_activity(self, contains: bool) -> None:
        if self._current is None or not self.cmb_an_act.currentText().strip():
            return
        df = self._current.df
        act = self.cmb_an_act.currentText()
        ids = lf.cases_with(df, act, contains)
        total = df["case_id"].nunique()
        verb = "mengandung" if contains else "TIDAK mengandung"
        pct = len(ids) / total * 100.0 if total else 0.0
        shown = ", ".join(ids[:500]) + (" …" if len(ids) > 500 else "")
        self.txt_an.setPlainText(
            f"Sublog: {self._current_key}\n"
            f"Case yang {verb} '{act.strip()}': {len(ids):,} dari {total:,} case = {pct:.2f}%\n\n"
            f"Case ID:\n{shown or '-'}"
        )

    # ================================================================ Simpan ===========
    def save_xes(self) -> None:
        if self._current is None or self._current.df.empty:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Simpan sublog XES", "sublog.xes", "XES (*.xes *.xes.gz)")
        if not path:
            return
        self.lbl_status.setText("Menyimpan XES…")
        run_in_background(
            lf.write_xes, self._current.df, path,
            on_finished=lambda n: self.lbl_status.setText(f"Tersimpan {n:,} case ke {path}"),
            on_error=lambda m, d: self._error(m, d),
        )
