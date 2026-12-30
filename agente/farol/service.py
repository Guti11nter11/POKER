"""Une el piloto con la página: guarda los ajustes, arranca y para el hilo y reparte las novedades."""

from __future__ import annotations

import io
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .brain import Brain, BrainError
from .pilot import Options, Pilot
from .screen import SourceError, android_devices, monitors, open_source
from .storage import JsonFile, Rivals, data_dir
from .vision.profile import Profile

DEFAULTS: dict[str, Any] = {
    "source": {"kind": "pantalla", "monitor": 1, "region": None, "serial": None},
    "blinds": None,
    "style": {"risk": 0, "bluffs": 0, "hands": 0, "friends": "normales"},
    "margin": 1.5,
    "when_unsure": "avisar",
    "stop_loss": None,
    "max_hands": None,
}
HISTORY_LIMIT = 5000


def _number(value: Any, low: float, high: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        return None
    return float(value)


def _clean_style(data: Any) -> dict:
    """La manera de jugar: riesgo de -2 a 2, faroles y manos de -1 a 1, y cómo son los amigos."""
    out = dict(DEFAULTS["style"])
    if isinstance(data, dict):
        for key, top in (("risk", 2), ("bluffs", 1), ("hands", 1)):
            value = _number(data.get(key), -top, top)
            out[key] = int(value) if value is not None else 0
        if data.get("friends") in ("normales", "pagan", "serios", "locos"):
            out["friends"] = data["friends"]
    return out


def clean_settings(data: dict) -> dict:
    """Ajustes con valores posibles, venga lo que venga de la página o del disco."""
    out = {**DEFAULTS, "source": dict(DEFAULTS["source"])}
    source = data.get("source")
    if isinstance(source, dict):
        out["source"]["kind"] = "android" if source.get("kind") == "android" else "pantalla"
        out["source"]["monitor"] = int(_number(source.get("monitor"), 1, 16) or 1)
        out["source"]["serial"] = source["serial"] if isinstance(source.get("serial"), str) else None
        region = source.get("region")
        if isinstance(region, (list, tuple)) and len(region) == 4:
            values = [_number(v, 0, 1) for v in region]
            if None not in values and values[2] > 0.02 and values[3] > 0.02:
                out["source"]["region"] = values
    blinds = data.get("blinds")
    if isinstance(blinds, (list, tuple)) and len(blinds) == 2:
        small, big = (_number(v, 0.001, 1e12) for v in blinds)
        if small and big and small <= big:
            out["blinds"] = [small, big]
    out["style"] = _clean_style(data.get("style"))
    margin = _number(data.get("margin"), 0, 10)
    out["margin"] = DEFAULTS["margin"] if margin is None else margin
    out["when_unsure"] = "pasar" if data.get("when_unsure") == "pasar" else "avisar"
    out["stop_loss"] = _number(data.get("stop_loss"), 1, 1e6)
    hands = _number(data.get("max_hands"), 1, 1e6)
    out["max_hands"] = int(hands) if hands else None
    return out


def jpeg(img: np.ndarray, side: int = 1280) -> bytes:
    pil = Image.fromarray(img)
    pil.thumbnail((side, side))
    out = io.BytesIO()
    pil.save(out, "JPEG", quality=75)
    return out.getvalue()


class Service:
    """Todo lo que la página puede pedir. Sus métodos se llaman desde cualquier hilo."""

    def __init__(self, notify: Callable[[dict], None] = lambda message: None, folder: Path | None = None):
        self.notify = notify
        self.folder = folder or data_dir()
        self._settings = JsonFile(self.folder / "ajustes.json")
        self.settings = clean_settings(self._settings.data)
        self._profile_path = self.folder / "mesa.json"
        self.profile = self._load_profile()
        self.rivals = Rivals(self.folder / "rivales.json")
        self._history = JsonFile(self.folder / "historial.json", {"hands": []})
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self.pilot: Pilot | None = None
        self._tools: tuple[Any, Brain] | None = None

    # --- Lo que hay -------------------------------------------------------------------------------

    def status(self) -> dict:
        pilot = self.pilot
        return {
            "type": "estado",
            "running": pilot is not None,
            "settings": self.settings,
            "marks": {k: getattr(self.profile, k) for k in ("amount_field", "slider")},
            "learned": bool(self.profile.buttons),
            "rivals": self.rivals.all(),
            "history": self._history.data["hands"],
            "pilot": pilot.snapshot() if pilot else None,
        }

    def sources(self) -> dict:
        """Pantallas y móviles entre los que elegir."""
        out: dict[str, Any] = {"type": "fuentes", "monitors": [], "devices": [], "problem": None}
        try:
            out["monitors"] = monitors()
        except SourceError as e:
            out["problem"] = str(e)
        try:
            out["devices"] = android_devices()
        except SourceError as e:
            out["android_problem"] = str(e)
        return out

    def preview(self, source: dict) -> bytes:
        """Una foto de la pantalla entera o del móvil, para elegir la zona de la mesa."""
        chosen = clean_settings({"source": source})["source"]
        return jpeg(open_source({**chosen, "region": None}).grab(), 1920)

    def frame(self) -> bytes | None:
        pilot = self.pilot
        return jpeg(pilot.frame) if pilot and pilot.frame is not None else None

    # --- Órdenes ----------------------------------------------------------------------------------

    def change(self, data: dict) -> None:
        """Cambia los ajustes. Si el piloto está en marcha, se aplican sin perder la mano."""
        with self._lock:
            old = self.settings
            self.settings = clean_settings({**old, **data})
            self._settings.data = dict(self.settings)
            self._settings.save()
            if self.pilot:
                if self.settings["source"] != old["source"]:
                    self.start(self.pilot.options.play)
                else:
                    self._apply(self.pilot)
        self.notify(self.status())

    def mark(self, name: str, region: list | None) -> None:
        """Guarda dónde está la casilla o la barra de la apuesta, señaladas a mano."""
        if name not in ("amount_field", "slider"):
            return
        with self._lock:
            self.profile = Profile.from_dict({**self.profile.to_dict(), name: region})
            self.profile.save(self._profile_path)
            if self.pilot:
                self._apply(self.pilot)
        self.notify(self.status())

    def start(self, play: bool = False) -> None:
        with self._lock:
            self.halt()
            source = open_source(self.settings["source"])
            reader, brain = self._load_tools()
            options = Options(play=play)
            pilot = Pilot(source, _WithProfile(reader, self), brain, self.rivals, options, self._changed, self._hand)
            self._apply(pilot)
            self.pilot = pilot
            self._thread = threading.Thread(target=self._run, args=(pilot,), name="piloto", daemon=True)
            self._thread.start()
        self.notify(self.status())

    def halt(self) -> None:
        with self._lock:
            pilot, thread = self.pilot, self._thread
            self.pilot = self._thread = None
        if pilot:
            pilot.stop()
        if thread and thread is not threading.current_thread():
            thread.join(timeout=5)

    def stop(self) -> None:
        self.halt()
        self.notify(self.status())

    def play(self, on: bool) -> None:
        if self.pilot:
            self.pilot.set_play(on)

    def save_shot(self) -> str | None:
        """Guarda lo que se ve ahora mismo, para enseñárselo a quien ajuste la lectura."""
        pilot = self.pilot
        if not pilot or pilot.frame is None:
            return None
        folder = self.folder / "capturas"
        folder.mkdir(exist_ok=True)
        path = folder / time.strftime("mesa-%Y%m%d-%H%M%S.png")
        Image.fromarray(pilot.frame).save(path)
        return str(path)

    def forget(self, what: str) -> None:
        with self._lock:
            if what == "rivales":
                self.rivals.forget()
            elif what == "historial":
                self._history.data["hands"] = []
                self._history.save()
            elif what == "mesa":
                self.profile = Profile()
                self._profile_path.unlink(missing_ok=True)
                if self.pilot:
                    self._apply(self.pilot)
        self.notify(self.status())

    # --- Por dentro -------------------------------------------------------------------------------

    def _load_tools(self) -> tuple[Any, Brain]:
        if self._tools is None:
            # Se cargan al empezar: abrir la página no tiene por qué esperar a los modelos.
            from .vision.table import TableReader

            brain = Brain()
            brain.warm_up()
            self._tools = TableReader(), brain
        return self._tools

    def _load_profile(self) -> Profile:
        try:
            return Profile.load(self._profile_path)
        except (OSError, ValueError, AttributeError, TypeError):
            return Profile()

    def _apply(self, pilot: Pilot) -> None:
        o, s = pilot.options, self.settings
        o.blinds = tuple(s["blinds"]) if s["blinds"] else None
        o.style = dict(s["style"])
        o.margin, o.when_unsure = s["margin"], s["when_unsure"]
        o.stop_loss, o.max_hands = s["stop_loss"], s["max_hands"]
        o.amount_field, o.slider = self.profile.amount_field, self.profile.slider
        pilot.follower.fixed_blinds = o.blinds

    def _run(self, pilot: Pilot) -> None:
        try:
            pilot.run()
        except Exception as e:
            # Un fallo que no se esperaba no puede dejar al usuario creyendo que Farol sigue jugando.
            detail = str(e) if isinstance(e, BrainError) else f"{type(e).__name__}: {e}"
            if self.pilot is pilot:
                self.pilot = None
            self.notify({"type": "error", "message": f"El piloto se ha parado por un fallo ({detail})."})
            self.notify(self.status())
            raise

    def _changed(self, state: dict) -> None:
        self.notify({"type": "piloto", "pilot": state})

    def _hand(self, hand: dict) -> None:
        hands = self._history.data["hands"]
        hands.append([hand["result"], int(hand["played"])])
        del hands[:-HISTORY_LIMIT]
        self._history.save()
        self.notify({"type": "mano", "history": hands, "rivals": self.rivals.all()})


class _WithProfile:
    """El lector de mesas con el perfil que haya en cada momento."""

    def __init__(self, reader: Any, service: Service):
        self._reader, self._service = reader, service

    def interpret(self, img: np.ndarray):
        return self._reader.interpret(img, self._service.profile)
