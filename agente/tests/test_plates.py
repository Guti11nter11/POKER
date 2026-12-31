"""Capturas reales de la mesa del usuario: cartas boca abajo, barra del turno y círculo naranja."""

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from farol.vision.profile import Profile
from farol.vision.table import TableReader, _Table, pure_amount, without_orange
from farol.vision.types import Box, Seat

HERE = Path(__file__).parent / "capturas"
# captura: (lo que debe quedar tras quitar el círculo, sigue en la mano, le toca)
CASES = {
    "rival_en_mano": (["taranto16", "256"], True, False),
    "rival_retirado": (["Gabipapik", "1.184"], False, False),
    "rival_sin_cartas": (["Gabipapik", "472"], None, True),
    "rival_allin": (["David63P", "456", "0"], True, False),
    "mi_placa_turno": (["10", "K", "Gutinter12", "436"], None, True),
    "rival_con_dorsos": (["Gutinter12", "496"], None, True),
    "rival_jose": (["josemanue71", "220"], True, False),
    "rival_damian": (["Damianaves", "302"], True, False),
}


@pytest.fixture(scope="module")
def reader():
    return TableReader()


@pytest.mark.parametrize("name", CASES)
def test_real_plates(reader, name):
    texts_left, in_hand, acting = CASES[name]
    img = np.asarray(Image.open(HERE / f"{name}.png").convert("RGB"))
    big = np.asarray(Image.fromarray(img).resize((img.shape[1] * 3, img.shape[0] * 3)))
    kept = without_orange(big, reader.texts.find(big))
    assert [t.text for t in kept] == texts_left
    name_t = next(t for t in kept if not t.text[0].isdigit() and len(t.text) > 2)
    stack_t = next(t for t in kept if t.box.y > name_t.box.y and t.text[0].isdigit())
    x0, y0 = min(name_t.box.x, stack_t.box.x), name_t.box.y
    x1 = max(name_t.box.x + name_t.box.w, stack_t.box.x + stack_t.box.w)
    seat = Seat(Box(x0, y0, x1 - x0, stack_t.box.y + stack_t.box.h - y0), stack=pure_amount(stack_t.text))
    _Table(reader, big, (big.shape[1], big.shape[0]), Profile())._look_at_plate(seat)
    assert (seat.in_hand, seat.acting) == (in_hand, acting)


def test_whole_table_at_showdown(reader):
    """Final de mano: tú te has retirado (se ve tu avatar) y dos rivales enseñan sus cartas arriba."""
    img = np.asarray(Image.open(HERE / "mesa_entera_final.png").convert("RGB"))
    view = reader.interpret(img)
    assert view.board == ["6h", "6d", "Ts", "As", "8c"] and view.pot == 596
    assert view.hole == []  # las de josemanue71 no son las tuyas
    assert view.hero_stack == 252
    assert {s.name for s in view.seats} == {"Hsr14", "josemanue71"}
    assert all(s.bet == 0 for s in view.seats)  # el círculo «100» no es una apuesta


@pytest.mark.parametrize(
    "name, turn, acting, folded",
    [
        ("tema2_turno_rival", False, "adrian82", None),  # casillas de adelanto: no son tu turno
        ("tema2_mi_turno", True, None, None),
        ("tema2_tiempo_extra", True, None, "adrian82"),  # tu barra en naranja (tiempo extra); tiburón = se retiró
    ],
)
def test_tournament_table_other_theme(reader, name, turn, acting, folded):
    """Mesa de 7 con otro tema (madera, dorsos rojos) y el panel del torneo arriba a la izquierda."""
    view = reader.interpret(np.asarray(Image.open(HERE / f"{name}.png").convert("RGB")))
    assert view.my_turn is turn and view.pot == 105
    assert view.hero_bet == 0  # el montón «30» de la izquierda es el bote, no tu apuesta
    assert len(view.seats) == 5 and all(s.name for s in view.seats)
    assert [acting in (s.name or "") for s in view.seats if s.acting] == ([True] if acting else [])
    assert [folded in (s.name or "") for s in view.seats if s.in_hand is False] == ([True] if folded else [])
    assert sorted(s.bet for s in view.seats if s.bet) == [25, 50]


def test_tournament_end_of_hand(reader):
    """Final de mano: ercasi14 gana sin enseñar (dorsos y «WINNER»), los demás retirados (avatares)."""
    view = reader.interpret(np.asarray(Image.open(HERE / "tema2_final_mano.png").convert("RGB")))
    assert view.board == ["7h", "2s", "Qh", "9d", "3d"] and view.pot == 3465 and view.hero_stack == 1522
    assert [s.name for s in view.seats if s.in_hand] == ["ercasi14"]
    assert all(s.bet == 0 for s in view.seats)  # el círculo «50» de JOSEMONFOR no es una apuesta
    assert [s.name for s in view.seats if s.dealer] == ["ivanadrian82"]
