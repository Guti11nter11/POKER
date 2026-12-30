"""El cronómetro: mide cuando se enciende y, apagado, no cambia nada."""

import numpy as np
import pytest
from test_pilot import fast, make  # noqa: F401  (fast se usa como fixture automática)

from farol import timing
from farol.pilot import only_outside
from farol.timing import Clock, clock, load, report, summary
from farol.vision.profile import Profile


@pytest.fixture(autouse=True)
def clean_clock():
    clock.turn_off()
    clock.take()
    yield
    clock.turn_off()
    clock.take()


def test_off_measures_nothing():
    c = Clock()
    with c.phase("captura"):
        pass
    c.count("lecturas")
    assert c.phase("captura") is c.phase("motor")
    assert c.take()["fases"] == {} and c.take()["cuentas"] == {}


def test_on_writes_lines_and_summary(tmp_path):
    c, path = Clock(), tmp_path / "registro" / "tiempos.jsonl"
    c.turn_on(path)
    for _ in range(3):
        with c.phase("captura"):
            pass
    c.add("motor", 0.5)
    c.count("lecturas", 2)
    c.flush()
    c.flush()  # sin nada nuevo no escribe otra línea
    lines = load(path)
    assert len(lines) == 1 and len(lines[0]["fases"]["captura"]) == 3
    s = summary(lines)
    assert s["fases"]["motor"]["max"] == 0.5 and s["fases"]["captura"]["veces"] == 3
    text = report(lines)
    assert "captura de pantalla" in text and "lecturas completas por minuto" in text


def test_empty_report():
    assert "Todavía no hay tiempos" in report([])


def test_change_only_outside_the_profile():
    profile = Profile(pot=(0.4, 0.4, 0.2, 0.1))
    old = np.zeros((100, 100, 3), np.uint8)
    clock_moved = old.copy()
    clock_moved[0:5, 0:5] = 255  # un reloj en la esquina
    pot_moved = old.copy()
    pot_moved[45, 50] = 255
    assert only_outside(old, clock_moved, profile)
    assert not only_outside(old, pot_moved, profile)
    assert not only_outside(old, clock_moved, None)


def test_pilot_measures_a_turn(brain, tmp_path):
    clock.turn_on(tmp_path / "t.jsonl")
    pilot, _, told, _ = make(brain, tmp_path)
    for _ in range(10):
        pilot.tick()
        if told and told[-1]["phase"] == "consejo":
            break
    got = clock.take()
    for phase in ("captura", "comparar", "interpretar", "motor", "seguidor", "provisional", "confirmado"):
        assert phase in got["fases"], phase
    assert len(got["fases"]["confirmado"]) == 1
    assert got["cuentas"]["lecturas"] >= 1 and got["cuentas"]["muestras"] >= 1000


def test_pilot_same_advice_with_clock_off(brain, tmp_path, monkeypatch):
    """Encendido o apagado, el piloto aconseja lo mismo: el cronómetro solo mira."""
    monkeypatch.setattr("farol.brain.random_seed", lambda: 7)

    def advice(on):
        if on:
            clock.turn_on(tmp_path / "t.jsonl")
        else:
            clock.turn_off()
        pilot, _, told, _ = make(brain, tmp_path, seed=5)
        for _ in range(10):
            pilot.tick()
            if told and told[-1]["phase"] == "consejo":
                break
        return told[-1]["analysis"]["action"]

    assert advice(False) == advice(True)
    assert timing.clock.enabled


def test_setting_turns_the_clock_on():
    from farol.service import clean_settings

    assert clean_settings({})["timing"] is False
    assert clean_settings({"timing": True})["timing"] is True
    assert clean_settings({"timing": "sí"})["timing"] is False
