"""Capturas reales de la mesa del usuario: cartas boca abajo, barra del turno y círculo naranja."""

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from farol.follower import Follower
from farol.storage import Rivals
from farol.vision.profile import Profile, SeatRegions
from farol.vision.table import (
    TableReader,
    _clean_name,
    _join_pieces,
    _mark_away_seats,
    _one_per_place,
    _Table,
    pure_amount,
    without_orange,
)
from farol.vision.types import Box, Seat, SeenText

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


@pytest.mark.parametrize("text", ["Casino", "CASINO", "Casino 7", "CASlNO", "SALIÓ DE LA MESA", "SALIÓDELAMESA"])
def test_interface_and_departure_texts_are_not_player_names(text):
    assert not _Table._is_name(SeenText(text, Box(10, 10, 120, 18), 0.99))


# Trozos del cartel que lee una zona aprendida que lo pilla a medias, y «CASINO» con una letra mal leída: en la
# captura del 1 de enero salían como jugadores «SALIÓ DELAMESA» y «CASINO».
@pytest.mark.parametrize(
    "text",
    [
        "SALIÓ DELAMES",
        "DELAMESA",
        "SALIO DE LA M",
        "LA MESA",
        "1 SALIÓ DELAMES",
        "SAL1Ó DE LA MESA",
        "SALIÓ DE LA MFSA",
        "CASIN0",
        "GASINO",
        "CAS1NO",
        "Levantarse",
        "SALIO DE",
        "DELAMFSA",
        "SALIÓ DELAMFS",
        "CASIND",
        # Los botones de tamaño de apuesta, cortados en el borde de la captura («MÁ» + el 450 del recuadro).
        "MÁ",
        "MÍN.",
        "MÁX.",
    ],
)
def test_pieces_of_the_banner_and_app_labels_are_not_names(text):
    assert not _Table._is_name(SeenText(text, Box(10, 10, 120, 18), 0.99))


@pytest.mark.parametrize(
    "text",
    [
        "jelizondoh",
        "MASA02222",
        "LAPA4A",
        "Francisc177",
        "Rosalio7",
        "Salvador",
        "Delamar",
        "KRISUNO",
        # Nombres de verdad parecidos al cartel o a «CASINO»: con una letra de margen desaparecían de la mesa.
        "Saliou",
        "Salido",
        "Odelia",
        "Delamo",
        "Casio",
        "Casini",
        "Casano",
        "Cosino",
        "Casina",
        "Casimo",
        "Caino",
    ],
)
def test_real_names_are_still_names(text):
    assert _Table._is_name(SeenText(text, Box(10, 10, 90, 18), 0.99))


def test_stack_digits_after_the_name_are_dropped():
    assert _clean_name("KRISUNO 15028") == "KRISUNO"
    assert _clean_name("Fernili8 704") == "Fernili8"
    assert _clean_name("Gutinter12") == "Gutinter12"
    assert _clean_name("007") == "007"
    # Un número corto puede ser parte del nombre: «Rival 3», «Ana 23».
    assert _clean_name("Rival 3") == "Rival 3"
    assert _clean_name("Ana 23") == "Ana 23"
    assert _clean_name("Pepe 1.500") == "Pepe"


def test_a_name_split_in_two_pieces_is_joined():
    name = [SeenText("LAP", Box(599, 366, 30, 18), 1.0), SeenText("4A", Box(638, 366, 17, 18), 1.0)]
    assert [t.text for t in _join_pieces(name)] == ["LAP4A"]
    # Ni el botón de repartidor, ni una apuesta, ni lo que está lejos se pegan al nombre.
    near = [
        SeenText("jelizondoh", Box(159, 367, 68, 18), 1.0),
        SeenText("D", Box(232, 367, 12, 18), 1.0),
        SeenText("75", Box(235, 367, 20, 18), 1.0),
        SeenText("AB", Box(300, 367, 20, 18), 1.0),
    ]
    assert [t.text for t in _join_pieces(near)] == ["jelizondoh", "D", "75", "AB"]
    # Ni un estado de la placa: «Ana» + «Fold» no es «AnaFold».
    fold = [SeenText("Ana", Box(0, 0, 30, 18), 1.0), SeenText("Fold", Box(34, 0, 30, 18), 1.0)]
    assert [t.text for t in _join_pieces(fold)] == ["Ana", "Fold"]


def test_a_zone_on_top_of_a_plate_is_not_another_player():
    """Una zona aprendida sobre el cartel «SALIÓ DE LA MESA» caía justo encima de la placa de jelizondoh: eran
    dos asientos y la mesa tenía un jugador de más. Se queda la placa con nombre y fichas, y se lleva el aviso."""
    banner = Seat(Box(137, 297, 135, 46), name="SALIO DE", left_table=True)
    plate = Seat(Box(148, 360, 92, 44), name="jelizondoh", stack=1568)
    other = Seat(Box(15, 205, 95, 45), name="KRISUNO", stack=15028)
    far_below = Seat(Box(20, 330, 95, 45), name="Ana", stack=300)
    seats = [banner, plate, other, far_below]
    kept = [seats[i] for i in _one_per_place(seats)]
    assert [s.name for s in kept] == ["jelizondoh", "KRISUNO", "Ana"]
    assert plate.left_table


def test_a_bet_next_to_the_level_badge_is_a_bet():
    """KRISUNO apostaba 75 justo a la derecha de su círculo de nivel y, con la mesa aprendida, se tiraba: el
    círculo va en la esquina, más arriba que el nombre, y la apuesta va a la altura del nombre."""
    plate = Box(29, 207, 70, 46)
    name_line = 219.5
    bet = SeenText("75", Box(122, 208, 26, 21), 1.0)
    badge = SeenText("73", Box(100, 200, 18, 14), 1.0)
    assert not _Table._badge(bet, plate, name_line)
    assert _Table._badge(badge, plate, name_line)


def test_away_banners_are_assigned_to_the_seat_below_without_duplicates():
    seats = [
        Seat(Box(100, 200, 110, 48), name="Ana", stack=200, in_hand=True),
        Seat(Box(500, 200, 110, 48), name="Luis", stack=200, in_hand=True),
    ]
    # La app muestra un aviso pegado a la placa y, a veces, otro rótulo flotante más arriba.
    texts = [
        SeenText("SALIÓ DE LA MESA", Box(105, 155, 140, 18), 0.99),
        SeenText("SALIÓDELAMESA", Box(112, 112, 150, 18), 0.95),
    ]
    _mark_away_seats(seats, texts)
    assert seats[0].left_table and seats[0].in_hand is True
    assert not seats[1].left_table and seats[1].in_hand is True
    # Dos avisos del mismo jugador siguen siendo un único asiento.
    assert len(seats) == 2
    assert "away" in seats[0].regions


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


def test_waiting_for_a_rebuy(reader):
    """Entre manos, «Esperando a que los jugadores realicen la recompra»: ivanadrian82 con 0 y su avatar."""
    view = reader.interpret(np.asarray(Image.open(HERE / "tema2_recompra.png").convert("RGB")))
    assert not view.my_turn and view.hole == [] and view.board == []
    # Con 0 fichas y su avatar a la vista no juega: o no sale, o sale fuera de la mano.
    assert not any("adrian" in s.name and s.in_hand for s in view.seats)
    assert len(view.seats) >= 4


def test_my_all_in_won(reader):
    view = reader.interpret(np.asarray(Image.open(HERE / "tema2_allin_ganado.png").convert("RGB")))
    assert view.hole == ["Jh", "Js"] and view.board == ["3d", "6d", "4d", "2s", "Jd"]
    assert view.pot == 3134 and view.hero_stack == 0 and view.hero_bet == 0
    assert [s.name for s in view.seats if s.in_hand] == [next(s.name for s in view.seats if "JOSE" in s.name)]
    assert any(s.name == "to_die4" and s.stack == 3000 for s in view.seats)


@pytest.mark.parametrize("name, turn", [("tema2_flop_turno_rival", False), ("tema2_flop_mi_turno", True)])
def test_tournament_flop(reader, name, turn):
    """Flop en el torneo: «Desconectado» encima de un avatar, casilla «○ Pasar/Retirarse» si no te toca."""
    view = reader.interpret(np.asarray(Image.open(HERE / f"{name}.png").convert("RGB")))
    assert view.hole == ["9c", "4h"] and view.board == ["Js", "Ac", "4s"] and view.pot == 920
    assert view.my_turn is turn and view.hero_stack == 2894
    assert view.hero_bet == 0  # el «9» que sale del dibujo de tu avatar no es una apuesta
    assert sorted(s.name[:4] for s in view.seats if s.in_hand) == ["Dav2", "erca", "to_d"]
    assert [s.name for s in view.seats if s.acting] == (["to_die4"] if not turn else [])
    if turn:
        assert view.buttons["bet"].amount == 200 and view.to_call == 0


HAND = json.loads((HERE / "tema2_mano_completa.json").read_text(encoding="utf-8"))["frames"]


@pytest.mark.parametrize("frame", HAND, ids=[f["file"][:-4] for f in HAND])
def test_whole_tournament_hand(reader, frame):
    """Una mano entera del torneo, captura a captura: lo apuntado en tema2_mano_completa.json."""
    view = reader.interpret(np.asarray(Image.open(HERE / frame["file"]).convert("RGB")))
    assert view.hole == frame["hole"] and view.board == frame["board"]
    assert view.pot == frame.get("pot", frame.get("pot_label"))
    assert view.my_turn is frame["my_turn"]
    assert view.hero_stack == frame["hero_stack"] and view.hero_bet == frame["hero_bet"]  # la insignia «26» no
    assert sorted(s.name[:4] for s in view.seats if s.in_hand) == sorted(frame["in_hand"])
    assert [s.name[:4] for s in view.seats if s.acting] == frame["acting"]
    assert {s.name[:4]: s.bet for s in view.seats if s.bet} == frame["bets"]  # «1.002», no «002»
    stacks = {s.name[:4]: s.stack for s in view.seats}
    assert all(stacks.get(n) == v for n, v in frame.get("stacks", {}).items())


def test_follows_the_whole_tournament_hand(reader, brain, tmp_path):
    """Las 9 capturas seguidas, sin decirle nada al seguidor: saca de la mesa y de la barra del turno que te
    retiraste, la apuesta del flop que no se ve en ninguna captura, y al final no se fía del bote desfasado."""
    follower = Follower(brain, Rivals(tmp_path / "rivales.json"))
    for frame in HAND:
        follower.update(reader.interpret(np.asarray(Image.open(HERE / frame["file"]).convert("RGB"))))
        state = brain.view(follower.hand)
        names = [p.name[:4] for p in follower.players]
        still = sorted(n for n, p in zip(names, state["players"]) if not p["folded"])
        assert still == sorted(frame["in_hand"] + (["Tú"] if frame["hole"] else [])), frame["file"]
        if frame["street"] == "fin":
            assert state["over"] and state["pot"] == 3132
        else:
            assert state["pot"] == frame["pot"] and state["street"] == frame["street"], frame["file"]
            assert names[state["to_act"]] == (frame["acting"] or ["Tú"])[0], frame["file"]
    assert (follower.hand["sb"], follower.hand["bb"], follower.hand["ante"]) == (150, 300, 30)
    preflop, flop, river = ["f", "f", "c", "c", "f", "x"], ["x", "x", "r300", "c", "c"], ["r1002", "f", "f"]
    assert follower.hand["actions"] == preflop + flop + ["x"] * 3 + river


def test_hole_zone_that_no_longer_fits(reader):
    """Mesa calibrada en otro sitio: la zona de la carta de la izquierda (una tira estrecha, medio tapada por la
    otra) ya no cae encima. Antes solo salía una carta y no había consejo; ahora se busca la pareja en toda la
    imagen a partir de la que sí se ve, y se avisa de que conviene recalibrar."""
    img = np.asarray(Image.open(HERE / "tema2_mano_01.png").convert("RGB"))
    size = (img.shape[1], img.shape[0])
    view = reader.interpret(img)
    profile = Profile.from_view(view, size, img)
    assert TableReader().interpret(img, profile).hole == ["Jc", "5h"]
    x, y, w, h = profile.hole[0]
    profile.hole[0] = (x - 1.2 * w, y, w, h)  # la ventana se ha movido un poco
    moved = TableReader().interpret(img, profile)
    assert moved.hole == ["Jc", "5h"]
    assert any("volver a calibrar" in p for p in moved.problems)


@pytest.mark.parametrize("banner_box", [Box(670, 505, 120, 18), Box(670, 505, 60, 18), Box(730, 505, 60, 18)])
def test_calibrated_seats_in_turn_order_and_left_the_table(reader, banner_box):
    """Mesa del torneo con dos jugadores que han salido de la mesa (cartel «SALIÓ DE LA MESA» encima de su
    placa). El perfil del usuario tenía los asientos en otro orden (los que se sientan después van al final) y
    una zona de nombre aprendida sobre el cartel: Farol dibujaba un rival «SALIÓ DELA…» de más y la mesa en
    otro orden, y la mano no cuadraba."""
    img = np.asarray(Image.open(HERE / "tema2_salio_mesa.png").convert("RGB"))
    size = (img.shape[1], img.shape[0])
    profile = Profile.from_view(reader.interpret(img), size, img)
    # Lo que falta en esta captura (te has retirado y no te toca) se pone donde iría.
    profile.hole = [(0.46, 0.75, 0.05, 0.1), (0.5, 0.75, 0.05, 0.1)]
    profile.buttons = {"fold": (0.55, 0.88, 0.1, 0.05)}
    profile.seats = profile.seats[2:] + profile.seats[:2]
    # La zona puede pillar el cartel entero o solo un trozo («SALIÓ DELA…», «…LAMESA»).
    banner = Profile.to_region(banner_box, size, 0.3)
    profile.seats.insert(1, SeatRegions(name=banner, stack=Profile.to_region(Box(690, 527, 70, 18), size, 0.4)))
    profile.confirmed = True
    view = TableReader().interpret(img, profile)
    got = [(s.name, s.stack, s.in_hand) for s in view.seats]
    assert [g[:2] for g in got] == [
        ("carloscruzca", 31213),
        ("Fermin05", 14945),
        ("RMVie", 4572),
        ("jmouton53", 0),
        ("Anemona69", 7340),
    ]
    assert got[-1][2] is False  # Anemona69 se ha ido: no juega esta mano


def test_stack_digits_are_not_part_of_the_name():
    """Con la zona del nombre leída con margen, de «2.269» asomaba «69» y el rival se llamaba «dejota101101 69»."""
    found = [SeenText("dejota101101", Box(10, 10, 80, 12), 0.9), SeenText("69", Box(60, 24, 14, 5), 0.8)]
    assert [t.text for t in _Table._name_words(found, Box(5, 6, 90, 22))] == ["dejota101101"]
    numeric = [SeenText("12345", Box(10, 10, 40, 12), 0.9)]
    assert _Table._name_words(numeric, Box(5, 6, 90, 22)) == numeric


# Tres capturas del torneo (31-dic) con el recuadro de datos arriba a la izquierda («Mi posición: 7/11»): lo que
# debe leerse de cada rival (fichas, apuesta), tus fichas y tus cartas.
TOURNAMENT_DATA = {
    "tema2_datos_torneo_1.png": (
        ["9d", "7d"],
        9320,
        {
            "chimy36": (10054, 0),
            "Gafitasmith": (24872, 2200),
            "carloscruzca": (23678, 0),
            "Fermin05": (9785, 0),
            "Anemona69": (4330, 500),
        },
    ),
    "tema2_datos_torneo_2.png": (
        ["2h", "2s"],
        11445,
        {
            "chimy36": (6679, 1000),
            "Gafitasmith": (23697, 0),
            "carloscruzca": (21928, 1000),
            "Fermin05": (11910, 0),
            "RMVie": (6107, 0),
            "Anemona69": (6455, 0),
        },
    ),
    "tema2_datos_torneo_3.png": (
        ["Qd", "8s"],
        7870,
        {
            "chimy36": (8204, 0),
            "Gafitasmith": (19522, 0),
            "carloscruzca": (27453, 0),
            "Fermin05": (13635, 0),
            "RMVie": (4732, 0),
            "Anemona69": (5880, 0),
        },
    ),
}


def _seen(view):
    return view.hole, view.hero_stack, {s.name: (s.stack, s.bet) for s in view.seats}


def test_tournament_data_box_badges_and_names(reader):
    """Sin perfil y con el perfil aprendido de las tres: el recuadro de datos no da fichas ni asientos («7/11»,
    «Menor stack: 4.955»), el círculo del nivel («23», «25», «48») no es una apuesta, «SALIÓDELAMESA» sin
    espacios no es un rival, lo que asoma de las fichas («1O.oE4») no se pega al nombre y tus fichas no salen de
    tu nombre («Gutinter12» → 12)."""
    imgs = {n: np.asarray(Image.open(HERE / n).convert("RGB")) for n in TOURNAMENT_DATA}
    profile = None
    for name, img in imgs.items():
        view = reader.interpret(img)
        hole, stack, rivals = TOURNAMENT_DATA[name]
        assert _seen(view) == (hole, stack, rivals), name
        learned = Profile.from_view(view, (img.shape[1], img.shape[0]), img)
        if profile is None:
            profile = learned
        else:
            profile.merge(learned)
    profile.confirmed = True
    calibrated = TableReader()
    for name, img in imgs.items():
        assert _seen(calibrated.interpret(img, profile)) == TOURNAMENT_DATA[name], name


def test_name_is_one_line_and_left_the_table_without_spaces():
    found = [
        SeenText("X0", Box(20, 2, 14, 8), 0.6),
        SeenText("chimy36", Box(10, 10, 50, 16), 0.9),
        SeenText("1O.oE4", Box(12, 24, 40, 8), 0.5),
    ]
    assert [t.text for t in _Table._name_words(found, Box(5, 6, 60, 24))] == ["chimy36"]
    assert not _Table._is_name(SeenText("SALIÓDELAMESA", Box(0, 0, 90, 14), 0.9))
    assert not _Table._is_name(SeenText("SALIÓDELA MESA", Box(0, 0, 90, 14), 0.9))


def test_a_bet_above_the_plate_next_to_the_badge_is_a_bet():
    """Diogo2675 ponía 200 encima y a la derecha de su placa, justo al lado de su círculo de nivel: se tiraba
    como si fuera el círculo, faltaba la ciega grande y la mano no cuadraba. El círculo es del tamaño de sus cifras
    y va pegado a la esquina; la apuesta queda mucho más lejos."""
    plate = Box(36, 352, 55, 28)
    line = 358.5
    assert not _Table._badge(SeenText("200", Box(115, 332, 26, 15), 1.0), plate, line)
    assert _Table._badge(SeenText("75", Box(95, 341, 14, 13), 1.0), plate, line)


def test_the_stack_is_below_the_name_never_above():
    """El «50» del círculo, encima del nombre de Pavita1955, no son sus fichas."""
    name = Box(530, 310, 54, 14)
    assert _Table._link(name, Box(517, 301, 16, 12), False) is None
    assert _Table._link(name, Box(540, 322, 43, 15), False) is not None


def test_a_newcomer_dealing_does_not_stop_farol():
    """Con la mesa aprendida, si repartía alguien que se sentó después de calibrar, buscar su sitio en el perfil
    lanzaba StopIteration y Farol se paraba entero (partida del usuario, 1 de enero)."""
    img = np.zeros((600, 1000, 3), np.uint8)
    reader = TableReader()
    table = _Table(reader, img, (1000, 600), Profile(seats=[SeatRegions(name=(0.1, 0.1, 0.1, 0.05))]))
    table.view.hole = ["As", "Kd"]
    newcomer = Seat(Box(700, 300, 90, 40), name="Nuevo", stack=500)
    reader.dealer_seen = (("As", "Kd"), Box(800, 310, 20, 20), 1)
    table._regional_dealer([newcomer], [SeatRegions()], [])
    assert newcomer.dealer and not table.view.learned


def test_two_zones_on_the_same_plate_are_one_player():
    """Una zona aprendida al lado de la placa de pataflex leía «patame»: dos jugadores en el mismo sitio."""
    real = Seat(Box(90, 112, 62, 24), name="pataflex", stack=14432)
    ghost = Seat(Box(55, 112, 60, 36), name="patame", stack=14432)
    other = Seat(Box(285, 75, 60, 30), name="jugg17", stack=23270)
    seats = [ghost, real, other]
    assert [seats[i].name for i in _one_per_place(seats)] == ["pataflex", "jugg17"]
