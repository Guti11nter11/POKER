"""Torneo: de lo que enseña el recuadro de datos a lo que el motor necesita para contar en premio."""

import numpy as np
import pytest
from PIL import Image

from farol.prizes import Tournament
from farol.vision.table import TableReader, read_standing
from farol.vision.types import Box, SeenText


@pytest.fixture(scope="module")
def reader():
    return TableReader()


def test_reads_place_and_paid_places():
    texts = [
        SeenText("Nivel actual:", Box(9, 3, 60, 15), 0.9),
        SeenText("Posiciones pagadas:10", Box(7, 25, 118, 17), 0.9),
        SeenText("7/11", Box(105, 73, 33, 16), 0.9),
        SeenText("Mi posición:", Box(8, 74, 61, 15), 0.9),
    ]
    assert read_standing(texts) == {"paid": 10, "rank": 7, "left": 11}
    assert read_standing([SeenText("Mi posición: 48 / 194", Box(4, 105, 160, 18), 0.9)]) == {"rank": 48, "left": 194}
    # Un puesto mayor que los que quedan es una mala lectura.
    assert read_standing([SeenText("Mi posición: 480/194", Box(4, 105, 160, 18), 0.9)]) is None


@pytest.mark.parametrize(
    "name, expected",
    [
        ("tema2_datos_torneo_1.png", {"paid": 10, "rank": 7, "left": 11}),
        ("tema2_datos_torneo_4.png", {"rank": 48, "left": 194}),
    ],
)
def test_reads_the_box_on_real_tables(reader, name, expected):
    img = np.asarray(Image.open(f"tests/capturas/{name}").convert("RGB"))
    assert reader.interpret(img, None).standing == expected


def test_ten_percent_of_entrants_unless_the_app_says():
    now = [0.0]
    t = Tournament(clock=lambda: now[0])
    assert t.prizes() is None
    t.see({"rank": 18, "left": 199}, bb=20)
    t.see({"rank": 48, "left": 194}, bb=20)
    # Han caído cinco, pero los inscritos siguen siendo 199: cobran 20.
    assert t.prizes() == {"left": 194, "paid": 20}
    t.see({"rank": 40, "left": 150, "paid": 30}, bb=40)
    assert t.prizes() == {"left": 150, "paid": 30}
    # Sin ver el recuadro en diez minutos, se juega por fichas.
    now[0] = 700.0
    assert t.prizes() is None


def test_lower_blinds_mean_another_tournament():
    t = Tournament(clock=lambda: 0.0)
    t.see({"rank": 3, "left": 180}, bb=400)
    t.see({"rank": 30, "left": 45}, bb=20)
    assert t.prizes() == {"left": 45, "paid": 4}
