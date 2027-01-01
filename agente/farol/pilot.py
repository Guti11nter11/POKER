"""El piloto que mira la mesa y aconseja. Nunca pulsa nada: juega la persona.

Vive en su propio hilo. Cada vuelta captura la mesa, la lee y sigue simulando la mano, sea o no el
turno, para que la página enseñe el análisis en directo. Cuando toca, espera a que la lectura se
repita, piensa un rato y dice qué haría.
"""

from __future__ import annotations

import copy
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from .brain import Brain, BrainError
from .follower import Follower, Situation, Unsure, same_amount
from .prizes import Tournament
from .screen import Source, SourceError
from .storage import Rivals
from .timing import clock
from .vision.types import TableView
from .vision.watch import Watch

#: Por debajo de esta seguridad en la lectura no se aconseja.
MIN_CONFIDENCE = 0.8
#: A partir de aquí lo leído es demasiado contradictorio para aconsejar con ello.
MAX_DOUBT = 4.5
#: Lo que se insiste en leer mejor antes de aceptar una lectura con dudas, en segundos.
PATIENCE = 2.0
#: Lo que tiene que durar la misma lectura en tu turno para dar el consejo por confirmado.
STEADY = 0.3
#: Lo que se piensa cada jugada, en segundos.
THINK = 2.0
#: Duda del seguidor que no baja la seguridad (suponer que alguien se retiró cuesta 0,3), y cuánta más duda
#: la deja en lo mínimo (0,1): con MAX_DOUBT, que es cuando ya no se aconseja, sale un 10 %.
GRASP_FREE = 0.35
GRASP_SPAN = MAX_DOUBT - GRASP_FREE
#: Simulaciones que se añaden por tanda visual; las siguientes continúan el mismo acumulado.
SAMPLES_PER_TICK = 1_000
#: Tiempo de cálculo cooperativo antes de volver a capturar la mesa visual.
#: No es un plazo duro: una llamada individual del motor no se puede interrumpir.
SLICE = 0.025
#: Cada cuánto se guardan los tiempos medidos, en segundos.
FLUSH = 5.0
#: Fallos inesperados seguidos que se saltan antes de dar el piloto por parado: uno suelto no puede parar Farol.
MAX_FAILURES = 20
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
        self.tournament = Tournament()
        #: La última captura que se leyó, y con qué se compara cada captura nueva.
        self.frame: np.ndarray | None = None
        self.frame_id = 0
        self._watch: Watch | None = None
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
        #: Por qué no hay consejo todavía en este turno (lectura, duda, no_cuadra, seguidor).
        self._why: str | None = None
        self._flushed = time.monotonic()
        #: Carpeta de datos donde se guardan la imagen y el detalle de un fallo inesperado (la pone el servicio).
        self.error_folder: Path | None = None
        self._failures = 0
        #: La última imagen capturada, aunque no se haya llegado a leer: es la que hay que guardar si falla.
        self._grabbed: np.ndarray | None = None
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
            #: Lo bien que se entiende la mano (de 0 a 1; `None` sin mano) y, si no del todo, por qué.
            "grasp": None,
            "grasp_why": "",
        }

    # --- Órdenes desde fuera -----------------------------------------------------------------------

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                pause = self.tick()
                self._failures = 0
            except SourceError as e:
                self._tell("ciego", str(e))
                pause = 2.0
            except Exception as e:
                # Un fallo de lectura o de cálculo que no se esperaba: se apunta, se avisa y se sigue mirando.
                # Solo si se repite sin parar se da el piloto por parado (el servicio lo dice en la página).
                self._failures += 1
                if self._failures > MAX_FAILURES:
                    raise
                pause = self._failed(e)
            if clock.enabled and time.monotonic() - self._flushed > FLUSH:
                clock.flush()
                self._flushed = time.monotonic()
            self._stop.wait(pause)
        clock.flush()

    def stop(self) -> None:
        self._stop.set()

    def _failed(self, error: Exception) -> float:
        """Avisa de un fallo inesperado, guarda la imagen y el detalle para poder arreglarlo, y vuelve a empezar."""
        traceback.print_exc()
        saved = self._keep_failure(error)
        self._thought = None
        where = " He guardado la imagen en la carpeta de capturas de Farol: pásasela a quien lo arregle."
        where = where if saved else ""
        self._tell(
            "fallo",
            f"Algo ha fallado al leer la mesa ({type(error).__name__}) y me lo he saltado. "
            f"No te fíes de esta jugada.{where}",
            analysis=None,
            busy=False,
        )
        return 1.0

    def _keep_failure(self, error: Exception) -> bool:
        """Guarda la imagen (solo la del primer fallo de una racha) y el detalle en `registro/errores.txt`."""
        if self.error_folder is None:
            return False
        stamp = time.strftime("%Y%m%d-%H%M%S")
        try:
            saved = False
            if self._grabbed is not None and self._failures == 1:
                from PIL import Image

                shots = self.error_folder / "capturas"
                shots.mkdir(parents=True, exist_ok=True)
                Image.fromarray(self._grabbed).save(shots / f"fallo-{stamp}.png")
                saved = True
            log = self.error_folder / "registro" / "errores.txt"
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a", encoding="utf-8") as f:
                f.write(f"--- {stamp}\n{''.join(traceback.format_exception(error))}\n")
            return saved
        except OSError:
            return False

    # --- Una vuelta --------------------------------------------------------------------------------

    def tick(self) -> float:
        """Mira la mesa y hace lo que toque. Devuelve los segundos hasta la siguiente mirada."""
        view = self._look()
        hand = self.follower.hand
        self.tournament.see(getattr(view, "standing", None), hand["bb"] if hand else None)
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
        self._understood(problem)
        message = "Esperando tu turno." if self.follower.hand else "Esperando a que repartan."
        if not view.cards and not view.hole and not view.board:
            message = "No veo ninguna carta en la zona elegida."
        notes = [_sentence(problem)] if problem else []
        # Seguro: si la mano ya no se entiende, no se dibuja la de antes con cifras viejas (salían un bote de 300
        # con 3.236 en la mesa y un rival de más). Mejor la mesa vacía y el aviso.
        table = None if problem else self._table()
        if table and self._drawn_pot_off(view, table):
            # Seguro: la mano entendida dice otro bote que la pantalla (un repartidor o unas ciegas de la mano
            # anterior): no se dibuja con cifras inventadas.
            table = None
            notes.append("Lo que entiendo de esta mano no cuadra con la pantalla: no la dibujo para no liarte.")
        message = self._waiting(view, table) or message
        analysis = None if problem else self._ponder(table)
        busy = bool(analysis) and not settled(analysis)
        self._tell("esperando", message, notes=notes, situation=table, analysis=analysis, busy=busy)
        return 0.1 if busy else 0.35

    def _understood(self, problem: str | None, doubt: float | None = None, cap: float = 0.3) -> None:
        """Apunta lo bien que se entiende la mano, para que la seguridad que se enseña no engañe.

        Leer bien las cartas no basta: si lo que se ve no cuadra con ninguna forma de jugar la mano, o hay que
        forzar alguna cantidad, la seguridad baja aunque la lectura sea buena."""
        if problem:
            self.state["grasp"], self.state["grasp_why"] = cap, _sentence(problem)
            return
        if self.follower.hand is None:
            self.state["grasp"], self.state["grasp_why"] = None, ""
            return
        doubt = self.follower.doubt if doubt is None else doubt
        if doubt is None:
            why = "Lo que veo no cuadra con ninguna forma de jugar la mano."
            self.state["grasp"], self.state["grasp_why"] = cap, why
        elif doubt <= GRASP_FREE:
            self.state["grasp"], self.state["grasp_why"] = 1.0, ""
        else:
            grasp = max(0.1, 1 - (doubt - GRASP_FREE) / GRASP_SPAN)
            self.state["grasp"] = round(grasp, 2)
            self.state["grasp_why"] = "Alguna cantidad de la mesa no cuadra del todo."

    @staticmethod
    def _drawn_pot_off(view: TableView, table: dict) -> bool:
        """El bote de la mano entendida no es el de la pantalla, ni contando las apuestas ni sin contarlas."""
        state = table["view"]
        if view.pot is None or state["over"]:
            return False
        on_table = (view.hero_bet or 0.0) + sum(s.bet for s in view.seats)
        drawn = state["pot"]
        off = min(abs(drawn - view.pot), abs(drawn - view.pot - on_table))
        return off > max(0.15 * view.pot, table["hand"]["bb"])

    @staticmethod
    def _waiting(view: TableView, table: dict | None) -> str | None:
        """Qué decir mientras juegan los demás: si te has retirado, o a quién le toca según su barra."""
        if table is None or table["view"]["over"]:
            return None
        if table["view"]["players"][0]["folded"]:
            return "Te has retirado. Esperando la mano siguiente."
        who = [s.name for s in view.seats if s.acting and s.name]
        return f"Le toca a {who[0]}. Esperando tu turno." if len(who) == 1 else None

    def _ponder(self, table: dict | None) -> dict | None:
        """Mientras juegan los demás: cómo va la mano y qué pueden llevar."""
        if table is None or table["view"]["over"] or table["view"]["players"][0]["folded"]:
            return None
        try:
            return self._simulate(table["hand"])
        except BrainError:
            # Una mano mal reconstruida (por ejemplo, «flop» sin cartas comunes) no debe parar el piloto:
            # se deja de pensar en turno ajeno y en el tuyo se avisa como siempre.
            return None

    def _simulate(self, hand: dict, raises: list[float] | None = None) -> dict:
        """Una tanda de simulaciones, que se suma a las anteriores si la situación es la misma."""
        end = time.monotonic() + SLICE
        while True:
            style = self.options.style
            with clock.phase("motor"):
                result = self.brain.think(
                    hand, samples=SAMPLES_PER_TICK, more=True, ranges=True, raises=raises, style=style,
                    prizes=self.tournament.prizes(),
                )
            clock.count("muestras", SAMPLES_PER_TICK)
            if settled(result) or time.monotonic() > end:
                return result

    def _look(self) -> TableView:
        """Captura y lee la mesa. Si no ha cambiado nada que importe, no se vuelve a leer.

        Sin mesa calibrada, cualquier cambio en la imagen obliga a leer. Con ella solo cuentan sus
        regiones, sin las zonas que se mueven solas (la barra del tiempo, que además se aprende aquí).
        """
        with clock.phase("captura"):
            img = self.source.grab()
        self._grabbed = img
        profile = getattr(self.reader, "profile", None)
        changes: dict | None = None
        with clock.phase("comparar"):
            if self.frame is None or self.frame.shape != img.shape:
                changed = True
            elif profile is not None:
                if self._watch is None or not self._watch.fits(profile, img):
                    self._watch = Watch(profile, (img.shape[1], img.shape[0]), self._watch)
                changes = self._watch.changes(self.frame, img)
                changed = bool(changes)
            else:
                changed = not np.array_equal(img, self.frame)
        if not changed:
            if clock.enabled and changes is not None and not np.array_equal(img, self.frame):
                clock.count("lecturas_evitadas")
            return self._view
        if clock.enabled:
            clock.count("lecturas")
        before = self._view
        with clock.phase("interpretar"):
            self._view = self.reader.interpret(img)
        if changes and self._watch is not None:
            zones = self._watch.learn(changes, before, self._view)
            if zones and hasattr(self.reader, "ignore"):
                self.reader.ignore(zones)
        self.frame = img
        self.frame_id += 1
        return self._view

    def _my_turn(self, view: TableView) -> float:
        now = time.monotonic()
        self._turn_since = self._turn_since or now
        key = _key(view)
        if view.confidence < MIN_CONFIDENCE or len(view.hole) != 2:
            what = view.problems[0] if view.problems else "No veo bien tus cartas."
            return self._unsure(view, _sentence(what), "lectura")
        # Dos lecturas iguales seguidas: así no se decide con las cartas a medio repartir. Mientras llega
        # la segunda ya se piensa con la primera, pero el consejo solo se da por bueno al confirmarla.
        # Con la mesa calibrada no se relee si no cambia nada: lo que se pide es que dure un poco igual.
        fresh = key != self._last_key
        if fresh:
            self._last_key, self._key_since = key, now
        confirmed = not fresh and now - self._key_since >= STEADY
        if confirmed and "espera" not in self._timed:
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
                return self._unsure(view, _sentence(str(e)), "seguidor")
            self._understood(None, situation.doubt)
            if confirmed:
                self._count_hand()
            if situation.doubt >= 1 and now - self._turn_since < PATIENCE:
                self._why = "duda"
                # Mientras se espera otra lectura, que la página no siga diciendo «Esperando tu turno».
                self._tell("comprobando", "Te toca. Compruebo lo que ha pasado antes de aconsejarte…", analysis=None)
                return 0.3
            if situation.doubt >= MAX_DOUBT:
                return self._unsure(view, "Lo que veo en la mesa no cuadra.", "no_cuadra")
            if "legal" not in situation.view:
                # La pantalla dice que te toca, pero la mano reconstruida aún no: se espera otra lectura.
                return self._unsure(view, "Todavía no sé qué ha hecho cada uno antes que tú.", "seguidor")
            self._thought = Thought(key, situation, self._sizes(view, situation), now, real=confirmed)
        thought = self._thought
        if confirmed and not thought.real:
            # La segunda lectura confirma la primera: ahora sí se apunta en la mano de verdad.
            try:
                with clock.phase("seguidor"):
                    real = self.follower.update(view)
            except (Unsure, BrainError) as e:
                return self._unsure(view, _sentence(str(e)), "seguidor")
            self._count_hand()
            thought.real = True
            if real.hand != thought.situation.hand:
                # La copia entendió otra cosa: se empieza a pensar con lo de verdad.
                if real.doubt >= MAX_DOUBT or "legal" not in real.view:
                    self._thought = None
                    return self._unsure(view, "Lo que veo en la mesa no cuadra.", "no_cuadra")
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
        if self._turn_since is not None and clock.enabled:
            # Acaba un turno tuyo: se cuenta, y si no llegó a darse consejo, por qué.
            clock.count("turnos")
            if "confirmado" not in self._timed:
                clock.count("sin_consejo")
                clock.count(f"sin_consejo_{self._why or 'pensando'}")
        self._last_key = self._thought = self._turn_since = self._why = None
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

    def _unsure(self, view: TableView, why: str, kind: str = "seguidor") -> float:
        """No se ve claro: se dice y se sigue mirando. `kind` es el motivo, para contar turnos sin consejo."""
        self._why = kind
        if kind != "lectura":
            self._understood(why, cap=0.5 if kind == "seguidor" and why.startswith("Todavía") else 0.3)
        self._tell("duda", why, analysis=None, busy=False)
        return 0.3

    # --- Cuentas ------------------------------------------------------------------------------------

    def _table(self) -> dict | None:
        """La mano tal como se entiende ahora, para dibujarla en la página."""
        hand = self.follower.hand
        if not hand:
            return None
        try:
            return {
                "hand": hand,
                "view": self.brain.view(hand),
                "people": [self._known(p["name"]) for p in hand["players"]],
            }
        except BrainError:
            # Una mano mal reconstruida (una carta repetida, por ejemplo) no debe parar el piloto.
            return None

    def _known(self, name: str) -> dict:
        """Lo que Farol ha aprendido de un rival: cómo juega (cuando ya lo sabe) y cuántas manos le ha visto."""
        rivals = self.follower.rivals
        saved = next((r for r in rivals.all() if r["name"] == rivals.key(name)), None) if name else None
        if not saved:
            return {"style": None, "hands": 0}
        label = saved.get("label") or None
        hands = (saved.get("profile") or {}).get("stats", {}).get("hands", 0)
        return {"style": label.split(":")[0] if label else None, "hands": hands}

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
        # Sin captura, la última lectura ya no vale: no se puede decir que te toca.
        turn = bool(v.my_turn) and self.state["phase"] not in ("ciego", "fallo")
        return {
            **self.state,
            "size": size,
            "confidence": round(v.confidence, 3),
            "seen": _boxes(v),
            # Te toca según la pantalla, haya consejo o no: la página lo dice siempre, y lo que cuesta seguir.
            "turn": turn,
            "to_call": v.to_call if turn else None,
        }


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
