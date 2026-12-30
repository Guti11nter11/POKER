"""El piloto automático: mira la mesa, decide y pulsa.

Vive en su propio hilo. Cada vuelta captura la mesa, la lee y sigue simulando la mano, sea o no el
turno, para que la página enseñe el análisis en directo. Cuando toca, espera a que la lectura se
repita, piensa un rato y dice qué haría. En manual ahí se queda; en automático avisa, deja un margen
para frenarlo y pulsa. Ante la duda no pulsa: equivocarse de botón es peor que perder el turno.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any, Protocol

import numpy as np

from .brain import Brain, BrainError
from .follower import Follower, Situation, Unsure, same_amount
from .screen import Source, SourceError
from .storage import Rivals
from .vision.profile import Profile, Region
from .vision.types import Box, Button, TableView

#: Por debajo de esta seguridad en la lectura no se pulsa.
MIN_CONFIDENCE = 0.8
#: A partir de aquí lo leído es demasiado contradictorio para jugar con ello.
MAX_DOUBT = 4.5
#: Lo que se insiste en leer mejor antes de aceptar una lectura con dudas, en segundos.
PATIENCE = 2.0
#: Lo que tarda como mucho una app en reaccionar a un botón, en segundos.
REACTION = 3.5
#: Pulsaciones como mucho en un mismo turno: insistir más solo puede liarla.
MAX_PRESSES = 4

#: Lo que se piensa cada jugada, en segundos: en automático hay prisa, en manual se puede afinar más.
THINK_PLAYING, THINK_ADVISING = 1.0, 2.0
#: Lo que dura cada tanda de simulaciones; entre una y otra se vuelve a mirar la mesa.
SLICE = 0.12
#: Manos simuladas a partir de las cuales el resultado ya no cambia.
ENOUGH = 400_000

#: Diferencia que se da por buena al ajustar una subida: 38 en vez de 40 da igual.
NEAR = 0.04

RAISES = ("bet", "raise", "allin")


class Reader(Protocol):
    def interpret(self, img: np.ndarray) -> TableView: ...


@dataclass
class Thought:
    """Lo que se lleva pensado de un turno."""

    key: tuple
    situation: Situation
    raises: list[float] | None
    since: float
    result: dict | None = None
    #: Manera de jugar con la que se pensó.
    style: dict | None = None
    done: bool = False


@dataclass
class Options:
    #: Pulsar los botones, o solo mirar y decir qué haría.
    play: bool = False
    blinds: tuple[float, float] | None = None
    #: Segundos entre anunciar la jugada y pulsar, para poder frenarla.
    margin: float = 1.5
    #: Qué hacer si no se ve claro: `avisar` y esperar, o `pasar` (pasar gratis o retirarse).
    when_unsure: str = "avisar"
    #: Dejar de jugar al perder tantas ciegas o tras tantas manos.
    stop_loss: float | None = None
    max_hands: int | None = None
    #: Manera de jugar elegida en la página; sin poner, la estándar.
    style: dict | None = None
    #: Cuánto se piensa cada jugada, en segundos; sin poner, lo normal de cada modo.
    think: float | None = None
    #: Dónde se escribe o se arrastra la cantidad, si la app lo permite. En proporción a la captura.
    amount_field: Region | None = None
    slider: Region | None = None


class Pilot:
    def __init__(
        self,
        source: Source,
        reader: Reader,
        brain: Brain,
        rivals: Rivals,
        options: Options | None = None,
        on_change: Callable[[dict], None] = lambda state: None,
        on_hand: Callable[[dict], None] = lambda hand: None,
    ):
        self.source = source
        self.reader = reader
        self.brain = brain
        self.options = options or Options()
        self.follower = Follower(brain, rivals, self.options.blinds)
        self.frame: np.ndarray | None = None
        self.frame_id = 0
        self._on_change, self._on_hand = on_change, on_hand
        self._stop = threading.Event()
        self._view = TableView()
        self._read_error: str | None = None
        self._last_key: tuple | None = None
        #: Turno que ya se ha jugado; mientras no cambie la mesa no se vuelve a pulsar.
        self._played_key: tuple | None = None
        self._turn_since: float | None = None
        self._presses = 0
        self._thought: Thought | None = None
        #: Número de la mano en curso, fichas con las que se empezó y ciega grande.
        self._stake: tuple[int, float, float] | None = None
        #: Con cuántas fichas se sentó: lo que se suele volver a comprar.
        self._buy_in = 0.0
        self.state: dict[str, Any] = {
            "phase": "mirando",
            "message": "Buscando la mesa…",
            "playing": self.options.play,
            "hands": 0,
            "result": 0.0,
            "situation": None,
            #: Lo que sale de las simulaciones, y si todavía se está afinando.
            "analysis": None,
            "busy": False,
            "notes": [],
        }

    # --- Órdenes desde fuera -----------------------------------------------------------------------

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                pause = self.tick()
            except SourceError as e:
                self._tell("ciego", str(e))
                pause = 2.0
            self._stop.wait(pause)

    def stop(self) -> None:
        self._stop.set()

    def set_play(self, on: bool, why: str = "") -> None:
        self.options.play = on
        self._played_key = None
        self._tell("mirando", why or ("Farol juega por ti." if on else "Farol solo mira."), playing=on)

    # --- Una vuelta --------------------------------------------------------------------------------

    def tick(self) -> float:
        """Mira la mesa y hace lo que toque. Devuelve los segundos hasta la siguiente mirada."""
        if self.options.play and self.source.stop_requested():
            self.set_play(False, "Parado: has llevado el ratón a la esquina.")
        view = self._look()
        if view.my_turn:
            return self._my_turn(view)
        self._new_turn()
        problem = None
        try:
            self.follower.update(view)
        except Unsure as e:
            problem = str(e)
        except BrainError as e:
            problem = f"no entiendo la mano ({e})"
        self._count_hand()
        message = "Esperando tu turno." if self.follower.hand else "Esperando a que repartan."
        if not view.cards and not view.hole and not view.board:
            message = "No veo ninguna carta en la zona elegida."
        notes = [_sentence(problem)] if problem else []
        table = self._table()
        analysis = None if problem else self._ponder(table)
        busy = bool(analysis) and not self._settled(analysis)
        self._tell("esperando", message, notes=notes, situation=table, analysis=analysis, busy=busy)
        return 0.1 if busy else 0.35

    def _ponder(self, table: dict | None) -> dict | None:
        """Mientras juegan los demás: cómo va la mano y qué pueden llevar."""
        if table is None or table["view"]["over"] or table["view"]["players"][0]["folded"]:
            return None
        return self._simulate(table["hand"])

    def _simulate(self, hand: dict, raises: list[float] | None = None) -> dict:
        """Una tanda de simulaciones, que se suma a las anteriores si la situación es la misma."""
        end = time.monotonic() + SLICE
        while True:
            style = self.options.style
            result = self.brain.think(hand, samples=4_000, more=True, ranges=True, raises=raises, style=style)
            if self._settled(result) or time.monotonic() > end:
                return result

    @staticmethod
    def _settled(result: dict) -> bool:
        return result["samples"] >= ENOUGH or result["settled"]

    def _look(self) -> TableView:
        """Captura y lee la mesa. Si la imagen es idéntica a la anterior no se vuelve a leer."""
        img = self.source.grab()
        if self.frame is None or not np.array_equal(img, self.frame):
            self._view = self.reader.interpret(img)
            self.frame = img
            self.frame_id += 1
        return self._view

    def _my_turn(self, view: TableView) -> float:
        now = time.monotonic()
        self._turn_since = self._turn_since or now
        key = _key(view)
        if key == self._played_key:
            return 0.4
        if view.confidence < MIN_CONFIDENCE or len(view.hole) != 2:
            what = view.problems[0] if view.problems else "No veo bien tus cartas."
            return self._unsure(view, _sentence(what))
        # Dos lecturas iguales seguidas: así no se decide con las cartas a medio repartir.
        if key != self._last_key:
            self._last_key = key
            return 0.2
        if self._thought is None or self._thought.key != key:
            try:
                situation = self.follower.update(view)
            except (Unsure, BrainError) as e:
                return self._unsure(view, _sentence(str(e)))
            self._count_hand()
            if situation.doubt >= 1 and now - self._turn_since < PATIENCE:
                return 0.3
            if situation.doubt >= MAX_DOUBT:
                return self._unsure(view, "Lo que veo en la mesa no cuadra.")
            self._thought = Thought(key, situation, self._sizes(view, situation), now)
        thought = self._thought
        situation = thought.situation
        if thought.style != self.options.style:
            # Han cambiado la manera de jugar a media jugada: se vuelve a pensar.
            thought.style, thought.done, thought.since = self.options.style, False, now
        if not thought.done:
            decision = thought.result = self._simulate(situation.hand, thought.raises)
            limit = self.options.think or (THINK_PLAYING if self.options.play else THINK_ADVISING)
            thought.done = self._settled(decision) or time.monotonic() - thought.since > limit
            if not thought.done:
                table = self._table()
                self._tell("pensando", "Simulando…", situation=table, analysis=decision, busy=True,
                           notes=situation.notes)
                return 0.0
        decision = thought.result
        if self._limit_reached():
            return 0.4
        if not self.options.play:
            self._tell("consejo", f"Yo haría esto: {_lower(decision['label'])}.", situation=self._table(),
                       analysis=decision, busy=False, notes=situation.notes)
            return 0.3
        if not self._countdown(decision):
            return 0.1
        fresh = self._look()
        if not fresh.my_turn or _key(fresh) != key:
            # La mesa ha cambiado durante el margen: se empieza de nuevo con lo que haya ahora.
            return 0.0
        self._play(decision, situation, fresh, key)
        return 0.1

    def _countdown(self, decision: dict) -> bool:
        """Anuncia la jugada y espera. Devuelve si se puede seguir adelante."""
        margin = self.options.margin
        deadline = time.monotonic() + margin
        waiting = None
        style = self.options.style
        while (left := deadline - time.monotonic()) > 0:
            if self._stop.wait(min(left, 0.1)) or not self.options.play or self.options.style != style:
                return False
            if self.source.stop_requested():
                self.set_play(False, "Parado: has llevado el ratón a la esquina.")
                return False
            busy = self.source.user_active()
            if busy:
                deadline = time.monotonic() + max(margin, 0.8)
            if busy != waiting:
                waiting = busy
                text = "Estás usando el ratón: espero." if busy else f"Voy a jugar: {_lower(decision['label'])}."
                self._tell("a punto", text, situation=self._table(), analysis=decision, busy=False, margin=margin)
        return True

    # --- Pulsar ------------------------------------------------------------------------------------

    def _play(self, decision: dict, situation: Situation, view: TableView, key: tuple) -> None:
        action, table = decision["action"], self._table()
        while self._presses < MAX_PRESSES:
            done = self._press_raise(action, situation, view) if action[0] == "r" else self._press(action, view)
            if done is None:
                if self._look().my_turn:
                    self._give_up(key, f"Quiero jugar «{decision['label']}» y no encuentro el botón. Púlsalo tú.")
                return
            self._presses += 1
            self._tell("pulsando", f"{decision['label']}.", situation=table, analysis=decision, busy=False)
            result, view = self._wait_reaction(view)
            if result == "jugado":
                self.follower.acted(done)
                self._new_turn()
                return
            if result == "cambio":
                # Siguen siendo las mismas cartas con otros botones: la app pide concretar la subida.
                self._last_key = self._thought = None
                return
        self._give_up(key, f"He pulsado «{decision['label']}» y la app no responde. Mira a ver qué pasa.")

    def _give_up(self, key: tuple, why: str) -> None:
        self._played_key = key
        self._tell("atascado", why)

    def _new_turn(self) -> None:
        self._last_key = self._played_key = self._thought = self._turn_since = None
        self._presses = 0

    def _press(self, action: str, view: TableView) -> str | None:
        """Pulsa pasar, igualar o retirarse. Devuelve lo que se ha jugado, o `None` si falta el botón."""
        if action == "f" and "check" in view.buttons:
            action = "x"
        order = {"f": ("fold",), "x": ("check",), "c": ("call", "allin")}[action]
        button = next((view.buttons[k] for k in order if k in view.buttons), None)
        if button is None:
            return None
        self.source.click(*button.box.center)
        return action

    def _press_raise(self, action: str, situation: Situation, view: TableView) -> str | None:
        """Sube a la cantidad elegida, ajustándola antes si la app deja escribirla o tiene barra."""
        target = float(action[1:])
        size = self.frame.shape[1], self.frame.shape[0]
        field, slider = (r and Profile.to_box(r, size) for r in (self.options.amount_field, self.options.slider))
        ways = ["escribir"] * 2 * bool(field) + ["arrastrar"] * 6 * bool(slider)
        legal = situation.view["legal"]
        # Lo que marca la barra en cada posición probada; al abrirse suele estar en el mínimo.
        marks = {0.0: legal["min_raise"], 1.0: legal["max_raise"]}
        at = 0.0
        while True:
            choices = [(self._total(b, situation), b) for k, b in view.buttons.items() if k in RAISES]
            if not choices:
                return None
            amount, button = min(choices, key=lambda c: abs(c[0] - target))
            if abs(amount - target) <= NEAR * target or not ways:
                self.source.click(*button.box.center)
                return f"r{amount:g}"
            if ways.pop(0) == "escribir":
                self.source.type_text(*field.center, f"{target:g}")
            else:
                goal = _interpolate(marks, target)
                self.source.drag(_along(slider, at), _along(slider, goal))
                at = goal
            self._stop.wait(0.35)
            view = self._look()
            if not view.my_turn:
                return None
            shown = view.buttons.get("raise") or view.buttons.get("bet")
            if shown and shown.amount is not None:
                marks[at] = self._total(shown, situation)

    def _sizes(self, view: TableView, situation: Situation) -> list[float] | None:
        """A qué cantidades se puede subir con los botones que hay; `None` si vale cualquiera."""
        if situation.view["legal"]["min_raise"] is None:
            return []
        kinds = [k for k in RAISES if k in view.buttons]
        if (self.options.amount_field or self.options.slider) and kinds:
            return None
        return sorted({self._total(view.buttons[k], situation) for k in kinds})

    @staticmethod
    def _total(button: Button, situation: Situation) -> float:
        """Apuesta total que hace un botón. Unas apps escriben el total y otras solo lo que se añade."""
        legal = situation.view["legal"]
        least, most = legal["min_raise"], legal["max_raise"]
        if button.kind == "allin":
            return most
        amount = button.amount
        if amount is None:
            return least
        level = max(p["bet"] for p in situation.view["players"])
        if amount < least * 0.99 and amount + level >= least * 0.99:
            amount += level
        return min(max(amount, least), most)

    def _wait_reaction(self, before: TableView) -> tuple[str, TableView]:
        """Espera a que la app reaccione: `jugado`, `cambio` (otros botones, misma jugada) o `igual`."""
        end = time.monotonic() + REACTION
        while True:
            self._stop.wait(0.25)
            view = self._look()
            if not view.my_turn or _spot(view) != _spot(before):
                return "jugado", view
            if _key(view) != _key(before):
                return "cambio", view
            if time.monotonic() > end or self._stop.is_set():
                return "igual", view

    def _unsure(self, view: TableView, why: str) -> float:
        """No se ve claro. Se sigue mirando y, si el usuario lo ha pedido, se pasa o se retira."""
        long = time.monotonic() - (self._turn_since or time.monotonic()) > 3 * PATIENCE
        if long and self.options.play and self.options.when_unsure == "pasar" and self._presses < MAX_PRESSES:
            done = self._press("x" if "check" in view.buttons else "f", view)
            if done:
                self._presses += 1
                self._tell("pulsando", f"{why} Por si acaso, {'paso' if done == 'x' else 'me retiro'}.")
                if self._wait_reaction(view)[0] == "jugado":
                    self.follower.acted(done)
                    self._new_turn()
                return 0.1
        self._tell("duda", f"{why} Te toca a ti." if long else why, analysis=None, busy=False)
        return 0.3

    # --- Cuentas ------------------------------------------------------------------------------------

    def _table(self) -> dict | None:
        """La mano tal como se entiende ahora, para dibujarla en la página."""
        hand = self.follower.hand
        return {"hand": hand, "view": self.brain.view(hand)} if hand else None

    def _count_hand(self) -> None:
        """Al empezar otra mano, apunta cómo acabó la anterior."""
        f = self.follower
        if f.hand is None or f.players[0].guessed:
            return
        number, stack, bb = f.opened, f.players[0].stack, f.hand["bb"]
        if self._stake is None:
            self._buy_in = stack
        elif self._stake[0] != number:
            _, before, old_bb = self._stake
            result = round(self._earned(before, stack) / old_bb, 2)
            self.state["hands"] += 1
            self.state["result"] = round(self.state["result"] + result, 2)
            self._on_hand({"result": result, "played": self.options.play})
        self._stake = (number, stack, bb)

    def _earned(self, before: float, now: float) -> float:
        """Fichas ganadas en la última mano: la diferencia, salvo si el héroe lo perdió todo y ha
        vuelto a comprar. Si eso se contara como «ni gana ni pierde», no saltaría el límite de pérdidas."""
        change = now - before
        hand = self.follower.closed
        if hand is None:
            return change
        me, *others = self.brain.view({**hand, "board": []})["players"]
        rivals = [(h["stack"], p["paid"]) for h, p in zip(hand["players"][1:], others) if not p["folded"]]
        if me["folded"] or me["stack"] > 0 or max((stack for stack, _ in rivals), default=0) < before:
            return change
        # Fue con todo contra alguien con más fichas. Si ahora tiene lo mismo que al sentarse, o menos
        # que antes, lo normal es que haya vuelto a comprar… salvo que la mano explique esa cantidad.
        if now >= before and not same_amount(now, self._buy_in, 0.01):
            return change
        table = sum(p["paid"] for p in others)
        nobody_called = same_amount(now, before + table, 0.003)
        split = any(paid < table and same_amount(now, before + (table - paid) / 2, 0) for _, paid in rivals)
        beaten_by_less = any(stack < before and abs(before - stack - now) <= 0.01 * before for stack, _ in rivals)
        return change if nobody_called or split or beaten_by_less else -before

    def _limit_reached(self) -> bool:
        o, s = self.options, self.state
        if not o.play:
            return False
        if o.stop_loss and s["result"] <= -o.stop_loss:
            self.set_play(False, f"Parado: ya van {o.stop_loss:g} ciegas perdidas, el límite que pusiste.")
        elif o.max_hands and s["hands"] >= o.max_hands:
            self.set_play(False, f"Parado: ya van {o.max_hands} manos, las que pediste.")
        return not o.play

    def _tell(self, phase: str, message: str, **more: Any) -> None:
        before = dict(self.state)
        self.state.update(phase=phase, message=message, **more)
        if self.state != before or self.frame_id != self.state.get("frame"):
            self.state["frame"] = self.frame_id
            self._on_change(self.snapshot())

    def snapshot(self) -> dict:
        """Todo lo que la página necesita para dibujar lo que ve y piensa el piloto."""
        v = self._view
        size = [self.frame.shape[1], self.frame.shape[0]] if self.frame is not None else [0, 0]
        return {**self.state, "size": size, "confidence": round(v.confidence, 3), "seen": _boxes(v)}


def _key(view: TableView) -> tuple:
    """Lo que identifica un turno: si esto no cambia, la situación es la misma."""
    buttons = tuple(sorted((k, b.amount) for k, b in view.buttons.items()))
    return tuple(view.hole), tuple(view.board), buttons, view.to_call


def _spot(view: TableView) -> tuple:
    """Lo que cambia en cuanto una jugada propia se acepta, aunque vuelva a tocar enseguida."""
    return view.hole, view.board, view.to_call, view.hero_bet, view.hero_stack


def _boxes(view: TableView) -> list[dict]:
    out = [{"kind": "carta", "text": c.code, **asdict(c.box)} for c in view.cards]
    out += [{"kind": "boton", "text": b.kind, **asdict(b.box)} for b in view.buttons.values()]
    out += [{"kind": "rival", "text": s.name or "", **asdict(s.box)} for s in view.seats]
    return out


def _along(track: Box, f: float) -> tuple[float, float]:
    """Punto de una barra: 0 es el mínimo (izquierda o abajo) y 1 el máximo."""
    if track.w >= track.h:
        return track.x + f * track.w, track.y + track.h / 2
    return track.x + track.w / 2, track.y + (1 - f) * track.h


def _interpolate(points: dict[float, float], target: float) -> float:
    """Posición de la barra que debería dar `target`, según las que ya se han probado.

    Pocas barras son proporcionales: se sigue la recta entre las dos lecturas más cercanas, sin
    salirse de entre la que se queda corta y la que se pasa.
    """
    (f0, a0), (f1, a1) = sorted(points.items(), key=lambda p: abs(p[1] - target))[:2]
    goal = f0 + (target - a0) * (f1 - f0) / (a1 - a0) if a1 != a0 else f0
    low = max((f for f, a in points.items() if a <= target), default=0.0)
    high = min((f for f, a in points.items() if a >= target), default=1.0)
    goal = min(max(goal, low), high)
    return (low + high) / 2 if goal in points else goal


def _lower(text: str) -> str:
    return text if text.startswith("All-in") else text[:1].lower() + text[1:]


def _sentence(text: str) -> str:
    text = text[:1].upper() + text[1:]
    return text if text.endswith((".", "…", "!", "?")) else f"{text}."
