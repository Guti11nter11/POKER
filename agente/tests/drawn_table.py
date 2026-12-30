"""Una mesa de póker dibujada a mano para probar la visión sin depender de ninguna app."""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from farol.vision.table import TableReader
from farol.vision.types import Box, SeenCard, SeenText

WIDTH, HEIGHT = 1280, 800


class DrawnTable:
    """Apunta textos y cartas en su sitio. Da la imagen y un lector que «ve» justo eso."""

    def __init__(self, width: int = WIDTH, height: int = HEIGHT):
        self.image = Image.new("RGB", (width, height), (24, 92, 60))
        self.draw = ImageDraw.Draw(self.image)
        self.texts: list[SeenText] = []
        self.cards: list[SeenCard] = []
        self.discs: list[SeenCard] = []

    def text(self, text: str, x: int, y: int, size: int = 20, ink=(245, 245, 245), score: float = 0.97) -> Box:
        """Escribe un texto centrado en (x, y)."""
        font = ImageFont.load_default(size)
        x0, y0, x1, y1 = (round(v) for v in self.draw.textbbox((x, y), text, font=font, anchor="mm"))
        self.draw.text((x, y), text, font=font, fill=ink, anchor="mm")
        box = Box(x0 - 3, y0 - 4, x1 - x0 + 6, y1 - y0 + 8)
        self.texts.append(SeenText(text, box, score))
        return box

    def button(self, text: str, x: int, y: int, color=(40, 60, 150), ink=(245, 245, 245), score: float = 0.97) -> Box:
        self.draw.rounded_rectangle([x - 75, y - 24, x + 75, y + 24], 8, fill=color)
        return self.text(text, x, y, ink=ink, score=score)

    def card(self, code: str, x: int, y: int, height: int = 90, score: float = 0.99) -> Box:
        """Pone una carta con la esquina en (x, y). Solo se dibuja el papel: el código lo da el lector falso."""
        box = Box(x, y, round(height * 0.7), height)
        color = (150, 40, 40) if code == "??" else (250, 250, 250)
        self.draw.rounded_rectangle([x, y, x + box.w, y + box.h], 5, fill=color)
        self.cards.append(SeenCard(code, box, score))
        return box

    def player(self, name: str, stack: str, x: int, y: int, holds: bool = True, bet: str = "") -> None:
        """Un rival con sus dorsos encima y su apuesta hacia el centro de la mesa."""
        self.text(name, x, y, 18)
        self.text(stack, x, y + 24, 18)
        if holds:
            self.card("??", x - 30, y - 62, 42)
            self.card("??", x + 2, y - 62, 42)
        if bet:
            self.text(bet, x + (WIDTH // 2 - x) // 4, y + (HEIGHT // 2 - y) // 3 + 20, 18)

    @property
    def img(self) -> np.ndarray:
        return np.asarray(self.image)

    def reader(self) -> TableReader:
        return TableReader(cards=_Cards(self), texts=_Texts(self))


def _shared(a: Box, b: Box) -> float:
    """Parte de `a` que cae dentro de `b`."""
    w = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
    h = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
    return w * h / (a.w * a.h) if w > 0 and h > 0 else 0.0


class _Cards:
    def __init__(self, table: DrawnTable):
        self.table = table

    def scan(self, img):
        return list(self.table.cards), list(self.table.discs)

    def read(self, img, box):
        return next((c for c in self.table.cards if _shared(c.box, box) > 0.6), None)

    def disc(self, img, box):
        return max((d.score for d in self.table.discs if _shared(d.box, box) > 0.6), default=0.0)


class _Texts:
    def __init__(self, table: DrawnTable):
        self.table = table

    def find(self, img, region=None):
        return [t for t in self.table.texts if region is None or _shared(t.box, region) > 0.6]

    def recognize(self, img, boxes, stretch=1.0):
        out = []
        for x0, y0, x1, y1 in boxes:
            box = Box(x0, y0, x1 - x0, y1 - y0)
            hit = next((t for t in self.table.texts if _shared(t.box, box) > 0.6), None)
            out.append((hit.text, hit.score) if hit else ("", 0.0))
        return out


def standard_table(turn: bool = True) -> DrawnTable:
    """Una mesa normal de cuatro en el flop: Ana ha apostado 40 y le toca al héroe."""
    t = DrawnTable()
    for i, code in enumerate(("Ah", "7d", "2c")):
        t.card(code, 440 + 72 * i, 330)
    t.card("Ks", 580, 560)
    t.card("Kd", 645, 560)
    t.text("Yo", 640, 665, 18)
    t.text("1.960", 640, 688, 18)
    t.player("Ana", "1.860", 150, 420, bet="40")
    t.player("Luis", "2.400", 640, 110)
    t.player("Marta", "900", 1120, 420, holds=False)
    t.text("Bote: 160", 640, 290)
    t.text("Ciegas 10/20", 90, 20, 16)
    t.discs.append(SeenCard("D", Box(215, 455, 24, 24), 0.9))
    if turn:
        t.button("Retirarse", 760, 750, (150, 40, 40))
        t.button("Igualar 40", 930, 750, (40, 120, 60))
        t.button("Subir a 80", 1100, 750, (190, 130, 30))
    return t
