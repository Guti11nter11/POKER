"""El seguidor de manos: de lecturas sueltas de la mesa a la mano completa."""

import copy
import random
from dataclasses import replace

import pytest
from fake_app import FakeApp

from farol.follower import MAX_PLAYERS, Follower, Unsure, blinds_from_bets, read_blinds, rough_blinds
from farol.storage import Rivals
from farol.vision.types import Box, Seat, TableView


@pytest.fixture
def follower(brain, tmp_path):
    return Follower(brain, Rivals(tmp_path / "rivales.json"))


def hero_policy(rng, state):
    legal = state["legal"]
    if rng.random() < 0.2 and legal["min_raise"] is not None:
        return f"r{min(legal['max_raise'], legal['min_raise'] * rng.choice([1, 1.5, 2])):g}"
    if legal["to_call"] == 0:
        return "x"
    return rng.choice(["c", "c", "f"])


def check(situation, app):
    """La situación deducida coincide con la real en todo lo que importa para decidir."""
    real, got = app.state, situation.view
    assert got["to_act"] == 0
    assert got["street"] == real["street"]
    assert got["legal"]["to_call"] == pytest.approx(real["legal"]["to_call"], abs=0.02)
    assert got["pot"] == pytest.approx(real["pot"], abs=0.05)
    assert [p["folded"] for p in got["players"]] == [p["folded"] for p in real["players"]]
    assert [p["stack"] for p in got["players"]] == pytest.approx([p["stack"] for p in real["players"]], abs=0.05)


@pytest.mark.parametrize("players", [2, 3, 6, 9])
@pytest.mark.parametrize("watch", ["cada acción", "solo mi turno"])
def test_follows_real_hands(brain, follower, players, watch):
    app = FakeApp(brain, players, seed=players)
    app.pot_has_bets = players != 3
    rng = random.Random(7)
    checked = 0
    for _ in range(12):
        app.new_hand()
        while not app.state["over"]:
            if app.state["to_act"] == 0:
                situation = follower.update(app.view())
                check(situation, app)
                checked += 1
                action = hero_policy(rng, app.state)
                app.apply(action)
                follower.acted(action)
            else:
                app.bot_acts()
                if watch == "cada acción" and not app.state["over"]:
                    follower.update(app.view())
    assert checked > 8


def _capacity_view(rival_count, left=()):
    seats = [
        Seat(
            Box(40 + i * 120, 100, 80, 36),
            name=f"Jugador{i}",
            stack=200,
            in_hand=False if i in left else True,
            left_table=i in left,
        )
        for i in range(rival_count)
    ]
    return TableView(
        hole=["As", "Kd"],
        pot=0,
        hero_stack=200,
        hero_dealer=True,
        seats=seats,
    )


def test_visual_follower_accepts_ten_real_players(brain, tmp_path):
    follower = Follower(brain, Rivals(tmp_path / "r.json"), fixed_blinds=(1, 2))
    follower._open(_capacity_view(MAX_PLAYERS - 1))
    assert len(follower.players) == MAX_PLAYERS
    assert follower.players[0].name == "Tú"


def test_visual_follower_ignores_departed_seats_before_counting_players(brain, tmp_path):
    follower = Follower(brain, Rivals(tmp_path / "r.json"), fixed_blinds=(1, 2))
    # Diez placas rivales visibles, pero una tiene el aviso «Salió de la mesa».
    follower._open(_capacity_view(MAX_PLAYERS, left={3}))
    assert len(follower.players) == MAX_PLAYERS
    assert "Jugador3" not in [player.name for player in follower.players]


def test_visual_follower_keeps_departed_player_until_current_hand_finishes(brain, tmp_path):
    follower = Follower(brain, Rivals(tmp_path / "r.json"), fixed_blinds=(1, 2))
    view = _capacity_view(MAX_PLAYERS - 1, left={3})
    view.seats[3].in_hand = True  # todavía hay cartas en la mano que ya estaba en curso
    follower._open(view)
    assert len(follower.players) == MAX_PLAYERS
    assert "Jugador3" in [player.name for player in follower.players]


def test_visual_follower_rejects_eleven_real_players(brain, tmp_path):
    follower = Follower(brain, Rivals(tmp_path / "r.json"), fixed_blinds=(1, 2))
    with pytest.raises(Unsure, match="como mucho pueden ser 10"):
        follower._open(_capacity_view(MAX_PLAYERS))


def test_missing_details_still_give_the_right_price(brain, follower):
    """Sin nombres, sin fichas, sin repartidor y sin una apuesta: manda el precio del botón."""
    app = FakeApp(brain, 6, seed=3)
    rng = random.Random(1)
    done = 0
    for _ in range(25):
        app.new_hand()
        while app.step():
            view = copy.deepcopy(app.view())
            view.pot = None
            view.hero_dealer = False
            for s in view.seats:
                s.name, s.dealer = None, False
                s.stack = s.stack if rng.random() < 0.5 else None
                s.bet = s.bet if rng.random() < 0.7 else 0.0
            situation = follower.update(view)
            assert situation.view["legal"]["to_call"] == pytest.approx(app.state["legal"]["to_call"], rel=0.021)
            assert situation.view["street"] == app.state["street"]
            done += 1
            action = hero_policy(rng, app.state)
            app.apply(action)
            follower.acted(action)
    assert done > 25


def test_new_hand_and_misread_card(brain, follower):
    app = FakeApp(brain, 4, seed=5)
    follower.fixed_blinds = (app.sb, app.bb)
    while not (app.step() and app.state["street"] == "flop"):
        if app.state["over"]:
            app.new_hand()
        else:
            app.apply("c" if app.state["legal"]["to_call"] else "x")
    view = app.view()
    follower.update(view)
    before = follower.hand["actions"]
    # Con la misma mesa delante, una carta distinta es un error de lectura: la mano sigue.
    wrong = copy.deepcopy(view)
    free = next(c for c in ("2c", "3c", "4c", "5c") if c not in view.hole + view.board)
    wrong.hole[0] = free
    follower.update(wrong)
    assert follower.hand["actions"] == before and follower.hands_seen == 0
    # Sin cartas en la mesa sí es otra mano.
    app.state["over"] = True
    app.new_hand()
    app.step()
    follower.update(app.view())
    assert follower.hands_seen == 1


def test_refuses_what_does_not_add_up(brain, follower):
    app = FakeApp(brain, 3, seed=9)
    app.step()
    view = app.view()
    for s in view.seats:
        s.in_hand = False
    with pytest.raises(Unsure, match="ningún rival"):
        follower.update(view)


def test_learns_from_each_rival(brain, follower):
    app = FakeApp(brain, 6, seed=11)
    for _ in range(16):
        app.new_hand()
        while not app.state["over"]:
            if app.state["to_act"] == 0:
                action = "x" if app.state["legal"]["to_call"] == 0 else "f"
                follower.update(app.view())
                app.apply(action)
                follower.acted(action)
            else:
                app.bot_acts()
                if not app.state["over"]:
                    follower.update(app.view())
    follower.close()
    known = {r["name"]: r for r in follower.rivals.all()}
    assert set(known) == {"Ana", "Luis", "Marta", "Paco", "Nuria"}
    assert all(r["profile"]["stats"]["hands"] >= 12 and r["label"] for r in known.values())


def test_blinds():
    assert read_blinds(["Mesa 3", "Ciegas: 10/20"]) == (10, 20)
    assert read_blinds(["Blinds 1.000/2.000 Ante 200"]) == (1000, 2000)
    assert read_blinds(["0,05 / 0,10 €"]) == (0.05, 0.1)
    assert read_blinds(["12/30/2026", "Ana 1/2 manos ganadas esta semana"]) is None
    # El puesto en el torneo no son las ciegas.
    assert read_blinds(["Mi posición: 89/148"]) is None
    assert read_blinds(["Jugadores restantes 52/149"]) is None
    options = blinds_from_bets([0, 25, 50, 150])
    assert min(options, key=options.get) == (25, 50)
    options = blinds_from_bets([0, 25, 50, 150], known=(10, 20))
    assert min(options, key=options.get) == (10, 20) and (25, 50) in options, "manda lo que ya se sabía"
    # Si solo se ve una apuesta, puede ser la grande o la pequeña.
    assert set(blinds_from_bets([0, 50, 0])) == {(25, 50), (50, 100)}
    assert blinds_from_bets([0, 0, 0]) == {}


def test_starts_in_the_middle_of_a_hand(brain, follower):
    """Si se empieza a mirar con la mano a medias y sin saber las ciegas, se calculan a ojo y se avisa."""
    assert rough_blinds(50, 3) == (10, 20)
    assert rough_blinds(3, 3) == (0.5, 1)
    app = FakeApp(brain, 4, seed=11)
    while app.step() is False or not app.view().board:
        if app.state["over"]:
            app.new_hand()
        else:
            app.apply("x" if app.state["legal"]["to_call"] == 0 else "c")
    situation = follower.update(app.view())
    check(situation, app)
    assert "a ojo" in situation.notes[-1]
    # En la siguiente mano ya se ven de verdad.
    app.new_hand()
    app.step()
    assert "a ojo" not in str(follower.update(app.view()).notes)
    assert follower.blinds == (app.sb, app.bb)


@pytest.mark.parametrize("players", [2, 3, 6])
def test_finds_out_the_blinds_by_itself(brain, follower, players):
    """Sin rótulo de ciegas y subiendo cada pocas manos, como en un torneo."""
    app = FakeApp(brain, players, seed=players + 40)
    rng = random.Random(3)
    for k in range(20):
        if k % 6 == 5:
            app.sb, app.bb = app.sb * 2, app.bb * 2
        app.new_hand()
        while app.step():
            situation = follower.update(app.view())
            check(situation, app)
            action = hero_policy(rng, app.state)
            app.apply(action)
            follower.acted(action)
    assert follower.blinds == (app.sb, app.bb)


def test_a_card_seen_twice_is_doubtful():
    import pytest as _pytest

    from farol.follower import Follower, Unsure
    from farol.vision.types import TableView

    with _pytest.raises(Unsure):
        Follower(None, None).update(TableView(hole=["As", "Kd"], board=["As", "7c", "2h"]))


@pytest.mark.parametrize("players", [3, 6, 9])
def test_follows_with_the_turn_bar_without_being_told(brain, follower, players):
    """Como al jugar de verdad: nadie le cuenta al seguidor qué hiciste; lo saca de la mesa y de la barra.

    Al retirarte desaparecen tus cartas: si la barra está ya en otro, es que te has ido."""
    app = FakeApp(brain, players, seed=players + 10)
    rng = random.Random(3)
    checked = gone = 0
    for _ in range(15):
        app.new_hand()
        while not app.state["over"]:
            if app.state["to_act"] == 0:
                check(follower.update(app.view()), app)
                checked += 1
                app.apply(hero_policy(rng, app.state))
            else:
                app.bot_acts()
            if app.state["over"]:
                break
            follower.update(app.view())
            if app.state["players"][0]["folded"]:
                assert brain.view(follower.hand)["players"][0]["folded"]
                gone += 1
    assert checked > 8 and gone > 3


def test_antes_after_a_raise_make_the_pot_add_up(brain, tmp_path):
    """Torneo a 100/200 con antes, y ya han subido a 500 antes de tu turno. La app enseña el «Pozo total» con lo
    apostado dentro: 920 = 500 + 200 + 100 + 120 de antes. Sin contar los antes salían ciegas de 50/100, un
    rival igualando 500 con 395 fichas y «no cuadra» justo en tu turno."""
    seats = [
        Seat(Box(30, 330, 60, 30), name="Ana", stack=895, bet=200, in_hand=True),
        Seat(Box(50, 160, 60, 30), name="Bea", stack=2417, in_hand=False, left_table=True),
        Seat(Box(310, 115, 60, 30), name="Carla", stack=2400, in_hand=False, left_table=True),
        Seat(Box(560, 160, 60, 30), name="Dani", stack=3558, bet=500, in_hand=True),
        Seat(Box(590, 350, 60, 30), name="Eva", stack=4557, in_hand=False, dealer=True),
    ]
    view = TableView(hole=["7d", "5s"], pot=920, hero_stack=5430, hero_bet=100, my_turn=True, to_call=400, seats=seats)
    follower = Follower(brain, Rivals(tmp_path / "rivales.json"))
    situation = follower.update(view)
    state = brain.view(follower.hand)
    assert (follower.hand["sb"], follower.hand["bb"]) == (100, 200)
    assert state["pot"] == 920
    assert [p["stack"] for p in state["players"]] == [5430, 895, 3558, 4557]
    assert situation.doubt < 1


def test_a_folded_bet_is_not_taken_for_antes(brain, follower):
    """Lo que sobra del bote también puede ser la apuesta de alguien que ya se retiró: con la app de pruebas,
    sin antes, el seguidor tiene que seguir explicando el bote sin inventarse antes."""
    app = FakeApp(brain, 6, seed=46)
    rng = random.Random(3)
    for _ in range(4):
        app.new_hand()
        while app.step():
            situation = follower.update(app.view())
            check(situation, app)
            assert not follower.hand.get("ante")
            action = hero_policy(rng, app.state)
            app.apply(action)
            follower.acted(action)


def test_a_stack_not_seen_at_the_start_is_corrected_when_seen(brain, tmp_path):
    """Si al abrir la mano no se leen las fichas de un rival, se suponen; en cuanto se ven, mandan las de la
    pantalla. Antes se quedaba con 4.000 cuando tenía 800 y aconsejaba con un rival cinco veces más grande."""

    def seats(ana):
        return [
            Seat(Box(30, 330, 60, 30), name="Ana", stack=ana, bet=100, in_hand=True),
            Seat(Box(310, 115, 60, 30), name="Bea", stack=3000, bet=200, in_hand=True),
            Seat(Box(590, 350, 60, 30), name="Eva", stack=5000, in_hand=False),
        ]

    follower = Follower(brain, Rivals(tmp_path / "rivales.json"))
    follower.update(TableView(hero_dealer=True, hole=["7d", "5s"], pot=300, hero_stack=4000, seats=seats(None)))
    assert follower.players[1].guessed
    view = TableView(hero_dealer=True, hole=["7d", "5s"], pot=300, hero_stack=4000, my_turn=True, to_call=200)
    follower.update(replace(view, seats=seats(800)))
    assert brain.view(follower.hand)["players"][1]["stack"] == 800


def test_stacks_that_do_not_match_the_hand_raise_doubt(brain, tmp_path):
    """Seguro: si las fichas de la pantalla no son las que quedan según la mano entendida, se avisa y se duda
    más, para no aconsejar con datos malos."""
    seats = [
        Seat(Box(30, 330, 60, 30), name="Ana", stack=1000, bet=200, in_hand=True),
        Seat(Box(590, 350, 60, 30), name="Eva", stack=5000, in_hand=False, dealer=True),
    ]
    follower = Follower(brain, Rivals(tmp_path / "rivales.json"))
    view = TableView(hole=["7d", "5s"], pot=300, hero_stack=4000, hero_bet=100, my_turn=True, to_call=100, seats=seats)
    calm = follower.update(view)
    assert not any("no cuadran" in n for n in calm.notes)
    # Misma mano, pero ahora Ana enseña 400 fichas sin haber apostado más: algo se ha leído mal.
    seats[0].stack = 400
    worried = follower.update(view)
    assert any("Ana" in n and "no cuadran" in n for n in worried.notes)
    assert worried.doubt >= 0.5 > calm.doubt


@pytest.mark.parametrize("pot_style", [None, True, False])
def test_new_blinds_and_a_wrongly_learned_pot_still_add_up(brain, tmp_path, pot_style):
    """Torneo nuevo a 75/150 con ante 20 después de jugar a 100/200, y quizá con la manera de contar el bote mal
    aprendida en una lectura mala: en tu turno salía «no cuadra». Las ciegas que se ven mandan sobre las viejas,
    y la otra manera de contar el bote sigue valiendo con un pequeño coste."""
    seats = [
        Seat(Box(790, 380, 60, 30), name="Ana", stack=12780, in_hand=True),
        Seat(Box(690, 265, 60, 30), name="Bea", stack=16349, in_hand=True),
        Seat(Box(740, 140, 60, 30), name="Carla", stack=2980, in_hand=True),
        Seat(Box(960, 110, 60, 30), name="Dani", stack=4008, in_hand=True, dealer=True),
        Seat(Box(1190, 140, 60, 30), name="Eva", stack=7246, bet=75, in_hand=True),
        Seat(Box(1250, 265, 60, 30), name="Fede", stack=2810, bet=150, in_hand=True),
        Seat(Box(1150, 380, 60, 30), name="Gil", stack=4154, in_hand=False),
    ]
    view = TableView(hole=["5h", "4s"], pot=385, hero_stack=3826, my_turn=True, to_call=150, seats=seats)
    follower = Follower(brain, Rivals(tmp_path / "rivales.json"))
    follower.blinds, follower._pot_has_bets = (100, 200), pot_style
    situation = follower.update(view)
    assert (follower.hand["sb"], follower.hand["bb"]) == (75, 150)
    assert brain.view(follower.hand)["pot"] == 385
    assert situation.doubt < 1
