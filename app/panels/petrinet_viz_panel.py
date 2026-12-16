"""Panel F10 Visualisasi Petri Net: tampilkan place, transition (termasuk silent tau),
arc, initial marking (IM), dan final marking (FM) dengan kontrol zoom/fit serta
ekspor gambar PNG & SVG.

Pemilik: Anggota C (feat/t2-c-petrinet-viz).

Desain:
    * Menggunakan renderer vektor native PySide6 (``QGraphicsView`` + ``QGraphicsScene``)
      dengan tata letak berlapis kiri-ke-kanan sehingga berjalan konsisten di semua OS
      tanpa bergantung pada biner eksternal Graphviz (``dot``).
    * Menerima ``(net, im, fm)`` melalui ``set_model(net, im, fm, model_name="")`` atau
      langsung ``DiscoveryResult`` melalui ``set_discovery_result(result)``.
    * Mendukung zoom in/out, reset 100%, fit-to-view, scroll-wheel zoom, drag-to-pan,
      serta ekspor PNG (raster resolusi tinggi) dan SVG (vektor melalui ``QSvgGenerator``).
    * Menangani model kosong, model berukuran besar, maupun kegagalan render/ekspor
      secara aman dengan pesan informatif tanpa menjatuhkan aplikasi dan tanpa
      mempertahankan tampilan model lama saat gagal.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import pandas as pd
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QWheelEvent,
)
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsPolygonItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsTextItem,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from app.panels.base import BasePanel

# --- Konstanta visual & tata letak -------------------------------------------------------
PLACE_RADIUS = 24.0
SILENT_WIDTH = 22.0
SILENT_HEIGHT = 48.0
TRANS_MIN_WIDTH = 96.0
TRANS_MAX_WIDTH = 176.0
TRANS_MIN_HEIGHT = 46.0
TRANS_PAD_X = 14.0
TRANS_PAD_Y = 10.0

LAYER_GAP_X = 78.0
NODE_GAP_Y = 38.0
SCENE_MARGIN = 48.0

MIN_ZOOM = 0.08
MAX_ZOOM = 6.0
ZOOM_STEP = 1.25

#: Ambang batas info model besar (hanya untuk notifikasi & optimasi sweep layout).
LARGE_MODEL_NODE_THRESHOLD = 80
BARYCENTER_MAX_NODES = 300

#: Batas sisi maksimum raster PNG agar model besar tidak memicu kehabisan memori.
MAX_PNG_SIDE_PX = 8192

# Palet warna harmonis dengan Apple Light (app/theme.py)
COLOR_BG = QColor("#ffffff")
COLOR_PLACE_FILL = QColor("#ffffff")
COLOR_PLACE_BORDER = QColor("#3a3a3c")
COLOR_IM_FILL = QColor("#e8f7ee")
COLOR_IM_BORDER = QColor("#1b8a4b")
COLOR_FM_FILL = QColor("#fff1eb")
COLOR_FM_BORDER = QColor("#c94a16")
COLOR_TRANS_FILL = QColor("#f5f8ff")
COLOR_TRANS_BORDER = QColor("#0071e3")
COLOR_SILENT_FILL = QColor("#2c2c2e")
COLOR_SILENT_BORDER = QColor("#1d1d1f")
COLOR_ARC_FORWARD = QColor("#48484a")
COLOR_ARC_BACK = QColor("#7a869a")
COLOR_TEXT = QColor("#1d1d1f")
COLOR_SUBTEXT = QColor("#636366")
COLOR_TOKEN = QColor("#1d1d1f")


class PetriNetRenderError(ValueError):
    """Model Petri net tidak valid atau gagal dirender."""


@dataclass(frozen=True)
class _NodeSpec:
    """Representasi internal satu simpul (place atau transition) untuk tata letak."""

    node_id: str
    kind: str  # "place" | "transition" | "silent"
    name: str
    label: str
    width: float
    height: float
    im_tokens: int = 0
    fm_tokens: int = 0
    obj: Any = None


@dataclass(frozen=True)
class _ArcSpec:
    """Representasi internal satu arc berarah."""

    source_id: str
    target_id: str
    weight: int = 1


@dataclass(frozen=True)
class _ModelSummary:
    """Ringkasan ukuran dan marking model Petri net yang sedang ditampilkan."""

    n_places: int
    n_transitions: int
    n_silent: int
    n_arcs: int
    im_text: str
    fm_text: str


# --- Ekstraksi & validasi model PM4Py ----------------------------------------------------

def _safe_marking_counts(marking: Any) -> dict[Any, int]:
    """Ambil pasangan ``{place_or_name: count}`` secara aman dari objek Marking/dict."""
    if marking is None:
        return {}
    if hasattr(marking, "items"):
        items = marking.items()
    else:
        raise PetriNetRenderError(
            f"Marking harus berupa mapping/PM4Py Marking, didapat {type(marking).__name__}."
        )
    out: dict[Any, int] = {}
    for place, count in items:
        try:
            c = int(count)
        except (TypeError, ValueError) as exc:
            raise PetriNetRenderError(f"Jumlah token marking tidak valid: {count!r}") from exc
        if c > 0:
            out[place] = c
    return out


def _lookup_marking(place: Any, marking_map: dict[Any, int]) -> int:
    if place in marking_map:
        return marking_map[place]
    pname = getattr(place, "name", None)
    if pname is not None and pname in marking_map:
        return marking_map[pname]
    for k, v in marking_map.items():
        if getattr(k, "name", None) == pname and pname is not None:
            return v
    return 0


def _short_label(text: str, limit: int = 16) -> str:
    clean = str(text).strip()
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1] + "…"


def _wrap_transition_text(text: str, max_chars: int = 20, max_lines: int = 3) -> str:
    """Bungkus label transition agar muat rapi di dalam kotak tanpa terpotong kasar."""
    words = str(text).split()
    if not words:
        return ""
    lines: list[str] = []
    cur = words[0]
    for word in words[1:]:
        if len(cur) + 1 + len(word) <= max_chars:
            cur = f"{cur} {word}"
        else:
            lines.append(cur)
            cur = word
    lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = _short_label(lines[-1], max_chars)
    return "\n".join(lines)


def _measure_transition_box(wrapped_text: str) -> tuple[float, float]:
    font = QFont()
    font.setPointSize(9)
    font.setWeight(QFont.Weight.DemiBold)
    metrics = QFontMetricsF(font)
    lines = wrapped_text.splitlines() or [""]
    text_w = max(metrics.horizontalAdvance(line) for line in lines)
    text_h = metrics.lineSpacing() * len(lines)
    w = max(TRANS_MIN_WIDTH, min(TRANS_MAX_WIDTH, text_w + 2 * TRANS_PAD_X))
    h = max(TRANS_MIN_HEIGHT, text_h + 2 * TRANS_PAD_Y)
    return float(w), float(h)


def _extract_graph(
    net: Any, im: Any, fm: Any
) -> tuple[dict[str, _NodeSpec], list[_ArcSpec], _ModelSummary]:
    """Validasi objek Petri net PM4Py dan ubah menjadi daftar simpul + arc internal."""
    if net is None:
        raise PetriNetRenderError("Model Petri net kosong (None).")

    for attr in ("places", "transitions", "arcs"):
        if not hasattr(net, attr):
            raise PetriNetRenderError(
                f"Objek model tidak memiliki atribut Petri net wajib '{attr}'."
            )

    places = list(net.places)
    transitions = list(net.transitions)
    arcs = list(net.arcs)

    if not places and not transitions:
        raise PetriNetRenderError("Model Petri net kosong (0 place, 0 transition).")

    im_map = _safe_marking_counts(im)
    fm_map = _safe_marking_counts(fm)

    obj_to_id: dict[int, str] = {}
    nodes: dict[str, _NodeSpec] = {}

    im_parts: list[str] = []
    fm_parts: list[str] = []

    # Urutkan place secara deterministik (IM dulu, lalu nama, FM belakangan)
    def _place_sort_key(p: Any) -> tuple[int, int, str]:
        pname = str(getattr(p, "name", p))
        in_im = 0 if _lookup_marking(p, im_map) > 0 else 1
        in_fm = 1 if _lookup_marking(p, fm_map) > 0 else 0
        return (in_im, in_fm, pname)

    for idx, p in enumerate(sorted(places, key=_place_sort_key)):
        nid = f"P_{idx}"
        pname = str(getattr(p, "name", f"p{idx}"))
        im_tok = _lookup_marking(p, im_map)
        fm_tok = _lookup_marking(p, fm_map)
        if im_tok > 0:
            im_parts.append(f"{_short_label(pname, 24)}:{im_tok}")
        if fm_tok > 0:
            fm_parts.append(f"{_short_label(pname, 24)}:{fm_tok}")
        spec = _NodeSpec(
            node_id=nid,
            kind="place",
            name=pname,
            label=_short_label(pname, 14),
            width=PLACE_RADIUS * 2,
            height=PLACE_RADIUS * 2,
            im_tokens=im_tok,
            fm_tokens=fm_tok,
            obj=p,
        )
        nodes[nid] = spec
        obj_to_id[id(p)] = nid

    n_silent = 0

    def _trans_sort_key(t: Any) -> tuple[int, str, str]:
        lbl = getattr(t, "label", None)
        tname = str(getattr(t, "name", t))
        return (1 if lbl is None else 0, str(lbl or ""), tname)

    for idx, t in enumerate(sorted(transitions, key=_trans_sort_key)):
        nid = f"T_{idx}"
        tname = str(getattr(t, "name", f"t{idx}"))
        raw_label = getattr(t, "label", None)
        if raw_label is None or str(raw_label).strip() == "":
            n_silent += 1
            spec = _NodeSpec(
                node_id=nid,
                kind="silent",
                name=tname,
                label="τ",
                width=SILENT_WIDTH,
                height=SILENT_HEIGHT,
                obj=t,
            )
        else:
            wrapped = _wrap_transition_text(str(raw_label))
            w, h = _measure_transition_box(wrapped)
            spec = _NodeSpec(
                node_id=nid,
                kind="transition",
                name=tname,
                label=wrapped,
                width=w,
                height=h,
                obj=t,
            )
        nodes[nid] = spec
        obj_to_id[id(t)] = nid

    arc_specs: list[_ArcSpec] = []
    for arc in arcs:
        src = getattr(arc, "source", None)
        tgt = getattr(arc, "target", None)
        sid = obj_to_id.get(id(src))
        tid = obj_to_id.get(id(tgt))
        if sid is None or tid is None:
            continue
        weight = int(getattr(arc, "weight", 1) or 1)
        arc_specs.append(_ArcSpec(source_id=sid, target_id=tid, weight=weight))

    summary = _ModelSummary(
        n_places=len(places),
        n_transitions=len(transitions),
        n_silent=n_silent,
        n_arcs=len(arc_specs),
        im_text=", ".join(im_parts) if im_parts else "(tidak ada)",
        fm_text=", ".join(fm_parts) if fm_parts else "(tidak ada)",
    )
    return nodes, arc_specs, summary


# --- Algoritma tata letak kiri-ke-kanan (Sugiyama ringan, tahan siklus) ------------------

def _compute_layout(
    nodes: dict[str, _NodeSpec], arcs: list[_ArcSpec]
) -> tuple[dict[str, QPointF], dict[str, int]]:
    """Hitung koordinat pusat ``(x, y)`` dan nomor lapisan tiap simpul secara deterministik."""
    adj: dict[str, list[str]] = defaultdict(list)
    rev: dict[str, list[str]] = defaultdict(list)
    indeg: dict[str, int] = {nid: 0 for nid in nodes}
    for arc in arcs:
        if arc.source_id == arc.target_id:
            continue
        adj[arc.source_id].append(arc.target_id)
        rev[arc.target_id].append(arc.source_id)
        indeg[arc.target_id] += 1

    # Urutan akar pencarian: place IM dulu, lalu simpul indegree 0, lalu sisanya
    im_nodes = [nid for nid, s in nodes.items() if s.im_tokens > 0]
    fm_only_nodes = {nid for nid, s in nodes.items() if s.fm_tokens > 0 and s.im_tokens == 0}
    zero_in = [nid for nid in nodes if indeg[nid] == 0 and nid not in im_nodes]
    roots = im_nodes + zero_in + [nid for nid in nodes if nid not in im_nodes and nid not in zero_in]

    # 1. Identifikasi back-edge (siklus) lewat DFS iteratif agar graf bebas siklus saat layering
    state: dict[str, int] = {}  # 0/absen = belum, 1 = aktif di stack, 2 = selesai
    back_edges: set[tuple[str, str]] = set()
    for start in roots:
        if state.get(start, 0) != 0:
            continue
        stack: list[tuple[str, int]] = [(start, 0)]
        state[start] = 1
        while stack:
            u, idx = stack[-1]
            nbrs = adj.get(u, [])
            if idx < len(nbrs):
                stack[-1] = (u, idx + 1)
                v = nbrs[idx]
                st = state.get(v, 0)
                if st == 0:
                    state[v] = 1
                    stack.append((v, 0))
                elif st == 1:
                    back_edges.add((u, v))
            else:
                state[u] = 2
                stack.pop()

    # 2. Longest-path layering pada DAG (edge tanpa back-edge) lewat Kahn's topological sort
    dag_adj: dict[str, list[str]] = defaultdict(list)
    dag_indeg: dict[str, int] = {nid: 0 for nid in nodes}
    for arc in arcs:
        if arc.source_id == arc.target_id or (arc.source_id, arc.target_id) in back_edges:
            continue
        dag_adj[arc.source_id].append(arc.target_id)
        dag_indeg[arc.target_id] += 1

    layer: dict[str, int] = {nid: 0 for nid in nodes}
    q = deque(nid for nid in nodes if dag_indeg[nid] == 0)
    while q:
        u = q.popleft()
        for v in dag_adj.get(u, []):
            if layer[u] + 1 > layer[v]:
                layer[v] = layer[u] + 1
            dag_indeg[v] -= 1
            if dag_indeg[v] == 0:
                q.append(v)

    # Pastikan IM berada di lapisan paling kiri (0) dan FM murni di lapisan paling kanan
    for nid in im_nodes:
        layer[nid] = 0
    if fm_only_nodes:
        max_non_fm = max(
            (lv for nid, lv in layer.items() if nid not in fm_only_nodes),
            default=0,
        )
        for nid in fm_only_nodes:
            layer[nid] = max(layer[nid], max_non_fm + 1 if max_non_fm > 0 or len(nodes) > 1 else 0)

    # 3. Kelompokkan per lapisan & kurangi persilangan garis dengan barycenter sweep
    layers_map: dict[int, list[str]] = defaultdict(list)
    for nid, lv in layer.items():
        layers_map[lv].append(nid)
    ordered_levels = sorted(layers_map.keys())
    layers: list[list[str]] = [layers_map[lv] for lv in ordered_levels]

    if len(nodes) <= BARYCENTER_MAX_NODES and len(layers) > 1:
        pos_in_layer: dict[str, int] = {}

        def _reindex() -> None:
            for grp in layers:
                for i, nid in enumerate(grp):
                    pos_in_layer[nid] = i

        _reindex()
        for _ in range(4):
            # Forward sweep
            for i in range(1, len(layers)):
                layers[i].sort(
                    key=lambda nid: (
                        sum(pos_in_layer[p] for p in rev.get(nid, []) if p in pos_in_layer)
                        / max(1, sum(1 for p in rev.get(nid, []) if p in pos_in_layer))
                        if any(p in pos_in_layer for p in rev.get(nid, []))
                        else pos_in_layer[nid],
                        nid,
                    )
                )
                _reindex()
            # Backward sweep
            for i in range(len(layers) - 2, -1, -1):
                layers[i].sort(
                    key=lambda nid: (
                        sum(pos_in_layer[c] for c in adj.get(nid, []) if c in pos_in_layer)
                        / max(1, sum(1 for c in adj.get(nid, []) if c in pos_in_layer))
                        if any(c in pos_in_layer for c in adj.get(nid, []))
                        else pos_in_layer[nid],
                        nid,
                    )
                )
                _reindex()

    # 4. Tetapkan koordinat X (berdasarkan lebar tiap lapisan) dan Y (terpusat per lapisan)
    coords: dict[str, QPointF] = {}
    cur_x = 0.0
    for grp in layers:
        col_w = max(nodes[nid].width for nid in grp)
        cx = cur_x + col_w / 2.0
        total_h = sum(nodes[nid].height for nid in grp) + NODE_GAP_Y * max(0, len(grp) - 1)
        cur_y = -total_h / 2.0
        for nid in grp:
            h = nodes[nid].height
            coords[nid] = QPointF(cx, cur_y + h / 2.0)
            cur_y += h + NODE_GAP_Y
        cur_x += col_w + LAYER_GAP_X

    return coords, layer


# --- Geometri pemotongan garis ke tepi lingkaran / persegi panjang -----------------------

def _border_point(spec: _NodeSpec, center: QPointF, toward: QPointF) -> QPointF:
    dx = toward.x() - center.x()
    dy = toward.y() - center.y()
    dist = math.hypot(dx, dy)
    if dist < 1e-6:
        return QPointF(center)
    ux, uy = dx / dist, dy / dist
    if spec.kind == "place":
        return QPointF(center.x() + ux * PLACE_RADIUS, center.y() + uy * PLACE_RADIUS)
    hw = spec.width / 2.0
    hh = spec.height / 2.0
    tx = hw / abs(ux) if abs(ux) > 1e-6 else float("inf")
    ty = hh / abs(uy) if abs(uy) > 1e-6 else float("inf")
    t = min(tx, ty)
    return QPointF(center.x() + ux * t, center.y() + uy * t)


def _arrowhead(tip: QPointF, from_pt: QPointF, size: float = 9.0) -> QPolygonF:
    dx = tip.x() - from_pt.x()
    dy = tip.y() - from_pt.y()
    dist = math.hypot(dx, dy)
    if dist < 1e-6:
        return QPolygonF()
    ux, uy = dx / dist, dy / dist
    px, py = -uy, ux
    base = QPointF(tip.x() - ux * size, tip.y() - uy * size)
    left = QPointF(base.x() + px * (size * 0.45), base.y() + py * (size * 0.45))
    right = QPointF(base.x() - px * (size * 0.45), base.y() - py * (size * 0.45))
    return QPolygonF([tip, left, right])


# --- Widget kanvas interaktif PetriNetView -----------------------------------------------

class PetriNetView(QGraphicsView):
    """Kanvas ``QGraphicsView`` interaktif untuk Petri net dengan zoom, pan, dan fit-to-view."""

    zoom_changed = Signal(float)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self._scene.setBackgroundBrush(QBrush(COLOR_BG))
        self.setScene(self._scene)

        self.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setMinimumHeight(320)
        self._zoom = 1.0

    def zoom_factor(self) -> float:
        return self._zoom

    def _apply_zoom(self, new_zoom: float) -> None:
        clamped = max(MIN_ZOOM, min(MAX_ZOOM, float(new_zoom)))
        if abs(clamped - self._zoom) < 1e-6:
            return
        factor = clamped / self._zoom
        self.scale(factor, factor)
        self._zoom = clamped
        self.zoom_changed.emit(self._zoom)

    def zoom_in(self) -> None:
        self._apply_zoom(self._zoom * ZOOM_STEP)

    def zoom_out(self) -> None:
        self._apply_zoom(self._zoom / ZOOM_STEP)

    def zoom_reset(self) -> None:
        self.resetTransform()
        self._zoom = 1.0
        self.zoom_changed.emit(self._zoom)

    def fit_to_view(self) -> None:
        rect = self._scene.itemsBoundingRect()
        if rect.isEmpty():
            return
        padded = rect.adjusted(-SCENE_MARGIN, -SCENE_MARGIN, SCENE_MARGIN, SCENE_MARGIN)
        self._scene.setSceneRect(padded)
        self.fitInView(padded, Qt.AspectRatioMode.KeepAspectRatio)
        # Baca skala aktual dari transform agar tombol zoom tetap selaras.
        actual = max(MIN_ZOOM, min(MAX_ZOOM, float(self.transform().m11())))
        self._zoom = actual
        self.zoom_changed.emit(self._zoom)

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta > 0:
            self.zoom_in()
            event.accept()
        elif delta < 0:
            self.zoom_out()
            event.accept()
        else:
            super().wheelEvent(event)

    def clear_diagram(self) -> None:
        self._scene.clear()
        self._scene.setSceneRect(QRectF())
        self.zoom_reset()

    def render_petri_net(
        self,
        nodes: dict[str, _NodeSpec],
        arcs: list[_ArcSpec],
        show_place_names: bool = True,
    ) -> None:
        """Gambar seluruh place, transition, arc, dan marking ke ``QGraphicsScene``."""
        self._scene.clear()
        coords, layers = _compute_layout(nodes, arcs)

        # Deteksi pasangan arc dua arah agar garis melengkung berlawanan
        arc_pairs = {(a.source_id, a.target_id) for a in arcs}

        # 1. Gambar arc terlebih dahulu (z = 0) agar simpul selalu berada di atas
        for arc in arcs:
            src = nodes[arc.source_id]
            tgt = nodes[arc.target_id]
            c1 = coords[arc.source_id]
            c2 = coords[arc.target_id]
            self._draw_arc(arc, src, tgt, c1, c2, layers, arc_pairs)

        # 2. Gambar simpul place & transition (z = 2)
        for nid, spec in nodes.items():
            center = coords[nid]
            if spec.kind == "place":
                self._draw_place(spec, center, show_place_names=show_place_names)
            elif spec.kind == "silent":
                self._draw_silent_transition(spec, center)
            else:
                self._draw_visible_transition(spec, center)

        rect = self._scene.itemsBoundingRect()
        if not rect.isEmpty():
            self._scene.setSceneRect(
                rect.adjusted(-SCENE_MARGIN, -SCENE_MARGIN, SCENE_MARGIN, SCENE_MARGIN)
            )
        self.fit_to_view()

    def _draw_arc(
        self,
        arc: _ArcSpec,
        src: _NodeSpec,
        tgt: _NodeSpec,
        c1: QPointF,
        c2: QPointF,
        layers: dict[str, int],
        arc_pairs: set[tuple[str, str]],
    ) -> None:
        is_self = arc.source_id == arc.target_id
        l1, l2 = layers[arc.source_id], layers[arc.target_id]
        is_back = l2 <= l1 and not is_self
        is_long_fwd = l2 > l1 + 1
        is_bidir = (arc.target_id, arc.source_id) in arc_pairs and not is_self

        color = COLOR_ARC_BACK if is_back else COLOR_ARC_FORWARD
        pen = QPen(color, 1.6)
        if is_back:
            pen.setStyle(Qt.PenStyle.DashLine)

        path = QPainterPath()
        if is_self:
            r = max(src.width, src.height) / 2.0 + 18.0
            start = QPointF(c1.x() - 6.0, c1.y() - src.height / 2.0)
            end = QPointF(c1.x() + 6.0, c1.y() - src.height / 2.0)
            ctrl1 = QPointF(c1.x() - r, c1.y() - src.height / 2.0 - r)
            ctrl2 = QPointF(c1.x() + r, c1.y() - src.height / 2.0 - r)
            path.moveTo(start)
            path.cubicTo(ctrl1, ctrl2, end)
            tip, tangent_from = end, ctrl2
            label_pos = QPointF(c1.x(), c1.y() - src.height / 2.0 - r * 0.8)
        else:
            dx = c2.x() - c1.x()
            dy = c2.y() - c1.y()
            dist = max(1.0, math.hypot(dx, dy))
            nx, ny = -dy / dist, dx / dist  # vektor normal tegak lurus

            curve = 0.0
            if is_back:
                curve = 42.0 + min(75.0, abs(l1 - l2) * 18.0)
            elif is_bidir:
                curve = 22.0
            elif is_long_fwd:
                # Lengkung lembut agar melewati simpul perantara dengan jelas
                sign = -1.0 if (c1.y() + c2.y()) <= 0 else 1.0
                curve = sign * (24.0 + min(60.0, (l2 - l1 - 1) * 14.0))

            if abs(curve) < 1e-3:
                p1 = _border_point(src, c1, c2)
                p2 = _border_point(tgt, c2, c1)
                path.moveTo(p1)
                path.lineTo(p2)
                tip, tangent_from = p2, p1
                label_pos = QPointF((p1.x() + p2.x()) / 2.0, (p1.y() + p2.y()) / 2.0 - 10.0)
            else:
                mid = QPointF((c1.x() + c2.x()) / 2.0 + nx * curve, (c1.y() + c2.y()) / 2.0 + ny * curve)
                p1 = _border_point(src, c1, mid)
                p2 = _border_point(tgt, c2, mid)
                path.moveTo(p1)
                path.quadTo(mid, p2)
                tip, tangent_from = p2, mid
                label_pos = QPointF(
                    0.25 * p1.x() + 0.5 * mid.x() + 0.25 * p2.x(),
                    0.25 * p1.y() + 0.5 * mid.y() + 0.25 * p2.y(),
                )

        arc_item = QGraphicsPathItem(path)
        arc_item.setPen(pen)
        arc_item.setZValue(0.5)
        arc_item.setToolTip(f"{src.name} → {tgt.name}" + (f" (weight={arc.weight})" if arc.weight != 1 else ""))
        self._scene.addItem(arc_item)

        poly = _arrowhead(tip, tangent_from)
        if not poly.isEmpty():
            head = QGraphicsPolygonItem(poly)
            head.setBrush(QBrush(color))
            head.setPen(QPen(color, 1.0))
            head.setZValue(0.6)
            self._scene.addItem(head)

        if arc.weight != 1:
            w_item = QGraphicsSimpleTextItem(str(arc.weight))
            font = QFont()
            font.setPointSize(8)
            font.setBold(True)
            w_item.setFont(font)
            w_item.setBrush(QBrush(color))
            br = w_item.boundingRect()
            w_item.setPos(label_pos.x() - br.width() / 2.0, label_pos.y() - br.height() / 2.0)
            w_item.setZValue(1.5)
            self._scene.addItem(w_item)

    def _draw_place(self, spec: _NodeSpec, center: QPointF, show_place_names: bool) -> None:
        r = PLACE_RADIUS
        is_im = spec.im_tokens > 0
        is_fm = spec.fm_tokens > 0

        fill = COLOR_IM_FILL if is_im else (COLOR_FM_FILL if is_fm else COLOR_PLACE_FILL)
        border = COLOR_IM_BORDER if is_im else (COLOR_FM_BORDER if is_fm else COLOR_PLACE_BORDER)
        pen_width = 2.4 if (is_im or is_fm) else 1.8

        circle = QGraphicsEllipseItem(center.x() - r, center.y() - r, 2 * r, 2 * r)
        circle.setBrush(QBrush(fill))
        circle.setPen(QPen(border, pen_width))
        circle.setZValue(2.0)

        tip_lines = [f"Place: {spec.name}"]
        if is_im:
            tip_lines.append(f"Initial Marking (IM): {spec.im_tokens} token")
        if is_fm:
            tip_lines.append(f"Final Marking (FM): {spec.fm_tokens} token")
        circle.setToolTip("\n".join(tip_lines))
        self._scene.addItem(circle)

        # Final marking: lingkaran konsentris ganda (standar notasi Petri net / automata)
        if is_fm:
            inner_r = r - 5.0
            inner = QGraphicsEllipseItem(
                center.x() - inner_r, center.y() - inner_r, 2 * inner_r, 2 * inner_r
            )
            inner.setBrush(QBrush(Qt.BrushStyle.NoBrush))
            inner.setPen(QPen(COLOR_FM_BORDER, 1.8))
            inner.setZValue(2.1)
            inner.setToolTip(circle.toolTip())
            self._scene.addItem(inner)

        # Initial marking: titik token hitam (1 token) atau angka jumlah token (> 1)
        if is_im:
            if spec.im_tokens == 1:
                tr = 6.0
                dot = QGraphicsEllipseItem(center.x() - tr, center.y() - tr, 2 * tr, 2 * tr)
                dot.setBrush(QBrush(COLOR_TOKEN))
                dot.setPen(QPen(COLOR_TOKEN, 1.0))
                dot.setZValue(2.2)
                self._scene.addItem(dot)
            else:
                tok_txt = QGraphicsSimpleTextItem(str(spec.im_tokens))
                f = QFont()
                f.setPointSize(10)
                f.setBold(True)
                tok_txt.setFont(f)
                tok_txt.setBrush(QBrush(COLOR_TOKEN))
                br = tok_txt.boundingRect()
                tok_txt.setPos(center.x() - br.width() / 2.0, center.y() - br.height() / 2.0)
                tok_txt.setZValue(2.2)
                self._scene.addItem(tok_txt)

        # Badge IM / FM di atas lingkaran agar terbaca seketika
        badges: list[tuple[str, QColor]] = []
        if is_im:
            badges.append((f"IM ({spec.im_tokens})" if spec.im_tokens > 1 else "IM", COLOR_IM_BORDER))
        if is_fm:
            badges.append((f"FM ({spec.fm_tokens})" if spec.fm_tokens > 1 else "FM", COLOR_FM_BORDER))
        if badges:
            badge_str = " · ".join(text for text, _ in badges)
            badge_item = QGraphicsSimpleTextItem(badge_str)
            bf = QFont()
            bf.setPointSize(8)
            bf.setBold(True)
            badge_item.setFont(bf)
            badge_item.setBrush(QBrush(badges[0][1]))
            br = badge_item.boundingRect()
            badge_item.setPos(center.x() - br.width() / 2.0, center.y() - r - br.height() - 3.0)
            badge_item.setZValue(2.3)
            self._scene.addItem(badge_item)

        # Label singkat nama place di bawah lingkaran
        if show_place_names and spec.label:
            lbl = QGraphicsSimpleTextItem(spec.label)
            lf = QFont()
            lf.setPointSize(8)
            lbl.setFont(lf)
            lbl.setBrush(QBrush(COLOR_SUBTEXT))
            br = lbl.boundingRect()
            lbl.setPos(center.x() - br.width() / 2.0, center.y() + r + 3.0)
            lbl.setZValue(2.2)
            self._scene.addItem(lbl)

    def _draw_visible_transition(self, spec: _NodeSpec, center: QPointF) -> None:
        w, h = spec.width, spec.height
        rect = QRectF(center.x() - w / 2.0, center.y() - h / 2.0, w, h)
        path = QPainterPath()
        path.addRoundedRect(rect, 8.0, 8.0)

        box = QGraphicsPathItem(path)
        box.setBrush(QBrush(COLOR_TRANS_FILL))
        box.setPen(QPen(COLOR_TRANS_BORDER, 1.8))
        box.setZValue(2.0)
        raw_lbl = spec.label.replace("\n", " ")
        box.setToolTip(f"Transition: {raw_lbl}\nID: {spec.name}")
        self._scene.addItem(box)

        text_item = QGraphicsTextItem(spec.label)
        tf = QFont()
        tf.setPointSize(9)
        tf.setWeight(QFont.Weight.DemiBold)
        text_item.setFont(tf)
        text_item.setDefaultTextColor(COLOR_TEXT)
        text_item.setTextWidth(w - 8.0)
        # Pusatkan teks secara horizontal & vertikal di dalam kotak
        opt = text_item.document().defaultTextOption()
        opt.setAlignment(Qt.AlignmentFlag.AlignCenter)
        text_item.document().setDefaultTextOption(opt)
        br = text_item.boundingRect()
        text_item.setPos(center.x() - br.width() / 2.0, center.y() - br.height() / 2.0)
        text_item.setZValue(2.2)
        text_item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self._scene.addItem(text_item)

    def _draw_silent_transition(self, spec: _NodeSpec, center: QPointF) -> None:
        w, h = spec.width, spec.height
        rect = QGraphicsRectItem(center.x() - w / 2.0, center.y() - h / 2.0, w, h)
        rect.setBrush(QBrush(COLOR_SILENT_FILL))
        rect.setPen(QPen(COLOR_SILENT_BORDER, 1.5))
        rect.setZValue(2.0)
        rect.setToolTip(f"Silent transition (τ)\nID: {spec.name}")
        self._scene.addItem(rect)

        tau = QGraphicsSimpleTextItem("τ")
        tf = QFont()
        tf.setPointSize(9)
        tf.setBold(True)
        tau.setFont(tf)
        tau.setBrush(QBrush(QColor("#e5e5ea")))
        br = tau.boundingRect()
        tau.setPos(center.x() - br.width() / 2.0, center.y() - br.height() / 2.0)
        tau.setZValue(2.2)
        self._scene.addItem(tau)

    # --- Ekspor gambar PNG & SVG ---------------------------------------------------------
    def export_png(self, path: str | Path, scale: float = 2.0) -> Path:
        """Render isi ``QGraphicsScene`` ke file PNG dengan latar putih."""
        rect = self._scene.itemsBoundingRect()
        if rect.isEmpty():
            raise PetriNetRenderError("Tidak ada diagram Petri net untuk diekspor.")
        src_rect = rect.adjusted(-SCENE_MARGIN, -SCENE_MARGIN, SCENE_MARGIN, SCENE_MARGIN)

        width = max(1, int(math.ceil(src_rect.width() * scale)))
        height = max(1, int(math.ceil(src_rect.height() * scale)))
        if max(width, height) > MAX_PNG_SIDE_PX:
            shrink = MAX_PNG_SIDE_PX / float(max(width, height))
            width = max(1, int(math.floor(width * shrink)))
            height = max(1, int(math.floor(height * shrink)))

        image = QImage(width, height, QImage.Format.Format_ARGB32)
        if image.isNull():
            raise PetriNetRenderError("Gagal mengalokasikan buffer gambar PNG.")
        image.fill(COLOR_BG)

        painter = QPainter(image)
        try:
            painter.setRenderHints(
                QPainter.RenderHint.Antialiasing
                | QPainter.RenderHint.TextAntialiasing
                | QPainter.RenderHint.SmoothPixmapTransform
            )
            self._scene.render(painter, target=QRectF(0, 0, width, height), source=src_rect)
        finally:
            painter.end()

        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not image.save(str(target), "PNG"):
            raise OSError(f"Gagal menyimpan file PNG ke {target}")
        return target

    def export_svg(self, path: str | Path) -> Path:
        """Render isi ``QGraphicsScene`` ke file vektor SVG melalui ``QSvgGenerator``."""
        rect = self._scene.itemsBoundingRect()
        if rect.isEmpty():
            raise PetriNetRenderError("Tidak ada diagram Petri net untuk diekspor.")
        src_rect = rect.adjusted(-SCENE_MARGIN, -SCENE_MARGIN, SCENE_MARGIN, SCENE_MARGIN)

        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)

        w = max(1, int(math.ceil(src_rect.width())))
        h = max(1, int(math.ceil(src_rect.height())))

        gen = QSvgGenerator()
        gen.setFileName(str(target))
        gen.setSize(QSize(w, h))
        gen.setViewBox(QRectF(0, 0, w, h))
        gen.setTitle("Visualisasi Petri Net")
        gen.setDescription("Diekspor dari Aplikasi Desktop Process Mining (F10)")

        painter = QPainter(gen)
        try:
            painter.fillRect(QRectF(0, 0, w, h), COLOR_BG)
            self._scene.render(painter, target=QRectF(0, 0, w, h), source=src_rect)
        finally:
            painter.end()

        if not target.exists() or target.stat().st_size == 0:
            raise OSError(f"Gagal menyimpan file SVG ke {target}")
        return target


# --- Panel F10: PetriNetVizPanel ---------------------------------------------------------

class PetriNetVizPanel(BasePanel):
    """Panel F10 Visualisasi Petri Net (place, transition, arc, IM/FM, zoom/fit, PNG/SVG).

    Pemilik: Anggota C (feat/t2-c-petrinet-viz).
    """

    title = "Visualisasi Petri Net"

    #: Dipancarkan saat render selesai (membawa nama model).
    rendered = Signal(str)
    #: Dipancarkan saat render gagal (membawa pesan error).
    render_failed = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._df: Optional[pd.DataFrame] = None
        self._net: Any = None
        self._im: Any = None
        self._fm: Any = None
        self._model_name: str = ""
        self._saved_models: dict[str, tuple[Any, Any, Any]] = {}
        self._summary: Optional[_ModelSummary] = None
        self._has_diagram: bool = False
        self.last_error: str = ""
        self._build_ui()
        self._update_controls()

    # --- UI ------------------------------------------------------------------------------
    def _build_ui(self) -> None:
        header = QLabel(
            "<h3>F10 — Visualisasi Petri Net</h3>"
            "<p>Menampilkan model Petri net hasil Process Discovery (place, transition, "
            "silent transition <code>τ</code>, arc, initial marking, dan final marking) "
            "dengan kontrol zoom/fit serta ekspor gambar PNG/SVG.</p>"
        )
        header.setWordWrap(True)

        # Baris info model & pemilih model tersimpan
        self.cmb_model = QComboBox()
        self.cmb_model.setMinimumWidth(260)
        self.cmb_model.setEnabled(False)
        self.cmb_model.currentIndexChanged.connect(self._on_model_selected)
        model_row = QHBoxLayout()
        model_row.addWidget(QLabel("Model tersimpan:"))
        model_row.addWidget(self.cmb_model, 1)

        self.lbl_model = QLabel("Model aktif: belum ada model Petri net.")
        self.lbl_model.setWordWrap(True)
        self.lbl_markings = QLabel("Initial Marking (IM): — · Final Marking (FM): —")
        self.lbl_markings.setWordWrap(True)
        self.lbl_markings.setStyleSheet("color: #636366; font-size: 12px;")

        # Toolbar kontrol zoom, fit, opsi label, dan ekspor PNG/SVG
        self.btn_zoom_in = QPushButton("Zoom +")
        self.btn_zoom_in.clicked.connect(self.zoom_in)
        self.btn_zoom_out = QPushButton("Zoom −")
        self.btn_zoom_out.clicked.connect(self.zoom_out)
        self.btn_zoom_reset = QPushButton("100%")
        self.btn_zoom_reset.clicked.connect(self.zoom_reset)
        self.btn_fit = QPushButton("Fit to View")
        self.btn_fit.clicked.connect(self.fit_to_view)

        self.lbl_zoom = QLabel("100%")
        self.lbl_zoom.setMinimumWidth(46)
        self.lbl_zoom.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_zoom.setStyleSheet("color: #636366; font-weight: 600;")

        self.chk_place_names = QCheckBox("Nama place")
        self.chk_place_names.setChecked(True)
        self.chk_place_names.toggled.connect(self._on_toggle_place_names)

        self.btn_export_png = QPushButton("Ekspor PNG…")
        self.btn_export_png.clicked.connect(self.export_png_dialog)
        self.btn_export_svg = QPushButton("Ekspor SVG…")
        self.btn_export_svg.clicked.connect(self.export_svg_dialog)

        toolbar = QHBoxLayout()
        for w in (
            self.btn_zoom_out,
            self.lbl_zoom,
            self.btn_zoom_in,
            self.btn_zoom_reset,
            self.btn_fit,
            self.chk_place_names,
        ):
            toolbar.addWidget(w)
        toolbar.addStretch(1)
        toolbar.addWidget(self.btn_export_png)
        toolbar.addWidget(self.btn_export_svg)

        # Status / pesan error atau peringatan model besar
        self.lbl_status = QLabel("Belum ada model Petri net. Jalankan Process Discovery terlebih dahulu.")
        self.lbl_status.setWordWrap(True)

        # Kanvas utama
        self.view = PetriNetView(self)
        self.view.zoom_changed.connect(self._on_zoom_changed)

        # Legenda simbol Petri net
        self.lbl_legend = QLabel(
            "<b>Legenda:</b> "
            "<span style='color:#1b8a4b;'>● Lingkaran hijau + titik</span> = Initial Marking (IM) · "
            "<span style='color:#c94a16;'>◎ Lingkaran ganda oranye</span> = Final Marking (FM) · "
            "<span style='color:#3a3a3c;'>○ Lingkaran</span> = Place · "
            "<span style='color:#0071e3;'>▭ Kotak biru</span> = Transition (aktivitas) · "
            "<span style='color:#1d1d1f;'>▮ Kotak hitam (τ)</span> = Silent transition · "
            "<span style='color:#7a869a;'>┄┄</span> = Back-edge (loop)"
        )
        self.lbl_legend.setWordWrap(True)
        self.lbl_legend.setStyleSheet("color: #636366; font-size: 11px;")

        layout = QVBoxLayout(self)
        layout.addWidget(header)
        layout.addLayout(model_row)
        layout.addWidget(self.lbl_model)
        layout.addWidget(self.lbl_markings)
        layout.addLayout(toolbar)
        layout.addWidget(self.lbl_status)
        layout.addWidget(self.view, 1)
        layout.addWidget(self.lbl_legend)

    # --- Kontrak BasePanel ---------------------------------------------------------------
    def set_log(self, df: pd.DataFrame, durations: pd.Series) -> None:
        """Simpan referensi log baru dan bersihkan visualisasi model lama."""
        self._df = df
        self._saved_models.clear()
        self.cmb_model.blockSignals(True)
        self.cmb_model.clear()
        self.cmb_model.setEnabled(False)
        self.cmb_model.blockSignals(False)
        self.reset()

    def _on_model_selected(self, index: int) -> None:
        if index < 0:
            return
        name = self.cmb_model.itemData(index)
        if name and name in self._saved_models:
            net, im, fm = self._saved_models[name]
            self.set_model(net, im, fm, model_name=name)

    def reset(self) -> None:
        """Kosongkan kanvas Petri net dan reset label status."""
        self._net = None
        self._im = None
        self._fm = None
        self._model_name = ""
        self._summary = None
        self._has_diagram = False
        self.last_error = ""
        self.view.clear_diagram()
        self.lbl_model.setText("Model aktif: belum ada model Petri net.")
        self.lbl_markings.setText("Initial Marking (IM): — · Final Marking (FM): —")
        self._set_status(
            "Belum ada model Petri net. Jalankan Process Discovery terlebih dahulu.",
            error=False,
        )
        self._update_controls()

    # --- API publik: terima model (net, im, fm) atau DiscoveryResult ---------------------
    def set_discovery_result(self, result: Any) -> bool:
        """Slot praktis untuk menerima ``DiscoveryResult`` dari ``DiscoveryPanel.model_ready``."""
        if result is None:
            return self.set_model(None, None, None, "")
        try:
            net = result.net
            im = result.initial_marking
            fm = result.final_marking
            name = getattr(result, "model_name", "") or getattr(result, "algorithm_label", "Petri Net")
        except AttributeError as exc:
            return self._handle_render_failure(
                f"Objek hasil discovery tidak lengkap: {exc}"
            )
        if net is not None:
            self._register_saved_model(name, net, im, fm)
        return self.set_model(net, im, fm, model_name=name)

    def _register_saved_model(self, name: str, net: Any, im: Any, fm: Any) -> None:
        self._saved_models[name] = (net, im, fm)
        self.cmb_model.blockSignals(True)
        idx = self.cmb_model.findData(name)
        if idx < 0:
            self.cmb_model.addItem(name, name)
            idx = self.cmb_model.count() - 1
        self.cmb_model.setCurrentIndex(idx)
        self.cmb_model.setEnabled(True)
        self.cmb_model.blockSignals(False)

    def set_model(
        self,
        net: Any,
        im: Any = None,
        fm: Any = None,
        model_name: str = "",
    ) -> bool:
        """Terima ``(net, im, fm)`` dan render ke kanvas tanpa menjatuhkan aplikasi bila gagal.

        Mengembalikan ``True`` jika render berhasil, ``False`` jika model kosong atau gagal.
        """
        # Dukung pemanggilan tidak sengaja dengan DiscoveryResult sebagai argumen pertama
        if net is not None and hasattr(net, "as_tuple") and im is None and fm is None:
            return self.set_discovery_result(net)

        self._net = net
        self._im = im
        self._fm = fm
        self._model_name = model_name or "Petri Net"
        self.last_error = ""

        if net is None:
            self.reset()
            self._set_status("Model Petri net kosong (None). Tidak ada diagram untuk ditampilkan.", error=False)
            return False

        return self._render_current()

    def _render_current(self) -> bool:
        try:
            nodes, arcs, summary = _extract_graph(self._net, self._im, self._fm)
            self.view.render_petri_net(
                nodes,
                arcs,
                show_place_names=self.chk_place_names.isChecked(),
            )
        except Exception as exc:
            return self._handle_render_failure(f"Gagal merender Petri net: {exc}")

        self._summary = summary
        self._has_diagram = True
        self.last_error = ""

        silent_info = f" ({summary.n_silent} silent τ)" if summary.n_silent else ""
        self.lbl_model.setText(
            f"Model aktif: <b>{self._model_name}</b> · "
            f"{summary.n_places} place · {summary.n_transitions} transition{silent_info} · "
            f"{summary.n_arcs} arc"
        )
        self.lbl_markings.setText(
            f"Initial Marking (IM): <b>{summary.im_text}</b> · "
            f"Final Marking (FM): <b>{summary.fm_text}</b>"
        )

        total_nodes = summary.n_places + summary.n_transitions
        if total_nodes >= LARGE_MODEL_NODE_THRESHOLD:
            self._set_status(
                f"Model berukuran besar ({total_nodes} simpul, {summary.n_arcs} arc) berhasil "
                "dirender. Gunakan Zoom, Fit to View, atau seret kanvas untuk menjelajah.",
                error=False,
            )
        else:
            self._set_status(
                f"Petri net berhasil dirender ({summary.n_places} place, "
                f"{summary.n_transitions} transition, {summary.n_arcs} arc).",
                error=False,
            )

        self._update_controls()
        self.rendered.emit(self._model_name)
        return True

    def _handle_render_failure(self, message: str) -> bool:
        """Bersihkan tampilan lama dan tampilkan pesan error informatif tanpa crash."""
        self.view.clear_diagram()
        self._summary = None
        self._has_diagram = False
        self.last_error = message
        self.lbl_model.setText("Model aktif: gagal ditampilkan.")
        self.lbl_markings.setText("Initial Marking (IM): — · Final Marking (FM): —")
        self._set_status(message, error=True)
        self._update_controls()
        self.render_failed.emit(message)
        return False

    def has_diagram(self) -> bool:
        return self._has_diagram

    def summary(self) -> Optional[_ModelSummary]:
        return self._summary

    # --- Kontrol Zoom & Fit --------------------------------------------------------------
    def zoom_in(self) -> None:
        if self._has_diagram:
            self.view.zoom_in()

    def zoom_out(self) -> None:
        if self._has_diagram:
            self.view.zoom_out()

    def zoom_reset(self) -> None:
        if self._has_diagram:
            self.view.zoom_reset()

    def fit_to_view(self) -> None:
        if self._has_diagram:
            self.view.fit_to_view()

    def zoom_factor(self) -> float:
        return self.view.zoom_factor()

    def _on_zoom_changed(self, factor: float) -> None:
        self.lbl_zoom.setText(f"{int(round(factor * 100))}%")

    def _on_toggle_place_names(self, _checked: bool) -> None:
        if self._net is not None and self._has_diagram:
            self._render_current()

    # --- Ekspor gambar PNG & SVG ---------------------------------------------------------
    def export_image(self, path: str | Path) -> Path:
        """Ekspor diagram aktif ke PNG atau SVG berdasarkan ekstensi ``path``."""
        if not self._has_diagram:
            raise PetriNetRenderError("Belum ada diagram Petri net untuk diekspor.")
        target = Path(path)
        ext = target.suffix.lower()
        if ext == ".svg":
            written = self.view.export_svg(target)
        elif ext == ".png" or ext == "":
            if ext == "":
                target = target.with_suffix(".png")
            written = self.view.export_png(target)
        else:
            raise PetriNetRenderError(
                f"Format ekspor '{ext}' tidak didukung. Gunakan .png atau .svg."
            )
        self._set_status(f"Diagram berhasil diekspor ke: {written}", error=False)
        return written

    def _default_filename(self, ext: str) -> str:
        safe = "".join(
            ch if ch.isalnum() or ch in ("-", "_") else "_"
            for ch in (self._model_name or "petri_net")
        ).strip("_")
        safe = safe[:48] or "petri_net"
        return str(Path.cwd() / "exports" / f"{safe}.{ext}")

    def export_png_dialog(self) -> Optional[Path]:
        if not self._has_diagram:
            return None
        path, _ = QFileDialog.getSaveFileName(
            self, "Simpan Petri Net (PNG)", self._default_filename("png"), "PNG Image (*.png)"
        )
        if not path:
            return None
        return self._safe_export(Path(path).with_suffix(".png"))

    def export_svg_dialog(self) -> Optional[Path]:
        if not self._has_diagram:
            return None
        path, _ = QFileDialog.getSaveFileName(
            self, "Simpan Petri Net (SVG)", self._default_filename("svg"), "SVG Vector (*.svg)"
        )
        if not path:
            return None
        return self._safe_export(Path(path).with_suffix(".svg"))

    def _safe_export(self, path: Path) -> Optional[Path]:
        try:
            return self.export_image(path)
        except Exception as exc:
            msg = f"Gagal mengekspor gambar Petri net: {exc}"
            self.last_error = msg
            self._set_status(msg, error=True)
            self._show_error("Ekspor Petri Net gagal", msg)
            return None

    def _show_error(self, title: str, message: str) -> None:
        """Dialog error (non-blocking). Dapat di-monkeypatch pada unit test."""
        box = QMessageBox(QMessageBox.Icon.Critical, title, message, parent=self)
        box.open()

    # --- Helper UI -----------------------------------------------------------------------
    def _set_status(self, text: str, error: bool) -> None:
        self.lbl_status.setText(text)
        self.lbl_status.setStyleSheet(
            "color: #c62828; font-weight: 600;" if error else "color: #636366;"
        )

    def _update_controls(self) -> None:
        enabled = self._has_diagram
        for w in (
            self.btn_zoom_in,
            self.btn_zoom_out,
            self.btn_zoom_reset,
            self.btn_fit,
            self.btn_export_png,
            self.btn_export_svg,
        ):
            w.setEnabled(enabled)
