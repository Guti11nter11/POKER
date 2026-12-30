"""Lo que Farol recuerda entre partidas: ajustes, cómo juega cada rival y resultados.

Todo son archivos JSON en la carpeta de datos del usuario. Nada sale del ordenador.
"""

from __future__ import annotations

import difflib
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any


def data_dir() -> Path:
    """Carpeta de datos. `FAROL_DATOS` permite elegir otra; si no, la habitual de cada sistema."""
    if chosen := os.environ.get("FAROL_DATOS"):
        base = Path(chosen)
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home())) / "Farol"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "Farol"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "farol"
    base.mkdir(parents=True, exist_ok=True)
    return base


class JsonFile:
    """Un diccionario guardado en disco. Escribe en un archivo aparte y lo cambia de golpe."""

    def __init__(self, path: Path, default: dict | None = None):
        self.path = path
        self._lock = threading.Lock()
        self.data: dict[str, Any] = dict(default or {})
        try:
            stored = json.loads(path.read_text("utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            # Un archivo dañado no debe impedir jugar: se aparta y se empieza de nuevo.
            path.replace(path.with_suffix(".danado.json"))
            return
        if isinstance(stored, dict):
            self.data.update(stored)

    def save(self) -> None:
        with self._lock:
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), "utf-8")
            temp.replace(self.path)


class Rivals:
    """Perfiles de los rivales por nombre. Lo leído en pantalla baila un poco, así que se casan por parecido."""

    def __init__(self, path: Path):
        self._file = JsonFile(path)

    def key(self, name: str) -> str:
        known = self._file.data
        clean = " ".join(name.split())
        if clean in known or not known:
            return clean
        close = difflib.get_close_matches(clean, known, n=1, cutoff=0.82) if len(clean) > 3 else []
        return close[0] if close else clean

    def profile(self, name: str) -> dict | None:
        return self._file.data.get(self.key(name), {}).get("profile")

    def update(self, name: str, profile: dict, label: str | None) -> None:
        self._file.data[self.key(name)] = {"profile": profile, "label": label}

    def all(self) -> list[dict]:
        return [{"name": k, **v} for k, v in self._file.data.items()]

    def forget(self) -> None:
        self._file.data.clear()
        self.save()

    def save(self) -> None:
        self._file.save()
