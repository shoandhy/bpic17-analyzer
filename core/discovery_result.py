"""Kontrak hasil Process Discovery (F09) — KONTRAK BERSAMA Tahap 2.

Menyimpan satu model Petri net (net, initial_marking, final_marking) beserta
metadata eksperimen. Tanpa import GUI.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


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
    log_label: str = ""

    @property
    def model_name(self) -> str:
        """Nama model untuk visualisasi dan evaluasi."""
        return f"{self.algorithm_label} — {self.log_label}" if self.log_label else self.algorithm_label

    def as_tuple(self) -> tuple[Any, Any, Any]:
        """Kembalikan ``(net, initial_marking, final_marking)``."""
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
        }