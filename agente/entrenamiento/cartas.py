"""Dibuja barajas inventadas: cada estilo es una baraja que podría ser la de cualquier aplicación.

No sabemos qué aplicación usa el jugador, así que el modelo no puede memorizar una baraja: tiene
que aprender qué es un número y qué es un palo. Por eso cada escena estrena tipografía, símbolos,
colores y maquetación.
"""

from __future__ import annotations

import colorsys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

RANKS = "23456789TJQKA"
SUITS = "shdc"
#: Altura a la que se dibuja cada carta antes de reducirla al tamaño de la escena.
MASTER_H = 288

# Columnas y filas de los palos en una carta clásica, en fracciones del hueco central.
_PIPS = {
    "2": [(1, 0.0), (1, 1.0)],
    "3": [(1, 0.0), (1, 0.5), (1, 1.0)],
    "4": [(0, 0.0), (2, 0.0), (0, 1.0), (2, 1.0)],
    "5": [(0, 0.0), (2, 0.0), (1, 0.5), (0, 1.0), (2, 1.0)],
    "6": [(0, 0.0), (2, 0.0), (0, 0.5), (2, 0.5), (0, 1.0), (2, 1.0)],
    "7": [(0, 0.0), (2, 0.0), (1, 0.25), (0, 0.5), (2, 0.5), (0, 1.0), (2, 1.0)],
    "8": [(0, 0.0), (2, 0.0), (1, 0.25), (0, 0.5), (2, 0.5), (1, 0.75), (0, 1.0), (2, 1.0)],
    "9": [(0, 0.0), (2, 0.0), (0, 1 / 3), (2, 1 / 3), (1, 0.5), (0, 2 / 3), (2, 2 / 3), (0, 1.0), (2, 1.0)],
    "T": [
        (0, 0.0),
        (2, 0.0),
        (1, 1 / 6),
        (0, 1 / 3),
        (2, 1 / 3),
        (0, 2 / 3),
        (2, 2 / 3),
        (1, 5 / 6),
        (0, 1.0),
        (2, 1.0),
    ],
}


def _bezier(points: list[tuple[float, float]], n: int = 24) -> np.ndarray:
    t = np.linspace(0, 1, n)[:, None]
    p = np.asarray(points, float)
    if len(p) == 3:
        return (1 - t) ** 2 * p[0] + 2 * t * (1 - t) * p[1] + t**2 * p[2]
    return (1 - t) ** 3 * p[0] + 3 * t * (1 - t) ** 2 * p[1] + 3 * t**2 * (1 - t) * p[2] + t**3 * p[3]


def _raster(shapes: list[np.ndarray], circles: list[tuple[float, float, float]] = ()) -> np.ndarray:
    """Pinta polígonos y círculos (coordenadas de -1 a 1) en una máscara cuadrada suavizada."""
    big = 576
    im = Image.new("L", (big, big), 0)
    draw = ImageDraw.Draw(im)
    for s in shapes:
        draw.polygon([tuple(q) for q in (s * 0.5 + 0.5) * big], fill=255)
    for x, y, r in circles:
        cx, cy, rr = (x * 0.5 + 0.5) * big, (y * 0.5 + 0.5) * big, r * 0.5 * big
        draw.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=255)
    box = im.getbbox()
    im = im.crop(box)
    s = 192 / max(im.size)
    im = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))), Image.LANCZOS)
    out = Image.new("L", (192, 192), 0)
    out.paste(im, ((192 - im.width) // 2, (192 - im.height) // 2))
    return np.asarray(out)


def procedural_suits(rng: np.random.Generator) -> np.ndarray:
    """Cuatro palos dibujados a mano (pica, corazón, diamante, trébol) con proporciones al azar."""
    u = rng.uniform

    def half_heart(cleft: float, lobe: float, belly: float) -> np.ndarray:
        right = np.concatenate(
            [
                _bezier([(0, 1), (u(0.12, 0.45), u(0.45, 0.7)), (1.0, u(0.2, 0.5)), (1.0, belly)]),
                _bezier([(1.0, belly), (1.0, -lobe), (u(0.25, 0.45), -lobe), (0, cleft)]),
            ]
        )
        return np.concatenate([right, right[::-1] * [-1, 1]])

    heart = half_heart(u(-0.62, -0.3), u(1.0, 1.45), u(-0.45, -0.15)) * [u(0.85, 1.0), u(0.85, 1.0)]

    bulge = u(-0.16, 0.08)
    kx = u(0.62, 1.0)
    corners = [(0, -1), (kx, 0), (0, 1), (-kx, 0)]
    diamond = np.concatenate(
        [
            _bezier([a, ((a[0] + b[0]) / 2 * (1 + 2 * bulge), (a[1] + b[1]) / 2 * (1 + 2 * bulge)), b], 12)
            for a, b in zip(corners, corners[1:] + corners[:1])
        ]
    )

    def stem(top: float, bottom: float, base: float) -> np.ndarray:
        neck = u(0.03, 0.12)
        right = _bezier([(neck, top), (neck, bottom - u(0.05, 0.3)), (base, bottom)], 12)
        return np.concatenate([right, right[::-1] * [-1, 1]])

    body = half_heart(u(-0.62, -0.3), u(1.0, 1.4), u(-0.45, -0.15)) * [u(0.8, 1.0), -0.82] + [0, -0.18]
    foot = u(0.85, 1.05)
    spade = [body, stem(0.1, foot, u(0.2, 0.55))]

    r = u(0.4, 0.5)
    dx = u(0.42, 0.56)
    cy = u(0.12, 0.3)
    leaf = [(0, -0.55, r), (-dx, cy, r), (dx, cy, r), (0, 0.0, u(0.15, 0.3))]
    club = _raster([stem(0.0, u(0.9, 1.05), u(0.2, 0.5))], leaf)
    return np.stack([_raster(spade), _raster([heart]), _raster([diamond]), club])


def _hsv(h: float, s: float, v: float) -> tuple[int, int, int]:
    return tuple(int(255 * c) for c in colorsys.hsv_to_rgb(h % 1.0, min(max(s, 0), 1), min(max(v, 0), 1)))


@dataclass
class Library:
    """Tipografías, símbolos, figuras y fotos con las que se componen las barajas."""

    fonts: list[Path]
    suits: list[np.ndarray]
    art: list[Path] = field(default_factory=list)
    photos: list[Path] = field(default_factory=list)
    _fonts: dict = field(default_factory=dict)

    def font(self, path: Path, size: int) -> ImageFont.FreeTypeFont:
        key = (path, size)
        if key not in self._fonts:
            if len(self._fonts) > 600:
                self._fonts.clear()
            self._fonts[key] = ImageFont.truetype(str(path), size)
        return self._fonts[key]

    def photo(self, rng: np.random.Generator, w: int, h: int) -> Image.Image:
        im = Image.open(self.photos[rng.integers(len(self.photos))]).convert("RGB")
        s = max(w / im.width, h / im.height) * rng.uniform(1.0, 1.6)
        im = im.resize((max(w, round(im.width * s)), max(h, round(im.height * s))), Image.BILINEAR)
        x = int(rng.integers(im.width - w + 1))
        y = int(rng.integers(im.height - h + 1))
        return im.crop((x, y, x + w, y + h))


@dataclass
class Sprite:
    """Una carta dibujada. `ranks` y `suits` marcan dónde está escrito el número y el palo."""

    image: Image.Image
    ranks: list[tuple[float, float, float, float]]
    suits: list[tuple[float, float, float, float]]


class Deck:
    """Una baraja con un estilo elegido al azar."""

    def __init__(self, rng: np.random.Generator, lib: Library):
        self.rng = rng
        self.lib = lib
        u = rng.uniform
        self.h = MASTER_H
        self.w = round(self.h * float(np.clip(rng.normal(0.715, 0.035), 0.6, 0.86)))
        if rng.random() < 0.06:
            self.w = round(self.h * u(0.55, 1.0))
        self.radius = 0 if rng.random() < 0.1 else u(0.03, 0.14) * self.w
        self.font = lib.fonts[rng.integers(len(lib.fonts))]
        self.suitset = procedural_suits(rng) if rng.random() < 0.4 else lib.suits[rng.integers(len(lib.suits))]
        self.ten = "T" if rng.random() < 0.14 else "10"
        self.squeeze = u(0.62, 0.92) if rng.random() < 0.6 else 1.0
        self.stretch = u(0.75, 1.2) if rng.random() < 0.3 else 1.0
        self._colors()
        self.layout = str(
            rng.choice(
                ["classic", "corner", "central", "row", "inside", "jumbo", "diagonal", "index"],
                p=[0.43, 0.20, 0.08, 0.08, 0.03, 0.07, 0.04, 0.07],
            )
        )
        # Lo que manda es el índice. Muchas apps ponen un solo palo en el centro de todas las cartas; y si el
        # dibujo acertara siempre, la red contaría palos en vez de leer el número.
        self.middle = str(rng.choice(["own", "single", "other", "empty"], p=[0.42, 0.33, 0.17, 0.08]))
        self.p = {k: float(rng.random()) for k in "abcdefghijklmnop"}
        self.border = u(0.004, 0.014) * self.h if rng.random() < 0.55 else 0
        g = int(u(60, 215))
        self.border_color = (g, g, g) if rng.random() < 0.8 else _hsv(u(0, 1), u(0.3, 1), u(0.3, 1))
        self.frame = rng.random() < 0.08
        self.shade = u(0.8, 1.0) if rng.random() < 0.3 else 1.0
        self.gloss = rng.random() < 0.08
        self.texture = rng.random() < 0.08
        self.faces = str(rng.choice(["art", "letter", "suit", "none", "photo"], p=[0.5, 0.14, 0.16, 0.1, 0.1]))
        self._shape = self._rounded()
        self._cache: dict[str, Sprite] = {}

    # --- colores -------------------------------------------------------------------------------

    def _colors(self) -> None:
        rng, u = self.rng, self.rng.uniform
        dark = tuple(int(v) for v in rng.integers(0, 48, 3)) if rng.random() < 0.6 else (0, 0, 0)
        red = _hsv(u(-0.035, 0.03), u(0.72, 1.0), u(0.68, 1.0))
        four = rng.random() < 0.4
        blue = _hsv(u(0.54, 0.66), u(0.6, 1.0), u(0.55, 1.0))
        diamond = blue if rng.random() < 0.8 else _hsv(u(0.06, 0.14), u(0.75, 1.0), u(0.8, 1.0))
        green = _hsv(u(0.28, 0.42), u(0.55, 1.0), u(0.35, 0.75))
        ink = {"s": dark, "h": red, "d": diamond if four else red, "c": green if four else dark}
        theme = str(rng.choice(["light", "cream", "dark", "full"], p=[0.68, 0.08, 0.10, 0.14]))
        if theme == "light":
            v = int(u(232, 256))
            paper = {s: (v, v, v) for s in SUITS}
        elif theme == "cream":
            c = (int(u(240, 256)), int(u(232, 250)), int(u(200, 238)))
            paper = {s: c for s in SUITS}
        elif theme == "dark":
            v = int(u(12, 62))
            c = (v, v, min(255, v + int(u(0, 24))))
            paper = {s: c for s in SUITS}
            w = int(u(205, 256))
            light = (w, w, w)
            bright = _hsv(u(-0.03, 0.03), u(0.45, 0.9), u(0.85, 1.0))
            ink = {
                "s": light,
                "h": bright,
                "d": _hsv(u(0.52, 0.62), u(0.35, 0.8), 1.0) if four else bright,
                "c": _hsv(u(0.28, 0.42), u(0.35, 0.8), u(0.75, 1.0)) if four else light,
            }
        else:
            # Fondo del color del palo y todo lo demás en blanco, como en muchas aplicaciones de móvil.
            gray = int(u(25, 85))
            paper = {
                "s": (gray, gray, gray),
                "h": _hsv(u(-0.03, 0.02), u(0.65, 0.95), u(0.6, 0.9)),
                "d": blue if four or rng.random() < 0.7 else _hsv(u(-0.03, 0.02), 0.8, 0.75),
                "c": green if four or rng.random() < 0.7 else (gray, gray, gray),
            }
            w = int(u(225, 256))
            ink = {s: (w, w, w) for s in SUITS}
        self.theme, self.paper, self.ink = theme, paper, ink
        # A veces el número va siempre en negro y solo el palo lleva color.
        self.rank_ink = dict(ink)
        if theme == "light" and rng.random() < 0.05:
            self.rank_ink = {s: dark for s in SUITS}

    # --- piezas --------------------------------------------------------------------------------

    def _rounded(self) -> Image.Image:
        k = 3
        m = Image.new("L", (self.w * k, self.h * k), 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, self.w * k - 1, self.h * k - 1], self.radius * k, fill=255)
        return m.resize((self.w, self.h), Image.BOX)

    def _rank_mask(self, rank: str, height: float) -> Image.Image:
        """El número con una altura de mayúscula de `height` píxeles, recortado al borde."""
        text = self.ten if rank == "T" else rank
        probe = self.lib.font(self.font, 100)
        cap = probe.getbbox("8")
        size = max(6, round(100 * height / max(1, cap[3] - cap[1])))
        font = self.lib.font(self.font, min(size, 700))
        box = font.getbbox(text)
        mask = Image.new("L", (max(1, box[2] - box[0] + 4), max(1, box[3] - box[1] + 4)), 0)
        ImageDraw.Draw(mask).text((2 - box[0], 2 - box[1]), text, font=font, fill=255)
        bb = mask.getbbox()
        if bb:
            mask = mask.crop(bb)
        k = self.stretch * (self.squeeze if text == "10" else 1.0)
        if k != 1.0:
            mask = mask.resize((max(1, round(mask.width * k)), mask.height), Image.BICUBIC)
        return mask

    def _suit_mask(self, suit: str, height: float) -> Image.Image:
        m = self.suitset[SUITS.index(suit)]
        im = Image.fromarray(m)
        bb = im.getbbox()
        im = im.crop(bb)
        s = height / im.height
        return im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))), Image.LANCZOS)

    def _put(self, im: Image.Image, mask: Image.Image, cx: float, cy: float, color, alpha: float = 1.0):
        """Estampa `mask` centrada en (cx, cy) y devuelve su caja en fracciones de la carta."""
        x, y = round(cx - mask.width / 2), round(cy - mask.height / 2)
        if alpha < 1:
            mask = mask.point(lambda v: int(v * alpha))
        im.paste(tuple(color), (x, y), mask)
        return (x / self.w, y / self.h, (x + mask.width) / self.w, (y + mask.height) / self.h)

    def _index(self, im, code, x, y, rank_h, suit_h, gap, side: bool = False):
        """Número y palo apilados (o en fila) con la esquina superior izquierda en (x, y)."""
        r = self._rank_mask(code[0], rank_h)
        s = self._suit_mask(code[1], suit_h)
        limit = self.w * 0.62
        if r.width > limit:
            r = r.resize((round(limit), r.height), Image.BICUBIC)
        if side:
            rb = self._put(im, r, x + r.width / 2, y + rank_h / 2, self.rank_ink[code[1]])
            sb = self._put(im, s, x + r.width + gap + s.width / 2, y + rank_h / 2, self.ink[code[1]])
            return rb, sb
        half = max(r.width, s.width) / 2
        cx_r = x + half if self.p["a"] < 0.75 else x + r.width / 2
        cx_s = x + half if self.p["a"] < 0.75 else x + s.width / 2
        rb = self._put(im, r, cx_r, y + r.height / 2, self.rank_ink[code[1]])
        sb = self._put(im, s, cx_s, y + r.height + gap + s.height / 2, self.ink[code[1]])
        return rb, sb

    # --- centro de la carta --------------------------------------------------------------------

    def _pips(self, im, code, size, x0, x1, y0, y1) -> None:
        up = self._suit_mask(code[1], size)
        down = up.transpose(Image.ROTATE_180)
        cols = (x0, (x0 + x1) / 2, x1)
        flip = self.p["b"] < 0.85
        for c, fy in _PIPS[code[0]]:
            self._put(im, down if flip and fy > 0.5 else up, cols[c], y0 + fy * (y1 - y0), self.ink[code[1]])

    def _picture(self, im, code, box) -> None:
        """Figura de J, Q y K. Su dibujo nunca debe decidir la lectura, así que es casi siempre ajeno."""
        rng = self.rng
        x0, y0, x1, y1 = (round(v) for v in box)
        w, h = x1 - x0, y1 - y0
        if w < 8 or h < 8:
            return
        kind = self.faces
        if kind == "art" and self.lib.art:
            same = [a for a in self.lib.art if a.stem[-1] == code[1]] if rng.random() < 0.65 else self.lib.art
            pic = Image.open(same[rng.integers(len(same))]).convert("RGBA")
            pic = pic.resize((w, h), Image.BILINEAR)
            im.paste(pic, (x0, y0), pic)
        elif kind == "photo" and self.lib.photos:
            im.paste(self.lib.photo(rng, w, h), (x0, y0))
        elif kind == "letter":
            m = self._rank_mask(code[0], h * 0.55)
            self._put(im, m, (x0 + x1) / 2, (y0 + y1) / 2, self.rank_ink[code[1]])
        elif kind == "suit":
            m = self._suit_mask(code[1], min(h, w) * 0.8)
            self._put(im, m, (x0 + x1) / 2, (y0 + y1) / 2, self.ink[code[1]])
        if self.p["c"] < 0.5:
            ImageDraw.Draw(im).rectangle([x0, y0, x1, y1], outline=tuple(self.ink[code[1]]), width=2)

    def _center(self, im, code, box) -> None:
        x0, y0, x1, y1 = box
        shown = RANKS[self.rng.integers(13)] if self.middle == "other" else code[0]
        if code[0] in "JQK" and not (self.middle == "single" and self.p["e"] < 0.6):
            self._picture(im, code, box)
        elif self.middle == "empty":
            return
        elif self.middle == "single" or shown in "AJQK":
            tall = (y1 - y0) * (0.25 + 0.5 * self.p["d"])
            m = self._suit_mask(code[1], tall)
            cy = (y0 + y1) / 2
            self._put(im, m, (x0 + x1) / 2, cy, self.ink[code[1]])
            if self.middle == "single" and self.p["b"] < 0.3:
                # El número repetido en pequeño debajo del palo.
                r = self._rank_mask(code[0], min(tall * 0.4, self.h * 0.13))
                self._put(im, r, (x0 + x1) / 2, cy + tall * 0.55 + r.height * 0.8, self.rank_ink[code[1]])
        else:
            size = min(self.h * (0.10 + 0.09 * self.p["e"]), (x1 - x0) / 2.3)
            self._pips(im, shown + code[1], size, x0 + size / 2, x1 - size / 2, y0 + size / 2, y1 - size / 2)

    # --- caras ---------------------------------------------------------------------------------

    def face(self, code: str) -> Sprite:
        if code not in self._cache:
            self._cache[code] = self._draw_face(code)
        return self._cache[code]

    def _draw_face(self, code: str) -> Sprite:
        w, h, p = self.w, self.h, self.p
        im = Image.new("RGB", (w, h), tuple(self.paper[code[1]]))
        ink = self.ink[code[1]]
        mx = w * (0.03 + 0.06 * p["f"])
        my = h * (0.02 + 0.045 * p["g"])
        ranks: list = []
        suits: list = []

        def note(pair) -> None:
            ranks.append(pair[0])
            suits.append(pair[1])

        if self.layout == "classic":
            rank_h = h * (0.085 + 0.115 * p["h"])
            suit_h = rank_h * (0.6 + 0.45 * p["i"])
            gap = h * (0.008 + 0.02 * p["j"])
            note(self._index(im, code, mx, my, rank_h, suit_h, gap))
            corner = im.copy()
            if p["k"] < 0.85:
                left = round(max(ranks[0][2], suits[0][2]) * w) + 1
                bottom = round(suits[0][3] * h) + 1
                patch = corner.crop((0, 0, left, bottom)).transpose(Image.ROTATE_180)
                im.paste(patch, (w - left, h - bottom))
                if p["k"] < 0.12:
                    im.paste(corner.crop((0, 0, left, bottom)), (w - left, 0))
                    ranks.append((1 - left / w, ranks[0][1], 1.0, ranks[0][3]))
                    suits.append((1 - left / w, suits[0][1], 1.0, suits[0][3]))
            inner = max(ranks[0][2], suits[0][2]) * w + w * 0.02
            self._center(im, code, (inner, h * 0.09, w - inner, h * 0.91))
        elif self.layout == "corner":
            rank_h = h * (0.24 + 0.18 * p["h"])
            suit_h = h * (0.14 + 0.13 * p["i"])
            big = h * (0.38 + 0.36 * p["j"])
            cx, cy = w * (0.52 + 0.28 * p["k"]), h * (0.62 + 0.2 * p["l"])
            alpha = 1.0 if p["m"] < 0.8 else 0.15 + 0.4 * p["n"]
            if code[0] in "JQK" and p["o"] < 0.4:
                self._picture(im, code, (w * 0.35, h * 0.4, w * 0.97, h * 0.98))
            else:
                m = self._suit_mask(code[1], big)
                box = self._put(im, m, cx, cy, ink, alpha)
                if alpha == 1.0:
                    suits.append(tuple(min(max(v, 0.0), 1.0) for v in box))
            if p["n"] < 0.72 or not suits:
                note(self._index(im, code, mx, my, rank_h, suit_h, h * 0.02))
            else:
                m = self._rank_mask(code[0], rank_h)
                ranks.append(self._put(im, m, mx + m.width / 2, my + m.height / 2, self.rank_ink[code[1]]))
        elif self.layout == "central":
            rank_h = h * (0.28 + 0.16 * p["h"])
            suit_h = h * (0.24 + 0.17 * p["i"])
            m = self._rank_mask(code[0], rank_h)
            if m.width > w * 0.86:
                m = m.resize((round(w * 0.86), m.height), Image.BICUBIC)
            top = h * (0.28 + 0.05 * p["j"])
            ranks.append(self._put(im, m, w / 2, top, self.rank_ink[code[1]]))
            s = self._suit_mask(code[1], suit_h)
            suits.append(self._put(im, s, w / 2, h * (0.7 + 0.05 * p["k"]), ink))
        elif self.layout == "row":
            rank_h = h * (0.17 + 0.17 * p["h"])
            suit_h = rank_h * (0.7 + 0.35 * p["i"])
            if p["j"] < 0.5:
                note(self._index(im, code, mx, my, rank_h, suit_h, w * 0.04, side=True))
            else:
                m = self._rank_mask(code[0], rank_h)
                ranks.append(self._put(im, m, mx + m.width / 2, my + rank_h / 2, self.rank_ink[code[1]]))
                s = self._suit_mask(code[1], suit_h)
                suits.append(self._put(im, s, w - mx - s.width / 2, my + rank_h / 2, ink))
            y0 = my + rank_h + h * 0.06
            if p["k"] < 0.6:
                m = self._suit_mask(code[1], (h - y0) * (0.45 + 0.4 * p["l"]))
                self._put(im, m, w / 2, (y0 + h * 0.97) / 2, ink)
            elif p["k"] < 0.8:
                self._center(im, code, (w * 0.16, y0, w * 0.84, h * 0.95))
        elif self.layout == "inside":
            s = self._suit_mask(code[1], h * (0.52 + 0.2 * p["h"]))
            if s.width > w * 0.95:
                s = s.resize((round(w * 0.95), round(s.height * w * 0.95 / s.width)), Image.LANCZOS)
            suits.append(self._put(im, s, w / 2, h * (0.5 + 0.08 * p["i"]), ink))
            m = self._rank_mask(code[0], h * (0.17 + 0.1 * p["j"]))
            ranks.append(self._put(im, m, w / 2, h * (0.5 + 0.08 * p["i"]), self.paper[code[1]]))
            if p["k"] < 0.6:
                note(self._index(im, code, mx, my, h * 0.13, h * 0.1, h * 0.01))
        elif self.layout == "jumbo":
            rank_h = h * (0.40 + 0.14 * p["h"])
            suit_h = h * (0.27 + 0.14 * p["i"])
            m = self._rank_mask(code[0], rank_h)
            if m.width > w * 0.9:
                m = m.resize((round(w * 0.9), m.height), Image.BICUBIC)
            side = p["j"]
            cx = w / 2 if side < 0.35 else mx + m.width / 2
            ranks.append(self._put(im, m, cx, my + m.height / 2, self.rank_ink[code[1]]))
            s = self._suit_mask(code[1], suit_h)
            cx = w / 2 if side < 0.35 else (mx + s.width / 2 if side < 0.7 else w - mx - s.width / 2)
            suits.append(self._put(im, s, cx, h - my - s.height / 2, ink))
        elif self.layout == "diagonal":
            size = h * (0.28 + 0.18 * p["h"])
            m = self._rank_mask(code[0], size)
            ranks.append(self._put(im, m, mx + m.width / 2, my + m.height / 2, self.rank_ink[code[1]]))
            s = self._suit_mask(code[1], size * (0.75 + 0.35 * p["i"]))
            suits.append(self._put(im, s, w - mx - s.width / 2, h - my - s.height / 2, ink))
        else:
            rank_h = h * (0.18 + 0.17 * p["h"])
            suit_h = rank_h * (0.6 + 0.4 * p["i"])
            note(self._index(im, code, mx, my, rank_h, suit_h, h * 0.02))
            if p["j"] < 0.3:
                corner = im.transpose(Image.ROTATE_180)
                mask = Image.new("L", (w, h), 0)
                ImageDraw.Draw(mask).rectangle([w // 2, h // 2, w, h], fill=255)
                im.paste(corner, (0, 0), mask)
        return Sprite(self._finish(im), ranks, suits)

    def _finish(self, im: Image.Image) -> Image.Image:
        rng = self.rng
        w, h = im.size
        if self.shade < 1:
            ramp = np.linspace(1.0, self.shade, h if self.p["o"] < 0.7 else w)
            ramp = ramp[:, None, None] if self.p["o"] < 0.7 else ramp[None, :, None]
            im = Image.fromarray((np.asarray(im) * ramp).astype(np.uint8))
        if self.gloss:
            shine = Image.new("L", (w, h), 0)
            ImageDraw.Draw(shine).ellipse([-w * 0.4, -h * 0.55, w * 1.4, h * 0.45], fill=46)
            im.paste((255, 255, 255), (0, 0), shine)
        if self.texture:
            noise = rng.normal(0, rng.uniform(2, 9), (h, w, 1))
            im = Image.fromarray(np.clip(np.asarray(im) + noise, 0, 255).astype(np.uint8))
        draw = ImageDraw.Draw(im)
        if self.frame:
            d = w * 0.045
            draw.rounded_rectangle([d, d, w - d, h - d], self.radius * 0.7, outline=self.border_color, width=2)
        if self.border:
            width = max(1, round(self.border))
            draw.rounded_rectangle([0, 0, w - 1, h - 1], self.radius, outline=self.border_color, width=width)
        im = im.convert("RGBA")
        im.putalpha(self._shape)
        return im

    # --- dorso ---------------------------------------------------------------------------------

    def back(self) -> Image.Image:
        if "back" not in self._cache:
            self._cache["back"] = Sprite(self._draw_back(), [], [])
        return self._cache["back"].image

    def _draw_back(self) -> Image.Image:
        rng, u = self.rng, self.rng.uniform
        w, h = self.w, self.h
        hue = float(rng.choice([u(-0.04, 0.03), u(0.55, 0.68), u(0.28, 0.45), u(0, 1)], p=[0.35, 0.35, 0.1, 0.2]))
        base = _hsv(hue, u(0.5, 1), u(0.2, 0.9)) if rng.random() < 0.85 else _hsv(0, 0, u(0.05, 0.4))
        other = (
            (255, 255, 255)
            if rng.random() < 0.4
            else tuple(int(np.clip(c * u(0.5, 1.6) + u(-10, 30), 0, 255)) for c in base)
        )
        margin = 0 if rng.random() < 0.3 else u(0.02, 0.09) * w
        im = Image.new("RGB", (w, h), (int(u(225, 256)),) * 3 if margin else base)
        inner = Image.new("RGB", (w, h), base)
        draw = ImageDraw.Draw(inner)
        kind = str(
            rng.choice(
                ["solid", "lattice", "dots", "stripes", "checker", "rings", "suits", "photo", "gradient"],
                p=[0.12, 0.26, 0.1, 0.09, 0.09, 0.08, 0.1, 0.06, 0.1],
            )
        )
        step = max(5, round(u(0.04, 0.16) * w))
        line = max(1, round(step * u(0.08, 0.35)))
        if kind == "lattice":
            for k in range(-h, w + h, step):
                draw.line([(k, 0), (k + h, h)], fill=other, width=line)
                draw.line([(k, h), (k + h, 0)], fill=other, width=line)
        elif kind == "dots":
            r = step * u(0.15, 0.4)
            for y in range(0, h + step, step):
                for x in range(0, w + step, step):
                    ox = x + (step / 2 if (y // step) % 2 else 0)
                    draw.ellipse([ox - r, y - r, ox + r, y + r], fill=other)
        elif kind == "stripes":
            slope = rng.choice([0, h])
            for k in range(-h, w + h, step):
                draw.line([(k, 0), (k + slope, h)], fill=other, width=max(1, step // 2))
        elif kind == "checker":
            for y in range(0, h, step):
                for x in range((y // step) % 2 * step, w, 2 * step):
                    draw.rectangle([x, y, x + step - 1, y + step - 1], fill=other)
        elif kind == "rings":
            for r in range(step, h, step * 2):
                draw.ellipse([w / 2 - r, h / 2 - r, w / 2 + r, h / 2 + r], outline=other, width=line)
        elif kind == "suits":
            size = step * u(0.8, 1.6)
            masks = [self._suit_mask(s, size) for s in SUITS]
            for j, y in enumerate(np.arange(0, h + size, size * 1.4)):
                for i, x in enumerate(np.arange(0, w + size, size * 1.4)):
                    m = masks[(i + j) % 4]
                    inner.paste(other, (round(x), round(y)), m)
        elif kind == "photo" and self.lib.photos:
            pic = self.lib.photo(rng, w, h)
            inner = Image.blend(pic, inner, u(0.0, 0.7))
        elif kind == "gradient":
            t = np.linspace(0, 1, h)[:, None, None]
            grad = np.asarray(base) * (1 - t) + np.asarray(other) * t
            inner = Image.fromarray(np.broadcast_to(grad, (h, w, 3)).astype(np.uint8))
        draw = ImageDraw.Draw(inner)
        if rng.random() < 0.35:
            r = u(0.12, 0.34) * w
            c = [w / 2 - r, h / 2 - r, w / 2 + r, h / 2 + r]
            fill = base if rng.random() < 0.6 else other
            if rng.random() < 0.6:
                draw.ellipse(c, fill=fill, outline=other, width=line)
            else:
                draw.rectangle(c, fill=fill, outline=other, width=line)
            if rng.random() < 0.7:
                m = self._suit_mask(SUITS[rng.integers(4)], r * u(0.8, 1.3))
                inner.paste(
                    other if fill == base else base, (round(w / 2 - m.width / 2), round(h / 2 - m.height / 2)), m
                )
        if rng.random() < 0.3:
            d = margin + 0.05 * w
            draw.rounded_rectangle([d, d, w - d, h - d], self.radius * 0.6, outline=other, width=max(1, line // 2))
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            [margin, margin, w - 1 - margin, h - 1 - margin], max(0, self.radius - margin * 0.5), fill=255
        )
        im.paste(inner, (0, 0), mask)
        return self._finish(im)


class RealDeck:
    """Una baraja publicada por otra persona, leída de una carpeta con `As.png`, `Td.png`..."""

    #: Zona de la esquina donde casi todas las barajas escriben número y palo.
    INDEX = (0.01, 0.01, 0.24, 0.30)

    def __init__(self, folder: Path, only: str = RANKS):
        self.folder = folder
        self.codes = [r + s for r in RANKS if r in only for s in SUITS if (folder / f"{r}{s}.png").exists()]
        self.backs = sorted(folder.glob("back_*.png"))
        self._cache: dict[str, Image.Image] = {}

    def _load(self, name: str) -> Image.Image:
        if name not in self._cache:
            self._cache[name] = Image.open(self.folder / name).convert("RGBA")
        return self._cache[name]

    def face(self, code: str) -> Sprite:
        return Sprite(self._load(f"{code}.png"), [self.INDEX], [self.INDEX])

    def mixed(self, code: str, other: str) -> Sprite:
        """Las esquinas de una carta con el centro de otra, para que aprenda a leer el índice y no el dibujo."""
        im, corners = self._load(f"{other}.png").copy(), self._load(f"{code}.png")
        if im.size != corners.size:
            return self.face(code)
        (w, h), (x0, _, x1, y1) = im.size, self.INDEX
        dx, dy = round((x1 if x0 < 0.5 else 1 - x0) * w), round(y1 * h)
        for x in (0, w - dx):
            for y in (0, h - dy):
                im.paste(corners.crop((x, y, x + dx, y + dy)), (x, y))
        return Sprite(im, [self.INDEX], [self.INDEX])


def soften(mask: Image.Image, radius: float) -> Image.Image:
    return mask.filter(ImageFilter.GaussianBlur(radius)) if radius > 0.3 else mask


def darken(im: Image.Image, factor: float) -> Image.Image:
    """Oscurece una carta sin tocar su transparencia (carta retirada o que no gana)."""
    rgb = im.convert("RGB").point(lambda v: int(v * factor))
    rgb.putalpha(im.getchannel("A"))
    return rgb


def tint_alpha(im: Image.Image, alpha: float) -> Image.Image:
    out = im.copy()
    out.putalpha(ImageChops.multiply(im.getchannel("A"), Image.new("L", im.size, int(255 * alpha))))
    return out
