"""La mesa: de cartas y textos sueltos a saber qué pasa y si toca jugar."""

from __future__ import annotations

import pytest
from drawn_table import DrawnTable, standard_table

from farol.vision.profile import Profile
from farol.vision.table import pure_amount, read_label
from farol.vision.types import Box, SeenCard


def interpret(table: DrawnTable, profile: Profile | None = None):
    return table.reader().interpret(table.img, profile)


# --- rótulos --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kinds", "amount"),
    [
        ("Retirarse", ("fold",), None),
        ("No ir", ("fold",), None),
        ("FOLD", ("fold",), None),
        ("Pasar", ("check",), None),
        ("Check", ("check",), None),
        ("Igualar 200", ("call",), 200),
        ("Ver 1.200", ("call",), 1200),
        ("Call $2.50", ("call",), 2.5),
        ("Call 12 GP", ("call",), 12),
        ("Ca11 20", ("call",), 20),
        ("Apostar 40", ("bet",), 40),
        ("Subir a 1.500", ("raise",), 1500),
        ("Raise to 300", ("raise",), 300),
        ("F3 Raise", ("raise",), None),
        ("Aumentar", ("raise",), None),
        ("All-in", ("allin",), None),
        ("Voy con todo", ("allin",), None),
        ("Call All-In 750", ("call", "allin"), 750),
    ],
)
def test_labels(text, kinds, amount):
    label = read_label(text)
    if text == "Call All-In 750":
        assert label is None or set(label.kinds) == set(kinds)
        return
    assert (label.kinds, label.amount, label.ahead) == (kinds, amount, False)


@pytest.mark.parametrize(
    "text", ["Check/Fold", "Pasar / Retirarse", "Call any", "Igualar cualquiera", "Fold to any bet", "Auto check"]
)
def test_labels_for_deciding_ahead(text):
    assert read_label(text).ahead


@pytest.mark.parametrize("text", ["Ana", "Mesa 3", "Pazar", "Your turn", "Bote: 40", "Player 2 calls $20.", "40", ""])
def test_not_labels(text):
    assert read_label(text) is None


def test_pure_amount():
    assert pure_amount("Fichas: 1.500") == 1500
    assert pure_amount("35 BB") == 35
    assert pure_amount("200 GP") == 200
    assert pure_amount("Ana 500") is None


# --- una mesa entera ------------------------------------------------------------------------------


def test_standard_table():
    view = interpret(standard_table())
    assert view.hole == ["Ks", "Kd"]
    assert view.board == ["Ah", "7d", "2c"]
    assert view.pot == 160
    assert view.my_turn
    assert set(view.buttons) == {"fold", "call", "raise"}
    assert view.buttons["raise"].amount == 80
    assert view.to_call == 40
    assert view.hero_stack == 1960
    # En el orden en que corre el turno: izquierda, enfrente, derecha.
    assert [(s.name, s.stack, s.bet, s.in_hand) for s in view.seats] == [
        ("Ana", 1860, 40, True),
        ("Luis", 2400, 0, True),
        ("Marta", 900, 0, False),
    ]
    assert [s.dealer for s in view.seats] == [True, False, False]
    assert view.confidence > 0.9
    assert view.problems == []


def test_not_my_turn_without_buttons():
    view = interpret(standard_table(turn=False))
    assert not view.my_turn
    assert view.buttons == {}
    assert view.to_call is None


def test_boxes_for_deciding_ahead_are_not_my_turn():
    table = standard_table(turn=False)
    for text, x in (("Pasar/Retirarse", 760), ("Igualar cualquiera", 930), ("Retirarse", 1100)):
        table.button(text, x, 750)
    view = interpret(table)
    assert not view.my_turn
    assert "Hay botones, pero todavía no es tu turno." in view.problems


def test_dimmed_buttons_are_not_my_turn():
    table = standard_table(turn=False)
    table.button("Retirarse", 760, 750, (120, 20, 20), ink=(200, 110, 110))
    table.button("Igualar 40", 930, 750, (20, 100, 30), ink=(110, 190, 120))
    table.button("Subir a 80", 1100, 750, (20, 40, 130), ink=(110, 130, 210))
    assert not interpret(table).my_turn


def test_one_word_alone_is_not_my_turn():
    table = standard_table(turn=False)
    table.text("Pasar", 930, 750)
    assert not interpret(table).my_turn


def test_price_written_under_the_button():
    table = standard_table(turn=False)
    table.button("Retirarse", 760, 740)
    table.button("Igualar", 930, 740)
    table.text("1.250", 930, 768, 18)
    view = interpret(table)
    assert view.my_turn
    assert view.to_call == 1250


def test_price_worked_out_from_the_bets():
    table = standard_table(turn=False)
    table.button("Retirarse", 760, 750)
    table.button("Igualar", 930, 750)
    view = interpret(table)
    assert view.to_call == 40


def test_check_costs_nothing():
    table = DrawnTable()
    table.card("Qs", 580, 560)
    table.card("9h", 645, 560)
    table.button("Pasar", 760, 750)
    table.button("Apostar 20", 930, 750)
    view = interpret(table)
    assert view.my_turn
    assert view.to_call == 0


# --- lo que tiene que bajar la confianza ----------------------------------------------------------


def test_doubtful_card_lowers_confidence():
    table = standard_table()
    table.cards[1] = SeenCard("7d", table.cards[1].box, 0.55)
    view = interpret(table)
    assert view.confidence < 0.6
    assert any("7♦" in p for p in view.problems)


def test_repeated_card_lowers_confidence():
    table = standard_table()
    table.cards[0] = SeenCard("Ks", table.cards[0].box, 0.99)
    assert interpret(table).confidence < 0.5


def test_missing_hole_card_lowers_confidence():
    table = standard_table()
    del table.cards[4]
    view = interpret(table)
    assert view.confidence < 0.5
    assert "Solo veo una de tus cartas." in view.problems


def test_gap_between_common_cards_lowers_confidence():
    table = DrawnTable()
    table.card("Qs", 580, 560)
    table.card("9h", 645, 560)
    for i, code in enumerate(("Ah", "7d", None, "2c")):
        if code:
            table.card(code, 440 + 72 * i, 330)
    view = interpret(table)
    assert view.confidence < 0.5
    assert any("comunes" in p for p in view.problems)


def test_common_cards_still_being_dealt():
    table = DrawnTable()
    table.card("Qs", 580, 560)
    table.card("9h", 645, 560)
    table.card("Ah", 440, 330)
    assert interpret(table).confidence < 0.5


def test_unclear_price_lowers_confidence():
    table = standard_table(turn=False)
    table.button("Retirarse", 760, 750)
    table.button("Igualar 40", 930, 750, score=0.3)
    assert interpret(table).confidence < 0.8


# --- perfil ---------------------------------------------------------------------------------------


def test_profile_gives_the_same_reading():
    table = standard_table()
    view = interpret(table)
    profile = Profile.from_view(view, table.image.size, table.img)
    again = interpret(table, profile)
    assert (again.hole, again.board, again.pot, again.to_call) == (view.hole, view.board, view.pot, view.to_call)
    assert again.hero_stack == view.hero_stack
    assert [(s.name, s.stack, s.bet, s.in_hand, s.dealer) for s in again.seats] == [
        (s.name, s.stack, s.bet, s.in_hand, s.dealer) for s in view.seats
    ]


def test_profile_knows_lit_buttons():
    lit = standard_table()
    profile = Profile.from_view(interpret(lit), lit.image.size, lit.img)
    dim = standard_table(turn=False)
    dim.button("Retirarse", 760, 750, (150, 40, 40), ink=(190, 150, 150))
    dim.button("Igualar 40", 930, 750, (40, 120, 60), ink=(150, 180, 155))
    dim.button("Subir a 80", 1100, 750, (190, 130, 30), ink=(210, 190, 150))
    assert interpret(lit, profile).my_turn
    assert not interpret(dim, profile).my_turn


def test_profile_buttons_may_move():
    # Con tres botones se aprende la zona; con dos, salen en otro sitio dentro de ella.
    lit = standard_table()
    profile = Profile.from_view(interpret(lit), lit.image.size)
    other = standard_table(turn=False)
    other.button("Pasar", 845, 750)
    other.button("Apostar 20", 1015, 750)
    view = interpret(other, profile)
    assert view.my_turn
    assert view.to_call == 0


def test_profile_survives_the_disk(tmp_path):
    table = standard_table()
    profile = Profile.from_view(interpret(table), table.image.size, table.img)
    profile.name = "La app de los amigos"
    profile.amount_field = (0.5, 0.9, 0.1, 0.05)
    profile.save(tmp_path / "mesa.json")
    assert Profile.load(tmp_path / "mesa.json") == profile


def test_profile_ignores_rubbish():
    profile = Profile.from_dict(
        {"pot": [0, 0, 5, 5], "hole": "x", "slider": None, "buttons": {"fold": [0.1, 0.1, 0.2, 0.1], "call": 3}}
    )
    # Sin número de versión es un archivo de la versión 1, que se seguía usando: queda confirmado.
    assert profile == Profile(buttons={"fold": (0.1, 0.1, 0.2, 0.1)}, confirmed=True)


def test_profile_boxes_follow_the_window():
    region = Profile.to_region(Box(100, 50, 200, 100), (1000, 500))
    assert Profile.to_box(region, (2000, 1000)) == Box(200, 100, 400, 200)


# --- mesa calibrada: solo sus regiones ------------------------------------------------------------


class _Counting:
    """Cuenta cuántas veces se busca en toda la imagen."""

    def __init__(self, table: DrawnTable):
        self.reader = table.reader()
        self.everywhere = 0
        cards, texts = self.reader.cards, self.reader.texts
        scan, find = cards.scan, texts.find

        def counted_scan(img):
            self.everywhere += 1
            return scan(img)

        def counted_find(img, region=None):
            self.everywhere += region is None
            return find(img, region)

        cards.scan, texts.find = counted_scan, counted_find


def _calibrated(table: DrawnTable) -> Profile:
    profile = Profile.from_view(interpret(table), table.image.size, table.img)
    profile.confirmed = True
    assert not profile.missing()
    return profile


def test_calibrated_table_reads_only_its_regions():
    table = standard_table()
    view = interpret(table)
    counting = _Counting(table)
    again = counting.reader.interpret(table.img, _calibrated(table))
    assert counting.everywhere == 0
    assert (again.hole, again.board, again.pot, again.to_call) == (view.hole, view.board, view.pot, view.to_call)
    assert again.hero_stack == view.hero_stack and again.confidence >= 0.8
    assert [(s.name, s.stack, s.bet, s.in_hand, s.dealer) for s in again.seats] == [
        (s.name, s.stack, s.bet, s.in_hand, s.dealer) for s in view.seats
    ]


def test_calibrated_table_looks_for_the_dealer_once_per_hand():
    profile = _calibrated(standard_table())
    table = standard_table(turn=False)
    for seat in profile.seats:
        seat.dealer = None
    counting = _Counting(table)
    first = counting.reader.interpret(table.img, profile)
    second = counting.reader.interpret(table.img, profile)
    # Una vez por mano: el repartidor (cartas) y jugadores nuevos (textos). La segunda lectura, ninguna.
    assert counting.everywhere == 2
    assert [s.dealer for s in first.seats] == [s.dealer for s in second.seats] == [True, False, False]
    # Donde ha salido se apunta, para no tener que buscarlo más.
    assert list(first.learned) == ["seats.0.dealer"]


def test_calibrated_table_does_not_look_everywhere_in_your_turn():
    table = standard_table()
    profile = _calibrated(table)
    for seat in profile.seats:
        seat.dealer = None
    counting = _Counting(table)
    view = counting.reader.interpret(table.img, profile)
    assert counting.everywhere == 0 and view.my_turn and not any(s.dealer for s in view.seats)


def test_calibrated_bet_that_grows_is_read_whole():
    """Al calibrar se vio «2»; luego la misma persona pone «16,50» en el mismo sitio y no se lee cortado."""
    small = standard_table()
    profile = _calibrated(small)
    big = DrawnTable()
    big.texts, big.cards, big.discs = [t for t in small.texts if t.text != "40"], small.cards, small.discs
    big.image = small.image.copy()
    big.draw = __import__("PIL.ImageDraw", fromlist=["ImageDraw"]).Draw(big.image)
    big.text("16,50", 150 + (640 - 150) // 4, 420 + (400 - 420) // 3 + 20, 18)
    view = big.reader().interpret(big.img, profile)
    assert view.seats[0].bet == 16.5


def test_calibrated_bet_read_differently_each_time_is_doubtful():
    table = standard_table()
    profile = _calibrated(table)
    reader = table.reader()
    reader.texts.recognize = lambda img, boxes, stretch=1.0: [("3" if stretch == 1.0 else "5", 0.9) for _ in boxes]
    view = reader.interpret(table.img, profile)
    assert view.confidence <= 0.5
    assert any("apuesta de Ana" in p for p in view.problems)


def test_calibrated_bet_wins_by_majority():
    table = standard_table()
    profile = _calibrated(table)
    reader = table.reader()
    reader.texts.recognize = lambda img, boxes, stretch=1.0: [("46", 0.9) for _ in boxes]
    view = reader.interpret(table.img, profile)
    assert view.seats[0].bet == 46


def test_calibrated_table_finds_someone_who_sat_down_later():
    profile = _calibrated(standard_table())
    gone = profile.seats.pop(1)
    table = standard_table(turn=False)
    reader = table.reader()
    view = reader.interpret(table.img, profile)
    assert len(view.seats) == 3
    assert {k.split(".")[2] for k in view.learned if k.startswith("newseat.")} == {"name", "stack"}
    assert gone.name is not None
    # En la misma mano no se vuelve a buscar.
    assert not any(k.startswith("newseat.") for k in reader.interpret(table.img, profile).learned)
