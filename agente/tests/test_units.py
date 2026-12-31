"""Unidades: «Fichas (puntos)» no convierte nada; «Céntimos y euros» lo pasa todo a céntimos."""

import pytest

from farol.service import clean_settings
from farol.vision.table import TableReader, _to_cents, pure_amount
from farol.vision.text import Bare, find_amounts, set_money
from farol.vision.types import Box, Button, Seat, TableView


@pytest.fixture
def cents():
    set_money("centimos")
    pure_amount.cache_clear()
    yield
    set_money("puntos")
    pure_amount.cache_clear()


def _value(text):
    return find_amounts(text)[0][0]


def test_points_keep_the_number():
    for text, value in [("6 c", 6), ("16", 16), ("12,02", 12.02), ("Bote 12", 12), ("Tú 73", 73)]:
        assert _value(text) == value


def test_cents_and_euros(cents):
    assert _value("4 c") == 4 and not isinstance(_value("4 c"), Bare)
    assert _value("3,47 €") == 347
    assert _value("12,02") == 1202
    assert _value("Bote 102,36") == 10236
    assert isinstance(_value("☀ 2"), Bare)
    assert pure_amount("6 c") == 6


def test_bare_numbers_follow_what_they_are(cents):
    view = TableView(pot=Bare(12), hero_stack=Bare(73), hero_bet=4.0)
    view.seats = [Seat(Box(0, 0, 1, 1), stack=Bare(2), bet=Bare(2)), Seat(Box(0, 0, 1, 1), stack=347.0)]
    view.buttons = {"call": Button("call", "Call 2", Box(0, 0, 1, 1), Bare(2))}
    _to_cents(view, {"stack": 100, "bet": 1})
    assert (view.pot, view.hero_stack, view.hero_bet) == (12, 7300, 4)
    assert [(s.stack, s.bet) for s in view.seats] == [(200, 2), (347, 0)]
    assert view.buttons["call"].amount == 2


def test_the_setting_is_kept_clean():
    assert clean_settings({})["money"] == "puntos"
    s = clean_settings({"money": "centimos", "stack_euros": False, "bet_euros": True})
    assert (s["money"], s["stack_euros"], s["bet_euros"]) == ("centimos", False, True)
    assert clean_settings({"money": "raro"})["money"] == "puntos"


def test_reader_switches_mode():
    reader = TableReader.__new__(TableReader)
    reader._crops = {}
    reader.set_money("centimos", stack_euros=False)
    try:
        assert _value("1,50") == 150 and reader.bare == {"stack": 1, "bet": 1}
    finally:
        reader.set_money("puntos")
    assert _value("1,50") == 1.5
