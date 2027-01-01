"""Conexión con la página de póker de un amigo: ella cuenta la mano y Farol aconseja.

La página manda la mano entera cada vez que cambia algo (`docs/conexion.md`). Farol nunca le contesta
con el consejo ni juega por nadie: solo dice si ha entendido el mensaje. Dos reglas no son opcionales:
la mesa tiene que enseñar a todos quién juega con ayuda, y solo se aceptan las cartas propias.
"""

from __future__ import annotations

import math
import re
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from .brain import Brain, BrainError
from .limits import MAX_PLAYERS
from .pilot import THINK, Options, settled
from .storage import Rivals

ACTIONS = "fxcr"
# El límite compartido viene de farol.limits y coincide con farol-core::game::MAXP.

#: Tiempo máximo de cálculo continuo antes de ceder el motor a una nueva actualización de la mesa.
#: Brain serializa las llamadas; una tanda corta evita que un POST de la partida espere 120 ms.
LINK_SLICE = 0.025


class LinkError(Exception):
    """El mensaje no vale. El texto, en español, es para quien programa la página."""


def clean_origin(value: Any) -> str | None:
    """`https://ejemplo.com` a partir de la dirección que pegue el usuario, o `None` si no es una web."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        parts = urlsplit(text if "://" in text else f"https://{text}")
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname or " " in parts.netloc:
        return None
    usual = {"http": 80, "https": 443}[parts.scheme]
    return f"{parts.scheme}://{parts.hostname}" + (f":{port}" if port and port != usual else "")


def read_hand(data: Any) -> dict:
    """Comprueba el mensaje y devuelve la mano como la entiende el motor, con el usuario en el asiento 0."""
    if not isinstance(data, dict):
        raise LinkError("El mensaje tiene que ser un objeto JSON.")
    if data.get("help_shown") is not True:
        raise LinkError("Falta «help_shown: true»: la mesa tiene que enseñar a todos quién juega con ayuda de Farol.")
    if isinstance(data.get("id"), bool) or not isinstance(data.get("id"), (str, int)):
        raise LinkError("Falta «id»: un número o texto distinto para cada mano.")
    players, hero, button = data.get("players"), data.get("hero"), data.get("button")
    if not isinstance(players, list) or not 2 <= len(players) <= MAX_PLAYERS:
        raise LinkError(f"«players» tiene que ser una lista de 2 a {MAX_PLAYERS} jugadores.")
    if not all(isinstance(p, dict) for p in players):
        raise LinkError("Cada jugador es un objeto con «name» y «stack».")
    n = len(players)
    for name, seat in (("hero", hero), ("button", button)):
        if type(seat) is not int or not 0 <= seat < n:
            raise LinkError(f"«{name}» es el puesto de un jugador en la lista, empezando por 0.")
    if any("cards" in p for i, p in enumerate(players) if i != hero):
        raise LinkError("Solo puedes mandar las cartas del propio jugador, nunca las de los demás.")
    cards = players[hero].get("cards")
    if not isinstance(cards, list) or len(cards) != 2:
        raise LinkError("Faltan las dos cartas del jugador «hero», por ejemplo [\"As\", \"Kd\"].")
    actions = data.get("actions", [])

    def valid_action(action: Any) -> bool:
        if action in ("f", "x", "c"):
            return True
        if not isinstance(action, str) or not re.fullmatch(r"r(?:\d+(?:\.\d+)?|\.\d+)", action):
            return False
        return math.isfinite(float(action[1:])) and float(action[1:]) > 0

    if not isinstance(actions, list) or not all(valid_action(a) for a in actions):
        raise LinkError("«actions» solo admite «f», «x», «c» o una subida positiva como «r40».")
    if not isinstance(data.get("board", []), list):
        raise LinkError("«board» es la lista de cartas del centro.")
    turned = [
        {"name": str(p.get("name") or f"Jugador {i + 1}")[:40], "stack": p.get("stack")} for i, p in enumerate(players)
    ]
    turned[hero]["cards"] = cards
    return {
        "players": turned[hero:] + turned[:hero],
        "button": (button - hero) % n,
        "sb": data.get("sb"),
        "bb": data.get("bb"),
        "ante": data.get("ante", 0),
        "hero": 0,
        "board": data.get("board", []),
        "actions": actions,
    }


class Link:
    """Hace el papel del piloto cuando la mano llega contada en vez de leída."""

    #: No hay imagen que enseñar.
    frame = None

    def __init__(
        self,
        brain: Brain,
        rivals: Rivals,
        options: Options | None = None,
        on_change: Callable[[dict], None] = lambda state: None,
        on_hand: Callable[[dict], None] = lambda hand: None,
    ):
        self.brain, self.rivals = brain, rivals
        self.options = options or Options()
        self._on_change, self._on_hand = on_change, on_hand
        self._stop, self._news = threading.Event(), threading.Event()
        self._lock = threading.Lock()
        self._hand: dict | None = None
        self._view: dict | None = None
        self._id: Any = None
        self._since = 0.0
        self._style: dict | None = None
        self._counted: Any = None
        #: Último análisis de un turno propio, para comentar luego lo que se hizo.
        self._mine: tuple[dict, dict] | None = None
        self._told: dict | None = None
        self.state: dict[str, Any] = {
            "phase": "mirando",
            "message": "Esperando a que la página de la partida se conecte.",
            "hands": 0,
            "result": 0.0,
            "situation": None,
            "analysis": None,
            "busy": False,
            "notes": [],
            #: Lo último que hizo la persona y lo que Farol pensaba en ese momento.
            "review": None,
        }

    # --- Desde fuera -------------------------------------------------------------------------------

    def receive(self, data: Any) -> None:
        """Una novedad de la página. Lanza `LinkError` si no se entiende."""
        hand = read_hand(data)
        for p in hand["players"]:
            if profile := self.rivals.profile(p["name"]):
                p["profile"] = profile
        try:
            view = self._look(hand)
        except BrainError as e:
            raise LinkError(f"La mano no cuadra: {e}.") from e
        result = data.get("result")
        if result is not None and (isinstance(result, bool) or not isinstance(result, (int, float)) or not math.isfinite(result)):
            raise LinkError("«result» son las fichas que el jugador gana o pierde en la mano: un número.")
        with self._lock:
            old, same = self._hand, self._id == data["id"]
            if old != hand:
                review = self._review(old, hand) if old and same else None
                if review or not same:
                    self.state["review"] = review
                self._hand, self._view, self._id = hand, view, data["id"]
                self._since, self._mine = time.monotonic(), None
            finished = result is not None and self._counted != data["id"]
            if finished:
                self._counted = data["id"]
        if finished:
            earned = round(result / hand["bb"], 2)
            self.state["hands"] += 1
            self.state["result"] = round(self.state["result"] + earned, 2)
            self._on_hand({"result": earned})
        self._news.set()

    def run(self) -> None:
        while not self._stop.is_set():
            self._news.clear()
            if not self.tick():
                self._news.wait(0.5)

    def stop(self) -> None:
        self._stop.set()
        self._news.set()

    def snapshot(self) -> dict:
        return dict(self.state)

    def _look(self, hand: dict) -> dict:
        """Cómo va la mano. Si acaba enseñando cartas, no hace falta saber las de los demás."""
        try:
            return self.brain.view(hand)
        except BrainError:
            # Con el river sin repartir, el motor no intenta decidir quién gana.
            view = self.brain.view({**hand, "board": hand["board"][:4]}) if len(hand["board"]) == 5 else None
            if view is None or not view["over"]:
                raise
            return view

    # --- Pensar ------------------------------------------------------------------------------------

    def tick(self) -> bool:
        """Una tanda de simulaciones. Devuelve si queda algo por pensar."""
        with self._lock:
            hand, view = self._hand, self._view
            if self.options.style != self._style:
                self._style, self._since = self.options.style, time.monotonic()
            style, since = self._style, self._since
        if hand is None:
            self._tell()
            return False
        situation = {"hand": hand, "view": view}
        if view["over"] or view["players"][0]["folded"]:
            message = "La mano ha terminado." if view["over"] else "Te has retirado. Esperando la siguiente mano."
            self._tell(phase="esperando", message=message, situation=situation, analysis=None, busy=False)
            return False
        if len(hand["board"]) < view["board_cards"]:
            self._tell(phase="esperando", message="Esperando las cartas del centro.", situation=situation, busy=False)
            return False
        mine = view["to_act"] == 0
        end = time.monotonic() + LINK_SLICE
        while True:
            result = self.brain.think(hand, samples=4_000, more=True, ranges=True, style=style)
            if settled(result) or time.monotonic() > end:
                break
        with self._lock:
            if self._hand is not hand:
                return True  # Ha llegado algo nuevo mientras se pensaba: esto ya no vale.
            if mine:
                self._mine = hand, result
        stable = settled(result)
        timed_out = time.monotonic() - since > (self.options.think or THINK)
        done = stable or timed_out
        if not mine:
            phase, message = "esperando", "Esperando tu turno."
        else:
            # El límite de tiempo detiene el cálculo, pero no convierte por sí solo una estimación
            # incierta en una recomendación estable.
            phase = "consejo"
            if stable:
                message = "Análisis estable."
            elif timed_out:
                message = "Límite de tiempo alcanzado: la estimación conserva incertidumbre."
            else:
                message = "Recomendación provisional: se está afinando."
        self._tell(phase=phase, message=message, situation=situation, analysis=result, busy=not done)
        return not done

    def _review(self, old: dict, new: dict) -> dict | None:
        """Si la persona acaba de jugar, lo que hizo y lo que Farol pensaba justo antes."""
        at = len(old["actions"])
        if not self._mine or self._mine[0] is not old:
            return None
        if new["actions"][:at] != old["actions"] or len(new["actions"]) <= at:
            return None
        return {"action": new["actions"][at], "analysis": self._mine[1]}

    def _tell(self, **more: Any) -> None:
        self.state.update(more)
        if self.state != self._told:
            self._told = dict(self.state)
            self._on_change(self.snapshot())
