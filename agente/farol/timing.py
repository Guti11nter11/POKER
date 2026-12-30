"""Cronómetro de Farol: cuánto tarda cada fase, para saber dónde se pierde el tiempo.

Apagado no hace casi nada: `clock.phase(...)` devuelve siempre el mismo objeto vacío.
Encendido, cada vuelta del piloto se guarda como una línea en `registro/tiempos.jsonl`.
`resumen()` lo convierte en una tabla legible (media, mediana, p90 y máximo por fase).
"""

from __future__ import annotations

import contextlib
import json
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

#: Fases que se miden, con el nombre que se enseña en el resumen.
NAMES = {
    "captura": "captura de pantalla",
    "comparar": "comparar con la anterior",
    "interpretar": "lectura completa de la mesa",
    "cartas_global": "buscar cartas en toda la imagen",
    "texto_global": "buscar textos en toda la imagen",
    "texto_region": "leer textos de una región",
    "carta_region": "leer una carta de una región",
    "seguidor": "reconstruir la mano",
    "espera_confirmar": "esperar la segunda lectura",
    "motor": "cada llamada al motor",
    "provisional": "turno detectado → consejo provisional",
    "confirmado": "turno detectado → consejo confirmado",
}
#: Contadores que se suman por minuto.
COUNTS = {
    "lecturas": "lecturas completas",
    "lecturas_evitadas": "capturas distintas sin cambios en las regiones (no se releen)",
    "muestras": "simulaciones del motor",
}
#: Contadores que se enseñan en total: turnos propios y los que acabaron sin consejo, por el motivo.
TOTALS = {
    "turnos": "turnos tuyos",
    "sin_consejo": "turnos sin consejo confirmado",
    "sin_consejo_lectura": "  porque la lectura no era segura",
    "sin_consejo_duda": "  porque la mano reconstruida tenía dudas",
    "sin_consejo_no_cuadra": "  porque lo que se veía no cuadraba",
    "sin_consejo_seguidor": "  porque no se entendía la mano",
    "sin_consejo_pensando": "  porque aún se estaba pensando",
}
_EMPTY = contextlib.nullcontext()


class _Phase:
    __slots__ = ("clock", "name", "start")

    def __init__(self, clock: Clock, name: str):
        self.clock, self.name = clock, name

    def __enter__(self) -> None:
        self.start = time.perf_counter()

    def __exit__(self, *_: Any) -> None:
        self.clock.add(self.name, time.perf_counter() - self.start)


class Clock:
    """Un único cronómetro para todo el programa. Seguro entre hilos."""

    def __init__(self) -> None:
        self.enabled = False
        self.path: Path | None = None
        self._lock = threading.Lock()
        self._times: dict[str, list[float]] = defaultdict(list)
        self._counts: dict[str, float] = defaultdict(float)

    def turn_on(self, path: Path | None) -> None:
        self.path, self.enabled = path, True

    def turn_off(self) -> None:
        self.flush()
        self.enabled = False

    def phase(self, name: str):
        """`with clock.phase("captura"): ...` mide ese trozo."""
        return _Phase(self, name) if self.enabled else _EMPTY

    def add(self, name: str, seconds: float) -> None:
        if self.enabled:
            with self._lock:
                self._times[name].append(seconds)

    def count(self, name: str, amount: float = 1) -> None:
        if self.enabled:
            with self._lock:
                self._counts[name] += amount

    def take(self) -> dict:
        """Lo medido desde la última vez, y se vacía."""
        with self._lock:
            out = {"t": round(time.time(), 3), "fases": dict(self._times), "cuentas": dict(self._counts)}
            self._times, self._counts = defaultdict(list), defaultdict(float)
        return out

    def flush(self) -> None:
        """Escribe una línea con lo medido. Sin nada medido no escribe."""
        if not self.enabled or self.path is None:
            return
        line = self.take()
        if not line["fases"] and not line["cuentas"]:
            return
        line["fases"] = {k: [round(s, 5) for s in v] for k, v in line["fases"].items()}
        with contextlib.suppress(OSError):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(line) + "\n")


clock = Clock()


def _quantile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def summary(lines: list[dict]) -> dict:
    """Estadísticas de todas las líneas: por fase en segundos y contadores por minuto."""
    times: dict[str, list[float]] = defaultdict(list)
    counts: dict[str, float] = defaultdict(float)
    stamps = []
    for line in lines:
        stamps.append(line.get("t", 0))
        for k, v in line.get("fases", {}).items():
            times[k] += v
        for k, v in line.get("cuentas", {}).items():
            counts[k] += v
    minutes = max((max(stamps) - min(stamps)) / 60, 1 / 60) if stamps else 1
    phases = {
        k: {
            "veces": len(v),
            "media": sum(v) / len(v),
            "mediana": _quantile(v, 0.5),
            "p90": _quantile(v, 0.9),
            "max": max(v),
        }
        for k, v in times.items()
        if v
    }
    return {
        "minutos": minutes,
        "fases": phases,
        "por_minuto": {k: v / minutes for k, v in counts.items()},
        "totales": dict(counts),
    }


def report(lines: list[dict]) -> str:
    """El resumen en texto para la consola."""
    if not lines:
        return "Todavía no hay tiempos guardados. Activa «Medir tiempos» en Ajustes y juega un rato."
    s = summary(lines)
    out = [f"Tiempos de {s['minutos']:.1f} minutos (en milisegundos)", ""]
    out.append(f"{'fase':<40}{'veces':>7}{'media':>9}{'mediana':>9}{'p90':>9}{'máximo':>9}")
    order = [k for k in NAMES if k in s["fases"]] + [k for k in s["fases"] if k not in NAMES]
    for k in order:
        p = s["fases"][k]
        out.append(
            f"{NAMES.get(k, k):<40}{p['veces']:>7}"
            + "".join(f"{1000 * p[m]:>9.0f}" for m in ("media", "mediana", "p90", "max"))
        )
    out.append("")
    for k, label in COUNTS.items():
        out.append(f"{label} por minuto: {s['por_minuto'].get(k, 0):.0f}")
    out.append("")
    for k, label in TOTALS.items():
        if k in ("turnos", "sin_consejo") or s["totales"].get(k):
            out.append(f"{label}: {s['totales'].get(k, 0):.0f}")
    return "\n".join(out)


def load(path: Path) -> list[dict]:
    lines = []
    with contextlib.suppress(OSError):
        for raw in path.read_text(encoding="utf-8").splitlines():
            with contextlib.suppress(ValueError):
                lines.append(json.loads(raw))
    return lines
