"""Filter event log (sublog) untuk demonstrasi: aktivitas, lifecycle, atribut case,
case memuat aktivitas, start/end activity, waktu mulai case, dan top-k variant.

Dua jenis filter:
    * level EVENT (aktivitas, lifecycle): membuang event; case yang tidak lagi punya event
      ikut hilang, ``event_pos`` dihitung ulang.
    * level CASE (atribut, memuat aktivitas, start/end, waktu, variant): memilih case dan
      MEMPERTAHANKAN semua event case tersebut.

Hasil filter adalah sublog baru (bukan AnalysisResult). Setiap filter dijalankan
terhadap log sumber yang diberikan (independen). Modul ini DILARANG mengimpor GUI.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional

import pandas as pd

from analyses.ex_11_7 import resolve_activity
from analyses.practice_tools import case_variants

TZ_OFFSET_COL = "tz_offset_min"


@dataclass(frozen=True)
class FilterResult:
    """Sublog hasil satu filter + info analisis tambahan."""

    name: str
    rule_text: str
    df: pd.DataFrame
    source_name: str
    info: dict = field(default_factory=dict)


# --- Utilitas umum -----------------------------------------------------------------------
def _finalize(sub: pd.DataFrame) -> pd.DataFrame:
    """Urutkan kanonik dan hitung ulang ``event_pos`` (salinan; df sumber tidak berubah)."""
    out = sub.sort_values(["case_id", "timestamp", "orig_idx"], kind="stable").reset_index(drop=True)
    out["event_pos"] = out.groupby("case_id", sort=False).cumcount().astype("int64")
    return out


def _keep_cases(df: pd.DataFrame, case_ids: Iterable[str]) -> pd.DataFrame:
    keep = {str(c) for c in case_ids}
    return _finalize(df[df["case_id"].astype(str).isin(keep)])


def log_stats(df: pd.DataFrame) -> dict:
    """Jumlah case, event, aktivitas unik, dan process variant."""
    if df.empty:
        return {"n_cases": 0, "n_events": 0, "n_activities": 0, "n_variants": 0}
    return {
        "n_cases": int(df["case_id"].nunique()),
        "n_events": int(len(df)),
        "n_activities": int(df["activity"].nunique()),
        "n_variants": int(case_variants(df).nunique()),
    }


def activity_table(df: pd.DataFrame) -> pd.DataFrame:
    """Per aktivitas: jumlah event, jumlah case yang memuatnya, dan % case."""
    cols = ["activity", "n_events", "n_cases", "pct_cases"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    total = df["case_id"].nunique()
    g = df.groupby(df["activity"].astype(str))
    out = pd.DataFrame({"n_events": g.size(), "n_cases": g["case_id"].nunique()})
    out["pct_cases"] = out["n_cases"] / total * 100.0
    out.index.name = "activity"
    return out.reset_index().sort_values("n_cases", ascending=False, kind="stable")[cols]


def variant_table(df: pd.DataFrame) -> pd.DataFrame:
    """Tabel process variant di ``df``: peringkat, jumlah case, % case, dan urutan aktivitas."""
    cols = ["rank", "n_cases", "pct", "variant"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    var = case_variants(df)
    if var.empty:
        return pd.DataFrame(columns=cols)
    counts = var.value_counts()
    return pd.DataFrame({
        "rank": range(1, len(counts) + 1),
        "n_cases": counts.to_numpy(),
        "pct": counts.to_numpy() / len(var) * 100.0,
        "variant": counts.index,
    })[cols]


def cases_with(df: pd.DataFrame, activity: str, contains: bool = True) -> list[str]:
    """Case (urut) yang memuat / tidak memuat ``activity``."""
    act = resolve_activity(df, activity)
    has = set(df.loc[df["activity"] == act, "case_id"].astype(str))
    all_ids = sorted(set(df["case_id"].astype(str)))
    return [c for c in all_ids if (c in has) == contains]


def removed_activities(before: pd.DataFrame, after: pd.DataFrame) -> list[str]:
    """Aktivitas yang ada di ``before`` tetapi tidak muncul lagi di ``after``."""
    return sorted(set(before["activity"].astype(str)) - set(after["activity"].astype(str)))


def local_timestamps(df: pd.DataFrame) -> pd.Series:
    """Timestamp jam dinding di zona waktu ASLI file (naive).

    Memakai kolom ``tz_offset_min`` dari loader; jika tidak ada, dipakai UTC.
    """
    ts = pd.to_datetime(df["timestamp"], utc=True)
    if TZ_OFFSET_COL in df.columns:
        ts = ts + pd.to_timedelta(df[TZ_OFFSET_COL].astype("int64"), unit="m")
    return ts.dt.tz_localize(None)


def case_attribute_columns(df: pd.DataFrame) -> list[str]:
    return [c for c in df.columns if str(c).startswith("case:")]


# --- Filter level event -----------------------------------------------------------------
def filter_activity(df: pd.DataFrame, pattern: str, match: str = "prefix",
                    keep: bool = True, source_name: str = "Log asli") -> FilterResult:
    """Pertahankan (atau buang) EVENT yang aktivitasnya berawalan/sama dengan ``pattern``."""
    act = df["activity"].astype(str)
    if match == "prefix":
        mask = act.str.startswith(str(pattern))
        desc = f"berawalan '{pattern}'"
    else:
        target = resolve_activity(df, pattern)
        mask = act == target
        desc = f"= '{target}'"
    if not keep:
        mask = ~mask
    sub = _finalize(df[mask])
    verb = "Hanya event dengan aktivitas" if keep else "Buang event dengan aktivitas"
    return FilterResult(
        name=f"Aktivitas {desc}" + ("" if keep else " (dibuang)"),
        rule_text=f"[Level event] {verb} {desc}; case tanpa event tersisa ikut hilang.",
        df=sub, source_name=source_name,
        info={"removed_activities": removed_activities(df, sub)},
    )


def filter_lifecycle(df: pd.DataFrame, values: Iterable[str],
                     keep: bool = True,
                     source_name: str = "Log asli") -> FilterResult:
    """Pertahankan (atau buang) EVENT dengan lifecycle transition di ``values`` (tanpa beda kapital)."""
    vals = {str(v).strip().lower() for v in values}
    lc = df["lifecycle"].astype("object").map(
        lambda v: None if v is None or pd.isna(v) else str(v).lower())
    mask = lc.isin(vals)
    if not keep:
        mask = ~mask
    sub = _finalize(df[mask])
    shown = ", ".join(sorted(v.upper() for v in vals))
    verb = "Hanya event dengan" if keep else "Buang event dengan"
    return FilterResult(
        name=f"Lifecycle = {shown}" + ("" if keep else " (dibuang)"),
        rule_text=f"[Level event] {verb} lifecycle:transition ∈ {{{shown}}}.",
        df=sub, source_name=source_name,
        info={"removed_activities": removed_activities(df, sub)},
    )


# --- Filter level case ------------------------------------------------------------------
def filter_case_attribute_range(df: pd.DataFrame, attribute: str, low: float, high: float,
                                source_name: str = "Log asli") -> FilterResult:
    """Case dengan atribut numerik ``low <= nilai <= high`` (inklusif); semua event dipertahankan."""
    if attribute not in df.columns:
        raise ValueError(f"Atribut case '{attribute}' tidak ada di log.")
    per_case = df.groupby(df["case_id"].astype(str))[attribute].first()
    num = pd.to_numeric(per_case, errors="coerce")
    ids = num[(num >= low) & (num <= high)].index
    return FilterResult(
        name=f"{attribute} ∈ [{low:g}, {high:g}]",
        rule_text=(f"[Level case] Case dengan {attribute} antara {low:g} dan {high:g} "
                   f"(inklusif); semua event case dipertahankan."),
        df=_keep_cases(df, ids), source_name=source_name,
        info={"n_non_numeric": int(num.isna().sum())},
    )


def filter_case_contains(df: pd.DataFrame, activity: str, contains: bool = True,
                         source_name: str = "Log asli") -> FilterResult:
    act = resolve_activity(df, activity)
    ids = cases_with(df, act, contains)
    verb = "mengandung" if contains else "tidak mengandung"
    return FilterResult(
        name=f"Case {verb} {act}",
        rule_text=f"[Level case] Case yang {verb} '{act}'; semua event case dipertahankan.",
        df=_keep_cases(df, ids), source_name=source_name,
    )


def filter_start_end(df: pd.DataFrame, start: Optional[str], end: Optional[str],
                     source_name: str = "Log asli") -> FilterResult:
    """Case yang event pertamanya ``start`` dan/atau event terakhirnya ``end``."""
    ordered = df.sort_values(["case_id", "event_pos"], kind="stable")
    g = ordered.groupby(ordered["case_id"].astype(str), sort=False)["activity"]
    first, last = g.first().astype(str), g.last().astype(str)
    mask = pd.Series(True, index=first.index)
    parts = []
    if start:
        s = resolve_activity(df, start)
        mask &= first == s
        parts.append(f"dimulai dengan '{s}'")
    if end:
        e = resolve_activity(df, end)
        mask &= last == e
        parts.append(f"diakhiri dengan '{e}'")
    desc = " dan ".join(parts) or "tanpa syarat"
    return FilterResult(
        name="Case " + desc,
        rule_text=f"[Level case] Case yang {desc}; semua event case dipertahankan.",
        df=_keep_cases(df, mask[mask].index), source_name=source_name,
    )


def filter_case_start_time(df: pd.DataFrame, start, end,
                           source_name: str = "Log asli") -> FilterResult:
    """Case yang event PERTAMA-nya (zona waktu asli) di ``[start, end)``.

    ``info['n_cases_after_end']``: case hasil yang punya event pada/setelah ``end``.
    """
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    local = local_timestamps(df)
    cid = df["case_id"].astype(str)
    first = local.groupby(cid).min()
    last = local.groupby(cid).max()
    ids = first[(first >= start) & (first < end)].index
    after = sorted(c for c in ids if last[c] >= end)
    tz_note = ("zona waktu asli file" if TZ_OFFSET_COL in df.columns
               else "UTC, offset asli tidak tersedia")
    return FilterResult(
        name=f"Case mulai {start.date()} s.d. sebelum {end.date()}",
        rule_text=(f"[Level case] Case dengan timestamp event pertama ≥ {start} dan < {end} "
                   f"({tz_note}); semua event case dipertahankan."),
        df=_keep_cases(df, ids), source_name=source_name,
        info={"n_cases_after_end": len(after), "cases_after_end": after, "end": end},
    )


def filter_top_variants(df: pd.DataFrame, k: int = 5,
                        source_name: str = "Log asli") -> FilterResult:
    """Case yang termasuk ``k`` process variant dengan frekuensi tertinggi."""
    k = int(k)
    if df.empty:
        return FilterResult(
            name=f"Top {k} variant",
            rule_text=f"[Level case] Case yang termasuk {k} process variant dengan frekuensi tertinggi.",
            df=df.copy(), source_name=source_name,
            info={"variants": variant_table(df), "tie_note": ""},
        )
    var = case_variants(df)
    counts = var.value_counts()
    top = counts.head(k)
    ids = var[var.isin(top.index)].index
    table = pd.DataFrame({"rank": range(1, len(top) + 1), "n_cases": top.to_numpy(),
                          "pct": top.to_numpy() / len(var) * 100.0, "variant": top.index})
    note = ""
    if len(counts) > k and counts.iloc[k - 1] == counts.iloc[k]:
        note = (f"Perhatian: variant ke-{k} dan ke-{k + 1} sama frekuensinya "
                f"({counts.iloc[k]} case).")
    return FilterResult(
        name=f"Top {k} variant",
        rule_text=f"[Level case] Case yang termasuk {k} process variant dengan frekuensi tertinggi.",
        df=_keep_cases(df, ids), source_name=source_name,
        info={"variants": table, "tie_note": note},
    )


# --- Simpan -------------------------------------------------------------------------------
def write_xes(df: pd.DataFrame, path: str) -> int:
    """Tulis sublog (event apa adanya) ke XES via PM4Py; atribut case ikut ditulis."""
    import pm4py

    if df.empty:
        raise ValueError("Sublog kosong: tidak ada event untuk disimpan.")
    out = pd.DataFrame({
        "case:concept:name": df["case_id"].astype(str).to_numpy(),
        "concept:name": df["activity"].astype(str).to_numpy(),
    })
    out["time:timestamp"] = pd.to_datetime(df["timestamp"], utc=True).to_numpy()
    out["time:timestamp"] = pd.to_datetime(out["time:timestamp"], utc=True)
    if df["lifecycle"].notna().any():
        out["lifecycle:transition"] = df["lifecycle"].astype("object").map(
            lambda v: None if v is None or pd.isna(v) else str(v).upper()).to_numpy()
    if df["resource"].notna().any():
        res = df["resource"].astype("object")
        out["org:resource"] = res.where(res.notna(), None).to_numpy()
    for col in case_attribute_columns(df):
        out[col] = df[col].to_numpy()
    pm4py.write_xes(out, str(path), case_id_key="case:concept:name")
    return int(out["case:concept:name"].nunique())
