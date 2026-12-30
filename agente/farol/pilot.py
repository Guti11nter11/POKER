"""El piloto que mira la mesa y aconseja. Nunca pulsa nada: juega la persona.

Vive en su propio hilo. Cada vuelta captura la mesa, la lee y sigue simulando la mano, sea o no el
turno, para que la página enseñe el análisis en directo. Cuando toca, espera a que la lectura se
repita, piensa un rato y dice qué haría.
"""

from __future__ import annotations

import copy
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
from .timing import clock
from .vision.types import TableView

#: Por debajo de esta seguridad en la lectura no se aconseja.
MIN_CONFIDENCE = 0.8
#: A partir de aquí lo leído es demasiado contradictorio para aconsejar con ello.
MAX_DOUBT = 4.5
#: Lo que se insiste en leer mejor antes de aceptar una lectura con dudas, en segundos.
PATIENCE = 2.0
#: Lo que se piensa cada jugada, en segundos.
THINK = 2.0
#: Simulaciones que se añaden por tanda visual; las siguientes continúan el mismo acumulado.
SAMPLES_PER_TICK = 1_000
#: Tiempo de cálculo cooperativo antes de volver a capturar la mesa visual.
#: No es un plazo duro: una llamada individual del motor no se puede interrumpir.
SLICE = 0.025
#: Cada cuánto se guardan los tiempos medidos, en segundos.
FLUSH = 5.0
#: Manos simuladas a partir de las cuales el resultado ya no cambia.
ENOUGH = 400_000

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
    #: Si ya se apuntó en el seguidor de verdad o solo en una copia de prueba.
    real: bool = True


@dataclass
class Options:
    blinds: tuple[float, float] | None = None
    #: Manera de jugar elegida en la página; sin poner, la estándar.
    style: dict | None = None
    #: Cuánto se piensa cada jugada, en segundos; sin poner, lo normal.
    think: float | None = None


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
        self._turn_since: float | None = None
        self._thought: Thought | None = None
        #: Para el cronómetro: cuándo se vio por primera vez la lectura que se espera confirmar
        #: y qué tiempos de consejo de este turno ya se han apuntado.
        self._key_since = 0.0
        self._timed: set[str] = set()
        self._flushed = time.monotonic()
        #: Número de la mano en curso, fichas con las que se empezó y ciega grande.
        self._stake: tuple[int, float, float] | None = None
        #: Con cuántas fichas se sentó: lo que se suele volver a comprar.
        self._buy_in = 0.0
        self.state: dict[str, Any] = {
            "phase": "mirando",
            "message": "Buscando la mesa…",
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
            if clock.enabled and time.monotonic() - self._flushed > FLUSH:
                clock.flush()
                self._flushed = time.monotonic()
            self._stop.wait(pause)
        clock.flush()

    def stop(self) -> None:
        self._stop.set()

    # --- Una vuelta --------------------------------------------------------------------------------

    def tick(self) -> float:
        """Mira la mesa y hace lo que toque. Devuelve los segundos hasta la siguiente mirada."""
        view = self._look()
        if view.my_turn:
            return self._my_turn(view)
        self._new_turn()
        problem = None
        try:
            with clock.phase("seguidor"):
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
        busy = bool(analysis) and not settled(analysis)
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
            with clock.phase("motor"):
                result = self.brain.think(
                    hand, samples=SAMPLES_PER_TICK, more=True, ranges=True, raises=raises, style=style
                )
            clock.count("muestras", SAMPLES_PER_TICK)
            if settled(result) or time.monotonic() > end:
                return result

    def _look(self) -> TableView:
        """Captura y lee la mesa. Si la imagen es idéntica a la anterior no se vuelve a leer."""
        with clock.phase("captura"):
            img = self.source.grab()
        with clock.phase("comparar"):
            changed = self.frame is None or not np.array_equal(img, self.frame)
        if changed:
            if clock.enabled:
                clock.count("lecturas")
                if self.frame is not None and only_outside(self.frame, img, getattr(self.reader, "profile", None)):
                    clock.count("lecturas_fuera")
            with clock.phase("interpretar"):
                self._view = self.reader.interpret(img)
            self.frame = img
            self.frame_id += 1
        return self._view

    def _my_turn(self, view: TableView) -> float:
        now = time.monotonic()
        self._turn_since = self._turn_since or now
        key = _key(view)
        if view.confidence < MIN_CONFIDENCE or len(view.hole) != 2:
            what = view.problems[0] if view.problems else "No veo bien tus cartas."
            return self._unsure(view, _sentence(what))
        # Dos lecturas iguales seguidas: así no se decide con las cartas a medio repartir. Mientras llega
        # la segunda ya se piensa con la primera, pero el consejo solo se da por bueno al confirmarla.
        confirmed = key == self._last_key
        if not confirmed:
            self._last_key, self._key_since = key, now
        elif "espera" not in self._timed:
            self._timed.add("espera")
            clock.add("espera_confirmar", now - self._key_since)
        if self._thought is None or self._thought.key != key:
            # Con la primera lectura se prueba en una copia del seguidor: si la segunda no la confirma,
            # la mano de verdad no se ha tocado.
            follower = self.follower if confirmed else _trial(self.follower)
            try:
                with clock.phase("seguidor"):
                    situation = follower.update(view)
            except (Unsure, BrainError) as e:
                return self._unsure(view, _sentence(str(e)))
            if confirmed:
                self._count_hand()
            if situation.doubt >= 1 and now - self._turn_since < PATIENCE:
                return 0.3
            if situation.doubt >= MAX_DOUBT:
                return self._unsure(view, "Lo que veo en la mesa no cuadra.")
            if "legal" not in situation.view:
                # La pantalla dice que te toca, pero la mano reconstruida aún no: se espera otra lectura.
                return self._unsure(view, "Todavía no sé qué ha hecho cada uno antes que tú.")
            self._thought = Thought(key, situation, self._sizes(view, situation), now, real=confirmed)
        thought = self._thought
        if confirmed and not thought.real:
            # La segunda lectura confirma la primera: ahora sí se apunta en la mano de verdad.
            try:
                with clock.phase("seguidor"):
                    real = self.follower.update(view)
            except (Unsure, BrainError) as e:
                return self._unsure(view, _sentence(str(e)))
            self._count_hand()
            thought.real = True
            if real.hand != thought.situation.hand:
                # La copia entendió otra cosa: se empieza a pensar con lo de verdad.
                if real.doubt >= MAX_DOUBT or "legal" not in real.view:
                    self._thought = None
                    return self._unsure(view, "Lo que veo en la mesa no cuadra.")
                thought = self._thought = Thought(key, real, self._sizes(view, real), now)
            thought.situation = real
        situation = thought.situation
        if not confirmed:
            decision = thought.result = self._simulate(situation.hand, thought.raises)
            self._timed_advice("provisional")
            self._tell(
                "pensando",
                "Primera lectura: falta confirmarla.",
                situation=self._table(),
                analysis=decision,
                busy=True,
                notes=situation.notes,
            )
            return 0.0
        if thought.style != self.options.style:
            # Han cambiado la manera de jugar a media jugada: se vuelve a pensar.
            thought.style, thought.done, thought.since = self.options.style, False, now
        if not thought.done:
            decision = thought.result = self._simulate(situation.hand, thought.raises)
            limit = self.options.think or THINK
            thought.done = settled(decision) or time.monotonic() - thought.since > limit
            if not thought.done:
                self._timed_advice("provisional")
                table = self._table()
                self._tell(
                    "pensando", "Simulando…", situation=table, analysis=decision, busy=True, notes=situation.notes
                )
                return 0.0
        decision = thought.result
        self._timed_advice("provisional")
        self._timed_advice("confirmado")
        self._tell(
            "consejo", advice(decision), situation=self._table(), analysis=decision, busy=False, notes=situation.notes
        )
        return 0.3

    def _new_turn(self) -> None:
        self._last_key = self._thought = self._turn_since = None
        self._timed.clear()

    def _timed_advice(self, which: str) -> None:
        """Apunta una sola vez por turno cuánto tardó en salir el consejo."""
        if clock.enabled and which not in self._timed and self._turn_since is not None:
            self._timed.add(which)
            clock.add(which, time.monotonic() - self._turn_since)

    @staticmethod
    def _sizes(view: TableView, situation: Situation) -> list[float] | None:
        """A la persona le vale cualquier cantidad: ninguna si no se puede subir, `None` si se puede."""
        can = situation.view["legal"]["min_raise"] is not None and any(k in view.buttons for k in RAISES)
        return None if can else []

    def _unsure(self, view: TableView, why: str) -> float:
        """No se ve claro: se dice y se sigue mirando."""
        self._tell("duda", why, analysis=None, busy=False)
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
            self._on_hand({"result": result})
        self._stake = (number, stack, bb)

    def _earned(self, before: float, now: float) -> float:
        """Fichas ganadas en la última mano: la diferencia, salvo si el héroe lo perdió todo y ha
        vuelto a comprar. Si eso se contara como «ni gana ni pierde», las cuentas saldrían mal."""
        change = now - before
        hand = self.follower.closed
        if hand is None:
            return change
        if "legal" in self.brain.view(hand) and now > before and same_amount(now, self._buy_in, 0.01):
            # La mano acabó justo cuando le tocaba al héroe, sin ver qué hizo, y ahora tiene lo mismo que al
            # sentarse: lo normal es que fuera con todo, perdiera y volviera a comprar.
            return -before
        me, *others = self.brain.view({**hand, "board": []})["players"]
        rivals = [(h["stack"], p["paid"]) for h, p in zip(hand["players"][1:], others) if not p["folded"]]
        # Varias personas con menos fichas pueden cubrir juntas el all-in: cuenta todas sus aportaciones,
        # no solo la pila del rival con más fichas.
        table = sum(p["paid"] for p in others)
        if me["folded"] or me["stack"] > 0 or table < before:
            return change
        # Fue con todo y perdió. Si ahora tiene lo mismo que al sentarse, lo normal es que haya recomprado.
        if now >= before and not same_amount(now, self._buy_in, 0.01):
            return change
        nobody_called = same_amount(now, before + table, 0.003)
        split = any(paid < table and same_amount(now, before + (table - paid) / 2, 0) for _, paid in rivals)
        beaten_by_less = any(stack < before and abs(before - stack - now) <= 0.01 * before for stack, _ in rivals)
        return change if nobody_called or split or beaten_by_less else -before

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


def _trial(follower: Follower) -> Follower:
    """Una copia del seguidor para probar una lectura sin cambiar la mano de verdad ni los rivales."""
    trial = copy.deepcopy(follower, {id(follower.brain): follower.brain, id(follower.rivals): follower.rivals})
    trial.rivals = _Untouched(follower.rivals)
    return trial


class _Untouched:
    """Los rivales guardados, que se pueden consultar pero no cambiar."""

    def __init__(self, rivals: Any):
        self._rivals = rivals

    def __getattr__(self, name: str) -> Any:
        return getattr(self._rivals, name)

    def update(self, *_: Any, **__: Any) -> None:
        pass

    def save(self) -> None:
        pass


def only_outside(old: np.ndarray, new: np.ndarray, profile: Any) -> bool:
    """Si todo lo que ha cambiado entre dos capturas queda fuera de las regiones del perfil.

    Sin perfil (o sin regiones) no se sabe: devuelve False. Solo se usa para medir.
    """
    regions = profile_regions(profile)
    if not regions or old.shape != new.shape:
        return False
    moved = np.any(old != new, axis=-1) if old.ndim == 3 else old != new
    height, width = moved.shape
    for x, y, w, h in regions:
        x0, y0 = int(x * width), int(y * height)
        x1, y1 = int(np.ceil((x + w) * width)), int(np.ceil((y + h) * height))
        if moved[y0:y1, x0:x1].any():
            return False
    return True


def profile_regions(profile: Any) -> list[tuple]:
    """Todas las regiones de un perfil, en proporciones (x, y, ancho, alto)."""
    if profile is None:
        return []
    out = [*profile.hole, *profile.board, *profile.buttons.values()]
    out += [r for r in (profile.pot, profile.hero_stack, profile.hero_bet, profile.hero_dealer) if r]
    for seat in profile.seats:
        out += [r for r in (seat.name, seat.stack, seat.bet, seat.cards, seat.dealer) if r]
    return out


def _key(view: TableView) -> tuple:
    """Lo que identifica un turno: si esto no cambia, la situación es la misma."""
    buttons = tuple(sorted((k, b.amount) for k, b in view.buttons.items()))
    return tuple(view.hole), tuple(view.board), buttons, view.to_call


def _boxes(view: TableView) -> list[dict]:
    out = [{"kind": "carta", "text": c.code, **asdict(c.box)} for c in view.cards]
    out += [{"kind": "boton", "text": b.kind, **asdict(b.box)} for b in view.buttons.values()]
    out += [{"kind": "rival", "text": s.name or "", **asdict(s.box)} for s in view.seats]
    return out


def settled(result: dict) -> bool:
    """Más simulaciones ya no cambiarían nada."""
    return result["samples"] >= ENOUGH or result["settled"]


def advice(decision: dict) -> str:
    return f"Yo haría esto: {_lower(decision['label'])}."


def _lower(text: str) -> str:
    return text if text.startswith("All-in") else text[:1].lower() + text[1:]


def _sentence(text: str) -> str:
    text = text[:1].upper() + text[1:]
    return text if text.endswith((".", "…", "!", "?")) else f"{text}."
