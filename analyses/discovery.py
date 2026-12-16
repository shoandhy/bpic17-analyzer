"""F09 Process Discovery: Alpha Miner & Inductive Miner lewat PM4Py.

Pemilik: Anggota B (feat/t2-b-discovery).

Protokol eksperimen (Pembagian Tugas Tahap 2, bagian 2):
    * Alpha Miner    : ``pm4py.discover_petri_net_alpha`` dengan parameter default.
    * Inductive Miner: ``pm4py.discover_petri_net_inductive`` dengan ``noise_threshold=0.0``.
    * Kedua algoritma menerima event log dan urutan event yang SAMA: DataFrame kanonik
      (urutan ``case_id, timestamp, orig_idx``) dikonversi ke kolom PM4Py oleh
      ``to_pm4py_log`` tanpa mengubah urutan baris.
    * Subset (jika seluruh log gagal) dipilih berbasis case secara deterministik
      (``case_limit`` case pertama menurut urutan case_id) dan diberi label jelas.
    * Waktu discovery hanya mengukur panggilan fungsi discovery PM4Py
      (tidak termasuk impor XES, konversi, maupun render).

Hasil: ``DiscoveryResult`` berisi ``(net, initial_marking, final_marking)`` untuk SATU
model, ditambah metadata (jumlah case/event, parameter, versi PM4Py, waktu discovery).
Modul ini DILARANG mengimpor GUI.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional

import pandas as pd

ALPHA = "alpha"
INDUCTIVE = "inductive"
HEURISTIC = "heuristic"

#: Nama tampilan tiap algoritma.
ALGORITHM_LABELS: dict[str, str] = {
    ALPHA: "Alpha Miner",
    INDUCTIVE: "Inductive Miner",
    HEURISTIC: "Heuristics Miner",
}

#: Parameter baseline wajib per algoritma (Alpha: default PM4Py; Inductive: noise 0.0).
DEFAULT_PARAMS: dict[str, dict[str, Any]] = {
    ALPHA: {},
    INDUCTIVE: {"noise_threshold": 0.0},
    HEURISTIC: {},  # parameter default PM4Py
}

REQUIRED_COLUMNS: tuple[str, ...] = ("case_id", "activity", "timestamp")


class DiscoveryError(ValueError):
    """Discovery tidak dapat dijalankan (log kosong/tidak valid, algoritma salah, PM4Py gagal)."""


@dataclass(frozen=True)
class DiscoveryResult:
    """Satu model Petri net hasil discovery beserta metadata eksperimennya."""

    algorithm: str  # "alpha" | "inductive"
    algorithm_label: str  # "Alpha Miner" | "Inductive Miner"
    net: Any
    initial_marking: Any
    final_marking: Any
    parameters: dict[str, Any] = field(default_factory=dict)
    n_cases: int = 0
    n_events: int = 0
    n_activities: int = 0
    pm4py_version: str = ""
    discovery_seconds: float = 0.0
    n_places: int = 0
    n_transitions: int = 0
    n_arcs: int = 0
    n_visible_transitions: int = 0
    n_silent_transitions: int = 0
    log_label: str = ""  # mis. "Seluruh log (1050 case)" atau "Subset: 100 case pertama ..."

    @property
    def model_name(self) -> str:
        """Nama model untuk panel lain (mis. evaluasi D)."""
        return f"{self.algorithm_label} — {self.log_label}" if self.log_label else self.algorithm_label

    def as_tuple(self) -> tuple[Any, Any, Any]:
        """``(net, initial_marking, final_marking)``."""
        return self.net, self.initial_marking, self.final_marking

    def metadata(self) -> dict[str, Any]:
        """Metadata eksperimen yang ditampilkan/diekspor (tanpa objek Petri net)."""
        return {
            "algorithm": self.algorithm_label,
            "parameters": dict(self.parameters),
            "log": self.log_label,
            "n_cases": self.n_cases,
            "n_events": self.n_events,
            "n_activities": self.n_activities,
            "pm4py_version": self.pm4py_version,
            "discovery_seconds": self.discovery_seconds,
            "n_places": self.n_places,
            "n_transitions": self.n_transitions,
            "n_arcs": self.n_arcs,
            "n_visible_transitions": self.n_visible_transitions,
            "n_silent_transitions": self.n_silent_transitions,
        }


def pm4py_version() -> str:
    import pm4py

    return str(getattr(pm4py, "__version__", "unknown"))


def select_cases(df: pd.DataFrame, case_limit: Optional[int]) -> tuple[pd.DataFrame, str]:
    """Pilih seluruh log atau subset berbasis case yang deterministik + labelnya.

    ``case_limit`` None/0 -> seluruh log. Selain itu ambil ``case_limit`` case pertama
    menurut urutan ``case_id`` (urutan yang sama dipakai kedua algoritma).
    """
    total = int(df["case_id"].nunique())
    if case_limit is not None and int(case_limit) < 0:
        raise DiscoveryError("Batas case tidak boleh negatif.")
    if not case_limit or int(case_limit) >= total:
        return df, f"Seluruh log ({total} case)"
    keep = set(sorted(df["case_id"].astype(str).unique())[: int(case_limit)])
    sub = df[df["case_id"].astype(str).isin(keep)]
    return sub, f"Subset: {int(case_limit)} case pertama (urut case_id) dari {total} case"


def to_pm4py_log(df: pd.DataFrame) -> pd.DataFrame:
    """Konversi DataFrame kanonik ke kolom PM4Py TANPA mengubah urutan baris.

    Tidak memodifikasi ``df`` asli.
    """
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise DiscoveryError("Kolom wajib tidak ada di event log: " + ", ".join(missing) + ".")
    if df.empty:
        raise DiscoveryError("Event log kosong: tidak ada event untuk discovery.")
    return pd.DataFrame(
        {
            "case:concept:name": df["case_id"].astype(str).to_numpy(),
            "concept:name": df["activity"].astype(str).to_numpy(),
            "time:timestamp": pd.to_datetime(df["timestamp"], utc=True).to_numpy(),
        }
    ).assign(**{"time:timestamp": lambda d: pd.to_datetime(d["time:timestamp"], utc=True)})


def _run_algorithm(algorithm: str, log: pd.DataFrame, params: dict[str, Any]):
    import pm4py

    if algorithm == ALPHA:
        return pm4py.discover_petri_net_alpha(log, **params)
    if algorithm == INDUCTIVE:
        return pm4py.discover_petri_net_inductive(log, **params)
    if algorithm == HEURISTIC:
        return pm4py.discover_petri_net_heuristics(log, **params)
    raise DiscoveryError(f"Algoritma tidak dikenal: {algorithm!r}")


def discover(
    df: pd.DataFrame,
    algorithm: str,
    case_limit: Optional[int] = None,
    **params: Any,
) -> DiscoveryResult:
    """Jalankan discovery ``algorithm`` ("alpha"/"inductive") pada DataFrame kanonik.

    ``params`` menimpa ``DEFAULT_PARAMS[algorithm]`` (nilai efektif disimpan di hasil).
    Melempar ``DiscoveryError`` dengan pesan berbahasa Indonesia jika gagal; tidak ada
    hasil parsial yang dikembalikan.
    """
    algorithm = str(algorithm).lower()
    if algorithm not in DEFAULT_PARAMS:
        raise DiscoveryError(
            f"Algoritma tidak dikenal: {algorithm!r}. Pilihan: {', '.join(DEFAULT_PARAMS)}."
        )
    if df is None:
        raise DiscoveryError("Belum ada event log yang dimuat.")
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise DiscoveryError("Kolom wajib tidak ada di event log: " + ", ".join(missing) + ".")
    if df.empty:
        raise DiscoveryError("Event log kosong: tidak ada event untuk discovery.")

    effective = {**DEFAULT_PARAMS[algorithm], **params}
    sub, label = select_cases(df, case_limit)
    log = to_pm4py_log(sub)

    start = time.perf_counter()
    try:
        net, im, fm = _run_algorithm(algorithm, log, effective)
    except DiscoveryError:
        raise
    except Exception as exc:
        raise DiscoveryError(
            f"{ALGORITHM_LABELS[algorithm]} gagal: {type(exc).__name__}: {exc}"
        ) from exc
    elapsed = time.perf_counter() - start

    return DiscoveryResult(
        algorithm=algorithm,
        algorithm_label=ALGORITHM_LABELS[algorithm],
        net=net,
        initial_marking=im,
        final_marking=fm,
        parameters=effective,
        n_cases=int(log["case:concept:name"].nunique()),
        n_events=int(len(log)),
        n_activities=int(log["concept:name"].nunique()),
        pm4py_version=pm4py_version(),
        discovery_seconds=float(elapsed),
        n_places=len(net.places),
        n_transitions=len(net.transitions),
        n_arcs=len(net.arcs),
        n_visible_transitions=sum(1 for t in net.transitions if t.label is not None),
        n_silent_transitions=sum(1 for t in net.transitions if t.label is None),
        log_label=label,
    )


# --- Hubungan antar aktivitas pada model -------------------------------------------------
def _neighbours(net: Any, transition: Any, incoming: bool) -> list[str]:
    """Label transition tetangga lewat satu place (τ untuk silent)."""
    out: set[str] = set()
    arcs = transition.in_arcs if incoming else transition.out_arcs
    for arc in arcs:
        place = arc.source if incoming else arc.target
        nxt = place.in_arcs if incoming else place.out_arcs
        names = [(a.source if incoming else a.target) for a in nxt]
        if not names:
            out.add("[source]" if incoming else "[sink]")
        for t in names:
            out.add(t.label if t.label is not None else "τ")
    return sorted(out)


def activity_relations(result: DiscoveryResult, activities: list[str]) -> dict[str, Any]:
    """Relasi berpasangan aktivitas menurut PERILAKU model (footprint reachability graph PM4Py)
    + struktur lokal (pendahulu/penerus langsung lewat satu place).

    Relasi: "sekuensial (a → b)", "sekuensial (b → a)", "paralel (a ∥ b)",
    "pilihan/eksklusif (a # b)". Mengembalikan dict berisi ``pairs`` (list baris) dan
    ``structure`` (list baris), serta ``error`` jika footprint gagal dihitung.
    """
    from pm4py.algo.discovery.footprints import algorithm as footprints

    net = result.net
    labels = {t.label for t in net.transitions if t.label is not None}
    acts = [a for a in activities if a]
    missing = [a for a in acts if a not in labels]
    pairs: list[dict[str, str]] = []
    error = ""
    try:
        fp = footprints.apply(net, result.initial_marking, result.final_marking,
                              variant=footprints.Variants.PETRI_REACH_GRAPH)
        seq, par = set(fp.get("sequence", set())), set(fp.get("parallel", set()))
        for i, a in enumerate(acts):
            for b in acts[i + 1:]:
                if a in missing or b in missing:
                    rel = "tidak ada di model"
                elif (a, b) in par or (b, a) in par:
                    rel = f"paralel ({a} ∥ {b})"
                elif (a, b) in seq:
                    rel = f"sekuensial ({a} → {b})"
                elif (b, a) in seq:
                    rel = f"sekuensial ({b} → {a})"
                else:
                    rel = f"pilihan / tidak berurutan langsung ({a} # {b})"
                pairs.append({"aktivitas_1": a, "aktivitas_2": b, "relasi": rel})
    except Exception as exc:  # model tak terbatas / terlalu besar
        error = f"Footprint gagal dihitung: {type(exc).__name__}: {exc}"
    structure = []
    for a in acts:
        for t in (t for t in net.transitions if t.label == a):
            structure.append({
                "aktivitas": a,
                "pendahulu": ", ".join(_neighbours(net, t, True)),
                "penerus": ", ".join(_neighbours(net, t, False)),
            })
    return {"pairs": pairs, "structure": structure, "missing": missing, "error": error}
