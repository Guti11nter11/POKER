"""El piloto mirando una app de mentira: lee, piensa y aconseja. Quien juega es la persona."""

import numpy as np
import pytest
from fake_app import FakeApp

from farol import pilot as pilot_module
from farol.pilot import Options, Pilot
from farol.prizes import Tournament
from farol.screen import SourceError
from farol.storage import Rivals


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    """La app de mentira responde al instante: no hace falta esperar como con una de verdad."""
    monkeypatch.setattr(pilot_module, "PATIENCE", 0.0)
    monkeypatch.setattr(pilot_module, "STEADY", 0.0)
    monkeypatch.setattr(pilot_module, "SLICE", 0.0)
    monkeypatch.setattr(pilot_module.threading.Event, "wait", lambda self, t=None: self.is_set(), raising=False)


class FakeSource:
    """Hace de pantalla y de lector: la imagen solo lleva un número que cambia cuando cambia la mesa."""

    name = "app de mentira"

    def __init__(self, app):
        self.app = app
        self.version = 0
        self.confidence = 0.98
        #: Manos que han llegado a verse: las que acaban antes de que hable el héroe pasan volando.
        self.shown = set()
        self.view = app.view()

    def refresh(self):
        self.version += 1
        self.shown.add(self.app.hands)
        self.view = self.app.view()
        self.view.confidence = self.confidence

    # Fuente
    def grab(self):
        return np.full((600, 1000, 3), self.version % 251, np.uint8)

    def person(self, action):
        """La persona juega y la mano sigue hasta que le vuelve a tocar."""
        self.app.apply(action)
        self.advance()

    def advance(self):
        while not self.app.step():
            self.app.new_hand()
        self.refresh()

    # Lector
    def interpret(self, img):
        return self.view


def make(brain, tmp_path, players=6, seed=2, **options):
    source = FakeSource(FakeApp(brain, players, seed=seed))
    source.advance()
    told, hands = [], []
    options = Options(**{"think": 0.001, "blinds": (10, 20), **options})
    pilot = Pilot(source, source, brain, Rivals(tmp_path / "r.json"), options, told.append, hands.append)
    return pilot, source, told, hands


@pytest.mark.parametrize("players", [2, 6])
def test_advises_whole_hands(brain, tmp_path, players):
    """La persona sigue cada consejo, y las cuentas del piloto cuadran con las fichas de verdad."""
    pilot, source, told, hands = make(brain, tmp_path, players)
    app, turns = source.app, 0
    start, chips = app.hands, lambda: app.hand["players"][0]["stack"] - app.bought
    before = chips()
    while app.hands < start + 15:
        told.clear()
        for _ in range(10):
            pilot.tick()
            if told and told[-1]["phase"] == "consejo":
                break
        assert told and told[-1]["phase"] == "consejo", told
        source.person(told[-1]["analysis"]["action"])
        turns += 1
    pilot.tick()
    pilot.tick()
    assert turns >= 15 and len(hands) == len(source.shown) - 1
    assert pilot.state["result"] == pytest.approx((chips() - before) / app.bb, abs=0.1)


def test_counts_a_multiway_all_in_rebuy(brain, tmp_path, monkeypatch):
    pilot, _source, _told, _hands = make(brain, tmp_path, players=6)
    pilot._buy_in = 2000
    pilot.follower.closed = {
        "players": [
            {"name": "Tú", "stack": 2000},
            {"name": "Ana", "stack": 800},
            {"name": "Luis", "stack": 1000},
            {"name": "Marta", "stack": 900},
        ]
    }
    monkeypatch.setattr(
        brain,
        "view",
        lambda _hand: {
            "players": [
                {"folded": False, "stack": 0, "paid": 2000},
                {"folded": False, "stack": 0, "paid": 800},
                {"folded": False, "stack": 0, "paid": 1000},
                {"folded": False, "stack": 0, "paid": 200},
            ]
        },
    )
    # Ningún rival tenía 2.000 fichas por sí solo, pero entre todos cubrieron el all-in.
    assert pilot._earned(before=2000, now=2000) == -2000


def test_shows_the_simulations_as_they_come(brain, tmp_path, monkeypatch):
    # La estabilidad estadística depende del azar; aquí fijamos el umbral para probar
    # de forma determinista las actualizaciones progresivas del piloto.
    monkeypatch.setattr(pilot_module, "settled", lambda result: result["samples"] >= 12_000)
    brain.warm_up()
    pilot, _source, told, _ = make(brain, tmp_path, seed=31, think=60)
    # Cada llamada suma 1.000 simulaciones; pueden entrar varias dentro del tramo cooperativo de 25 ms.
    for _ in range(4):
        pilot.tick()
        live = [s for s in told if s["phase"] == "pensando"]
        if len(live) >= 2:
            break
    counts = [s["analysis"]["samples"] for s in live]
    # Cada tanda se suma a la anterior y la jugada solo se da por buena al final.
    assert len(counts) >= 2 and counts == sorted(set(counts)) and all(s["busy"] for s in live)
    assert counts[0] >= pilot_module.SAMPLES_PER_TICK
    assert all(s["analysis"]["action"] for s in live), "debe existir una primera acción mientras se afina"
    pilot.options.think = 0.001
    while told[-1]["phase"] != "consejo":
        pilot.tick()
    assert told[-1]["analysis"]["samples"] > counts[-1] and not told[-1]["busy"]


def test_keeps_analysing_between_turns(brain, tmp_path):
    pilot, source, told, _ = make(brain, tmp_path)
    source.view.my_turn = False
    source.view.buttons = {}
    source.version += 1
    pilot.tick()
    waiting = told[-1]
    assert waiting["phase"] == "esperando"
    assert 0 < waiting["analysis"]["equity"] < 1 and waiting["analysis"]["samples"] > 0


def test_says_when_it_does_not_see_clearly(brain, tmp_path):
    pilot, source, told, _ = make(brain, tmp_path)
    source.confidence = 0.5
    source.refresh()
    for _ in range(6):
        pilot.tick()
    assert told[-1]["phase"] == "duda" and told[-1]["analysis"] is None


def test_blind_source(brain, tmp_path):
    pilot, source, told, _ = make(brain, tmp_path)

    def broken():
        pilot.stop()
        raise SourceError("No encuentro el móvil.")

    source.grab = broken
    pilot.run()
    assert told[-1]["phase"] == "ciego" and "móvil" in told[-1]["message"]


def test_the_page_is_told_when_it_is_my_turn_and_not_when_blind(brain, tmp_path):
    """«TE TOCA» sale en tu turno haya consejo o no, con lo que cuesta seguir. Si se pierde la captura, la última
    lectura ya no vale: la página no puede seguir diciendo que te toca."""
    pilot, source, told, _ = make(brain, tmp_path)
    source.app.new_hand()
    while not source.view.my_turn and source.app.step():
        source.refresh()
    assert source.view.my_turn
    pilot.tick()
    assert told[-1]["turn"] and told[-1]["to_call"] == source.view.to_call

    def broken():
        pilot.stop()
        raise SourceError("No encuentro el móvil.")

    source.grab = broken
    pilot.run()
    assert told[-1]["phase"] == "ciego" and not told[-1]["turn"] and told[-1]["to_call"] is None


def test_changing_the_style_mid_turn_thinks_again(brain, tmp_path):
    pilot, _source, told, _ = make(brain, tmp_path)
    for _ in range(4):
        pilot.tick()
    assert told[-1]["phase"] == "consejo" and "standard" not in told[-1]["analysis"]
    pilot.options.style = {"risk": 2, "bluffs": 1, "hands": 1, "friends": "pagan"}
    for _ in range(4):
        pilot.tick()
    assert told[-1]["phase"] == "consejo" and told[-1]["analysis"]["standard"]["cost_bb"] >= 0


def test_screen_says_my_turn_but_hand_does_not(brain, tmp_path, monkeypatch):
    """Si la mano reconstruida no está en el turno del héroe, avisa y sigue, sin pararse (pasó en Windows)."""
    from farol.follower import Situation

    pilot, _, told, _ = make(brain, tmp_path)
    real = pilot.follower.update

    def without_turn(view):
        s = real(view)
        return Situation(s.hand, {k: v for k, v in s.view.items() if k != "legal"}, s.doubt, s.notes)

    monkeypatch.setattr(pilot.follower, "update", without_turn)
    for _ in range(6):
        pilot.tick()
    assert told and all(t["phase"] != "consejo" for t in told)


def test_first_reading_gives_a_provisional_advice(brain, tmp_path):
    """Con la primera lectura ya sale una jugada provisional; «consejo» solo tras la segunda lectura."""
    pilot, _, told, _ = make(brain, tmp_path)
    pilot.tick()
    assert told[-1]["phase"] == "pensando" and told[-1]["analysis"]["action"]
    assert not any(t["phase"] == "consejo" for t in told)
    for _ in range(5):
        pilot.tick()
    assert told[-1]["phase"] == "consejo"


def test_an_engine_error_while_pondering_does_not_stop_the_pilot():
    from farol.brain import BrainError
    from farol.pilot import Pilot

    class Broken:
        def think(self, *a, **k):
            raise BrainError("faltan cartas comunes: hay 0 y hacen falta 3")

    pilot = Pilot.__new__(Pilot)
    pilot.brain = Broken()
    pilot.options = type("O", (), {"style": {}})()
    pilot.tournament = Tournament()
    table = {"view": {"over": False, "players": [{"folded": False}]}, "hand": {}}
    assert pilot._ponder(table) is None


def test_an_engine_error_while_drawing_the_table_does_not_stop_the_pilot():
    from farol.brain import BrainError
    from farol.pilot import Pilot

    class Broken:
        def view(self, hand):
            raise BrainError("la carta As está repetida")

    pilot = Pilot.__new__(Pilot)
    pilot.brain = Broken()
    pilot.follower = type("F", (), {"hand": {"x": 1}})()
    assert pilot._table() is None


def test_says_whose_turn_it_is(brain, tmp_path):
    """Mientras juegan los demás, la página dice a quién le toca (por su barra) o que te has retirado.

    Nadie le cuenta al piloto lo que hiciste: lo saca de la mesa, como al jugar de verdad."""
    pilot, source, told, _ = make(brain, tmp_path, players=6)
    app, seen = source.app, set()
    for _ in range(25):
        for _ in range(10):
            pilot.tick()
            if told and told[-1]["phase"] == "consejo":
                break
        app.apply(told[-1]["analysis"]["action"])
        while not app.state["over"] and app.state["to_act"] != 0:
            source.refresh()
            told.clear()
            pilot.tick()
            if app.state["players"][0]["folded"]:
                assert told[-1]["message"] == "Te has retirado. Esperando la mano siguiente."
                seen.add("fuera")
            else:
                who = app.state["players"][app.state["to_act"]]["name"]
                assert told[-1]["message"] == f"Le toca a {who}. Esperando tu turno."
                seen.add("turno")
            app.bot_acts()
        source.advance()
    assert seen == {"fuera", "turno"}


def test_confidence_drops_when_the_hand_does_not_add_up(brain, tmp_path):
    """La seguridad que se enseña no se queda en el 98 % de la lectura si la mano no se entiende."""
    pilot, source, told, _ = make(brain, tmp_path)
    for seat in source.view.seats:
        seat.in_hand = False  # como cuando no se ven las cartas de nadie
    pilot.tick()
    assert told[-1]["phase"] == "duda" and told[-1]["confidence"] == 0.98
    assert told[-1]["grasp"] == 0.3 and told[-1]["grasp_why"] == "Es tu turno pero no veo a ningún rival con cartas."
    source.refresh()
    for _ in range(10):
        pilot.tick()
        if told[-1]["phase"] == "consejo":
            break
    assert told[-1]["phase"] == "consejo" and told[-1]["grasp"] == 1.0 and told[-1]["grasp_why"] == ""


def test_an_unexpected_error_is_skipped_saved_and_told(brain, tmp_path):
    """Un fallo que no se esperaba (en la partida del usuario, un StopIteration al leer la mesa aprendida) paraba el
    piloto entero. Ahora se salta: la página lo dice, se guardan la imagen y el detalle, y se sigue mirando."""
    pilot, source, told, _ = make(brain, tmp_path)
    pilot.error_folder = tmp_path
    calls = []

    def flaky(img):
        calls.append(1)
        if len(calls) == 1:
            raise StopIteration  # el fallo de verdad
        pilot.stop()
        return source.view

    source.interpret = flaky
    pilot.run()
    assert len(calls) == 2  # siguió mirando después del fallo
    failed = next(t for t in told if t["phase"] == "fallo")
    assert "StopIteration" in failed["message"] and not failed["turn"]
    assert len(list((tmp_path / "capturas").glob("fallo-*.png"))) == 1
    assert "StopIteration" in (tmp_path / "registro" / "errores.txt").read_text("utf-8")


def test_the_pilot_stops_if_it_fails_every_time(brain, tmp_path):
    pilot, source, told, _ = make(brain, tmp_path)

    def broken(img):
        raise RuntimeError("siempre")

    source.interpret = broken
    pilot._stop.wait = lambda pause: None  # sin esperas entre vueltas
    with pytest.raises(RuntimeError):
        pilot.run()
    assert told[-1]["phase"] == "fallo"
