"""Dónde está cada cosa en la app que se usa.

Todo se guarda en proporción a la ventana (de 0 a 1), así el perfil sigue valiendo si la ventana
cambia de tamaño. Ninguna región es obligatoria: lo que falte se busca solo.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .types import Box, TableView

if TYPE_CHECKING:
    import numpy as np

#: Versión del formato de `mesa.json`. La 1 no tenía zonas a ignorar ni confirmación.
VERSION = 3
#: Región relativa: x, y, ancho, alto.
Region = tuple[float, float, float, float]


def away_region(name: Region | None) -> Region | None:
    """Zona de estado encima del nombre: ahí aparece «Salió de la mesa» en esta app.

    Se deriva de la región ya calibrada para que los perfiles antiguos también puedan detectar
    el aviso, sin obligar a recalibrar ni fijar coordenadas de pantalla.
    """
    if name is None:
        return None
    x, y, w, h = name
    left, top = max(0.0, x - 0.45 * w), max(0.0, y - 5.5 * h)
    right, bottom = min(1.0, x + 1.45 * w), min(1.0, y + 0.35 * h)
    return (left, top, max(0.0, right - left), max(0.0, bottom - top))


@dataclass
class SeatRegions:
    """Lo que se mira de cada rival."""

    name: Region | None = None
    stack: Region | None = None
    bet: Region | None = None
    cards: Region | None = None
    dealer: Region | None = None
    #: Cartel de estado encima de la placa (p. ej. «Salió de la mesa»).
    away: Region | None = None


@dataclass
class Profile:
    """Regiones fijas de una mesa. Se propone solo con `from_view` y el usuario lo retoca."""

    name: str = ""
    hole: list[Region] = field(default_factory=list)
    board: list[Region] = field(default_factory=list)
    pot: Region | None = None
    hero_stack: Region | None = None
    hero_bet: Region | None = None
    hero_dealer: Region | None = None
    #: Botones por acción (fold, check, call, bet, raise, allin).
    buttons: dict[str, Region] = field(default_factory=dict)
    #: Colores de cada botón encendido (letra y fondo), para no confundirlo con uno apagado.
    look: dict[str, list[int]] = field(default_factory=dict)
    #: Casilla donde se escribe la apuesta y barra para arrastrarla. Las marca el usuario.
    amount_field: Region | None = None
    slider: Region | None = None
    #: Rivales en el sentido de las agujas del reloj, desde la izquierda del héroe.
    seats: list[SeatRegions] = field(default_factory=list)
    #: Zonas que se mueven solas (barras de tiempo, animaciones, avatares, chat): un cambio ahí no
    #: obliga a volver a leer. Pueden estar pegadas o dentro de la zona de un asiento.
    ignore: list[Region] = field(default_factory=list)
    #: Si la persona ha dado el visto bueno. Solo un perfil confirmado se usa para leer.
    confirmed: bool = False
    version: int = VERSION

    # --- qué falta

    def missing(self, every_seat: bool = True) -> list[str]:
        """Lo imprescindible que todavía no se sabe dónde está, dicho en llano. Vacía si está completo.

        Con `every_seat=False` no se exige el nombre y las fichas de cada rival: basta con que haya rivales.
        Un asiento tapado o que nunca se ve entero no debe impedir usar la mesa."""
        out = []
        if len(self.hole) != 2:
            out.append("tus dos cartas")
        if len(self.board) != 5:
            out.append("las cartas de la mesa (hace falta ver el flop)")
        if self.pot is None:
            out.append("el bote")
        if self.hero_stack is None:
            out.append("tus fichas")
        if not self.buttons:
            out.append("los botones de jugar")
        if not self.seats:
            out.append("los rivales")
        for i, seat in enumerate(self.seats if every_seat else [], 1):
            if seat.name is None or seat.stack is None:
                out.append(f"el nombre o las fichas del rival {i}")
        return out

    def merge(self, other: Profile) -> None:
        """Completa lo que falta con lo que trae otra propuesta. Lo que ya se sabe no se toca."""
        if len(self.hole) != 2 and len(other.hole) == 2:
            self.hole = list(other.hole)
        if len(self.board) != 5 and len(other.board) == 5:
            self.board = list(other.board)
        for key in ("pot", "hero_stack", "hero_bet", "hero_dealer", "amount_field", "slider"):
            if getattr(self, key) is None:
                setattr(self, key, getattr(other, key))
        for key, region in other.buttons.items():
            self.buttons.setdefault(key, region)
        for key, colors in other.look.items():
            self.look.setdefault(key, colors)
        old = self.seats
        if len(other.seats) > len(old):
            # Se ven más rivales que antes: manda la lectura nueva, sin perder lo que ya se sabía de cada uno.
            self.seats, old = [SeatRegions(**asdict(s)) for s in other.seats], old
            pairs = [(s, _same_seat(s, old)) for s in self.seats]
        else:
            pairs = [(s, _same_seat(s, other.seats)) for s in self.seats]
        for seat, twin in pairs:
            if twin is not None:
                for f in fields(SeatRegions):
                    if getattr(seat, f.name) is None:
                        setattr(seat, f.name, getattr(twin, f.name))
        for region in other.ignore:
            if region not in self.ignore:
                self.ignore.append(region)

    def watched(self) -> list[tuple[str, Region]]:
        """Todas las regiones, con su clase: cartas, texto, botón, repartidor o ignorar."""
        out = [("cartas", r) for r in (*self.hole, *self.board)]
        out += [("texto", r) for r in (self.pot, self.hero_stack, self.hero_bet) if r]
        out += [("repartidor", self.hero_dealer)] if self.hero_dealer else []
        out += [("boton", r) for r in self.buttons.values()]
        for seat in self.seats:
            out += [("texto", r) for r in (seat.name, seat.stack, seat.bet) if r]
            out += [("cartas", seat.cards)] if seat.cards else []
            out += [("repartidor", seat.dealer)] if seat.dealer else []
            state = seat.away or away_region(seat.name)
            if state:
                out.append(("estado", state))
        out += [("ignorar", r) for r in self.ignore]
        return out

    # --- medidas

    @staticmethod
    def to_box(region: Region, size: tuple[int, int]) -> Box:
        """De proporciones a píxeles de una imagen (ancho, alto)."""
        width, height = size
        x, y, w, h = region
        return Box(round(x * width), round(y * height), max(1, round(w * width)), max(1, round(h * height)))

    @staticmethod
    def to_region(box: Box, size: tuple[int, int], margin: float = 0.0) -> Region:
        """De píxeles a proporciones, con un margen opcional en fracción del alto de la caja."""
        width, height = size
        m = margin * box.h
        x0, y0 = max(0.0, box.x - m), max(0.0, box.y - m)
        x1, y1 = min(float(width), box.x + box.w + m), min(float(height), box.y + box.h + m)
        return tuple(round(v, 5) for v in (x0 / width, y0 / height, (x1 - x0) / width, (y1 - y0) / height))

    # --- propuesta automática

    @classmethod
    def from_view(cls, view: TableView, size: tuple[int, int], img: np.ndarray | None = None) -> Profile:
        """Propone un perfil a partir de una buena lectura automática.

        Lo mejor es una captura en tu turno. Con la imagen se guarda además el color de los botones
        encendidos, que es la forma más segura de saber cuándo te toca.
        """

        def one(key: str, margin: float) -> Region | None:
            boxes = view.regions.get(key)
            return cls.to_region(boxes[0], size, margin) if boxes else None

        profile = cls(
            hole=[cls.to_region(b, size) for b in view.regions.get("hole", [])] if len(view.hole) == 2 else [],
            board=[cls.to_region(b, size) for b in _five_slots(view.regions.get("board", []))],
            pot=one("pot", 0.4),
            hero_stack=one("hero_stack", 0.4),
            hero_bet=one("hero_bet", 0.5),
            hero_dealer=one("hero_dealer", 0.2),
            buttons={k: cls.to_region(b.box, size, 0.3) for k, b in view.buttons.items()},
        )
        for seat in view.seats:
            margins = {"name": 0.3, "stack": 0.4, "bet": 0.5, "cards": 0.05, "dealer": 0.2, "away": 0.1}
            profile.seats.append(
                SeatRegions(**{k: cls.to_region(b, size, margins[k]) for k, b in seat.regions.items() if k in margins})
            )
        if img is not None:
            from .table import look

            profile.look = {k: look(img, b.box) for k, b in view.buttons.items()}
        return profile

    # --- disco

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Profile:
        """Acepta archivos de otras versiones: lo que no conoce lo ignora y lo mal escrito también."""

        def region(v: Any) -> Region | None:
            if not isinstance(v, (list, tuple)) or len(v) != 4:
                return None
            if not all(isinstance(k, (int, float)) and -0.01 <= k <= 1.01 for k in v) or v[2] <= 0 or v[3] <= 0:
                return None
            return tuple(float(k) for k in v)

        def several(v: Any) -> list[Region]:
            return [r for r in map(region, v if isinstance(v, list) else []) if r]

        def table(v: Any) -> dict[str, Any]:
            return v if isinstance(v, dict) else {}

        singles = ("pot", "hero_stack", "hero_bet", "hero_dealer", "amount_field", "slider")
        version = data.get("version")
        # Un mesa.json de la versión 1 lo había preparado alguien a mano: se sigue usando como antes.
        confirmed = data.get("confirmed") is True if isinstance(version, int) and version >= 2 else bool(data)
        return cls(
            ignore=several(data.get("ignore")),
            confirmed=confirmed,
            name=str(data.get("name", "")),
            hole=several(data.get("hole"))[:2],
            board=several(data.get("board"))[:5],
            buttons={str(k): r for k, v in table(data.get("buttons")).items() if (r := region(v))},
            look={
                str(k): [int(c) for c in v]
                for k, v in table(data.get("look")).items()
                if isinstance(v, list) and len(v) == 6 and all(isinstance(c, (int, float)) for c in v)
            },
            seats=[
                SeatRegions(**{f.name: region(s.get(f.name)) for f in fields(SeatRegions)})
                for s in data.get("seats") or []
                if isinstance(s, dict)
            ],
            **{k: region(data.get(k)) for k in singles},
        )

    def save(self, path: Path | str) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=1), "utf-8")

    @classmethod
    def load(cls, path: Path | str) -> Profile:
        profile = cls.from_dict(json.loads(Path(path).read_text("utf-8")))
        profile.tidy()
        return profile

    def tidy(self) -> bool:
        """Quita rivales que no existen: dos asientos en el mismo sitio, o uno sin nombre cuando los demás lo
        tienen (en esa mesa todo jugador enseña su nombre). Devuelve si ha quitado alguno."""
        kept: list[SeatRegions] = []
        named = any(s.name for s in self.seats)
        for seat in self.seats:
            if named and seat.name is None:
                continue
            if any(_overlap(a, b) > 0.3 for other in kept for a, b in ((seat.name, other.name), (seat.stack, other.stack))):
                continue
            kept.append(seat)
        changed = len(kept) != len(self.seats)
        self.seats = kept
        return changed


def _overlap(a: Region | None, b: Region | None) -> float:
    """Qué parte de la menor de dos regiones cae dentro de la otra (0 si falta alguna)."""
    if a is None or b is None:
        return 0.0
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    return w * h / min(a[2] * a[3], b[2] * b[3])


def _same_seat(seat: SeatRegions, others: list[SeatRegions]) -> SeatRegions | None:
    """El asiento de otra lectura que es el mismo: el que tiene el nombre o las fichas en el mismo sitio."""

    def middle(s: SeatRegions) -> tuple[float, float] | None:
        r = s.name or s.stack
        return (r[0] + r[2] / 2, r[1] + r[3] / 2) if r else None

    here = middle(seat)
    if here is None:
        return None
    best, gap = None, 0.06
    for other in others:
        there = middle(other)
        if there is not None and (d := max(abs(here[0] - there[0]), abs(here[1] - there[1]))) < gap:
            best, gap = other, d
    return best


def _five_slots(boxes: list[Box]) -> list[Box]:
    """Los cinco huecos de las comunes a partir de las 3, 4 o 5 que se ven."""
    if len(boxes) < 3:
        return []
    boxes = sorted(boxes, key=lambda b: b.x)
    step = (boxes[-1].x - boxes[0].x) / (len(boxes) - 1)
    w = round(sum(b.w for b in boxes) / len(boxes))
    h = round(sum(b.h for b in boxes) / len(boxes))
    y = round(sum(b.y for b in boxes) / len(boxes))
    return [Box(round(boxes[0].x + k * step), y, w, h) for k in range(5)]
