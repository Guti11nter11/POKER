"""Encuentra y lee cartas en una imagen.

Dos redes pequeñas trabajan juntas. El *buscador* recorre la imagen a varias escalas y dice dónde
hay cartas; el *lector* mira cada carta de cerca y dice cuál es. Son dos opiniones: si no casan, la
puntuación baja y el piloto automático prefiere no actuar.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from functools import cached_property

import numpy as np
from PIL import Image

from .models import open_model
from .types import Box, SeenCard

RANKS = "23456789TJQKA"
SUITS = "shdc"

#: Clases del buscador.
FACE, BACK, DEALER = 0, 1, 2

# --- Lo que comparten el entrenamiento y el uso ---------------------------------------------------
# Si estas funciones cambian hay que volver a entrenar: la red solo entiende recortes hechos así.

#: Tamaño del recorte que lee el lector (alto, ancho).
CROP_H, CROP_W = 96, 72
#: Margen alrededor de la caja, en fracción de su lado mayor. La caja nunca es perfecta.
CROP_MARGIN = 0.05
#: Relleno de lo que queda fuera de la carta.
CROP_FILL = 114

#: Altura de carta que el buscador sabe ver en cada nivel de la pirámide.
LEVEL_MIN, LEVEL_MAX = 26.0, 56.0
#: Ancho máximo con el que se analiza una captura; más resolución no aporta y cuesta tiempo.
MAX_SIDE = 1600
STRIDE = 4


def card_crop(img: np.ndarray, box: tuple[float, float, float, float]) -> np.ndarray:
    """Recorta una carta (x0, y0, x1, y1) y la encaja en el lienzo del lector.

    Solo entra la carta y un margen pequeño: así la vecina de al lado, que en las cartas propias
    casi siempre está encima, no confunde la lectura.
    """
    height, width = img.shape[:2]
    x0, y0, x1, y1 = box
    m = CROP_MARGIN * max(x1 - x0, y1 - y0)
    x0, y0, x1, y1 = x0 - m, y0 - m, x1 + m, y1 + m
    scale = min(CROP_H / max(1e-6, y1 - y0), CROP_W / max(1e-6, x1 - x0))
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    out = np.full((CROP_H, CROP_W, 3), CROP_FILL, np.uint8)
    # Lo que se sale de la imagen se queda en gris.
    vx0, vy0, vx1, vy1 = max(0.0, x0), max(0.0, y0), min(float(width), x1), min(float(height), y1)
    if vx1 - vx0 < 1 or vy1 - vy0 < 1:
        return out
    dx0 = round((vx0 - cx) * scale + CROP_W / 2)
    dy0 = round((vy0 - cy) * scale + CROP_H / 2)
    dx1 = min(CROP_W, max(dx0 + 1, round((vx1 - cx) * scale + CROP_W / 2)))
    dy1 = min(CROP_H, max(dy0 + 1, round((vy1 - cy) * scale + CROP_H / 2)))
    dx0, dy0 = max(0, dx0), max(0, dy0)
    ix0, iy0 = int(vx0), int(vy0)
    ix1, iy1 = min(width, int(np.ceil(vx1))), min(height, int(np.ceil(vy1)))
    patch = Image.fromarray(img[iy0:iy1, ix0:ix1])
    region = (vx0 - ix0, vy0 - iy0, vx1 - ix0, vy1 - iy0)
    patch = patch.resize((dx1 - dx0, dy1 - dy0), Image.BILINEAR, box=region)
    out[dy0:dy1, dx0:dx1] = np.asarray(patch)
    return out


def pyramid(img: np.ndarray) -> list[tuple[float, np.ndarray]]:
    """La imagen a varias escalas, cada una la mitad de la anterior, con el factor de cada una."""
    height, width = img.shape[:2]
    scale = min(1.0, MAX_SIDE / max(height, width))
    if max(height, width) < 700:
        scale = 2.0
    levels = []
    pil = Image.fromarray(img)
    while min(height, width) * scale >= 48:
        w, h = round(width * scale), round(height * scale)
        if scale != 1.0:
            pil = pil.resize((w, h), Image.BILINEAR)
        levels.append((scale, np.asarray(pil)))
        scale /= 2
    return levels


# --- Uso ------------------------------------------------------------------------------------------

#: Pequeños movimientos del recorte, en fracción del lado mayor: izquierda, arriba, derecha, abajo.
#: Una lectura buena no cambia al mover el recorte un par de píxeles; una casual, sí.
_SHAKES = np.array(
    [
        (0, 0, 0, 0),
        (-0.02, -0.02, 0.02, 0.02),
        (0.02, -0.015, 0.02, -0.015),
        (-0.02, 0.015, -0.02, 0.015),
        (0.015, 0.015, -0.015, -0.015),
    ]
)


@dataclass(frozen=True)
class Spot:
    """Algo que el buscador ha señalado: qué es, dónde (x0, y0, x1, y1) y cómo de seguro está."""

    kind: int
    box: tuple[float, float, float, float]
    score: float

    @property
    def size(self) -> float:
        return max(self.box[2] - self.box[0], self.box[3] - self.box[1])


def _shared(a: tuple, b: tuple) -> tuple[float, float]:
    """Solape de dos cajas: sobre la unión y sobre la más pequeña."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0, 0.0
    inter = w * h
    sa, sb = (a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])
    return inter / (sa + sb - inter), inter / max(1e-6, min(sa, sb))


def _to_box(b: tuple) -> Box:
    x, y = round(b[0]), round(b[1])
    return Box(x, y, max(1, round(b[2]) - x), max(1, round(b[3]) - y))


class CardReader:
    """Encuentra las cartas de una imagen (`find`) o lee una región conocida (`read`)."""

    #: Por debajo de esto el buscador no propone nada.
    FIND_MIN = 0.35
    #: Para dar por buena una carta que el lector no entiende, o un dorso, el buscador tiene que verla clara.
    SURE_FACE, SURE_BACK = 0.7, 0.6
    CACHE = 200

    def __init__(self, threads: int = 2):
        self._threads = threads
        self._cache: OrderedDict[tuple, SeenCard | None] = OrderedDict()

    # Los modelos se abren al usarlos: crear el lector no cuesta nada.
    @cached_property
    def _finder(self):
        return open_model("cartas_buscar.onnx", self._threads)

    @cached_property
    def _reader(self):
        return open_model("cartas.onnx", self._threads)

    # --- imagen completa

    def find(self, img: np.ndarray) -> list[SeenCard]:
        """Todas las cartas visibles: «As» si está boca arriba, «??» si está boca abajo."""
        return self.scan(img)[0]

    def scan(self, img: np.ndarray) -> tuple[list[SeenCard], list[SeenCard]]:
        """Cartas y, aparte, posibles botones de repartidor (con código «D»)."""
        spots: list[Spot] = []
        for scale, level in pyramid(img):
            spots += self._spots(level, scale)
        spots = self._distinct(spots)
        cards = self._identify(img, [s for s in spots if s.kind != DEALER])
        discs = [SeenCard("D", _to_box(s.box), s.score) for s in spots if s.kind == DEALER]
        return [c for c in cards if c is not None], discs

    def _spots(self, level: np.ndarray, scale: float) -> list[Spot]:
        """Máximos del mapa de centros de un nivel, ya en píxeles de la imagen original."""
        h, w = level.shape[:2]
        full = np.full((-(-h // 16) * 16, -(-w // 16) * 16, 3), CROP_FILL, np.uint8)
        full[:h, :w] = level
        heat, dist = (o[0] for o in self._finder.run(None, {"x": full[None]}))
        padded = np.pad(heat, ((0, 0), (1, 1), (1, 1)))
        out = []
        for c, iy, ix in np.argwhere(heat > self.FIND_MIN).tolist():
            around = padded[c, iy : iy + 3, ix : ix + 3]
            score = float(heat[c, iy, ix])
            if score < around.max():
                continue
            # Los vecinos también opinan sobre los bordes; la media tiembla menos.
            total, box = 0.0, np.zeros(4)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    y, x, weight = iy + dy, ix + dx, float(around[dy + 1, dx + 1])
                    if weight > 0.5 * score:
                        cx, cy = (x + 0.5) * STRIDE, (y + 0.5) * STRIDE
                        left, top, right, bottom = dist[:, y, x]
                        box += weight * np.array([cx - left, cy - top, cx + right, cy + bottom])
                        total += weight
            x0, y0, x1, y1 = (box / total / scale).tolist()
            out.append(Spot(c, (max(0.0, x0), max(0.0, y0), min(w / scale, x1), min(h / scale, y1)), score))
        return out

    @staticmethod
    def _distinct(spots: list[Spot]) -> list[Spot]:
        """Quita repeticiones: la misma carta vista a dos escalas o como carta y dorso a la vez."""
        keep: list[Spot] = []
        for s in sorted(spots, key=lambda s: -s.score):
            for k in keep:
                union, small = _shared(s.box, k.box)
                same = (s.kind == DEALER) == (k.kind == DEALER)
                if same and (union > 0.45 or (small > 0.85 and s.size < 0.8 * k.size)):
                    break
            else:
                keep.append(s)
        return keep

    def _identify(self, img: np.ndarray, spots: list[Spot]) -> list[SeenCard | None]:
        """Mira de cerca cada hallazgo. Los dorsos, una vez; las cartas, varias con el recorte movido."""
        crops, owner = [], []
        for i, s in enumerate(spots):
            for shake in _SHAKES if s.kind == FACE else _SHAKES[:1]:
                x0, y0, x1, y1 = np.array(s.box) + shake * s.size
                crops.append(card_crop(img, (x0, y0, x1, y1)))
                owner.append(i)
        if not crops:
            return []
        probs = self._reader.run(None, {"x": np.stack(crops)})[0]
        owners = np.array(owner)
        return [self._verdict(probs[owners == i].mean(0), s) for i, s in enumerate(spots)]

    @classmethod
    def _verdict(cls, p: np.ndarray, spot: Spot) -> SeenCard | None:
        """Junta las dos opiniones. Un hueco vacío o un mueble pueden engañar a una red, pero no a las dos."""
        state, rank, suit = p[:3], p[3:16], p[16:20]
        kind = int(state.argmax())
        if kind == 2:
            return None
        if kind == 1:
            if spot.kind != BACK or spot.score < cls.SURE_BACK:
                return None
            return SeenCard("??", _to_box(spot.box), float(state[1]))
        score = float(state[0] * rank.max() * suit.max())
        if score < 0.25 and (spot.kind != FACE or spot.score < cls.SURE_FACE):
            return None
        return SeenCard(RANKS[int(rank.argmax())] + SUITS[int(suit.argmax())], _to_box(spot.box), score)

    # --- región conocida

    def read(self, img: np.ndarray, box: Box) -> SeenCard | None:
        """Lee la carta de una región ya conocida. `None` si ahí no hay ninguna carta."""
        height, width = img.shape[:2]
        # Se mira un poco alrededor porque la región marcada a mano nunca ajusta del todo.
        mx, my = round(box.w * 0.3), round(box.h * 0.2)
        x0, y0 = max(0, box.x - mx), max(0, box.y - my)
        x1, y1 = min(width, box.x + box.w + mx), min(height, box.y + box.h + my)
        if x1 - x0 < 8 or y1 - y0 < 8:
            return None
        patch = img[y0:y1, x0:x1]
        key = (patch.shape, x0, y0, box, hash(patch.tobytes()))
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        found = self._read(patch, (box.x - x0, box.y - y0, box.x + box.w - x0, box.y + box.h - y0))
        if found is not None:
            b = found.box
            found = SeenCard(found.code, Box(b.x + x0, b.y + y0, b.w, b.h), found.score)
        self._cache[key] = found
        if len(self._cache) > self.CACHE:
            self._cache.popitem(last=False)
        return found

    def disc(self, img: np.ndarray, box: Box) -> float:
        """Cómo de seguro es que en una región esté el botón de repartidor."""
        height, width = img.shape[:2]
        m = round(0.5 * max(box.w, box.h))
        patch = img[
            max(0, box.y - m) : min(height, box.y + box.h + m), max(0, box.x - m) : min(width, box.x + box.w + m)
        ]
        if min(patch.shape[:2]) < 8:
            return 0.0
        scale = 20.0 / max(box.w, box.h)
        size = max(16, round(patch.shape[1] * scale)), max(16, round(patch.shape[0] * scale))
        level = np.asarray(Image.fromarray(patch).resize(size, Image.BILINEAR))
        return max((s.score for s in self._spots(level, scale) if s.kind == DEALER), default=0.0)

    def _read(self, patch: np.ndarray, region: tuple[float, float, float, float]) -> SeenCard | None:
        size = max(region[2] - region[0], region[3] - region[1])
        scale = 40.0 / size
        h, w = patch.shape[:2]
        level = Image.fromarray(patch).resize((max(16, round(w * scale)), max(16, round(h * scale))), Image.BILINEAR)
        spots = [s for s in self._spots(np.asarray(level), scale) if s.kind != DEALER]
        near = [(s.score * _shared(s.box, region)[0], s) for s in spots if _shared(s.box, region)[0] > 0.3]
        # Sin pista del buscador se lee la región tal cual: el lector también sabe decir «aquí no hay nada».
        spot = max(near, key=lambda n: n[0])[1] if near else Spot(FACE, region, 0.0)
        return self._identify(patch, [spot])[0]
