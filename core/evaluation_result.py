"""Kontrak hasil Evaluasi Model (F11 Soundness & F12 4 Metrik) — KONTRAK BERSAMA Tahap 2.

Menyimpan status soundness (Sound / Not Sound / N/A + diagnostik) dan empat metrik
kualitas (Fitness, Precision, Generalization, Simplicity) dengan fallback N/A bila
gagal (tidak pernah diganti 0). Tanpa import GUI.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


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