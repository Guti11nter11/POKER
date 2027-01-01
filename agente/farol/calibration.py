"""Calibración automática: Farol aprende solo dónde está cada cosa en la mesa.

Mientras se juega, cada lectura buena (cartas claras y rivales a la vista) propone un perfil y se junta
con lo que ya se sabía. Cuando está todo lo imprescindible, la persona ve las cajas sobre una captura
y da el visto bueno con un botón. Hasta entonces se lee como siempre, sin perfil.
"""

from __future__ import annotations

import io
import threading

import numpy as np
from PIL import Image, ImageDraw

from .vision.profile import Profile
from .vision.types import TableView

#: Seguridad de lectura mínima para aprender de una captura (la misma que pide el piloto para aconsejar).
GOOD = 0.8
#: Colores de cada clase de región en la captura de comprobación.
COLORS = {
    "cartas": (60, 220, 90),
    "texto": (255, 210, 40),
    "boton": (70, 150, 255),
    "repartidor": (200, 110, 255),
    "ignorar": (255, 70, 70),
    "estado": (255, 90, 90),
}


# Lecturas buenas tras las que se acepta la mesa aunque algún rival no se haya visto entero.
PATIENCE = 20
# Lecturas buenas seguidas, ya lista, tras las que la mesa se guarda sola.
SETTLE = 10


class Calibrator:
    """Junta las lecturas buenas en un perfil propuesto. Seguro entre hilos."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self.draft = Profile()
            self.reads = 0
            self.size: tuple[int, int] | None = None
            self.picture: np.ndarray | None = None
            self._best = -1
            self._ready_since: int | None = None

    def offer(self, img: np.ndarray, view: TableView) -> bool:
        """Aprende de una lectura si es buena. Devuelve si ha cambiado lo que falta."""
        if view.confidence < GOOD or len(view.hole) != 2 or not view.seats:
            return False
        height, width = img.shape[:2]
        with self._lock:
            if self.size != (width, height):
                # La zona de la mesa ha cambiado de tamaño: lo aprendido ya no vale.
                self.draft, self.reads, self.picture, self._best = Profile(), 0, None, -1
                self._ready_since = None
                self.size = (width, height)
            before = self.draft.missing()
            self.draft.merge(Profile.from_view(view, (width, height), img if view.my_turn else None))
            self.reads += 1
            # Para enseñar, la captura más completa: con mesa y en tu turno si puede ser.
            score = len(view.board) + 3 * view.my_turn + len(view.seats)
            if score > self._best:
                self.picture, self._best = img, score
            changed = self.draft.missing() != before
            if changed or not self.ready:
                self._ready_since = self.reads if self.ready else None
            return changed

    @property
    def settled(self) -> bool:
        """Lista desde hace `SETTLE` lecturas buenas sin que cambie lo que falta: se puede guardar sola."""
        return self._ready_since is not None and self.reads - self._ready_since >= SETTLE

    @property
    def ready(self) -> bool:
        if self.reads == 0 or self.draft.missing(every_seat=False):
            return False
        return self.reads >= PATIENCE or not self.draft.missing()

    def state(self, profile: Profile) -> dict:
        """Lo que la página enseña de la calibración."""
        if profile.confirmed:
            return {"confirmed": True, "ready": True, "missing": [], "reads": self.reads}
        with self._lock:
            return {"confirmed": False, "ready": self.ready, "missing": self.draft.missing(), "reads": self.reads}

    def proposal(self) -> Profile | None:
        """El perfil para guardar, si ya está completo."""
        with self._lock:
            if not self.ready:
                return None
            out = Profile.from_dict(self.draft.to_dict())
        # Un asiento del que no se sabe ni el nombre ni las fichas no sirve para leer: fuera.
        out.seats = [s for s in out.seats if s.name is not None or s.stack is not None] or out.seats
        out.tidy()
        out.confirmed = True
        return out

    def picture_with_boxes(self, profile: Profile | None = None, frame: np.ndarray | None = None) -> bytes | None:
        """La captura con las cajas del perfil encima, en JPEG. Sin perfil, las del propuesto."""
        with self._lock:
            img = frame if frame is not None else self.picture
            chosen = profile or self.draft
        if img is None:
            return None
        return draw_boxes(img, chosen)


def draw_boxes(img: np.ndarray, profile: Profile, side: int = 1280) -> bytes:
    pil = Image.fromarray(img).convert("RGB")
    size = pil.size
    draw = ImageDraw.Draw(pil)
    line = max(2, round(max(size) / 500))
    for kind, region in profile.watched():
        box = Profile.to_box(region, size)
        draw.rectangle((box.x, box.y, box.x + box.w, box.y + box.h), outline=COLORS[kind], width=line)
    pil.thumbnail((side, side))
    out = io.BytesIO()
    pil.save(out, "JPEG", quality=80)
    return out.getvalue()
