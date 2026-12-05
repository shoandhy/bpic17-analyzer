"""Evaluasi kualitas model Petri net: F11 (Soundness) & F12 (4 Dimensi Kualitas).

Pemilik: Anggota D (feat/t2-d-evaluasi).

Seluruh pengukuran wajib memanggil fungsi bawaan PM4Py dengan parameter default:
    - Soundness     : ``pm4py.check_soundness(net, im, fm)``
    - Fitness       : ``pm4py.fitness_token_based_replay(log, net, im, fm)`` -> ``log_fitness``
    - Precision     : ``pm4py.precision_token_based_replay(log, net, im, fm)``
    - Generalization: ``pm4py.generalization_tbr(log, net, im, fm)``
    - Simplicity    : ``pm4py.simplicity_petri_net(net, im, fm)``

Aturan wajib (Instruksi Tahap 2):
    * Dilarang mengimpor GUI di modul ini.
    * Pada beberapa versi PM4Py, ``check_soundness`` mengembalikan tuple
      ``(bool, diagnostics)``. Status boolean HARUS dibaca dari elemen pertama,
      bukan mengevaluasi truthiness tuple.
    * Apabila suatu metrik gagal dihitung, kembalikan ``value=None`` (tampil ``N/A``)
      beserta pesan penyebabnya — JANGAN mengganti kegagalan dengan nilai ``0``.
"""

from __future__ import annotations

from dataclasses import dataclass
import multiprocessing
import pickle
from typing import Any, Callable, Optional

import pandas as pd

#: Batas waktu default (detik) untuk pemeriksaan soundness WOFLAN agar model kompleks
#: (seperti Inductive Miner pada Sepsis Log) tidak membuat aplikasi macet selamanya.
DEFAULT_SOUNDNESS_TIMEOUT: float = 15.0


@dataclass(frozen=True)
class SoundnessResult:
    """Hasil pemeriksaan correctness/soundness (F11)."""

    is_sound: Optional[bool]  # True -> Sound, False -> Not Sound, None -> N/A
    status: str  # "Sound" | "Not Sound" | "N/A"
    diagnostics: str = ""
    error: Optional[str] = None


@dataclass(frozen=True)
class MetricResult:
    """Hasil satu metrik kualitas model (F12)."""

    name: str
    value: Optional[float]  # None jika gagal -> tampil "N/A"
    error: Optional[str] = None

    @property
    def display_value(self) -> str:
        if self.value is None:
            return "N/A"
        return f"{self.value:.4f}"


@dataclass(frozen=True)
class ModelEvaluationResult:
    """Ringkasan lengkap F11 (soundness) + F12 (4 dimensi kualitas) untuk satu model."""

    model_name: str
    pm4py_version: str
    soundness: SoundnessResult
    fitness: MetricResult
    precision: MetricResult
    generalization: MetricResult
    simplicity: MetricResult

    def metrics(self) -> list[MetricResult]:
        return [self.fitness, self.precision, self.generalization, self.simplicity]


def to_pm4py_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Konversi DataFrame kanonik (``case_id``, ``activity``, ``timestamp``) ke kolom PM4Py.

    Tidak memodifikasi ``df`` asli. Jika kolom PM4Py sudah ada, langsung dipakai.
    """
    if {"case:concept:name", "concept:name", "time:timestamp"} <= set(df.columns):
        return df.copy()
    out = pd.DataFrame(
        {
            "case:concept:name": df["case_id"].astype(str),
            "concept:name": df["activity"].astype(str),
            "time:timestamp": df["timestamp"],
        }
    )
    if "lifecycle" in df.columns:
        out["lifecycle:transition"] = df["lifecycle"]
    if "resource" in df.columns:
        out["org:resource"] = df["resource"]
    return out


def _format_diagnostics(diag: Any) -> str:
    """Ringkas diagnostik WOFLAN agar mudah dibaca di GUI."""
    if diag is None:
        return ""
    if isinstance(diag, dict):
        for k, v in diag.items():
            if "diagnostic_messages" in str(k).lower() and isinstance(v, (list, tuple)):
                return "\n".join(str(item) for item in v)
    return str(diag)


def parse_soundness_output(raw: Any) -> SoundnessResult:
    """Parse keluaran ``pm4py.check_soundness(net, im, fm)`` secara aman.

    Menangani baik kembalian ``bool`` langsung maupun tuple ``(bool, diagnostics)``.
    """
    if isinstance(raw, tuple):
        if len(raw) == 0:
            return SoundnessResult(
                is_sound=None,
                status="N/A",
                error="check_soundness mengembalikan tuple kosong",
            )
        flag = raw[0]
        diag = raw[1] if len(raw) > 1 else ""
        if not isinstance(flag, bool):
            return SoundnessResult(
                is_sound=None,
                status="N/A",
                diagnostics=_format_diagnostics(diag),
                error=f"Nilai status soundness bukan boolean: {flag!r}",
            )
        return SoundnessResult(
            is_sound=flag,
            status="Sound" if flag else "Not Sound",
            diagnostics=_format_diagnostics(diag),
        )

    if isinstance(raw, bool):
        return SoundnessResult(
            is_sound=raw,
            status="Sound" if raw else "Not Sound",
            diagnostics="",
        )

    return SoundnessResult(
        is_sound=None,
        status="N/A",
        error=f"Format keluaran check_soundness tidak dikenali: {type(raw).__name__}",
    )


def _soundness_subprocess_entry(payload: bytes, conn: Any) -> None:
    """Jalankan ``pm4py.check_soundness`` di proses terpisah agar bisa dihentikan saat timeout."""
    try:
        import pm4py

        net, im, fm = pickle.loads(payload)
        raw = pm4py.check_soundness(net, im, fm)
        conn.send(("ok", parse_soundness_output(raw)))
    except Exception as exc:
        conn.send(
            (
                "ok",
                SoundnessResult(
                    is_sound=None,
                    status="N/A",
                    error=f"{type(exc).__name__}: {exc}",
                ),
            )
        )
    finally:
        conn.close()


def evaluate_soundness(
    net: Any, im: Any, fm: Any, timeout: Optional[float] = None
) -> SoundnessResult:
    """Jalankan F11: ``pm4py.check_soundness(net, im, fm)``.

    Jika ``timeout`` (detik) diberikan, pemeriksaan dijalankan pada subprocess terpisah agar
    state-space explosion pada model kompleks tidak membekukan aplikasi; melewati batas
    waktu mengembalikan ``status="N/A"`` beserta penyebabnya.
    """
    if timeout is not None and net is not None:
        try:
            payload = pickle.dumps((net, im, fm))
        except Exception:
            payload = None
        if payload is not None:
            ctx = multiprocessing.get_context("spawn")
            parent_conn, child_conn = ctx.Pipe(duplex=False)
            proc = ctx.Process(
                target=_soundness_subprocess_entry,
                args=(payload, child_conn),
                daemon=True,
            )
            proc.start()
            child_conn.close()
            try:
                if parent_conn.poll(timeout):
                    _, res = parent_conn.recv()
                    proc.join(timeout=2)
                    return res
                proc.terminate()
                proc.join(timeout=2)
                if proc.is_alive():
                    proc.kill()
                return SoundnessResult(
                    is_sound=None,
                    status="N/A",
                    error=(
                        f"Pemeriksaan soundness melewati batas waktu ({timeout:.0f} detik) "
                        "karena kompleksitas state-space Petri net terlalu besar."
                    ),
                )
            finally:
                parent_conn.close()

    try:
        import pm4py

        raw = pm4py.check_soundness(net, im, fm)
        return parse_soundness_output(raw)
    except Exception as exc:
        return SoundnessResult(
            is_sound=None,
            status="N/A",
            error=f"{type(exc).__name__}: {exc}",
        )


def evaluate_fitness(log: Any, net: Any, im: Any, fm: Any) -> MetricResult:
    """Jalankan F12 Fitness: ``pm4py.fitness_token_based_replay`` -> ``log_fitness``."""
    try:
        import pm4py

        res = pm4py.fitness_token_based_replay(log, net, im, fm)
        if isinstance(res, dict) and "log_fitness" in res:
            val = float(res["log_fitness"])
        else:
            val = float(res)
        return MetricResult(name="Fitness", value=val)
    except Exception as exc:
        return MetricResult(
            name="Fitness",
            value=None,
            error=f"{type(exc).__name__}: {exc}",
        )


def evaluate_precision(log: Any, net: Any, im: Any, fm: Any) -> MetricResult:
    """Jalankan F12 Precision: ``pm4py.precision_token_based_replay``."""
    try:
        import pm4py

        val = float(pm4py.precision_token_based_replay(log, net, im, fm))
        return MetricResult(name="Precision", value=val)
    except Exception as exc:
        return MetricResult(
            name="Precision",
            value=None,
            error=f"{type(exc).__name__}: {exc}",
        )


def evaluate_generalization(log: Any, net: Any, im: Any, fm: Any) -> MetricResult:
    """Jalankan F12 Generalization: ``pm4py.generalization_tbr``."""
    try:
        import pm4py

        val = float(pm4py.generalization_tbr(log, net, im, fm))
        return MetricResult(name="Generalization", value=val)
    except Exception as exc:
        return MetricResult(
            name="Generalization",
            value=None,
            error=f"{type(exc).__name__}: {exc}",
        )


def evaluate_simplicity(net: Any, im: Any, fm: Any) -> MetricResult:
    """Jalankan F12 Simplicity: ``pm4py.simplicity_petri_net``."""
    try:
        import pm4py

        val = float(pm4py.simplicity_petri_net(net, im, fm))
        return MetricResult(name="Simplicity", value=val)
    except Exception as exc:
        return MetricResult(
            name="Simplicity",
            value=None,
            error=f"{type(exc).__name__}: {exc}",
        )


def evaluate_model(
    df_or_log: Any,
    net: Any,
    im: Any,
    fm: Any,
    model_name: str = "",
    soundness_timeout: Optional[float] = DEFAULT_SOUNDNESS_TIMEOUT,
    progress: Optional[Callable[[int, str], None]] = None,
) -> ModelEvaluationResult:
    """Evaluasi lengkap F11 (Soundness) + F12 (4 dimensi kualitas) untuk satu Petri net."""
    import pm4py

    def _report(pct: int, msg: str) -> None:
        if progress is not None:
            progress(pct, msg)

    log = to_pm4py_dataframe(df_or_log) if isinstance(df_or_log, pd.DataFrame) else df_or_log

    _report(10, "Menghitung Simplicity…")
    simplicity = evaluate_simplicity(net, im, fm)

    _report(25, "Menghitung Fitness (token-based replay)…")
    fitness = evaluate_fitness(log, net, im, fm)

    _report(45, "Menghitung Generalization…")
    generalization = evaluate_generalization(log, net, im, fm)

    _report(60, "Menghitung Precision (token-based replay)…")
    precision = evaluate_precision(log, net, im, fm)

    _report(80, "Memeriksa Soundness (WOFLAN)…")
    soundness = evaluate_soundness(net, im, fm, timeout=soundness_timeout)

    _report(100, "Evaluasi selesai.")
    return ModelEvaluationResult(
        model_name=model_name,
        pm4py_version=str(getattr(pm4py, "__version__", "unknown")),
        soundness=soundness,
        fitness=fitness,
        precision=precision,
        generalization=generalization,
        simplicity=simplicity,
    )
