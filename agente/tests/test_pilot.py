"""El piloto jugando contra una app de mentira: lee, decide, pulsa y se frena cuando debe."""

import time

import numpy as np
import pytest
from fake_app import FakeApp

from farol import pilot as pilot_module
from farol.pilot import Options, Pilot
from farol.screen import SourceError
from farol.storage import Rivals


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    """La app de mentira responde al instante: no hace falta esperar como con una de verdad."""
    monkeypatch.setattr(pilot_module, "REACTION", 0.3)
    monkeypatch.setattr(pilot_module, "PATIENCE", 0.0)
    monkeypatch.setattr(pilot_module, "SLICE", 0.0)
    monkeypatch.setattr(pilot_module.threading.Event, "wait", lambda self, t=None: self.is_set(), raising=False)


class FakeSource:
    """Hace de pantalla y de lector: la imagen solo lleva un número que cambia cuando cambia la mesa."""

    name = "app de mentira"

    def __init__(self, app):
        self.app = app
        self.clicks = []
        self.version = 0
        self.dead = False
        self.moving = self.corner = False
        self.confidence = 0.98
        self.sizing = None
        #: Manos que han llegado a verse: las que acaban antes de que hable el héroe pasan volando.
        self.shown = set()
        self.view = app.view()

    def refresh(self):
        self.version += 1
        self.shown.add(self.app.hands)
        self.view = self.app.view()
        self.view.confidence = self.confidence
        raises = self.view.buttons.get("raise") or self.view.buttons.get("bet")
        if raises and self.sizing is not None:
            legal = self.app.state["legal"]
            amount = min(max(self.sizing, legal["min_raise"]), legal["max_raise"])
            self.view.buttons[raises.kind] = type(raises)(raises.kind, f"Subir a {amount:g}", raises.box, amount)

    # Fuente
    def grab(self):
        return np.full((600, 1000, 3), self.version % 251, np.uint8)

    def click(self, x, y):
        self.clicks.append((x, y))
        if self.dead:
            return
        for b in self.view.buttons.values():
            if b.box.x <= x <= b.box.x + b.box.w and b.box.y <= y <= b.box.y + b.box.h:
                self.press(b)
                return
        raise AssertionError(f"pulsación fuera de los botones: {x}, {y}")

    def press(self, button):
        action = {"fold": "f", "check": "x", "call": "c"}.get(button.kind) or f"r{button.amount:g}"
        self.app.apply(action)
        self.sizing = None
        self.advance()

    def advance(self):
        while not self.app.step():
            self.app.new_hand()
        self.refresh()

    def drag(self, start, end):
        legal = self.app.state["legal"]
        f = (end[0] - 100) / 200
        # Una barra que no es lineal: hay que ir corrigiendo.
        self.sizing = round(legal["min_raise"] + (legal["max_raise"] - legal["min_raise"]) * f**1.5)
        self.refresh()

    def type_text(self, x, y, text):
        self.sizing = float(text)
        self.refresh()

    def user_active(self):
        return self.moving

    def stop_requested(self):
        return self.corner

    # Lector
    def interpret(self, img):
        return self.view


def make(brain, tmp_path, players=6, seed=2, **options):
    source = FakeSource(FakeApp(brain, players, seed=seed))
    source.advance()
    told, hands = [], []
    options = Options(**{"play": True, "margin": 0, "think": 0.001, "blinds": (10, 20), **options})
    pilot = Pilot(source, source, brain, Rivals(tmp_path / "r.json"), options, told.append, hands.append)
    return pilot, source, told, hands


@pytest.mark.parametrize("players", [2, 6])
def test_plays_hands_by_itself(brain, tmp_path, players):
    pilot, source, told, hands = make(brain, tmp_path, players)
    app = source.app
    start, chips = app.hands, lambda: app.hand["players"][0]["stack"] - app.bought
    before = chips()
    for _ in range(400):
        pilot.tick()
        if source.app.hands >= start + 15:
            break
    assert source.app.hands >= start + 15
    assert len(source.clicks) >= 15
    # Las cuentas del piloto cuadran con las fichas de verdad, aunque se haya arruinado por el camino.
    # Se deja de jugar para que dé por acabada la última mano sin meterse en la siguiente.
    pilot.options.play = False
    pilot.tick()
    pilot.tick()
    assert len(hands) == len(source.shown) - 1
    assert pilot.state["result"] == pytest.approx((chips() - before) / app.bb, abs=0.1)
    phases = {s["phase"] for s in told}
    assert "atascado" not in phases and "duda" not in phases, [
        s["message"] for s in told if s["phase"] in ("atascado", "duda")
    ]


def test_only_watches_when_not_playing(brain, tmp_path):
    pilot, source, told, _ = make(brain, tmp_path, play=False)
    for _ in range(6):
        pilot.tick()
    assert source.clicks == []
    assert told[-1]["phase"] == "consejo" and told[-1]["analysis"]["label"]


def test_shows_the_simulations_as_they_come(brain, tmp_path):
    pilot, source, told, _ = make(brain, tmp_path, play=False, think=0.2)
    for _ in range(4):
        pilot.tick()
    live = [s for s in told if s["phase"] == "pensando"]
    counts = [s["analysis"]["samples"] for s in live]
    # Cada tanda se suma a la anterior y la jugada solo se da por buena al final.
    assert len(counts) >= 2 and counts == sorted(set(counts)) and all(s["busy"] for s in live)
    while told[-1]["phase"] != "consejo":
        pilot.tick()
    assert told[-1]["analysis"]["samples"] > counts[-1] and not told[-1]["busy"]


def test_keeps_analysing_between_turns(brain, tmp_path):
    pilot, source, told, _ = make(brain, tmp_path, play=False)
    source.view.my_turn = False
    source.view.buttons = {}
    source.version += 1
    pilot.tick()
    waiting = told[-1]
    assert waiting["phase"] == "esperando" and source.clicks == []
    assert 0 < waiting["analysis"]["equity"] < 1 and waiting["analysis"]["samples"] > 0


def test_does_not_press_without_a_clear_reading(brain, tmp_path):
    pilot, source, told, _ = make(brain, tmp_path)
    source.confidence = 0.5
    source.refresh()
    for _ in range(6):
        pilot.tick()
    assert source.clicks == [] and told[-1]["phase"] == "duda"
    # Con la opción de pasar o retirarse, sí se quita de en medio.
    pilot.options.when_unsure = "pasar"
    pilot.tick()
    assert len(source.clicks) == 1


def test_stops_when_told(brain, tmp_path):
    pilot, source, _, _ = make(brain, tmp_path)
    source.corner = True
    pilot.tick()
    assert not pilot.options.play and source.clicks == []

    # Mientras la persona usa el ratón, espera; al soltarlo, juega.
    pilot, source, told, _ = make(brain, tmp_path, margin=0.05)
    source.moving = True
    released = time.monotonic() + 0.3
    source.user_active = lambda: time.monotonic() < released
    while not source.clicks:
        pilot.tick()
    assert time.monotonic() >= released
    assert any("ratón" in s["message"] for s in told)


def test_gives_up_if_the_app_does_not_answer(brain, tmp_path):
    pilot, source, told, _ = make(brain, tmp_path)
    source.dead = True
    for _ in range(12):
        pilot.tick()
    assert told[-1]["phase"] == "atascado"
    assert len(source.clicks) == pilot_module.MAX_PRESSES


@pytest.mark.parametrize("tool", ["amount_field", "slider"])
def test_adjusts_the_raise(brain, tmp_path, tool):
    """Con casilla o con barra, la subida que se pulsa es la que se había decidido."""
    pilot, source, _, _ = make(brain, tmp_path, **{tool: (0.1, 0.8, 0.2, 0.02)})
    legal = source.app.state["legal"]
    target = round(legal["min_raise"] * 2.3)
    pilot.tick()
    situation = pilot.follower.update(source.view)
    done = pilot._press_raise(f"r{target}", situation, source.view)
    assert float(done[1:]) == pytest.approx(target, rel=pilot_module.NEAR + 0.001)


def test_limits(brain, tmp_path):
    pilot, _, told, _ = make(brain, tmp_path, max_hands=3)
    for _ in range(200):
        pilot.tick()
        if not pilot.options.play:
            break
    assert pilot.state["hands"] == 3 and "3 manos" in told[-1]["message"]


def test_blind_source(brain, tmp_path):
    pilot, source, told, _ = make(brain, tmp_path)

    def broken():
        pilot.stop()
        raise SourceError("No encuentro el móvil.")

    source.grab = broken
    pilot.run()
    assert told[-1]["phase"] == "ciego" and "móvil" in told[-1]["message"]


def test_changing_the_style_mid_turn_thinks_again(brain, tmp_path):
    pilot, source, told, _ = make(brain, tmp_path, play=False)
    for _ in range(4):
        pilot.tick()
    assert told[-1]["phase"] == "consejo" and "standard" not in told[-1]["analysis"]
    pilot.options.style = {"risk": 2, "bluffs": 1, "hands": 1, "friends": "pagan"}
    for _ in range(4):
        pilot.tick()
    assert told[-1]["phase"] == "consejo" and told[-1]["analysis"]["standard"]["cost_bb"] >= 0
    assert source.clicks == []
