"""Qué ha cambiado entre dos capturas, mirando solo lo que importa de una mesa calibrada.

La barra del tiempo de cada jugador se encoge sin parar: si cada cambio obligara a leer otra vez, se
leería la mesa varias veces por segundo sin que nada hubiera pasado. Aquí solo cuentan las regiones del
perfil, sin sus zonas a ignorar. Además se aprende como ruido lo que cambia en el nombre o en las fichas
de alguien sin que cambie lo que se lee allí.
"""

from __future__ import annotations

import math

import numpy as np

from .profile import Profile, Region
from .types import Box, TableView

#: Diferencia de color que no cuenta como cambio.
TOLERANCE = 12
#: Píxeles cambiados que no bastan para volver a leer una región.
FEW = 3
#: Veces que un píxel tiene que cambiar sin que cambie la lectura para tomarlo por ruido.
HITS = 2


class Watch:
    """Las regiones de un perfil sobre capturas de un tamaño, con el ruido aprendido."""

    def __init__(self, profile: Profile, size: tuple[int, int], before: Watch | None = None):
        """`before`: la vigilancia anterior de la misma mesa, para no olvidar lo ya aprendido."""
        self.profile, self.size = profile, size
        self.signature = _signature(profile)
        width, height = size
        self.noise = np.zeros((height, width), bool)
        self.hits = np.zeros((height, width), np.uint8)
        if before is not None and before.profile is profile and before.size == size:
            self.noise, self.hits = before.noise, before.hits
        for region in profile.ignore:
            self.noise[self._slice(Profile.to_box(region, size))] = True
        self.boxes: list[Box] = []
        self._index: dict[Region, int] = {}
        for kind, region in profile.watched():
            if kind != "ignorar":
                self._index.setdefault(region, len(self.boxes))
                self.boxes.append(Profile.to_box(region, size))
        # Quien no tiene sitio para su apuesta o sus cartas las tiene cerca de su placa: se vigila alrededor.
        for seat in profile.seats:
            if not seat.bet or not seat.cards:
                around = [Profile.to_box(r, size) for r in (seat.name, seat.stack, seat.cards) if r]
                if around:
                    self.boxes.append(_around(around))
        if not profile.hero_bet:
            around = [Profile.to_box(r, size) for r in (*profile.hole, profile.hero_stack) if r]
            if around:
                self.boxes.append(_around(around))
        #: Donde suele estar la barra del tiempo: el nombre y las fichas de cada uno.
        self.plates = [r for r in (profile.hero_stack, *(x for s in profile.seats for x in (s.name, s.stack))) if r]

    def fits(self, profile: Profile, img: np.ndarray) -> bool:
        """¿Sirve para esta captura? No si la mesa es otra, la ventana cambió o el perfil aprendió sitios."""
        same = profile is self.profile and (img.shape[1], img.shape[0]) == self.size
        return same and _signature(profile) == self.signature

    def _slice(self, box: Box) -> tuple[slice, slice]:
        width, height = self.size
        x0, y0 = max(0, box.x), max(0, box.y)
        return slice(y0, max(y0, min(height, box.y + box.h))), slice(x0, max(x0, min(width, box.x + box.w)))

    def changes(self, old: np.ndarray, new: np.ndarray) -> dict[int, np.ndarray]:
        """Regiones donde ha cambiado algo que no es ruido, con sus píxeles cambiados. Vacío: nada nuevo."""
        out = {}
        for i, box in enumerate(self.boxes):
            part = self._slice(box)
            diff = np.abs(old[part].astype(np.int16) - new[part].astype(np.int16))
            moved = (diff.max(-1) if diff.ndim == 3 else diff) > TOLERANCE
            moved &= ~self.noise[part]
            if np.count_nonzero(moved) > FEW:
                out[i] = moved
        return out

    def learn(self, changes: dict[int, np.ndarray], before: TableView, after: TableView) -> list[Region]:
        """Aprende como ruido lo que cambió en una placa sin cambiar lo leído allí. Devuelve las zonas nuevas.

        Nunca se aprende sobre la letra ni a su misma altura, así una cifra que crece hacia un lado se
        sigue viendo; y hace falta verlo dos veces. Las regiones vacías no enseñan nada: no se sabe dónde
        saldría la letra.
        """
        fresh: list[Region] = []
        for region in self.plates:
            i = self._index.get(region)
            was, now = before.seen.get(region), after.seen.get(region)
            if i not in changes or not was or not now or not now[0] or was[0] != now[0]:
                continue
            box, moved = self.boxes[i], changes[i].copy()
            for ink in (*was[1], *now[1]):
                margin = 0.35 * ink.h
                top, bottom = ink.y - box.y - margin, ink.y + ink.h - box.y + margin
                moved[max(0, math.floor(top)) : max(0, math.ceil(bottom))] = False
            if not moved.any():
                continue
            part = self._slice(box)
            hits = self.hits[part]
            hits[moved] = np.minimum(hits[moved], 254) + 1
            new = (hits >= HITS) & ~self.noise[part]
            if new.any():
                self.noise[part] |= new
                fresh += self._zones(new, part)
        return fresh

    def _zones(self, mask: np.ndarray, part: tuple[slice, slice]) -> list[Region]:
        """Franjas seguidas de ruido, como regiones del perfil."""
        rows = np.flatnonzero(mask.any(1))
        out: list[Region] = []
        start = prev = rows[0]
        for r in [*rows[1:], None]:
            if r is not None and r == prev + 1:
                prev = r
                continue
            cols = np.flatnonzero(mask[start : prev + 1].any(0))
            y0, x0 = part[0].start + start, part[1].start + cols[0]
            box = Box(int(x0), int(y0), int(cols[-1] - cols[0] + 1), int(prev - start + 1))
            out.append(Profile.to_region(box, self.size))
            if r is not None:
                start = prev = r
        return out


def _signature(profile: Profile) -> tuple:
    """Las regiones que se vigilan, sin las zonas a ignorar: si cambian, hay que volver a montarlo."""
    return tuple(r for kind, r in profile.watched() if kind != "ignorar")


def _around(boxes: list[Box]) -> Box:
    """Lo que rodea a un jugador: su placa y sus cartas, con mucho margen."""
    x0, y0 = min(b.x for b in boxes), min(b.y for b in boxes)
    x1, y1 = max(b.x + b.w for b in boxes), max(b.y + b.h for b in boxes)
    h = y1 - y0
    return Box(round(x0 - h), round(y0 - 1.5 * h), round(x1 - x0 + 2 * h), round(4 * h))
