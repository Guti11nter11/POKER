"""Las cartas: encontrarlas en una pantalla, leerlas y no inventarse ninguna."""

from __future__ import annotations

import time

import numpy as np
import pytest
from drawn_cards import draw_card
from PIL import Image, ImageDraw, ImageFont

from farol.vision.cards import RANKS, SUITS, CardReader, card_crop
from farol.vision.types import Box


@pytest.fixture(scope="module")
def reader() -> CardReader:
    return CardReader()


def felt(width: int = 1280, height: int = 720) -> Image.Image:
    """Un tapete con algo de degradado, como los de casi cualquier app."""
    y, x = np.mgrid[0:height, 0:width]
    light = 1.15 - 0.6 * np.hypot(x / width - 0.5, y / height - 0.5)
    return Image.fromarray((np.array([28, 104, 66]) * light[..., None]).clip(0, 255).astype(np.uint8))


def place(table: Image.Image, code: str, x: int, y: int, height: int) -> Box:
    card = draw_card(code, height)
    table.paste(card, (x, y), card)
    return Box(x, y, *card.size)


def overlap(a: Box, b: Box) -> float:
    w = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
    h = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
    shared = max(0, w) * max(0, h)
    return shared / (a.w * a.h + b.w * b.h - shared)


@pytest.mark.parametrize("height", [44, 96, 170])
def test_reads_the_whole_deck(reader, height):
    step = round(height * 0.7) + 14
    columns = 1240 // step
    codes = [r + s for s in SUITS for r in RANKS]
    good = 0
    for at in range(0, len(codes), columns):
        table = felt(1280, height + 60)
        boxes = {code: place(table, code, 20 + k * step, 30, height) for k, code in enumerate(codes[at : at + columns])}
        seen = reader.find(np.asarray(table))
        for code, box in boxes.items():
            hit = next((c for c in seen if overlap(c.box, box) > 0.6), None)
            assert hit is not None, f"no ha visto {code}"
            assert hit.code == code or hit.score < 0.8, f"{code} leída como {hit.code} con {hit.score:.2f}"
            good += hit.code == code
    assert good >= 50


def test_finds_everything_on_a_table(reader):
    table = felt()
    expected = {}
    for k, code in enumerate(("Qh", "7c", "Td", "2s", "Kc")):
        expected[code] = place(table, code, 400 + 96 * k, 270, 124)
    place(table, "As", 570, 520, 150)
    expected["Ad"] = place(table, "Ad", 630, 520, 150)
    backs = [place(table, "??", x, y, 60) for x, y in ((150, 300), (180, 300), (1050, 120), (1080, 120))]
    seen = reader.find(np.asarray(table))
    assert sorted(c.code for c in seen if c.code != "??") == sorted([*expected, "As"])
    assert min(c.score for c in seen if c.code != "??") > 0.8
    for code, box in expected.items():
        assert overlap(next(c.box for c in seen if c.code == code), box) > 0.75
    # De dos dorsos montados puede verse uno solo, pero no puede faltar ninguna pareja.
    covers = [c.box for c in seen if c.code == "??"]
    assert {i // 2 for i, b in enumerate(backs) for c in covers if overlap(b, c) > 0.4} == {0, 1}


def test_an_interface_is_not_a_card(reader):
    screen = felt()
    draw = ImageDraw.Draw(screen)
    for k, text in enumerate(("Retirarse", "Igualar 40", "Subir a 80")):
        draw.rounded_rectangle([700 + 180 * k, 640, 860 + 180 * k, 700], 10, fill=(40, 70, 160))
        draw.text((780 + 180 * k, 670), text, font=ImageFont.load_default(22), fill="white", anchor="mm")
    for x, color in ((300, (200, 60, 60)), (340, (60, 90, 200)), (380, (240, 240, 240))):
        draw.ellipse([x, 400, x + 34, 434], fill=color, outline="white", width=4)
    draw.rectangle([60, 60, 200, 250], fill=(245, 245, 245))
    draw.text((130, 155), "Hola", font=ImageFont.load_default(40), fill="black", anchor="mm")
    assert [c for c in reader.find(np.asarray(screen)) if c.score > 0.6] == []


def test_reads_a_known_region(reader):
    table = felt()
    box = place(table, "9h", 600, 500, 130)
    img = np.asarray(table)
    exact = reader.read(img, box)
    assert (exact.code, exact.score > 0.8) == ("9h", True)
    # Una región marcada a mano nunca ajusta del todo.
    loose = reader.read(img, Box(box.x - 9, box.y - 8, box.w + 20, box.h + 14))
    assert loose.code == "9h"
    assert overlap(loose.box, box) > 0.75
    assert reader.read(img, Box(200, 200, 90, 130)) is None


def test_same_pixels_same_answer(reader):
    table = felt()
    box = place(table, "Js", 600, 500, 120)
    img = np.asarray(table)
    first = reader.read(img, box)
    start = time.perf_counter()
    assert reader.read(img.copy(), box) == first
    assert time.perf_counter() - start < 0.02


def test_crop_outside_the_image():
    img = np.zeros((50, 50, 3), np.uint8)
    assert card_crop(img, (-40.0, -40.0, 20.0, 30.0)).shape == (96, 72, 3)
    assert card_crop(img, (200.0, 200.0, 220.0, 230.0)).min() == 114
