"""Puente con el cerebro: el mismo WebAssembly que usa la página web, ejecutado desde Python.

Todo se pide con `Brain.call(op, ...)`, que cruza JSON con el motor (ver `motor/farol-core/src/api.rs`).
"""

from __future__ import annotations

import json
import secrets
import threading
from pathlib import Path
from typing import Any

import wasmtime

MODELS = Path(__file__).parent / "modelos"


class BrainError(Exception):
    """El motor ha rechazado la petición; el mensaje está en español y se puede enseñar."""


class Brain:
    """Una instancia del motor. Se puede compartir entre hilos: atiende las peticiones de una en una."""

    def __init__(self, wasm: Path = MODELS / "farol.wasm", plan: Path = MODELS / "plan.bin"):
        for f in (wasm, plan):
            if not f.exists():
                raise BrainError(f"falta el archivo {f.name}; vuelve a descargar Farol")
        self._engine = wasmtime.Engine()
        self._module = wasmtime.Module.from_file(self._engine, str(wasm))
        self._plan = plan.read_bytes()
        self._lock = threading.Lock()
        self._start()

    def _start(self) -> None:
        self._store = wasmtime.Store(self._engine)
        exports = wasmtime.Instance(self._store, self._module, []).exports(self._store)
        self._mem = exports["memory"]
        self._fn = {k: exports[k] for k in ("alloc", "dealloc", "load_plan", "call")}
        at = self._write(self._plan)
        ok = self._fn["load_plan"](self._store, at, len(self._plan))
        self._fn["dealloc"](self._store, at, len(self._plan))
        if not ok:
            raise BrainError("la estrategia (plan.bin) está dañada o es de otra versión")

    def _write(self, data: bytes) -> int:
        at = self._fn["alloc"](self._store, len(data))
        self._mem.write(self._store, data, at)
        return at

    def call(self, op: str, **request: Any) -> Any:
        data = json.dumps({"op": op, **request}).encode()
        with self._lock:
            try:
                at = self._write(data)
                out = self._fn["call"](self._store, at, len(data))
                self._fn["dealloc"](self._store, at, len(data))
                size = int.from_bytes(self._mem.read(self._store, out, out + 4), "little")
                answer = bytes(self._mem.read(self._store, out + 4, out + 4 + size))
                self._fn["dealloc"](self._store, out, size + 4)
            except (wasmtime.Trap, wasmtime.WasmtimeError) as e:
                # Tras un fallo interno la memoria del motor no es de fiar: se empieza de cero.
                self._start()
                raise BrainError(f"fallo interno del motor en «{op}»") from e
        result = json.loads(answer)
        if "error" in result:
            raise BrainError(result["error"])
        return result["ok"]

    def view(self, hand: dict) -> dict:
        return self.call("view", hand=hand)

    def think(
        self,
        hand: dict,
        samples: int = 20_000,
        more: bool = False,
        ranges: bool = False,
        raises: list[float] | None = None,
        style: dict | None = None,
        prizes: dict | None = None,
    ) -> dict:
        """Simula la mano y dice qué hacer, o cómo va si es el turno de otro.

        Con `more` sigue sumando simulaciones a la última situación pensada, si es la misma.
        `raises` limita las subidas a esas cantidades; `None` deja elegir cualquiera. `style` es la manera
        de jugar de los ajustes (`risk`, `bluffs`, `hands` y `friends`); sin ella, la estándar. `prizes`
        (`left` y `paid`) hace que en torneo las fichas se cuenten en premio.
        """
        opts = {"samples": samples, "seed": random_seed(), "ranges": ranges, "raises": raises, "more": more}
        if style:
            opts["style"] = {k: style[k] for k in ("risk", "bluffs", "hands")}
            opts["friends"] = style["friends"]
        if prizes:
            opts["prizes"] = {"left": int(prizes["left"]), "paid": int(prizes["paid"])}
        return self.call("think", hand=hand, opts=opts)

    def warm_up(self) -> None:
        """Prepara lo que el motor calcula una sola vez, para que la primera jugada no espere."""
        players = [{"name": "", "stack": 200, "cards": ["As", "Kd"]}, {"name": "", "stack": 200}]
        self.think({"players": players, "button": 0, "sb": 1, "bb": 2, "hero": 0, "board": [], "actions": []}, 100)

    def deal(self, players: int) -> dict:
        return self.call("deal", players=players, seed=random_seed())


def random_seed() -> int:
    """Azar del sistema operativo: nadie puede prever las cartas ni las decisiones."""
    return secrets.randbits(52)
