"""Sigue una mano a partir de lecturas sueltas de la mesa.

La visión dice qué hay en la pantalla en un instante; el motor necesita la mano entera: quién
empezó con cuánto y qué ha hecho cada uno. Aquí se casa lo uno con lo otro. Regla de oro: si lo que
se ve no cuadra (sobre todo, lo que cuesta seguir), se dice en vez de inventarlo.
"""

from __future__ import annotations

import logging
import math
import re
import statistics
from dataclasses import dataclass, field, replace

from .brain import Brain, BrainError
from .limits import MAX_PLAYERS
from .storage import Rivals
from .vision.text import parse_amount
from .vision.types import Seat, TableView

log = logging.getLogger("farol")

STREETS = {0: "preflop", 3: "flop", 4: "turn", 5: "river"}


class Unsure(Exception):
    """Lo que se ve no cuadra. El mensaje, en español, se enseña al usuario."""


@dataclass
class Player:
    """Un sitio de la mesa durante la mano. El 0 es siempre el héroe."""

    name: str
    center: tuple[float, float] | None
    #: Fichas al empezar la mano, y si se han supuesto porque no se veían.
    stack: float
    guessed: bool = False


@dataclass
class Situation:
    """La mano tal como la entiende Farol, lista para preguntar al motor."""

    hand: dict
    view: dict
    #: Cuánto ha habido que forzar lo leído para que cuadre: 0 si todo encaja, 1 o más si falta algo.
    doubt: float
    #: Cosas que se han tenido que suponer, para contárselas al usuario.
    notes: list[str] = field(default_factory=list)


def same_amount(a: float, b: float, slack: float = 0.02) -> bool:
    return abs(a - b) <= max(slack * max(abs(a), abs(b)), 0.011)


NUMBER = r"\d[\d.,]*\s*[kKmM]?"
LABELLED = re.compile(
    rf"(?:ciegas?|blinds?|nivel|level|stakes|nlh?e?)\D{{0,14}}({NUMBER})\s*[/|-]\s*({NUMBER})", re.IGNORECASE
)
PLAIN = re.compile(rf"^\D{{0,8}}({NUMBER})\s*/\s*({NUMBER})\D{{0,6}}$")


#: Rótulos con «a/b» que no son ciegas: el puesto en el torneo, los jugadores que quedan, las plazas pagadas.
_NOT_BLINDS = re.compile(r"posici|position|jugador|player|restante|quedan|plaza|pagad|paid|mesa|table", re.IGNORECASE)


def read_blinds(texts: list[str], plain: bool = True) -> tuple[float, float] | None:
    """Busca un rótulo del tipo «Ciegas 10/20» entre los textos de la mesa.

    Con `plain`, vale también un «10/20» suelto. Eso es solo una pista: en el torneo, «Mi posición 89/148» salía
    como ciegas de 89/148 y Farol se callaba en tu turno.
    """
    for pattern in (LABELLED, PLAIN) if plain else (LABELLED,):
        for text in texts:
            if pattern is PLAIN and _NOT_BLINDS.search(text):
                continue
            if m := pattern.search(text):
                sb, bb = parse_amount(m[1]), parse_amount(m[2])
                if sb and bb and 1.4 <= bb / sb <= 3.1:
                    return sb, bb
    return None


def blinds_from_bets(bets: list[float], known: tuple[float, float] | None = None) -> dict[tuple[float, float], float]:
    """Cuánto pueden valer las ciegas según lo apostado antes del flop, y lo que cuesta creerlo.

    `known` son las de la mano anterior, que pueden haber subido.
    """
    options = {known: 0.0} if known else {}

    def add(sb: float, bb: float, cost: float) -> None:
        usual = 0.0 if same_amount(bb, 2 * sb) else 0.3
        options.setdefault((sb, bb), cost + usual)

    seen = sorted({b for b in bets if b > 0})
    if len(seen) >= 2 and 1.4 <= seen[1] / seen[0] <= 3.1:
        pair = (seen[0], seen[1])
        if known and pair != known and same_amount(seen[1], 2 * seen[0]) and len(seen) == 2:
            # Se ven justo la pequeña y la grande de siempre (75 y 150) y son otras que las de la mano anterior
            # (otro torneo, otra mesa): mandan las que se ven. Con las viejas primero, la mano no cuadraba.
            options[known] = 0.15
            options[pair] = 0.0
        add(seen[0], seen[1], 0.2)
    # La pequeña puede haber igualado, o no verse ya: queda la grande, o una de las dos.
    for b in seen[:2]:
        add(b / 2, b, 0.5)
        add(b, b * 2, 0.6)
    return options


def rough_blinds(spent: float, cards: int) -> tuple[float, float]:
    """Unas ciegas verosímiles para una mano ya empezada en la que cada uno ha puesto `spent`."""
    target = spent / {3: 2.5, 4: 5, 5: 9}.get(cards, 5)
    unit = 10 ** math.floor(math.log10(target))
    big = max(m * unit for m in (1, 2, 5) if m * unit <= target * 1.001)
    return big / 2, big


class Follower:
    def __init__(self, brain: Brain, rivals: Rivals, fixed_blinds: tuple[float, float] | None = None):
        self.brain = brain
        self.rivals = rivals
        self.fixed_blinds = fixed_blinds
        self.blinds: tuple[float, float] | None = None
        self.players: list[Player] = []
        #: La mano según el motor y su reparto inicial, para poder rehacerla.
        self.hand: dict | None = None
        self._start: dict | None = None
        #: La mano se empezó a seguir antes del flop: las fichas de salida llevan dentro los antes.
        self._opened_preflop = False
        #: Los antes se han deducido del bote después de una subida: se avisa de que son una suposición.
        self._antes_guessed = False
        #: La última mano que se dio por terminada.
        self.closed: dict | None = None
        #: Quién puede ser el repartidor, del más al menos probable. Solo uno si se ha visto su ficha.
        self._dealers: list[int] = [0]
        #: Lo mismo con las ciegas y los antes, y lo que cuesta creer cada opción.
        self._stakes: list[tuple[dict, float]] = []
        #: Si las ciegas de esta mano se han calculado a ojo.
        self._rough = False
        #: Sitio de quien repartió la mano anterior: `None` si no se sabe, "héroe" si fue él.
        self._last_button: tuple[float, float] | str | None = None
        #: Si el bote que enseña la app ya cuenta las apuestas de la ronda. `None` = aún no se sabe.
        self._pot_has_bets: bool | None = None
        self._pot_votes = {True: 0, False: 0}
        #: Lo que costó explicar la última lectura (0 si encaja del todo); `None` si no se pudo explicar.
        self.doubt: float | None = None
        #: Manos empezadas y manos terminadas.
        self.opened = 0
        self.hands_seen = 0
        self.hands_unlearned = 0  # manos que el motor no aceptó para aprender

    # --- Una lectura nueva ------------------------------------------------------------------------

    def update(self, view: TableView) -> Situation | None:
        """Incorpora una lectura. Devuelve la situación si es el turno del héroe y todo cuadra."""
        seen = [*view.hole, *view.board]
        if len(set(seen)) != len(seen):
            # La misma carta en dos sitios: alguna está mal leída (o es de otro jugador). Mejor no usarla.
            raise Unsure("la misma carta sale dos veces")
        if self._is_new_hand(view):
            self.close()
            self._open(view)
        if self.hand is None:
            return None
        if len(view.hole) == 2:
            self._set_hole(view.hole)
        return self._follow(view)

    def acted(self, action: str) -> None:
        """Apunta lo que acaba de hacer el héroe: es más fiable que deducirlo de la pantalla."""
        if self.hand:
            # En una copia: la de antes puede estar todavía de camino a la página.
            self.hand = {**self.hand, "actions": [*self.hand["actions"], action]}

    def close(self) -> None:
        """Da la mano por terminada y aprende de lo que ha hecho cada rival."""
        hand, self.hand, self._start = self.hand, None, None
        self.closed = hand or self.closed
        if not hand or not hand["actions"]:
            return
        self.hands_seen += 1
        try:
            learned = self.brain.call("learn", hand=self._with_profiles(hand))
        except BrainError as e:
            # Sin esto, una mano mal reconstruida dejaba de enseñar sin que nadie lo supiera.
            self.hands_unlearned += 1
            log.warning("No se ha podido aprender de la mano %s: %s", self.hands_seen, e)
            return
        named = [(i, p.name) for i, p in enumerate(self.players) if i and not p.name.startswith("Rival ")]
        for i, name in named:
            self.rivals.update(name, learned["profiles"][i], learned["styles"][i])
        if named:
            self.rivals.save()

    # --- Empieza una mano --------------------------------------------------------------------------

    def _is_new_hand(self, view: TableView) -> bool:
        if len(view.hole) != 2:
            # Sin cartas propias no se abre ninguna mano, pero la que había puede haber terminado.
            if self.hand and len(view.board) < len(self.hand["board"]):
                self.close()
            return False
        if self.hand is None:
            return True
        board = self.hand["board"]
        if len(view.board) < len(board):
            return True
        if set(view.hole) == set(self.hand["players"][0]["cards"]):
            return False
        # Otras cartas con la misma mesa: era un error de lectura, no una mano nueva.
        return not (board and view.board[: len(board)] == board)

    def _set_hole(self, hole: list[str]) -> None:
        for hand in (self.hand, self._start):
            hand["players"][0]["cards"] = list(hole)

    def _open(self, view: TableView) -> None:
        # Los avisos de salida identifican asientos que ya no participan en manos nuevas.
        seats = [s for s in view.seats if not (s.left_table and s.in_hand is not True)]
        if len(seats) != len(view.seats):
            view = replace(view, seats=seats)
        bets = [view.hero_bet, *(s.bet for s in seats)]
        preflop = not view.board
        n = len(seats) + 1
        if n < 2:
            raise Unsure("no veo a ningún rival en la mesa")
        if n > MAX_PLAYERS:
            raise Unsure(f"veo {n} jugadores y como mucho pueden ser {MAX_PLAYERS}")
        inside = [True, *(s.in_hand is not False for s in seats)]
        middle = max(0.0, view.pot - sum(bets)) if view.board and view.pot else 0.0
        blinds = self._possible_blinds(view, bets)
        self._rough = not blinds and middle > 0
        if self._rough:
            blinds = {rough_blinds(middle / sum(inside), len(view.board)): 0.0}
        if not blinds:
            raise Unsure("no sé cuánto valen las ciegas: escríbelas en los ajustes")
        self._stakes = sorted(
            (
                ({"sb": sb, "bb": bb, **antes}, cost + extra)
                for (sb, bb), cost in blinds.items()
                for antes, extra in self._antes(view, bets, sb, bb, preflop)
            ),
            key=lambda k: k[1],
        )
        sb, bb = self._stakes[0][0]["sb"], self._stakes[0][0]["bb"]
        self._dealers = self._find_dealers(view, bets, sb, bb)

        # Lo que puso cada uno en rondas que no se han visto: quien ya no está, como mucho su ciega,
        # y los demás el resto a partes iguales. Así el bote cuadra aunque no se sepa la historia.
        spent = [0.0] * n
        if middle:
            for seat, blind in zip(_blind_seats(self._dealers[0], n), (sb, bb)):
                spent[seat] = 0.0 if inside[seat] else blind
            each = max(bb, (middle - sum(spent)) / sum(inside))
            spent = [each if here else x for here, x in zip(inside, spent)]

        previous = {p.name: p.stack for p in self.players}
        seen = [view.hero_stack, *(s.stack for s in seats)]
        known = [s for s in seen if s]
        typical = statistics.median(known) if known else 100 * bb
        # Antes del flop, lo que cada uno pagó de ante ya no está ni en sus fichas ni en su apuesta: se le devuelve
        # al empezar la mano, y el motor lo vuelve a quitar. Sin esto, las fichas salían 30 por debajo.
        self._opened_preflop = preflop
        paid = self._paid(self._stakes[0][0], self._dealers[0], n)
        self.players = []
        for i, stack in enumerate(seen):
            name = "Tú" if i == 0 else self._name(seats[i - 1], i)
            guessed = stack is None
            if guessed:
                # No se ven: se supone lo de antes o lo normal en la mesa, y se corrige en cuanto se vean.
                stack = previous.get(name, typical)
            start = max(stack + bets[i] + spent[i] + paid[i], bb)
            self.players.append(Player(name, None if i == 0 else seats[i - 1].box.center, start, guessed))
        self.opened += 1
        self._start = {
            "players": [{"name": p.name, "stack": round(p.stack, 2)} for p in self.players],
            "button": self._dealers[0],
            "hero": 0,
            "board": [],
            "actions": [],
            **self._stakes[0][0],
        }
        self.hand = {**self._start, "players": [dict(p) for p in self._start["players"]]}
        self._set_hole(view.hole)

    def _possible_blinds(self, view: TableView, bets: list[float]) -> dict[tuple[float, float], float]:
        """Las ciegas que se saben seguro o, si no, las que podrían ser."""
        texts = [t.text for t in view.texts]
        if sure := self.fixed_blinds or read_blinds(texts, plain=False):
            return {sure: 0.0}
        # Un «a/b» suelto solo manda si antes del flop alguien ha puesto justo una de esas ciegas.
        hint = read_blinds(texts)
        if hint and not view.board and any(b and (same_amount(b, hint[0]) or same_amount(b, hint[1])) for b in bets):
            return {hint: 0.0}
        if not view.board:
            return blinds_from_bets(bets, self.blinds)
        return {self.blinds: 0.0} if self.blinds else {}

    def _name(self, seat: Seat, i: int) -> str:
        return self.rivals.key(seat.name) if seat.name else f"Rival {i}"

    def _antes(
        self, view: TableView, bets: list[float], sb: float, bb: float, preflop: bool
    ) -> list[tuple[dict, float]]:
        """Los antes posibles y lo que cuesta creerlos. Si antes de jugar ya hay más bote que ciegas, son antes.

        También puede haberlos cuando alguien ya ha subido: en la mesa del amigo el «Pozo total» lleva dentro lo
        apostado, y lo que sobra son los antes (los 120 del centro con 100/200, 500 y 100 apostados). Sin
        contarlos el bote no cuadraba y Farol se callaba justo en tu turno. Pero lo que sobra también puede ser
        la apuesta de alguien que se retiró y ya no se ve: por eso es solo otra opción, algo más cara, y gana la
        que mejor explica el bote.
        """
        if not preflop or view.pot is None:
            return [({}, 0.0)]
        raised = sum(bets) > sb + bb + 0.01
        if not raised:
            extras = [view.pot - (sb + bb)]
        else:
            extras = {True: [view.pot - sum(bets)], False: [view.pot], None: [view.pot - sum(bets), view.pot]}[
                self._pot_has_bets
            ]
        self._antes_guessed = raised
        for extra in extras:
            # Tras una subida, un ante de más de un cuarto de ciega grande por jugador no es creíble: sería
            # cualquier resto del bote (salía 116 por jugador con 100/200).
            most = (0.25 if raised else 0.6) * bb * len(bets)
            if 0.01 < extra <= most:
                antes = {"bb_ante": bb} if same_amount(extra, bb) else {"ante": round(extra / len(bets), 2)}
                return [({}, 0.0), (antes, 0.3)] if raised else [(antes, 0.0)]
        return [({}, 0.0)]

    def _paid(self, stakes: dict, button: int, n: int) -> list[float]:
        """Lo que pagó cada uno de ante antes del flop (nada si la mano se empezó a seguir más tarde)."""
        if not self._opened_preflop:
            return [0.0] * n
        paid = [stakes.get("ante", 0.0)] * n
        if stakes.get("bb_ante"):
            paid[_blind_seats(button, n)[1]] += stakes["bb_ante"]
        return paid

    def _find_dealers(self, view: TableView, bets: list[float], sb: float, bb: float) -> list[int]:
        n = len(bets)
        if view.hero_dealer:
            return [0]
        for i, s in enumerate(view.seats, 1):
            if s.dealer:
                return [i]
        # Sin ficha de repartidor a la vista: primero el siguiente al de la mano anterior y, por
        # encima de eso, las posiciones en las que cuadran las ciegas.
        after = self._after_last_button(view.seats)
        order = [(after + k) % n for k in range(n)]
        if view.board:
            return order
        folded = [False, *(s.in_hand is False for s in view.seats)]

        def fits(b: int) -> int:
            points = 0
            for seat, blind in zip(_blind_seats(b, n), (sb, bb)):
                points += 4 if same_amount(bets[seat], blind) else 2 if bets[seat] > blind else folded[seat]
            return points

        return sorted(order, key=fits, reverse=True)

    def _after_last_button(self, seats: list[Seat]) -> int:
        """El asiento siguiente al que repartió la mano anterior."""
        last = self._last_button
        if last is None:
            return 0
        if last == "héroe":
            return 1
        nearest = min(range(len(seats)), key=lambda i: _distance(seats[i].box.center, last))
        return (nearest + 2) % (len(seats) + 1)

    # --- Sigue la mano -----------------------------------------------------------------------------

    def _match(self, view: TableView) -> list[Seat | None]:
        """Asiento de la lectura que corresponde a cada jugador, por cercanía: a veces falta alguno."""
        found: list[Seat | None] = [None] * len(self.players)
        free = list(view.seats)
        centers = [p.center for p in self.players[1:]]
        gaps = [_distance(a, b) for k, a in enumerate(centers) for b in centers[k + 1 :]]
        # Un asiento marcado como abandonado solo se conserva durante la mano que ya estaba abierta.
        # Si no pertenece a ninguno de los jugadores de esta mano, no puede emparejarse con otro.
        limit = min(gaps) / 2 if gaps else max((max(s.box.w, s.box.h) for s in view.seats), default=0) * 1.5
        free = [
            s for s in free if not s.left_table or any(_distance(s.box.center, center) <= limit for center in centers)
        ]
        for i, center in enumerate(centers, 1):
            near = min(free, key=lambda s: _distance(s.box.center, center), default=None)
            if near and _distance(near.box.center, center) <= limit:
                found[i] = near
                free.remove(near)
        return found

    def _follow(self, view: TableView) -> Situation | None:
        if len(view.board) not in STREETS:
            raise Unsure(f"veo {len(view.board)} cartas en la mesa y no puede ser")
        seats = self._match(view)
        self._notice_dealer(view, seats)
        state = self.brain.view(self.hand)["players"]
        folded = [p["folded"] for p in state]
        turn = self._turn(view, seats)
        lost = len(view.hole) != 2 and not view.my_turn and not folded[0]
        if lost and turn is None:
            # Las cartas propias desaparecen un momento en las animaciones y al acabar la mano.
            return None
        # Sin tus cartas y con el turno en otro, puede que te hayas retirado: lo decide lo que se ve.
        in_hand: list[bool | None] = [None if lost else view.my_turn or not folded[0]]
        bets, stacks = [view.hero_bet], [view.hero_stack]
        for i, seat in enumerate(seats[1:], 1):
            if seat and seat.name and self.players[i].name.startswith("Rival "):
                self._rename(i, self.rivals.key(seat.name))
            unseen = seat is None or seat.in_hand is None
            in_hand.append((False if folded[i] else None) if unseen else seat.in_hand)
            bets.append(seat.bet if seat else 0.0)
            stacks.append(seat.stack if seat else None)
            if self.players[i].guessed and stacks[i] is not None:
                spent = self.players[i].stack - state[i]["stack"] - state[i]["bet"]
                self._set_stack(i, stacks[i] + spent + max(bets[i], state[i]["bet"]))
        if turn is not None:
            if in_hand[turn] is False:
                turn = None  # la barra se queda un momento debajo de quien acaba de retirarse
            else:
                in_hand[turn] = True  # quien tiene el turno sigue en la mano aunque no se le vean las cartas
        if not any(x is not False for x in in_hand[1:]):
            if view.my_turn:
                raise Unsure("es tu turno pero no veo a ningún rival con cartas")
            return None

        # Con un solo jugador con cartas la mano ha acabado: el rótulo del bote se queda un rato con lo de antes
        # mientras se reparte el premio, y las fichas del ganador ya lo incluyen. No sirven para reconstruirla.
        over = sum(x is True for x in in_hand) == 1 and None not in in_hand
        if over:
            # Solo cuenta quién queda: las apuestas ya son del ganador y no dicen nada de cómo se jugó.
            bets, stacks = [p["bet"] for p in state], [None] * len(stacks)
        seen = {
            "in_hand": in_hand,
            "board": view.board,
            "bets": bets,
            "stacks": stacks,
            "pot": None if over else self._total_pot(view, bets),
            "to_act": 0 if view.my_turn else turn,
            "to_call": view.to_call if view.my_turn else None,
        }
        # La barra del turno ayuda mucho, pero justo después de jugar puede seguir debajo del anterior: si con
        # ella no cuadra, se prueba sin ella. Cuesta más que suponer que alguien se ha retirado (0,3), porque
        # la barra es una prueba clara: solo se deja de lado cuando con ella no hay manera de explicar la mesa.
        tries = [(seen, 0.0)] if turn is None else [(seen, 0.0), ({**seen, "to_act": None}, 0.5)]
        # Al empezar se comparan todas las ciegas posibles: gana la explicación más sencilla.
        compare = len(self._stakes) > 1 and not self.hand["actions"]
        best: tuple[float, float, dict, dict, str] | None = None
        error = ""
        good = False
        for base, extra, note in self._starting_points():
            for snap, ignored in tries:
                try:
                    found = self.brain.call("catch_up", hand=base, **snap)
                    after = self.brain.view(found["hand"])
                except BrainError as e:
                    error = error or str(e)
                    continue
                pot_error = 0.0 if over else self._pot_error(after, view, bets)
                doubt = extra + ignored + found["doubt"] + 4 * pot_error
                raises = sum(a[0] == "r" for a in found["hand"]["actions"])
                cost = doubt + 0.3 * raises
                if best is None or cost < best[0]:
                    best = (cost, doubt, found["hand"], after, note)
                if doubt < 0.4:
                    good = True
                    break
            if good and not compare:
                break
        self.doubt = None if best is None else round(best[1], 2)
        if best is None:
            if view.my_turn:
                raise Unsure(error)
            return None
        _, doubt, self.hand, after, note = best
        dealer = self.hand["button"]
        self._start = {**self.hand, "actions": [], "board": []}
        if not self._rough:
            self.blinds = self.hand["sb"], self.hand["bb"]
        self._last_button = self.players[dealer].center or "héroe"
        if not over:
            self._learn_pot_style(after, view, bets)
        if not view.my_turn:
            return None
        notes = [note] if note else []
        # Seguro: si las fichas que se ven no son las que quedan según la mano entendida, algo se ha leído o
        # entendido mal. Se duda más (primero se comprueba otra lectura) en vez de aconsejar con datos malos.
        apart = [] if over else self._stacks_apart(after, stacks)
        if apart:
            doubt += 0.5
            self.doubt = round(doubt, 2)
            notes.append(f"Las fichas de {', '.join(apart)} no cuadran con lo que ha pasado en la mano.")
        if doubt >= 1:
            notes.append("Alguna cantidad de la mesa no se ve bien.")
        if self._antes_guessed and (self.hand.get("ante") or self.hand.get("bb_ante")):
            each = self.hand.get("ante") or self.hand.get("bb_ante")
            notes.append(f"Cuento {each:g} de ante por jugador para que cuadre el bote.")
        if self._rough:
            notes.append(
                f"No he visto las ciegas y calculo a ojo que son {self.hand['sb']:g}/{self.hand['bb']:g}. "
                "Puedes escribirlas en los ajustes."
            )
        return Situation(self._with_profiles(self.hand), after, round(doubt, 2), notes)

    def _stacks_apart(self, after: dict, stacks: list[float | None]) -> list[str]:
        """Quién tiene en la pantalla otras fichas que las que le quedan según la mano entendida."""
        bb = self.hand["bb"]
        out = []
        for i, (seen, player) in enumerate(zip(stacks, after["players"])):
            if seen is None:
                continue
            left = player["stack"]
            if abs(seen - left) > max(bb, 0.03 * max(seen, left)):
                out.append("ti" if i == 0 else self.players[i].name)
        return out

    @staticmethod
    def _turn(view: TableView, seats: list[Seat | None]) -> int | None:
        """El rival con la barra del turno debajo, si es uno solo y no te toca a ti."""
        if view.my_turn:
            return None
        acting = [i for i, s in enumerate(seats) if s and s.acting]
        return acting[0] if len(acting) == 1 else None

    def _starting_points(self) -> list[tuple[dict, float, str]]:
        """Desde dónde explicar lo que se ve: lo último que se sabía o, si no cuadra, la mano desde cero.

        Al rehacerla se prueba con otros repartidores y otras ciegas si no se han visto con seguridad.
        """
        note = "He tenido que reconstruir la mano." if self.hand["actions"] else ""
        points = [(self.hand, 0.0, "")]
        n = len(self._start["players"])
        old = self._paid(self._start, self._start["button"], n)
        for stakes, cost in self._stakes:
            blank = {k: v for k, v in self._start.items() if k not in ("ante", "bb_ante")}
            for k, dealer in enumerate(self._dealers):
                # Las fichas de salida llevan dentro los antes de la opción con la que se abrió la mano.
                new = self._paid(stakes, dealer, n)
                players = [{**p, "stack": round(p["stack"] - o + w, 2)} for p, o, w in zip(blank["players"], old, new)]
                start = {**blank, **stakes, "players": players, "button": dealer, "actions": [], "board": []}
                points.append((start, cost + 0.2 * k + 0.5 * bool(note), note))
        return points

    def _notice_dealer(self, view: TableView, seats: list[Seat | None]) -> None:
        """La ficha del repartidor puede tardar en verse: cuando aparece, manda ella."""
        seen = [0] if view.hero_dealer else [i for i, s in enumerate(seats) if s and s.dealer]
        if len(seen) == 1 and self._dealers != seen:
            self._dealers = seen
            if self._start["button"] != seen[0]:
                # Con ante de ciega grande, lo pagó otro asiento: sus fichas de salida cambian con el repartidor.
                n = len(self._start["players"])
                old = self._paid(self._start, self._start["button"], n)
                new = self._paid(self._start, seen[0], n)
                self._start["button"] = seen[0]
                for i, (o, w) in enumerate(zip(old, new)):
                    if o != w:
                        stack = round(self._start["players"][i]["stack"] - o + w, 2)
                        self.players[i].stack = stack
                        for hand in (self._start, self.hand):
                            hand["players"][i]["stack"] = stack
                self.hand = {**self._start, "players": self.hand["players"]}

    def _pot_error(self, after: dict, view: TableView, bets: list[float]) -> float:
        """Diferencia relativa entre el bote que se ve y el deducido. 0 si no hay con qué comparar."""
        if view.pot is None:
            return 0.0
        with_bets, without = after["pot"], after["pot"] - sum(bets)

        def off(x: float) -> float:
            return abs(view.pot - x) / max(x, view.pot, 0.01)

        if self._pot_has_bets is None:
            return min(off(with_bets), off(without))
        # La manera aprendida manda, pero la otra sigue valiendo con un pequeño coste: si se aprendió mal, la mano
        # sigue cuadrando en vez de quedarse sin consejo.
        learned, other = (with_bets, without) if self._pot_has_bets else (without, with_bets)
        return min(off(learned), off(other) + 0.05)

    def _total_pot(self, view: TableView, bets: list[float]) -> float | None:
        if view.pot is None or self._pot_has_bets is None:
            return None
        return view.pot if self._pot_has_bets else view.pot + sum(bets)

    def _learn_pot_style(self, after: dict, view: TableView, bets: list[float]) -> None:
        """Unas apps cuentan en el bote las apuestas de la ronda y otras no: se ve comparando."""
        on_table = sum(bets)
        if view.pot is None or on_table <= 0:
            return
        if same_amount(view.pot, after["pot"]):
            vote = True
        elif same_amount(view.pot, after["pot"] - on_table):
            vote = False
        else:
            return
        # Se decide por mayoría: una lectura mala suelta ya no cambia para siempre cómo se entiende el bote
        # (con la manera equivocada, la mano siguiente «no cuadraba» en tu turno).
        self._pot_votes[vote] += 1
        yes, no = self._pot_votes[True], self._pot_votes[False]
        self._pot_has_bets = None if yes == no else yes > no

    def _set_stack(self, i: int, stack: float) -> None:
        """Las fichas de este jugador se habían supuesto y ahora se ven."""
        self.players[i].stack, self.players[i].guessed = stack, False
        for hand in (self.hand, self._start):
            hand["players"][i]["stack"] = round(stack, 2)

    def _rename(self, i: int, name: str) -> None:
        self.players[i].name = name
        for hand in (self.hand, self._start):
            hand["players"][i]["name"] = name

    def _with_profiles(self, hand: dict) -> dict:
        players = [dict(p) for p in hand["players"]]
        for p in players[1:]:
            if profile := self.rivals.profile(p["name"]):
                p["profile"] = profile
        return {**hand, "players": players}


def _blind_seats(dealer: int, n: int) -> tuple[int, int]:
    """Quién pone la ciega pequeña y quién la grande. Con dos jugadores, la pequeña es del repartidor."""
    small = dealer if n == 2 else (dealer + 1) % n
    return small, (small + 1) % n


def _distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
