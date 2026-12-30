"""Paso 3: con la mesa calibrada solo se relee si cambia algo que importa; la barra del tiempo, no."""

from __future__ import annotations

from itertools import pairwise

import numpy as np

from farol import pilot as pilot_module
from farol.pilot import Pilot
from farol.vision.profile import Profile, SeatRegions
from farol.vision.types import Box, TableView
from farol.vision.watch import Watch

SIZE = (200, 100)
#: Un rival con el nombre arriba (y 10-20) y las fichas debajo (y 22-34); la barra iría en y 36-38.
NAME = (0.1, 0.08, 0.3, 0.14)
STACK = (0.1, 0.22, 0.3, 0.18)
POT = (0.5, 0.6, 0.3, 0.2)


def _profile() -> Profile:
    return Profile(pot=POT, seats=[SeatRegions(name=NAME, stack=STACK, bet=(0.5, 0.1, 0.1, 0.1))], confirmed=True)


def _blank() -> np.ndarray:
    return np.zeros((SIZE[1], SIZE[0], 3), np.uint8)


def _view(stack_text: str = "500") -> TableView:
    view = TableView()
    view.seen[NAME] = ("Ana", [Box(25, 10, 30, 8)])
    view.seen[STACK] = (stack_text, [Box(25, 24, 30, 8)])
    return view


def test_only_the_profile_regions_count():
    watch = Watch(_profile(), SIZE)
    old = _blank()
    corner = old.copy()
    corner[90:100, 0:15] = 255  # un reloj en una esquina, fuera de todo
    assert watch.changes(old, corner) == {}
    pot = old.copy()
    pot[70:75, 120:130] = 255
    assert watch.changes(old, pot)


def test_the_clock_bar_is_learned_as_noise():
    profile = _profile()
    watch = Watch(profile, SIZE)
    frames = [_blank()]
    for width in (60, 40):
        # La barra (y 36-38) se encoge mientras el nombre y las fichas siguen igual.
        frame = _blank()
        frame[36:39, 20 : 20 + width] = 200
        frames.append(frame)
    learned = []
    for old, new in pairwise(frames):
        changes = watch.changes(old, new)
        assert changes
        learned += watch.learn(changes, _view(), _view())
    learned += watch.learn(watch.changes(frames[0], frames[2]), _view(), _view())
    assert learned, "la barra tendría que quedar como zona a ignorar"
    for _, y, _, _ in learned:
        # Nunca sobre la letra de las fichas (y 24-32) ni a su altura.
        assert y * SIZE[1] >= 32
    shrinking = frames[2].copy()
    shrinking[36:39, 40:60] = 0
    assert watch.changes(frames[2], shrinking) == {}
    # Lo que se lee sí cuenta: las fichas cambian.
    stack = frames[2].copy()
    stack[26:30, 30:40] = 255
    assert watch.changes(frames[2], stack)


def test_nothing_is_learned_if_the_reading_changed():
    watch = Watch(_profile(), SIZE)
    old, new = _blank(), _blank()
    new[36:39, 20:80] = 200
    for _ in range(3):
        assert watch.learn(watch.changes(old, new), _view("500"), _view("480")) == []


def test_saved_zones_are_ignored_from_the_start():
    profile = _profile()
    profile.ignore = [(0.1, 0.36, 0.3, 0.03)]
    watch = Watch(profile, SIZE)
    new = _blank()
    new[36:39, 20:80] = 200
    assert watch.changes(_blank(), new) == {}


class _Screen:
    """Fuente y lector de mentira: cuenta cuántas veces se lee la mesa."""

    def __init__(self, profile):
        self.profile = profile
        self.img = _blank()
        self.reads = 0
        self.zones = []

    def grab(self):
        return self.img.copy()

    def interpret(self, img):
        self.reads += 1
        return _view()

    def ignore(self, zones):
        self.zones += zones


def test_pilot_does_not_reread_for_changes_outside(tmp_path):
    from farol.storage import Rivals

    screen = _Screen(_profile())
    pilot = Pilot(screen, screen, None, Rivals(tmp_path / "r.json"))
    pilot._look()
    screen.img[90:100, 0:15] = 255
    pilot._look()
    assert screen.reads == 1
    screen.img[70:75, 120:130] = 255
    pilot._look()
    assert screen.reads == 2


def test_steady_reading_is_needed_to_confirm():
    assert pilot_module.STEADY > 0
