"""Alat bantu praktek: info log, variant, filter tanggal mulai, sublog, dwelling time.

Melengkapi soal praktek format PM4Py (rentang waktu & jumlah variant, case terlama/
tercepat setelah filter tanggal, sublog memuat/tidak memuat aktivitas, rata-rata
dwelling time antar dua aktivitas, sublog menurut target hari, perbandingan kelompok,
dan simpan sublog ke XES agar bisa diimpor ulang untuk Discovery/Evaluasi).

Semua fungsi bekerja pada DataFrame kanonik (lihat ``core/loader.py``), tidak mengubah
``df`` in-place, dan tidak memuat angka jawaban. Modul ini DILARANG mengimpor GUI.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional

import pandas as pd

from analyses.ex_11_7 import resolve_activity

_SEP = " → "  # pemisah aktivitas dalam string variant


# --- Variant & info log ---------------------------------------------------------------
def case_variants(df: pd.DataFrame) -> pd.Series:
    """Variant tiap case: urutan aktivitas (urut ``event_pos``) sebagai string.

    Index ``case_id``. Dua case satu variant jika urutan aktivitasnya identik
    (definisi yang sama dengan ``pm4py.get_variants`` berbasis ``concept:name``).
    """
    if df.empty:
        return pd.Series(dtype="object", name="variant")
    ordered = df.sort_values(["case_id", "event_pos"], kind="stable")
    var = ordered.groupby(ordered["case_id"].astype(str), sort=False)["activity"].agg(
        lambda s: _SEP.join(s.astype(str))
    )
    var.name = "variant"
    return var


def log_info(df: pd.DataFrame) -> dict:
    """Event paling awal/akhir, jumlah case, event, aktivitas, variant, dan tabel variant."""
    if df.empty:
        return {"n_cases": 0, "n_events": 0, "n_activities": 0, "n_variants": 0,
                "first_event": None, "last_event": None, "variants": pd.DataFrame()}
    var = case_variants(df)
    counts = var.value_counts()
    table = pd.DataFrame({
        "n_cases": counts.to_numpy(),
        "pct": counts.to_numpy() / len(var) * 100.0,
        "n_events": [v.count(_SEP) + 1 for v in counts.index],
        "variant": counts.index,
    })
    return {
        "n_cases": int(df["case_id"].nunique()),
        "n_events": int(len(df)),
        "n_activities": int(df["activity"].nunique()),
        "n_variants": int(counts.size),
        "first_event": df["timestamp"].min(),
        "last_event": df["timestamp"].max(),
        "variants": table,
    }


# --- Filter tanggal mulai --------------------------------------------------------------
def _utc(ts) -> pd.Timestamp:
    t = pd.Timestamp(ts)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def cases_by_start(
    df: pd.DataFrame,
    durations: pd.Series,
    start=None,
    end=None,
) -> pd.DataFrame:
    """Case yang event PERTAMA-nya >= ``start`` dan < ``end`` (UTC; ``None`` = tanpa batas).

    Diurutkan dari durasi terlama. Kolom: case_id, start, end, n_events, duration_days.
    Durasi tetap dari seluruh event case.
    """
    g = df.groupby(df["case_id"].astype(str), sort=False)["timestamp"]
    table = pd.DataFrame({"start": g.min(), "end": g.max(), "n_events": g.size()})
    mask = pd.Series(True, index=table.index)
    if start is not None:
        mask &= table["start"] >= _utc(start)
    if end is not None:
        mask &= table["start"] < _utc(end)
    table = table[mask].copy()
    dur = durations.copy()
    dur.index = dur.index.astype(str)
    table["duration_days"] = dur.reindex(table.index).to_numpy()
    table.index.name = "case_id"
    table = table.reset_index()
    return table.sort_values("duration_days", ascending=False, kind="stable").reset_index(drop=True)


# --- Dwelling time ----------------------------------------------------------------------
DWELL_COLS = ["case_id", "a_time", "b_activity", "b_time", "dwell_days", "duration_days"]


def dwelling_times(
    df: pd.DataFrame,
    durations: pd.Series,
    a: str,
    b: str,
    b_prefix: bool = False,
) -> pd.DataFrame:
    """Waktu dari kemunculan PERTAMA ``a`` sampai kemunculan pertama ``b`` SESUDAHNYA.

    ``b_prefix=True``: ``b`` dicocokkan sebagai awalan (mis. "Release" untuk Release A–E).
    Case tanpa ``a``, atau tanpa ``b`` setelah ``a``, tidak ikut (tidak bisa dihitung).
    """
    a = resolve_activity(df, a)
    act = df["activity"].astype(str)
    ev_a = df[act == a]
    if b_prefix:
        ev_b = df[act.str.startswith(str(b).strip())]
    else:
        ev_b = df[act == resolve_activity(df, b)]
    if ev_a.empty or ev_b.empty:
        return pd.DataFrame(columns=DWELL_COLS)

    first_a = (
        ev_a.sort_values(["case_id", "event_pos"])
        .groupby("case_id", sort=False).head(1)[["case_id", "event_pos", "timestamp"]]
        .rename(columns={"event_pos": "a_pos", "timestamp": "a_time"})
    )
    m = ev_b[["case_id", "event_pos", "timestamp", "activity"]].merge(first_a, on="case_id")
    m = m[m["event_pos"] > m["a_pos"]]
    if m.empty:
        return pd.DataFrame(columns=DWELL_COLS)
    first_b = m.sort_values(["case_id", "event_pos"]).groupby("case_id", sort=False).head(1)
    out = pd.DataFrame({
        "case_id": first_b["case_id"].astype(str).to_numpy(),
        "a_time": pd.to_datetime(first_b["a_time"], utc=True).to_numpy(),
        "b_activity": first_b["activity"].astype(str).to_numpy(),
        "b_time": pd.to_datetime(first_b["timestamp"], utc=True).to_numpy(),
    })
    out["a_time"] = pd.to_datetime(out["a_time"], utc=True)
    out["b_time"] = pd.to_datetime(out["b_time"], utc=True)
    out["dwell_days"] = (out["b_time"] - out["a_time"]).dt.total_seconds() / 86400.0
    dur = durations.copy()
    dur.index = dur.index.astype(str)
    out["duration_days"] = dur.reindex(out["case_id"]).to_numpy()
    return out.sort_values("case_id").reset_index(drop=True)


# --- Kelompok & perbandingan ---------------------------------------------------------------
@dataclass(frozen=True)
class Group:
    name: str
    case_ids: list


def group_summary(
    df: pd.DataFrame,
    durations: pd.Series,
    groups: list[Group],
    value: Optional[pd.Series] = None,
    value_label: str = "mean_value_days",
) -> pd.DataFrame:
    """Per kelompok: jumlah case, % dari log, jumlah variant, mean/median durasi case.

    ``value`` (opsional, index case_id), mis. dwelling time, ikut dirata-rata per kelompok.
    """
    total = int(df["case_id"].nunique()) if not df.empty else 0
    var = case_variants(df)
    dur = durations.copy()
    dur.index = dur.index.astype(str)
    rows = []
    for g in groups:
        ids = [str(c) for c in g.case_ids]
        d = dur.reindex(ids).dropna()
        row = {
            "kelompok": g.name,
            "n_cases": len(ids),
            "pct_log": (len(ids) / total * 100.0) if total else None,
            "n_variants": int(var.reindex(ids).dropna().nunique()),
            "mean_duration_days": float(d.mean()) if not d.empty else None,
            "median_duration_days": float(d.median()) if not d.empty else None,
        }
        if value is not None:
            v = value.reindex(ids).dropna()
            row[value_label] = float(v.mean()) if not v.empty else None
        rows.append(row)
    return pd.DataFrame(rows)


def compare_activities(df: pd.DataFrame, groups: list[Group]) -> pd.DataFrame:
    """Per aktivitas: % case yang memuatnya dan rata-rata kemunculan per case, per kelompok.

    Diurutkan menurut selisih % terbesar antara dua kelompok pertama (ciri pembeda /
    dugaan penyebab). Ini hubungan, bukan bukti sebab-akibat.
    """
    cid = df["case_id"].astype(str)
    counts = df.groupby([cid, df["activity"].astype(str)]).size().unstack(fill_value=0)
    out = pd.DataFrame(index=counts.columns)
    out.index.name = "activity"
    for g in groups:
        sub = counts.reindex([str(c) for c in g.case_ids]).dropna(how="all").fillna(0)
        n = len(sub)
        out[f"{g.name}: % case"] = ((sub > 0).sum() / n * 100.0) if n else float("nan")
        out[f"{g.name}: per case"] = (sub.sum() / n) if n else float("nan")
    if len(groups) >= 2:
        diff = (out[f"{groups[0].name}: % case"] - out[f"{groups[1].name}: % case"]).abs()
        out = out.assign(_d=diff).sort_values("_d", ascending=False).drop(columns="_d")
    return out.reset_index()


# --- Simpan sublog -------------------------------------------------------------------------
def write_sublog_xes(df: pd.DataFrame, case_ids: Iterable[str], path: str) -> int:
    """Tulis SELURUH event dari ``case_ids`` (urutan kanonik) ke file XES lewat PM4Py.

    Mengembalikan jumlah case yang ditulis. File dapat diimpor ulang lewat Impor Dataset
    untuk dijalankan Discovery/Evaluasi pada sublog tersebut.
    """
    import pm4py

    keep = {str(c) for c in case_ids}
    sub = df[df["case_id"].astype(str).isin(keep)]
    if sub.empty:
        raise ValueError("Sublog kosong: tidak ada case untuk disimpan.")
    out = pd.DataFrame({
        "case:concept:name": sub["case_id"].astype(str).to_numpy(),
        "concept:name": sub["activity"].astype(str).to_numpy(),
    })
    out["time:timestamp"] = pd.to_datetime(sub["timestamp"], utc=True).to_numpy()
    out["time:timestamp"] = pd.to_datetime(out["time:timestamp"], utc=True)
    if "lifecycle" in sub.columns and sub["lifecycle"].notna().any():
        out["lifecycle:transition"] = sub["lifecycle"].astype("object").to_numpy()
    if "resource" in sub.columns and sub["resource"].notna().any():
        res = sub["resource"].astype("object")
        out["org:resource"] = res.where(res.notna(), None).to_numpy()
    pm4py.write_xes(out, str(path), case_id_key="case:concept:name")
    return int(out["case:concept:name"].nunique())
