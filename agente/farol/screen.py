"""De dónde sale la imagen de la mesa y dónde se pulsa: esta pantalla o un móvil Android por cable.

Todas las fuentes hablan en píxeles de la imagen que devuelven, de modo que el piloto no tiene que
saber nada de monitores, escalas ni teléfonos.
"""

from __future__ import annotations

import io
import logging
import os
import subprocess
import sys
import threading
import time
from typing import Protocol

import numpy as np
from PIL import Image

log = logging.getLogger("farol")


class SourceError(Exception):
    """No se puede ver o tocar la mesa. El mensaje, en español, se enseña al usuario."""


class Source(Protocol):
    name: str

    def grab(self) -> np.ndarray:
        """Imagen actual, en RGB."""

    def click(self, x: float, y: float) -> None: ...

    def drag(self, start: tuple[float, float], end: tuple[float, float]) -> None: ...

    def type_text(self, x: float, y: float, text: str) -> None:
        """Sustituye lo que haya en la casilla que está en ese punto."""

    def user_active(self) -> bool:
        """La persona está usando el ratón ahora mismo: hay que dejarla."""

    def stop_requested(self) -> bool:
        """La persona ha hecho el gesto de parada."""


# --- Esta pantalla --------------------------------------------------------------------------------


def _prepare_windows() -> None:
    """Sin esto, con la pantalla al 125 % o al 150 % Windows da unas coordenadas que no son las reales."""
    if sys.platform == "win32":
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()


_prepare_windows()


def _capture():
    import mss

    # mss no admite usar el mismo objeto desde varios hilos: uno por hilo.
    local = _capture.local
    if not hasattr(local, "sct"):
        _ask_mac("CGPreflightScreenCaptureAccess", "CGRequestScreenCaptureAccess", "Grabación de pantalla")
        try:
            local.sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()
        except Exception as e:
            raise SourceError(_blind(e)) from e
    return local.sct


_capture.local = threading.local()


def _blind(error: Exception) -> str:
    log.warning("captura de pantalla: %s", error)
    if os.environ.get("WAYLAND_DISPLAY"):
        return "Este escritorio (Wayland) no deja ver la pantalla. Cierra la sesión y vuelve a entrar eligiendo «Xorg»."
    return "No puedo ver la pantalla de este ordenador."


def _ask_mac(check: str, request: str, section: str) -> None:
    """En Mac hay que dar permiso a mano; sin él, las capturas salen sin ventanas y los clics se pierden."""
    if sys.platform != "darwin":
        return
    try:
        import Quartz

        allowed = getattr(Quartz, check)() or getattr(Quartz, request)()
    except (ImportError, AttributeError):
        return
    if not allowed:
        raise SourceError(
            f"Falta un permiso del Mac: Ajustes del Sistema, Privacidad y seguridad, «{section}». "
            "Activa Terminal y vuelve a abrir Farol."
        )


def monitors() -> list[dict]:
    """Pantallas conectadas, con su tamaño y posición."""
    return [
        {"id": i, "x": m["left"], "y": m["top"], "width": m["width"], "height": m["height"]}
        for i, m in enumerate(_capture().monitors)
        if i > 0
    ]


class Screen:
    """Una pantalla de este ordenador, o un trozo de ella. Las medidas de `region` van en 0..1."""

    #: Llevar el ratón a la esquina superior izquierda para todo.
    CORNER = 4

    def __init__(self, monitor: int = 1, region: tuple[float, float, float, float] | None = None):
        found = {m["id"]: m for m in monitors()}
        if monitor not in found:
            raise SourceError("Esa pantalla ya no está conectada.")
        m = found[monitor]
        x, y, w, h = region or (0, 0, 1, 1)
        self._area = {
            "left": round(m["x"] + x * m["width"]),
            "top": round(m["y"] + y * m["height"]),
            "width": max(80, round(w * m["width"])),
            "height": max(80, round(h * m["height"])),
        }
        self.name = "Esta pantalla" if len(found) == 1 else f"Pantalla {monitor}"
        self._scale = 1.0
        self._mouse = None
        self._last_position: tuple[int, int] | None = None
        self._moved_at = 0.0

    def grab(self) -> np.ndarray:
        try:
            shot = _capture().grab(self._area)
        except SourceError:
            raise
        except Exception as e:
            raise SourceError(_blind(e)) from e
        # En las pantallas Retina la imagen trae más píxeles que la zona pedida.
        self._scale = shot.width / self._area["width"]
        return np.frombuffer(shot.rgb, np.uint8).reshape(shot.height, shot.width, 3)

    def _controller(self):
        if self._mouse is None:
            _ask_mac("CGPreflightPostEventAccess", "CGRequestPostEventAccess", "Accesibilidad")
            try:
                from pynput import mouse
            except Exception as e:
                log.warning("ratón: %s", e)
                raise SourceError("No puedo mover el ratón en este ordenador.") from e
            self._buttons, self._mouse = mouse.Button, mouse.Controller()
        return self._mouse

    def _to_screen(self, x: float, y: float) -> tuple[int, int]:
        return round(self._area["left"] + x / self._scale), round(self._area["top"] + y / self._scale)

    def click(self, x: float, y: float) -> None:
        self.drag((x, y), (x, y))

    def drag(self, start: tuple[float, float], end: tuple[float, float]) -> None:
        mouse = self._controller()
        back = mouse.position
        mouse.position = self._to_screen(*start)
        time.sleep(0.06)
        mouse.press(self._buttons.left)
        if start != end:
            for k in range(1, 11):
                mouse.position = self._to_screen(*(a + (b - a) * k / 10 for a, b in zip(start, end)))
                time.sleep(0.02)
        time.sleep(0.06)
        mouse.release(self._buttons.left)
        time.sleep(0.06)
        # Se devuelve el ratón adonde estaba para no estorbar.
        mouse.position = back
        self._last_position = tuple(mouse.position)

    def type_text(self, x: float, y: float, text: str) -> None:
        from pynput import keyboard

        self.click(x, y)
        keys = keyboard.Controller()
        time.sleep(0.1)
        with keys.pressed(keyboard.Key.cmd if sys.platform == "darwin" else keyboard.Key.ctrl):
            keys.tap("a")
        keys.type(text)
        time.sleep(0.1)

    def user_active(self) -> bool:
        now = tuple(self._controller().position)
        if self._last_position is not None and now != self._last_position:
            self._moved_at = time.monotonic()
        self._last_position = now
        return time.monotonic() - self._moved_at < 0.8 if self._moved_at else False

    def stop_requested(self) -> bool:
        x, y = self._controller().position
        first = _capture().monitors[1]
        return abs(x - first["left"]) <= self.CORNER and abs(y - first["top"]) <= self.CORNER


# --- Móvil Android --------------------------------------------------------------------------------


def _adb_path() -> str:
    try:
        import adbutils

        return adbutils.adb_path()
    except Exception:
        return "adb"


def _adb(*args: str, timeout: float = 15) -> bytes:
    # En Windows, sin esto parpadea una consola negra en cada captura.
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    try:
        done = subprocess.run([_adb_path(), *args], capture_output=True, timeout=timeout, check=False, **flags)
    except FileNotFoundError as e:
        raise SourceError("Falta el programa que habla con el móvil: ejecuta «pip install adbutils».") from e
    except subprocess.TimeoutExpired as e:
        raise SourceError("El móvil no responde. Desbloquéalo y comprueba el cable.") from e
    if done.returncode:
        raise SourceError(_explain(done.stderr.decode(errors="replace")))
    return done.stdout


def _explain(error: str) -> str:
    if "unauthorized" in error:
        return "Mira el móvil: tiene que pedirte permiso para la depuración USB. Acéptalo."
    if "not found" in error or "no devices" in error or "offline" in error:
        return "No encuentro el móvil. Conéctalo por cable y activa la depuración USB."
    return f"El móvil ha dado un error: {error.strip().splitlines()[-1] if error.strip() else 'desconocido'}"


def android_devices() -> list[dict]:
    """Móviles conectados. `ready` es falso si aún no han dado permiso."""
    out = []
    for line in _adb("devices", "-l").decode(errors="replace").splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2:
            model = next(
                (p.removeprefix("model:").replace("_", " ") for p in parts if p.startswith("model:")), parts[0]
            )
            out.append({"serial": parts[0], "name": model, "ready": parts[1] == "device"})
    return out


class Android:
    """Un móvil o tableta Android conectado por cable, con la depuración USB activada."""

    def __init__(self, serial: str | None = None):
        ready = [d for d in android_devices() if d["ready"] and serial in (None, d["serial"])]
        if not ready:
            raise SourceError("No encuentro el móvil. Conéctalo por cable y activa la depuración USB.")
        self._serial, self.name = ready[0]["serial"], ready[0]["name"]

    def _shell(self, *args: object) -> None:
        _adb("-s", self._serial, "shell", *map(str, args))

    def grab(self) -> np.ndarray:
        png = _adb("-s", self._serial, "exec-out", "screencap", "-p")
        try:
            return np.asarray(Image.open(io.BytesIO(png)).convert("RGB"))
        except OSError as e:
            raise SourceError("El móvil no me deja ver la pantalla: desbloquéalo.") from e

    def click(self, x: float, y: float) -> None:
        self._shell("input", "tap", round(x), round(y))

    def drag(self, start: tuple[float, float], end: tuple[float, float]) -> None:
        self._shell("input", "swipe", *(round(v) for v in (*start, *end)), 300)

    def type_text(self, x: float, y: float, text: str) -> None:
        self.click(x, y)
        time.sleep(0.4)
        # No hay «seleccionar todo»: se va al final y se borra hacia atrás.
        self._shell("input", "keyevent", "KEYCODE_MOVE_END", *["KEYCODE_DEL"] * 12)
        self._shell("input", "text", "".join(c for c in text if c.isdigit() or c in ".,"))

    def user_active(self) -> bool:
        return False

    def stop_requested(self) -> bool:
        return False


def open_source(settings: dict) -> Source:
    """Crea la fuente que dicen los ajustes: `{"kind": "pantalla"|"android", ...}`."""
    if settings.get("kind") == "android":
        return Android(settings.get("serial"))
    region = settings.get("region")
    return Screen(int(settings.get("monitor", 1)), tuple(region) if region else None)
