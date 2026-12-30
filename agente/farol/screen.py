"""De dónde sale la imagen de la mesa: esta pantalla o un móvil Android por cable.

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
from typing import Protocol

import numpy as np
from PIL import Image

log = logging.getLogger("farol")


class SourceError(Exception):
    """No se puede ver la mesa. El mensaje, en español, se enseña al usuario."""


class Source(Protocol):
    name: str

    def grab(self) -> np.ndarray:
        """Imagen actual, en RGB."""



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

    def grab(self) -> np.ndarray:
        try:
            shot = _capture().grab(self._area)
        except SourceError:
            raise
        except Exception as e:
            raise SourceError(_blind(e)) from e
        return np.frombuffer(shot.rgb, np.uint8).reshape(shot.height, shot.width, 3)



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

    def grab(self) -> np.ndarray:
        png = _adb("-s", self._serial, "exec-out", "screencap", "-p")
        try:
            return np.asarray(Image.open(io.BytesIO(png)).convert("RGB"))
        except OSError as e:
            raise SourceError("El móvil no me deja ver la pantalla: desbloquéalo.") from e



def open_source(settings: dict) -> Source:
    """Crea la fuente que dicen los ajustes: `{"kind": "pantalla"|"android", ...}`."""
    if settings.get("kind") == "android":
        return Android(settings.get("serial"))
    region = settings.get("region")
    return Screen(int(settings.get("monitor", 1)), tuple(region) if region else None)
