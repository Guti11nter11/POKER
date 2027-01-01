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
from .calibration import Calibrator, draw_boxes
from .link import Link, LinkError, clean_origin
from .pilot import Options, Pilot
from .screen import SourceError, android_devices, monitors, open_source
from .storage import JsonFile, Rivals, data_dir
from .timing import clock
from .vision.profile import Profile, SeatRegions
from .vision.table import profile_fits

DEFAULTS: dict[str, Any] = {
    "source": {"kind": "conexion", "page": None, "monitor": 1, "region": None, "serial": None},
    "blinds": None,
    "style": {"risk": 0, "bluffs": 0, "hands": 0, "friends": "normales"},
    #: Medir cuánto tarda cada fase (se guarda en registro/tiempos.jsonl).
    "timing": False,
    #: Cómo enseña la mesa las cantidades: «puntos» o «centimos» (céntimos y euros).
    "money": "puntos",
    #: En «centimos», qué son los números solos: en las fichas y en apuestas y bote.
    "stack_euros": True,
    "bet_euros": False,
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
        out["source"]["kind"] = source["kind"] if source.get("kind") in ("pantalla", "android") else "conexion"
        out["source"]["page"] = clean_origin(source.get("page"))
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
    out["timing"] = data.get("timing") is True
    out["money"] = "centimos" if data.get("money") == "centimos" else "puntos"
    out["stack_euros"] = data.get("stack_euros") is not False
    out["bet_euros"] = data.get("bet_euros") is True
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
        self.calibrator = Calibrator()
        self.rivals = Rivals(self.folder / "rivales.json")
        self._history = JsonFile(self.folder / "historial.json", {"hands": []})
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self.pilot: Pilot | Link | None = None
        self._tools: tuple[Any, Brain] | None = None
        self._brain: Brain | None = None

    # --- Lo que hay -------------------------------------------------------------------------------

    def status(self) -> dict:
        pilot = self.pilot
        return {
            "type": "estado",
            "running": pilot is not None,
            "settings": self.settings,
            "learned": bool(self.profile.buttons),
            "calibration": self._calibration_state(),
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
                    self.start()
                else:
                    self._apply(self.pilot)
        self.notify(self.status())

    def start(self) -> None:
        with self._lock:
            self.halt()
            pilot = self._make_pilot()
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

    def receive(self, data: Any) -> None:
        """Lo que cuenta la página de la partida."""
        pilot = self.pilot
        if not isinstance(pilot, Link):
            raise LinkError("Farol no está escuchando: pulsa «Ya estoy sentado» en su página.")
        pilot.receive(data)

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
                self._keep_old_profile()
                self.calibrator.reset()
                if self.pilot:
                    self._apply(self.pilot)
        self.notify(self.status())

    # --- Calibración ------------------------------------------------------------------------------

    def confirm_calibration(self) -> None:
        """La persona da por buenas las zonas aprendidas: se guardan y desde ya se lee con ellas."""
        with self._lock:
            proposal = self.calibrator.proposal()
            if proposal is None:
                missing = ", ".join(self.calibrator.state(self.profile)["missing"]) or "jugar alguna mano"
                raise SourceError(f"Todavía no está aprendida la mesa. Falta: {missing}.")
            proposal.save(self._profile_path)
            self.profile = proposal
        self._calibration_changed()
        self.notify(self.status())

    def improve_profile(self, places: dict[str, tuple], ignore: list[tuple] | None = None) -> None:
        """La mesa confirmada sigue aprendiendo sola: sitios que faltaban y zonas que se mueven solas.

        Solo se añade lo que no se sabía; lo que ya estaba (y lo que confirmó la persona) no se toca.
        """
        with self._lock:
            profile = self.profile
            if not profile.confirmed:
                return
            changed = False
            newcomers: dict[str, dict] = {}
            for key, region in places.items():
                parts = key.split(".")
                if parts[0] == "newseat":
                    newcomers.setdefault(parts[1], {})[parts[2]] = tuple(region)
                    continue
                holder = profile
                if parts[0] == "seats":
                    if int(parts[1]) >= len(profile.seats):
                        continue
                    holder = profile.seats[int(parts[1])]
                if getattr(holder, parts[-1], 0) is None:
                    setattr(holder, parts[-1], tuple(region))
                    changed = True
            for found in newcomers.values():
                # Alguien que se sentó después de aprender la mesa: se añade su asiento.
                profile.seats.append(SeatRegions(**found))
                changed = True
            changed |= profile.tidy()
            for region in ignore or []:
                if tuple(region) not in profile.ignore:
                    profile.ignore.append(tuple(region))
                    changed = True
            if changed:
                profile.save(self._profile_path)

    def table_changed(self) -> None:
        """La mesa aprendida ya no casa con lo que se ve: se guarda como anterior y se aprende otra vez sola."""
        with self._lock:
            if not self.profile.confirmed:
                return
            self._keep_old_profile()
            self.profile = Profile()
            self.calibrator.reset()
        self.notify(
            {
                "type": "error",
                "message": "La mesa ha cambiado (otra mesa, la ventana movida o gente en otros sitios): Farol la "
                "vuelve a aprender solo y mientras lee la pantalla entera. Si la de antes era mejor, usa «Volver "
                "a la mesa anterior».",
            }
        )
        self._calibration_changed()
        self.notify(self.status())

    def _keep_old_profile(self) -> None:
        """Antes de olvidar la mesa aprendida se guarda una copia en `mesa.anterior.json`: si la nueva sale peor,
        se vuelve a la de antes con «Volver a la mesa anterior». Solo se guarda la última."""
        if self._profile_path.exists():
            self._profile_path.replace(self._previous_profile)

    def restore_profile(self) -> None:
        """Vuelve a la mesa aprendida anterior. La de ahora, si la hay, pasa a ser la anterior: se puede deshacer."""
        with self._lock:
            old = self._previous_profile
            if not old.exists():
                raise SourceError("No hay ninguna mesa anterior guardada.")
            try:
                profile = Profile.load(old)
            except (OSError, ValueError, KeyError, TypeError) as e:
                raise SourceError("La mesa anterior está dañada: vuelve a calibrar.") from e
            profile.confirmed = True
            swap = old.with_name("mesa.cambio.json")
            if self._profile_path.exists():
                self._profile_path.replace(swap)
            old.replace(self._profile_path)
            if swap.exists():
                swap.replace(old)
            profile.save(self._profile_path)
            self.profile = profile
            self.calibrator.reset()
        self._calibration_changed()
        self.notify(self.status())

    def recalibrate(self) -> None:
        """Olvida las zonas y vuelve a aprenderlas desde cero."""
        with self._lock:
            self.calibrator.reset()
            if self.profile.confirmed:
                self.profile = Profile()
                self._keep_old_profile()
        self._calibration_changed()
        self.notify(self.status())

    def calibration_picture(self) -> bytes | None:
        """La captura con las cajas: las guardadas sobre lo que se ve ahora, o las que se están aprendiendo."""
        pilot = self.pilot
        if self.profile.confirmed:
            frame = getattr(pilot, "frame", None)
            return draw_boxes(frame, self.profile) if frame is not None else None
        return self.calibrator.picture_with_boxes()

    def _learn(self, img: np.ndarray, view: Any) -> None:
        if self.calibrator.offer(img, view):
            self._calibration_changed()
        if not self.profile.confirmed and self.calibrator.settled:
            # Ya sabe dónde está todo desde hace un rato: se guarda solo, sin esperar a «Está bien».
            # Si las cajas no caen en su sitio, «Volver a calibrar» lo olvida y vuelve a aprender.
            try:
                self.confirm_calibration()
            except SourceError:
                pass

    def _calibration_changed(self) -> None:
        self.notify({"type": "calibracion", "calibration": self._calibration_state()})

    def _calibration_state(self) -> dict:
        # `previous`: hay una mesa anterior guardada y la página puede ofrecer volver a ella.
        return {**self.calibrator.state(self.profile), "previous": self._previous_profile.exists()}

    @property
    def _previous_profile(self) -> Path:
        return self._profile_path.with_name("mesa.anterior.json")

    # --- Por dentro -------------------------------------------------------------------------------

    def _make_pilot(self) -> Pilot | Link:
        chosen = self.settings["source"]
        if chosen["kind"] == "conexion":
            if not chosen["page"]:
                raise SourceError("Escribe primero la dirección de la página donde jugáis.")
            return Link(self._load_brain(), self.rivals, Options(), self._changed, self._hand)
        source = open_source(chosen)
        reader, brain = self._load_tools()
        pilot = Pilot(source, _WithProfile(reader, self), brain, self.rivals, Options(), self._changed, self._hand)
        pilot.error_folder = self.folder
        return pilot

    def _load_brain(self) -> Brain:
        if self._brain is None:
            self._brain = Brain()
            self._brain.warm_up()
        return self._brain

    def _load_tools(self) -> tuple[Any, Brain]:
        if self._tools is None:
            # Se cargan al empezar: abrir la página no tiene por qué esperar a los modelos.
            from .vision.table import TableReader

            self._tools = TableReader(), self._load_brain()
            self._set_money()
        return self._tools

    def _set_money(self) -> None:
        if self._tools is not None and hasattr(self._tools[0], "set_money"):
            s = self.settings
            self._tools[0].set_money(s["money"], s["stack_euros"], s["bet_euros"])

    def _load_profile(self) -> Profile:
        try:
            return Profile.load(self._profile_path)
        except (OSError, ValueError, AttributeError, TypeError):
            return Profile()

    def _apply(self, pilot: Pilot | Link) -> None:
        o, s = pilot.options, self.settings
        o.blinds = tuple(s["blinds"]) if s["blinds"] else None
        o.style = dict(s["style"])
        self._set_money()
        if s["timing"]:
            clock.turn_on(self.folder / "registro" / "tiempos.jsonl")
        elif clock.enabled:
            clock.turn_off()
        if isinstance(pilot, Pilot):
            pilot.follower.fixed_blinds = o.blinds

    def _run(self, pilot: Pilot | Link) -> None:
        try:
            pilot.run()
        except Exception as e:
            # Un fallo que no se esperaba no puede dejar al usuario creyendo que Farol sigue mirando.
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
        hands.append([hand["result"], 0])
        del hands[:-HISTORY_LIMIT]
        self._history.save()
        self.notify({"type": "mano", "history": hands, "rivals": self.rivals.all()})


class _WithProfile:
    """El lector de mesas con el perfil que haya en cada momento."""

    def __init__(self, reader: Any, service: Service):
        self._reader, self._service = reader, service
        #: Mano (tus cartas) en la que ya se comprobó que la mesa aprendida sigue valiendo.
        self._checked: tuple[str, ...] | None = None

    @property
    def profile(self) -> Profile | None:
        """El perfil con el que se lee: solo si la persona lo ha confirmado."""
        profile = self._service.profile
        return profile if profile.confirmed else None

    def interpret(self, img: np.ndarray):
        profile = self.profile
        view = self._reader.interpret(img, profile)
        if profile is None:
            # Mientras no hay mesa confirmada, cada lectura buena enseña dónde está cada cosa.
            self._service._learn(img, view)
            return view
        whole = self._check_fit(img, view)
        if whole is not None:
            return whole
        if view.learned and view.confidence >= 0.8:
            self._service.improve_profile(view.learned)
        return view

    def _check_fit(self, img: np.ndarray, view: Any):
        """Seguro: una vez por mano se lee también la pantalla entera y se compara con lo leído por zonas. Si la
        mesa aprendida ya no casa (otra mesa, otra ventana), se deja de usar y se aprende otra vez sola. Devuelve
        la lectura entera si hay que quedarse con ella."""
        hand = tuple(view.hole)
        if len(hand) != 2 or hand == self._checked:
            return None
        self._checked = hand
        whole = self._reader.interpret(img, None)
        if profile_fits(view, whole):
            return None
        self._service.table_changed()
        self._service._learn(img, whole)
        return whole

    def ignore(self, regions: list[tuple]) -> None:
        """Zonas que cambian solas sin cambiar nada de lo que se lee (la barra del tiempo)."""
        self._service.improve_profile({}, regions)
