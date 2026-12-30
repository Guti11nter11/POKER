"""Compone mesas de póker inventadas y apunta dónde queda cada carta y cuánto se ve de ella."""

from __future__ import annotations

import io
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from cartas import RANKS, SUITS, Deck, Library, RealDeck, Sprite, darken, soften, tint_alpha
from PIL import Image, ImageDraw, ImageFont

FACE, BACK, DEALER = 0, 1, 2

_NAMES = [
    "Ana", "Luis", "Marta", "Pepe", "Juan", "Sofía", "Carlos", "Lucía", "Dani", "Javi", "Nuria", "Paco",
    "Elena", "Raúl", "Iker", "Álex", "Bea", "Hugo", "Leo", "Mario", "Vero", "Toni", "Sara", "Pablo", "Rubén",
    "Noa", "Irene", "Jorge", "Laura", "Nico", "Player", "Shark", "Fish", "Lucky", "Ace", "King", "Queen",
    "Joker", "River", "Bluff", "Tiger", "Wolf", "Dragon", "Pro", "Boss", "Doc", "Rocky", "Max", "Kim", "Sam",
    "Bob", "Alice", "John", "Mike", "Emma", "Tom", "Guest", "Invitado", "Jugador", "Tú", "You", "Dealer",
]  # fmt: skip
_WORDS = [
    "Retirarse", "Pasar", "Igualar", "Subir", "Apostar", "Fold", "Check", "Call", "Raise", "Bet", "All-in",
    "Todo", "Bote", "Pot", "Total", "Ciega", "Blinds", "Mesa", "Table", "Torneo", "Chat", "Enviar", "Send",
    "Opciones", "Menú", "Salir", "Sentarse", "Sit", "Out", "Recompra", "Rebuy", "Lobby", "Turno", "Tiempo",
    "Historial", "Ajustes", "Flop", "Turn", "River", "Preflop", "Showdown", "Ganador", "Winner", "Pareja",
    "Doble", "Trío", "Escalera", "Color", "Full", "Póker", "Straight", "Flush", "Pair", "Kicker", "Side",
    "Main", "Rake", "Hand", "Mano", "Nivel", "Level", "Nueva", "Partida", "New", "Game", "Repartir", "Deal",
    "Ayuda", "Help", "Min", "Max", "1/2", "3/4", "Auto",
]  # fmt: skip


@dataclass
class Label:
    """Lo que hay en la escena: clase, código y la parte visible, en píxeles (x0, y0, x1, y1)."""

    kind: int
    code: str
    box: tuple[float, float, float, float]
    #: Se ven el número y el palo; si no, nadie debería estar seguro de qué carta es.
    readable: bool
    #: Demasiado tapada para exigir que se encuentre.
    ignore: bool = False


@dataclass
class Placed:
    kind: int
    code: str
    sprite: Sprite
    cx: float
    cy: float
    w: float
    h: float
    angle: float
    bounds: tuple[int, int, int, int]
    alpha: np.ndarray


def _money(rng: np.random.Generator) -> str:
    v = float(10 ** rng.uniform(0, 6))
    style = rng.integers(7)
    if style == 0:
        return f"{v:,.0f}"
    if style == 1:
        return f"{v:,.0f}".replace(",", ".")
    if style == 2:
        return f"${v:,.2f}"
    if style == 3:
        return f"{v:.2f}".replace(".", ",") + " €"
    if style == 4:
        return f"{v / 1000:.1f}K"
    if style == 5:
        return f"{rng.uniform(1, 200):.1f} BB"
    return f"{v:.0f}"


class Scene:
    def __init__(
        self,
        rng: np.random.Generator,
        lib: Library,
        decks: list[RealDeck],
        icons: np.ndarray,
        ui: list[Path],
        only: RealDeck | None = None,
    ):
        self.rng, self.lib, self.icons, self.ui = rng, lib, icons, ui
        u = rng.uniform
        if rng.random() < 0.24:
            self.W, self.H = int(u(400, 640)), int(u(760, 1100))
        else:
            self.W, self.H = int(u(860, 1360)), int(u(560, 820))
        self.decks: list = []
        for _ in range(1 if rng.random() < 0.8 else 2):
            real = decks and rng.random() < 0.4
            self.decks.append(decks[rng.integers(len(decks))] if real else Deck(rng, lib))
        # Algunas mesas llevan cartas con el índice de una y el dibujo de otra (solo al entrenar).
        self.mixed = only is None and rng.random() < 0.35
        if only is not None:
            self.decks = [only]
        #: Huecos dibujados donde irían las comunes: parecen cartas y no lo son.
        self.slots: list[tuple[float, float, float, float]] = []
        self.back_deck = Deck(rng, lib)
        self.resample = [Image.LANCZOS, Image.BILINEAR, Image.BICUBIC, Image.BOX, Image.HAMMING][
            rng.choice(5, p=[0.35, 0.3, 0.2, 0.08, 0.07])
        ]
        self.shadow = rng.random() < 0.45
        self.ui_font = lib.fonts[rng.integers(len(lib.fonts))]
        self.placed: list[Placed] = []
        self.labels: list[Label] = []
        self.im = self._background()
        self.draw = ImageDraw.Draw(self.im)
        self.owner = np.zeros((self.H, self.W), np.int16)

    # --- fondo ---------------------------------------------------------------------------------

    def _color(self, lo: float = 0, hi: float = 255) -> tuple[int, int, int]:
        return tuple(int(v) for v in self.rng.uniform(lo, hi, 3))

    def _gradient(self) -> Image.Image:
        rng = self.rng
        a, b = np.array(self._color(0, 200)), np.array(self._color(0, 200))
        if rng.random() < 0.6:
            hue = rng.choice(["green", "blue", "red", "gray", "black"], p=[0.45, 0.2, 0.12, 0.13, 0.1])
            base = {
                "green": (20, 100, 50),
                "blue": (20, 50, 110),
                "red": (110, 20, 30),
                "gray": (70, 74, 80),
                "black": (18, 18, 22),
            }
            a = np.clip(np.array(base[str(hue)]) * rng.uniform(0.6, 1.8), 0, 255)
            b = a * rng.uniform(0.3, 1.0)
        small_h, small_w = 40, 64
        yy, xx = np.mgrid[0:small_h, 0:small_w].astype(float)
        if rng.random() < 0.55:
            cy, cx = rng.uniform(0.3, 0.7) * small_h, rng.uniform(0.3, 0.7) * small_w
            t = np.sqrt(((yy - cy) / small_h) ** 2 + ((xx - cx) / small_w) ** 2) * rng.uniform(1, 2)
        else:
            t = yy / small_h if rng.random() < 0.7 else xx / small_w
        t = np.clip(t, 0, 1)[..., None]
        arr = (a * (1 - t) + b * t).astype(np.uint8)
        return Image.fromarray(arr).resize((self.W, self.H), Image.BILINEAR)

    def _background(self) -> Image.Image:
        rng, W, H = self.rng, self.W, self.H
        kind = rng.choice(["gradient", "photo", "ui", "flat"], p=[0.62, 0.13, 0.13, 0.12])
        if kind == "photo":
            im = self.lib.photo(rng, W, H)
            factor = rng.uniform(0.3, 1.0)
            im = im.point([int(v * factor) for v in range(256)] * 3)
        elif kind == "ui" and self.ui:
            src = Image.open(self.ui[rng.integers(len(self.ui))]).convert("RGB")
            s = max(W / src.width, H / src.height)
            src = src.resize((max(W, round(src.width * s)), max(H, round(src.height * s))), Image.BILINEAR)
            y = int(rng.integers(src.height - H + 1))
            im = src.crop((0, y, W, y + H))
        elif kind == "flat":
            im = Image.new("RGB", (W, H), self._color(0, 255 if rng.random() < 0.3 else 130))
        else:
            im = self._gradient()
        if rng.random() < (0.75 if kind != "ui" else 0.2):
            im = self._table(im)
        if rng.random() < 0.2:
            noise = rng.normal(0, rng.uniform(2, 10), (H // 2 + 1, W // 2 + 1, 1)).repeat(2, 0).repeat(2, 1)
            im = Image.fromarray(np.clip(np.asarray(im) + noise[:H, :W], 0, 255).astype(np.uint8))
        return im

    def _table(self, im: Image.Image) -> Image.Image:
        rng, W, H = self.rng, self.W, self.H
        u = rng.uniform
        mask = Image.new("L", (W // 2, H // 2), 0)
        x0, x1 = u(0.02, 0.18) * W, W - u(0.02, 0.18) * W
        y0, y1 = u(0.05, 0.25) * H, H - u(0.1, 0.35) * H
        d = ImageDraw.Draw(mask)
        box = [x0 / 2, y0 / 2, x1 / 2, y1 / 2]
        if rng.random() < 0.5:
            d.ellipse(box, fill=255)
        else:
            d.rounded_rectangle(box, min(x1 - x0, y1 - y0) * u(0.1, 0.25), fill=255)
        mask = mask.resize((W, H), Image.BILINEAR)
        rim = Image.new("RGB", (W, H), self._color(10, 120))
        im = Image.composite(rim, im, mask)
        k = u(0.93, 0.98)
        inner = mask.resize((round(W * k), round(H * k)), Image.BILINEAR)
        full = Image.new("L", (W, H), 0)
        full.paste(inner, ((W - inner.width) // 2, (H - inner.height) // 2))
        return Image.composite(self._gradient(), im, full)

    # --- cartas --------------------------------------------------------------------------------

    def _filter(self, im: Image.Image, w: int, h: int) -> Image.Image:
        # Reducir de golpe con bilineal deja dientes de sierra que ninguna aplicación enseña.
        gap = 2.0 if self.resample in (Image.BILINEAR, Image.BICUBIC) else None
        return im.resize((w, h), self.resample, reducing_gap=gap)

    def card(self, kind: int, code: str, sprite: Sprite, cx: float, cy: float, h: float, angle: float = 0.0, fx=None):
        """Pone una carta centrada en (cx, cy) con altura `h`."""
        src = sprite.image
        w = max(4, round(src.width * h / src.height))
        h = max(6, round(h))
        im = self._filter(src, w, h)
        if fx:
            im = fx(im)
        if angle:
            im = im.rotate(angle, Image.BICUBIC, expand=True)
        x, y = round(cx - im.width / 2), round(cy - im.height / 2)
        a = im.getchannel("A")
        if self.shadow:
            d = max(1, round(h * 0.02))
            sh = soften(a, d).point(lambda v: int(v * 0.4))
            self.im.paste((0, 0, 0), (x + d, y + d), sh)
        self.im.paste(im, (x, y), a)
        x0, y0, x1, y1 = max(0, x), max(0, y), min(self.W, x + im.width), min(self.H, y + im.height)
        if x1 - x0 < 4 or y1 - y0 < 4:
            return
        alpha = np.asarray(a)[y0 - y : y1 - y, x0 - x : x1 - x] > 128
        self.placed.append(Placed(kind, code, sprite, cx, cy, w, h, angle, (x0, y0, x1, y1), alpha))
        self.owner[y0:y1, x0:x1][alpha] = len(self.placed)

    def cover(self, x0: float, y0: float, x1: float, y1: float) -> None:
        """Apunta que un panel opaco tapa lo que hubiera debajo."""
        self.owner[max(0, int(y0)) : max(0, int(y1)), max(0, int(x0)) : max(0, int(x1))] = 0

    def _seen(self, p: Placed, idx: int, boxes) -> float:
        """Fracción visible de la mejor de las zonas `boxes` (número o palo) de una carta."""
        best = 0.0
        g = (np.arange(5) + 0.5) / 5
        co, si = math.cos(math.radians(p.angle)), math.sin(math.radians(p.angle))
        for bx0, by0, bx1, by1 in boxes:
            gx, gy = np.meshgrid(bx0 + g * (bx1 - bx0), by0 + g * (by1 - by0))
            ux, uy = (gx - 0.5) * p.w, (gy - 0.5) * p.h
            sx = np.round(p.cx + ux * co + uy * si).astype(int)
            sy = np.round(p.cy - ux * si + uy * co).astype(int)
            ok = (sx >= 0) & (sy >= 0) & (sx < self.W) & (sy < self.H)
            hit = np.zeros(ok.shape, bool)
            hit[ok] = self.owner[sy[ok], sx[ok]] == idx
            best = max(best, float(hit.mean()))
        return best

    def _finish_labels(self) -> None:
        for i, p in enumerate(self.placed, 1):
            x0, y0, x1, y1 = p.bounds
            mine = self.owner[y0:y1, x0:x1] == i
            frac = mine.sum() / max(1, p.alpha.sum())
            if frac < 0.06:
                continue
            # La parte visible que cuenta: filas y columnas que se ven en buena medida.
            col = mine.sum(0) / np.maximum(1, p.alpha.sum(0))
            cols = _run(col >= 0.35)
            if cols is None:
                continue
            row = mine[:, cols[0] : cols[1]].sum(1) / np.maximum(1, p.alpha[:, cols[0] : cols[1]].sum(1))
            rows = _run(row >= 0.35)
            if rows is None:
                continue
            box = (x0 + cols[0], y0 + rows[0], x0 + cols[1], y0 + rows[1])
            bw, bh = box[2] - box[0], box[3] - box[1]
            readable = (
                p.kind == FACE and self._seen(p, i, p.sprite.ranks) > 0.93 and self._seen(p, i, p.sprite.suits) > 0.8
            )
            small = bw < 7 or bh < 12
            ignore = small or (p.kind == FACE and not readable) or (p.kind == BACK and frac < 0.15)
            self.labels.append(Label(p.kind, p.code, box, readable, ignore))

    # --- adornos -------------------------------------------------------------------------------

    def _font(self, size: float, path: Path | None = None) -> ImageFont.FreeTypeFont:
        return self.lib.font(path or self.ui_font, max(7, round(size)))

    def text(self, x: float, y: float, s: str, size: float, color=None, anchor: str = "mm") -> None:
        color = color or (self._color(200, 256) if self.rng.random() < 0.8 else self._color(0, 80))
        self.draw.text((x, y), s, font=self._font(size), fill=color, anchor=anchor)

    def panel(self, x0, y0, x1, y1, color=None, radius=None, alpha: float = 1.0, outline=None) -> None:
        color = color or self._color(0, 110 if self.rng.random() < 0.7 else 255)
        radius = min(x1 - x0, y1 - y0) * (self.rng.uniform(0, 0.5) if radius is None else radius)
        if alpha >= 1:
            self.draw.rounded_rectangle([x0, y0, x1, y1], radius, fill=color, outline=outline)
        else:
            w, h = max(1, round(x1 - x0)), max(1, round(y1 - y0))
            m = Image.new("L", (w, h), 0)
            ImageDraw.Draw(m).rounded_rectangle([0, 0, w - 1, h - 1], radius, fill=int(255 * alpha))
            self.im.paste(color, (round(x0), round(y0)), m)

    def chip(self, x: float, y: float, d: float) -> None:
        rng = self.rng
        color = self._color(0, 255)
        r = d / 2
        self.draw.ellipse([x - r, y - r, x + r, y + r], fill=color, outline=(230, 230, 230))
        n = int(rng.integers(4, 9))
        for k in range(n):
            a = 360 / n * k
            self.draw.arc(
                [x - r, y - r, x + r, y + r], a, a + 160 / n, fill=(245, 245, 245), width=max(1, round(r * 0.28))
            )
        if rng.random() < 0.4 and d > 16:
            self.text(
                x, y, str(rng.choice(["1", "5", "10", "25", "50", "100", "1K", "BB", "SB", "CP", "CG"])), d * 0.36
            )

    def blind(self, x: float, y: float, d: float) -> None:
        """Discos de ciega: se parecen al del repartidor y no lo son."""
        rng = self.rng
        color = self._color(0, 256)
        ink = (20, 20, 20) if sum(color) > 400 else (245, 245, 245)
        self._disc(
            x,
            y,
            d,
            str(
                rng.choice(["SB", "BB", "CP", "CG", "SMALL\nBLIND", "BIG\nBLIND", "CIEGA\nGRANDE", "S", "B", "1", "2"])
            ),
            color,
            ink,
            ink,
        )
        self.cover(x - d / 2, y - d / 2, x + d / 2, y + d / 2)

    def dealer(self, x: float, y: float, d: float) -> None:
        """El disco que marca quién reparte."""
        rng, r = self.rng, d / 2
        light = rng.random() < 0.7
        fill = self._color(225, 256) if light else self._color(0, 200)
        if light and rng.random() < 0.3:
            fill = (int(rng.uniform(225, 256)), int(rng.uniform(170, 220)), int(rng.uniform(0, 90)))
        ink = self._color(0, 70) if light else self._color(225, 256)
        edge = self._color(0, 256) if rng.random() < 0.6 else ink
        s = str(rng.choice(["D", "DEALER", "BTN", "DB", "BU"], p=[0.78, 0.12, 0.04, 0.03, 0.03]))
        self._disc(x, y, d, s, fill, ink, edge)
        self.cover(x - r, y - r, x + r, y + r)
        self.labels.append(Label(DEALER, "D", (x - r, y - r, x + r, y + r), True, d < 10))

    def _disc(self, x: float, y: float, d: float, s: str, fill, ink, edge) -> None:
        rng, r, n = self.rng, d / 2, round(d * 4)
        im = Image.new("RGBA", (n + 4, n + 4), (0, 0, 0, 0))
        dr = ImageDraw.Draw(im)
        dr.ellipse(
            [1, 1, n + 1, n + 1], fill=(*fill, 255), outline=(*edge, 255), width=round(n * rng.uniform(0.01, 0.1))
        )
        longest = max(len(k) for k in s.split("\n"))
        size = {1: 0.68, 2: 0.45, 3: 0.36, 5: 0.24, 6: 0.23}[longest] * n * rng.uniform(0.85, 1.1)
        dr.text((n / 2 + 2, n / 2 + 2), s, font=self._font(size), fill=(*ink, 255), anchor="mm", align="center")
        if rng.random() < 0.3:
            im = im.rotate(rng.uniform(-45, 45), Image.BICUBIC)
        im = im.resize((round(d) + 1, round(d) + 1), Image.LANCZOS)
        if self.shadow:
            self.im.paste((0, 0, 0), (round(x - r) + 1, round(y - r) + 2), im.getchannel("A").point(lambda v: v // 2))
        self.im.paste(im, (round(x - r), round(y - r)), im)

    def word_over(self, x: float, y: float, size: float) -> None:
        """Rótulo de la última jugada escrito encima de las cartas, con reborde."""
        s = str(
            self.rng.choice(
                ["Call", "Fold", "Raise", "Check", "Bet", "All-in", "Pasa", "Va", "Sube", "No va", "Winner"]
            )
        )
        light = self.rng.random() < 0.6
        a, b = ((255, 255, 255), (0, 0, 0)) if light else ((10, 10, 10), (255, 255, 255))
        self.draw.text(
            (x, y), s, font=self._font(size), fill=a, stroke_width=max(1, round(size / 10)), stroke_fill=b, anchor="mm"
        )

    def button(self, x0, y0, x1, y1) -> None:
        rng = self.rng
        color = self._color(20, 230)
        self.panel(x0, y0, x1, y1, color, rng.uniform(0, 0.5), outline=self._color() if rng.random() < 0.4 else None)
        s = str(rng.choice(_WORDS))
        if rng.random() < 0.45:
            s += " " + _money(rng)
        light = sum(color) < 380
        self.text(
            (x0 + x1) / 2,
            (y0 + y1) / 2,
            s,
            (y1 - y0) * rng.uniform(0.3, 0.5),
            (255, 255, 255) if light else (15, 15, 15),
        )
        self.cover(x0, y0, x1, y1)

    def avatar(self, x: float, y: float, d: float) -> None:
        d = max(12, round(d))
        pic = self.lib.photo(self.rng, d, d)
        m = Image.new("L", (d, d), 0)
        dr = ImageDraw.Draw(m)
        if self.rng.random() < 0.6:
            dr.ellipse([0, 0, d - 1, d - 1], fill=255)
        else:
            dr.rounded_rectangle([0, 0, d - 1, d - 1], d * self.rng.uniform(0, 0.25), fill=255)
        self.im.paste(pic, (round(x - d / 2), round(y - d / 2)), m)
        self.cover(x - d / 2, y - d / 2, x + d / 2, y + d / 2)

    def icon(self, x: float, y: float, size: float) -> None:
        size = max(8, round(size))
        m = Image.fromarray(self.icons[self.rng.integers(len(self.icons))]).resize((size, size), Image.BILINEAR)
        self.im.paste(self._color(), (round(x), round(y)), m)

    def clutter(self) -> None:
        """Textos, iconos y paneles que no son cartas pero que a veces se les parecen."""
        rng, W, H = self.rng, self.W, self.H
        for _ in range(int(rng.integers(0, 7))):
            s = " ".join(str(rng.choice(_WORDS)) for _ in range(int(rng.integers(1, 5))))
            self.text(rng.uniform(0, W), rng.uniform(0, H), s, rng.uniform(9, 26))
        for _ in range(int(rng.integers(0, 6))):
            self.icon(rng.uniform(0, W - 30), rng.uniform(0, H - 30), rng.uniform(14, 60))
        if rng.random() < 0.35:
            # Cartas escritas como texto (registro de la mano): no son cartas de la mesa.
            x, y, size = rng.uniform(0, W * 0.7), rng.uniform(0, H * 0.8), rng.uniform(10, 20)
            font = next((f for f in self.lib.fonts if f.stem == "DejaVuSans"), self.ui_font)
            for k in range(int(rng.integers(1, 8))):
                s = " ".join(
                    f"{rng.choice([*'AKQJ98765432', '10'])}{rng.choice(list('♠♥♦♣'))}"
                    for _ in range(int(rng.integers(1, 6)))
                )
                s = f"{rng.choice(_NAMES)}: {s}" if rng.random() < 0.6 else f"[{s}]"
                self.draw.text((x, y + k * size * 1.35), s, font=self._font(size, font), fill=self._color(120, 256))
        if rng.random() < 0.3:
            # Botones o casillas claras con una letra suelta: el engaño más parecido a una carta.
            size = rng.uniform(26, 90)
            x, y = rng.uniform(0, W - size), rng.uniform(0, H - size * 1.4)
            for k in range(int(rng.integers(1, 5))):
                x0 = x + k * size * 1.1
                light = rng.random() < 0.6
                self.panel(
                    x0, y, x0 + size, y + size * rng.uniform(0.6, 1.4), self._color(215, 256) if light else None, 0.12
                )
                s = str(rng.choice([*RANKS, "10", "OK", "+", "-", "X", "1/2", "?", "Max", "BB", "x2"]))
                self.text(
                    x0 + size / 2,
                    y + size * 0.45,
                    s,
                    size * rng.uniform(0.3, 0.7),
                    self._color(0, 90) if light else None,
                )

    # --- mesas ---------------------------------------------------------------------------------

    def _deal(self) -> list[str]:
        order = self.rng.permutation(52)
        return [RANKS[k // 4] + SUITS[k % 4] for k in order]

    def _face(self, code: str, deck=None) -> tuple[str, Sprite]:
        deck = deck or self.decks[0]
        codes = getattr(deck, "codes", None)
        if codes is not None and code not in codes:
            code = codes[self.rng.integers(len(codes))]
        if codes and self.mixed:
            same = [c for c in codes if c[1] == code[1]]
            return code, deck.mixed(code, same[self.rng.integers(len(same))])
        return code, deck.face(code)

    def _backs(self) -> Sprite:
        deck = self.decks[0]
        if isinstance(deck, RealDeck):
            if deck.backs and self.rng.random() < 0.7:
                return Sprite(deck._load(deck.backs[self.rng.integers(len(deck.backs))].name), [], [])
            deck = self.back_deck
        return Sprite(deck.back(), [], [])

    def _pair(self, cx, cy, h, sprites, overlap, angle, lift, fx=None) -> tuple[float, float, float, float]:
        """Dos cartas juntas; la segunda tapa parte de la primera según `overlap`."""
        w = sprites[0][2].image.width * h / sprites[0][2].image.height
        dx = w * (1 - overlap)
        for k, (kind, code, sp) in enumerate(sprites):
            side = k - 0.5
            self.card(kind, code, sp, cx + side * dx, cy + side * lift * h, h, -side * angle, fx)
        return cx - dx / 2 - w / 2, cy - h / 2, cx + dx / 2 + w / 2, cy + h / 2

    def _fx(self):
        rng = self.rng
        r = rng.random()
        if r < 0.07:
            k = rng.uniform(0.35, 0.8)
            return lambda im: darken(im, k)
        if r < 0.09:
            k = rng.uniform(0.55, 0.85)
            return lambda im: tint_alpha(im, k)
        return None

    def table(self) -> None:
        rng, u, W, H = self.rng, self.rng.uniform, self.W, self.H
        tall = H > W
        unit = (W / 640) if tall else (H / 720)
        deal = self._deal()
        if rng.random() < 0.5:
            self.clutter()

        # Comunes, en fila.
        hb = u(58, 150) * unit * (0.85 if tall else 1)
        n = int(rng.choice([0, 3, 4, 5], p=[0.16, 0.32, 0.24, 0.28]))
        wb = hb * 0.72
        gap = wb * u(1.0, 1.28) if rng.random() < 0.85 else wb * u(0.55, 1.0)
        by = H * u(0.32, 0.5)
        bx = W / 2 - 2 * gap + u(-0.06, 0.06) * W
        if rng.random() < 0.35:
            slot = self._color(0, 160)
            mark = str(rng.choice(["fffTR", "FFFTR", "12345", "ftrxx"])) if rng.random() < 0.3 else ""
            for k in range(5):
                x = bx + k * gap
                self.panel(x - wb / 2, by - hb / 2, x + wb / 2, by + hb / 2, slot, 0.08, 0.35, None)
                self.slots.append((x - wb / 2, by - hb / 2, x + wb / 2, by + hb / 2))
                if mark:
                    self.text(x, by, mark[k], hb * 0.4, tuple(min(255, c + 40) for c in slot))
        for k in range(n):
            code, sp = self._face(deal.pop())
            up = -hb * u(0.05, 0.15) if rng.random() < 0.08 else 0
            self.card(FACE, code, sp, bx + k * gap, by + up, hb, 0 if rng.random() < 0.93 else u(-6, 6), self._fx())
        size = u(12, 26) * unit
        self.text(
            W / 2,
            by + (hb / 2 + size) * rng.choice([-1, 1]),
            f"{rng.choice(['Pot', 'Bote', 'Total', 'Pot:'])} {_money(rng)}",
            size,
        )
        if rng.random() < 0.3:
            self.text(
                W / 2,
                by + hb * 1.3,
                str(rng.choice(["POKER", "Texas Hold'em", "Club", "Mesa 1"])),
                u(18, 50) * unit,
                self._color(30, 160),
            )

        # Rivales alrededor.
        seats = int(rng.integers(1, 9))
        hv = hb * u(0.4, 0.95)
        style = {
            "overlap": u(-0.08, 0.75),
            "angle": 0 if rng.random() < 0.65 else u(4, 22),
            "lift": 0 if rng.random() < 0.7 else u(-0.08, 0.08),
            "hide": u(0, 0.55) if rng.random() < 0.45 else 0,
        }
        spots = []
        for k in range(seats):
            a = math.pi * (1.0 + (k + 0.5) / seats) + u(-0.05, 0.05)
            sx = W / 2 + math.cos(a) * W * u(0.36, 0.42)
            sy = H * 0.45 + math.sin(a) * H * u(0.3, 0.37) * (1.0 if rng.random() < 0.8 else 0.3)
            spots.append((sx, sy))
        for sx, sy in spots:
            size = u(11, 18) * unit
            pw, ph = u(90, 150) * unit, size * u(2.2, 3.4)
            if rng.random() < 0.6:
                self.avatar(sx, sy - ph * 0.8, u(40, 80) * unit)
            state = rng.random()
            top = sy
            if state < 0.75:
                if state < 0.58:
                    b = self._backs()
                    pair = [(BACK, "??", b), (BACK, "??", b)]
                else:
                    pair = [(FACE, *self._face(deal.pop())) for _ in range(2)]
                cy = sy + rng.choice([-1, 1]) * (ph / 2 + hv * 0.45)
                if style["hide"]:
                    cy = sy - ph / 2 - hv / 2 + hv * style["hide"]
                self._pair(sx + u(-4, 4), cy, hv, pair, style["overlap"], style["angle"], style["lift"], self._fx())
                if state < 0.58 and rng.random() < 0.25:
                    self.word_over(sx, cy + hv * u(-0.3, 0.4), max(9, hv * u(0.18, 0.36)))
            if rng.random() < 0.9:
                self.panel(sx - pw / 2, top - ph / 2, sx + pw / 2, top + ph / 2)
                self.cover(sx - pw / 2, top - ph / 2, sx + pw / 2, top + ph / 2)
                self.text(
                    sx,
                    top - ph * 0.22,
                    f"{rng.choice(_NAMES)}{'' if rng.random() < 0.6 else int(rng.integers(1, 999))}",
                    size,
                )
                self.text(sx, top + ph * 0.24, _money(rng), size)
            if rng.random() < 0.4:
                bxx, byy = sx + (W / 2 - sx) * u(0.25, 0.45), sy + (H * 0.45 - sy) * u(0.25, 0.45)
                self.chip(bxx, byy, u(12, 26) * unit)
                self.text(bxx + 14 * unit, byy, _money(rng), size, anchor="lm")

        # El héroe, abajo.
        hh = min(hb * u(0.85, 1.75), H * 0.36)
        hx, hy = W * u(0.42, 0.58), H * u(0.74, 0.86)
        if tall:
            hy = H * u(0.72, 0.85)
        if rng.random() < 0.94:
            pair = [(FACE, *self._face(deal.pop())) for _ in range(2)]
            overlap = u(-0.14, 0.08) if rng.random() < 0.5 else u(0.08, 0.72)
            angle = 0 if rng.random() < 0.62 else u(3, 24)
            lift = 0 if rng.random() < 0.7 else u(-0.1, 0.1)
            box = self._pair(hx, hy, hh, pair, overlap, angle, lift, self._fx())
            if rng.random() < 0.5:
                ph = hh * u(0.25, 0.45)
                top = box[3] - hh * (u(0.0, 0.5) if rng.random() < 0.6 else 0)
                self.panel(box[0] - 20, top, box[2] + 20, top + ph)
                self.cover(box[0] - 20, top, box[2] + 20, top + ph)
                self.text(hx, top + ph * 0.3, str(rng.choice(_NAMES)), ph * 0.32)
                self.text(hx, top + ph * 0.7, _money(rng), ph * 0.32)
        if rng.random() < 0.75:
            k = int(rng.integers(1, 5))
            bw, bh = u(80, 150) * unit, u(28, 58) * unit
            x = u(0.02, 0.98) * W - k * (bw + 6)
            x = max(4.0, x)
            y = H - bh - u(4, 30)
            for j in range(k):
                self.button(x + j * (bw + 6), y, x + j * (bw + 6) + bw, y + bh)
        if rng.random() < 0.8:
            sx, sy = spots[rng.integers(len(spots))] if rng.random() < 0.7 else (hx, hy - hh * 0.6)
            self.dealer(sx + u(-90, 90) * unit, sy + u(20, 70) * unit, u(14, 44) * unit)
        if rng.random() < 0.35:
            for sx, sy in spots[:2]:
                self.blind(sx + u(-90, 90) * unit, sy + u(-70, 70) * unit, u(14, 44) * unit)

    def scatter(self) -> None:
        """Cartas tiradas sin orden, para que el modelo no dependa de la forma de la mesa."""
        rng, u, W, H = self.rng, self.rng.uniform, self.W, self.H
        self.clutter()
        deal = self._deal()
        base = float(np.exp(u(math.log(34), math.log(230))))
        for _ in range(int(np.clip(rng.poisson(9), 2, 22))):
            h = float(np.clip(base * np.exp(rng.normal(0, 0.35)), 27, 270))
            deck = self.decks[rng.integers(len(self.decks))]
            x, y = u(0.04, 0.96) * W, u(0.04, 0.96) * H
            angle = 0 if rng.random() < 0.55 else u(-16, 16)
            r = rng.random()
            if r < 0.2:
                self.card(BACK, "??", self._backs(), x, y, h, angle, self._fx())
            elif r < 0.55:
                self.card(FACE, *self._face(deal.pop(), deck), x, y, h, angle, self._fx())
            else:
                m = int(rng.integers(2, 6))
                step = h * 0.72 * u(0.28, 1.1)
                fan = 0 if rng.random() < 0.6 else u(2, 12)
                for j in range(m):
                    if not deal:
                        break
                    code, sp = self._face(deal.pop(), deck)
                    self.card(
                        FACE, code, sp, x + j * step, y + (abs(j - m / 2) * fan * 0.2), h, -(j - m / 2) * fan, None
                    )
        for _ in range(int(rng.integers(0, 4))):
            self.dealer(u(0.05, 0.95) * W, u(0.05, 0.95) * H, u(12, 60))
        for _ in range(int(rng.integers(0, 4))):
            (self.chip if rng.random() < 0.6 else self.blind)(u(0, W), u(0, H), u(12, 60))
        for _ in range(int(rng.integers(0, 4))):
            x, y = u(0, 0.8) * W, u(0, 0.9) * H
            self.button(x, y, x + u(60, 180), y + u(22, 60))

    # --- acabado -------------------------------------------------------------------------------

    def compose(self) -> tuple[np.ndarray, list[Label]]:
        rng = self.rng
        r = rng.random()
        if r < 0.70:
            self.table()
        elif r < 0.95:
            self.scatter()
        else:
            self.clutter()
            self.clutter()
        self._finish_labels()
        return self._degrade(), self.labels

    def _degrade(self) -> np.ndarray:
        rng, im = self.rng, self.im
        if rng.random() < 0.16:
            # Ventana escalada por el sistema o por el emulador.
            k = rng.uniform(0.55, 0.95)
            small = im.resize((round(self.W * k), round(self.H * k)), Image.BILINEAR)
            im = small.resize((self.W, self.H), Image.BILINEAR if rng.random() < 0.7 else Image.BICUBIC)
        if rng.random() < 0.1:
            im = soften(im, rng.uniform(0.35, 0.9))
        if rng.random() < 0.3:
            k = rng.uniform(0.75, 1.2, 3) if rng.random() < 0.4 else np.full(3, rng.uniform(0.7, 1.2))
            off = rng.uniform(-12, 18)
            lut = [int(np.clip(v * k[c] + off, 0, 255)) for c in range(3) for v in range(256)]
            im = im.point(lut)
        if rng.random() < 0.4:
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=int(rng.uniform(35, 95)), subsampling=int(rng.integers(3)))
            im = Image.open(buf).convert("RGB")
        arr = np.asarray(im)
        if rng.random() < 0.04:
            arr = np.clip(arr + rng.normal(0, rng.uniform(1, 6), arr.shape), 0, 255).astype(np.uint8)
        return arr


def _run(ok: np.ndarray) -> tuple[int, int] | None:
    """El tramo seguido más largo de valores verdaderos."""
    if not ok.any():
        return None
    d = np.diff(np.concatenate([[0], ok.astype(int), [0]]))
    a, b = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
    k = int(np.argmax(b - a))
    return int(a[k]), int(b[k])
