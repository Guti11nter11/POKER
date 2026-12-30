"""Los textos: entender cantidades escritas de mil maneras y leer renglones de una imagen."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from farol.vision.text import TextReader, parse_amount
from farol.vision.types import Box


@pytest.mark.parametrize(
    ("text", "amount"),
    [
        # Miles y decimales, a la española y a la inglesa.
        ("1.234", 1234),
        ("1,234", 1234),
        ("1.234,56", 1234.56),
        ("1,234.56", 1234.56),
        ("1.234.567", 1234567),
        ("1 200", 1200),
        ("1'500", 1500),
        ("0,50", 0.5),
        ("0.250", 0.25),
        ("12.5", 12.5),
        (".50", 0.5),
        # Abreviaturas.
        ("12,5K", 12500),
        ("3M", 3_000_000),
        ("1.2k", 1200),
        ("2 mil", 2000),
        # Monedas y ciegas.
        ("€2,40", 2.4),
        ("2,40 €", 2.4),
        ("$1", 1),
        ("40 BB", 40),
        ("12.5bb", 12.5),
        ("200 GP", 200),
        ("50¢", 0.5),
        # Con algo delante o detrás.
        ("Pot: 1,200", 1200),
        ("Igualar 200", 200),
        ("Subir a 1.500", 1500),
        ("Bote: 3.450 fichas", 3450),
        # Letras que en realidad son cifras.
        ("1O0", 100),
        ("l00", 100),
        ("$1l0", 110),
        ("2.OOO", 2000),
        ("Call $2O", 20),
        ("S500", 500),
        ("Cal1 200", 200),
    ],
)
def test_amounts(text, amount):
    assert parse_amount(text) == pytest.approx(amount)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Igualar",
        "All-in",
        "Olga",
        "Lolo",
        "Cal1",
        # Hay cifras, pero no son dinero.
        "50%",
        "12:45",
        "1/2",
        "3-bet",
        "1st",
        "Mesa #4",
        # Se ha perdido una cifra por delante: mejor no saberlo.
        ",900",
    ],
)
def test_not_amounts(text):
    assert parse_amount(text) is None


# --- lectura --------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def reader() -> TextReader:
    return TextReader()


@pytest.fixture(scope="module")
def screen() -> np.ndarray:
    image = Image.new("RGB", (900, 720), (22, 70, 52))
    draw = ImageDraw.Draw(image)
    for text, xy, size, ink in (
        ("Bote: 1.250", (450, 200), 26, (250, 240, 200)),
        ("Igualar 200", (300, 640), 22, (255, 255, 255)),
        ("Subir a 400", (600, 640), 22, (255, 220, 120)),
        ("Marta", (120, 300), 18, (230, 230, 230)),
        ("$3,475.50", (120, 330), 18, (230, 230, 230)),
    ):
        draw.text(xy, text, font=ImageFont.load_default(size), fill=ink, anchor="mm")
    return np.asarray(image)


def test_reads_a_screen(reader, screen):
    texts = reader.find(screen)
    assert [t.text for t in texts] == ["Bote: 1.250", "Marta", "$3,475.50", "Igualar 200", "Subir a 400"]
    assert min(t.score for t in texts) > 0.5
    pot = texts[0].box
    assert pot.x < 450 < pot.x + pot.w
    assert pot.y < 200 < pot.y + pot.h


def test_reads_only_a_region(reader, screen):
    texts = reader.find(screen, Box(200, 610, 200, 60))
    assert [t.text for t in texts] == ["Igualar 200"]
    # Las cajas siguen siendo de la imagen entera.
    assert texts[0].box.y > 600


def test_nothing_to_read(reader):
    assert reader.find(np.full((300, 400, 3), 90, np.uint8)) == []
    assert reader.find(np.zeros((300, 400, 3), np.uint8), Box(390, 290, 50, 50)) == []


def test_same_line_reads_the_same_in_any_company(reader, screen):
    # Una cantidad no puede cambiar porque aparezca otro texto en pantalla.
    boxes = reader.lines(screen)
    together = TextReader().recognize(screen, boxes)
    apart = [TextReader().recognize(screen, [b])[0] for b in boxes]
    assert [t for t, _ in together] == [t for t, _ in apart]
    assert [s for _, s in together] == pytest.approx([s for _, s in apart], abs=1e-3)


def test_box_past_the_edge_does_not_break():
    """Una caja que se sale de la captura no tumba al piloto (pasó en Windows con un texto en el borde)."""
    import numpy as np

    from farol.vision.text import TextReader

    img = np.full((80, 200, 3), 30, np.uint8)
    got = TextReader().recognize(img, [(150, 40, 260, 95), (-10, -5, 20, 10), (300, 300, 320, 320)])
    assert len(got) == 3
