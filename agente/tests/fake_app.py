"""Una app de póker de mentira: juega manos completas con el motor y enseña la mesa como la vería la visión."""

from __future__ import annotations

import math
import random

from farol.brain import Brain
from farol.vision.types import Box, Button, Seat, TableView

STYLES = ["amigo", "pagador", "serio", "maniaco", "roca"]
BOARD = {"preflop": 0, "flop": 3, "turn": 4, "river": 5}


class FakeApp:
    """El asiento 0 es el héroe. Los demás los juegan los bots del motor."""

    def __init__(
        self, brain: Brain, players: int = 6, seed: int = 1, sb: float = 10, bb: float = 20, stack: float = 2000
    ):
        self.brain = brain
        self.rng = random.Random(seed)
        self.n = players
        self.sb, self.bb = sb, bb
        self.first_stack = stack
        self.stacks = [stack, *(stack * self.rng.choice([0.5, 1, 1, 2]) for _ in range(players - 1))]
        #: Lo que el héroe ha pagado por sentarse, contando las veces que se ha arruinado.
        self.bought = stack
        self.names = ["Tú", *["Ana", "Luis", "Marta", "Paco", "Nuria", "Iker", "Lola", "Javi"][: players - 1]]
        self.button = 0
        self.pot_has_bets = True
        self.hands = 0
        self.state: dict | None = None
        self.new_hand()

    def new_hand(self) -> None:
        if self.state and self.state["over"]:
            for i, p in enumerate(self.state["players"]):
                self.stacks[i] = p["stack"] + p.get("won", 0)
        for i, s in enumerate(self.stacks):
            if s < self.bb:
                self.stacks[i] = self.first_stack
                self.bought += (self.first_stack - s) * (i == 0)
        self.button = (self.button + 1) % self.n
        self.hands += 1
        dealt = self.brain.call("deal", players=self.n, seed=self.rng.getrandbits(50))
        self.hand = {
            "players": [
                {"name": n, "stack": s, "cards": c} for n, s, c in zip(self.names, self.stacks, dealt["holes"])
            ],
            "button": self.button,
            "sb": self.sb,
            "bb": self.bb,
            "hero": 0,
            "board": dealt["board"],
            "actions": [],
        }
        self.state = self.brain.view(self.hand)

    def step(self) -> bool:
        """Avanza hasta el turno del héroe o hasta el final de la mano. Devuelve si le toca al héroe."""
        while not self.state["over"] and self.state["to_act"] != 0:
            self.bot_acts()
        return not self.state["over"]

    def bot_acts(self) -> None:
        p = self.state["to_act"]
        board = self.hand["board"][: BOARD[self.state["street"]]]
        hand = {**self.hand, "hero": p, "board": board}
        style = STYLES[p % len(STYLES)]
        self.apply(self.brain.call("bot", hand=hand, style=style, seed=self.rng.getrandbits(50))["action"])

    def apply(self, action: str) -> None:
        self.hand["actions"].append(action)
        self.state = self.brain.view(self.hand)

    # --- Lo que se ve -----------------------------------------------------------------------------

    def view(self, my_turn: bool | None = None) -> TableView:
        s = self.state
        players = s["players"]
        turn = (not s["over"] and s["to_act"] == 0) if my_turn is None else my_turn
        bets = sum(p["bet"] for p in players)
        me = players[0]
        view = TableView(
            hole=[] if me["folded"] else list(self.hand["players"][0]["cards"]),
            board=self.hand["board"][: BOARD[s["street"]]],
            pot=s["pot"] if self.pot_has_bets else s["pot"] - bets,
            my_turn=turn,
            hero_stack=me["stack"],
            hero_bet=me["bet"],
            hero_dealer=self.button == 0,
            seats=[self._seat(i, p) for i, p in enumerate(players) if i],
            confidence=0.98,
        )
        if turn:
            view.to_call = s["legal"]["to_call"]
            view.buttons = self.buttons()
        return view

    def buttons(self) -> dict[str, Button]:
        legal = self.state["legal"]
        out = {}

        def add(kind: str, text: str, amount: float | None = None) -> None:
            out[kind] = Button(kind, text, Box(300 + 130 * len(out), 560, 120, 44), amount)

        if legal["to_call"] > 0:
            add("fold", "Retirarse")
            add("call", f"Igualar {legal['to_call']:g}", legal["to_call"])
        else:
            add("check", "Pasar")
        if legal["min_raise"] is not None:
            opened = max(p["bet"] for p in self.state["players"]) > 0
            kind, text = ("raise", "Subir a") if opened else ("bet", "Apostar")
            add(kind, f"{text} {legal['min_raise']:g}", legal["min_raise"])
            add("allin", "All-in", legal["max_raise"])
        return out

    def _seat(self, i: int, p: dict) -> Seat:
        angle = math.pi / 2 + 2 * math.pi * i / self.n
        x, y = int(640 + 460 * math.cos(angle)), int(330 + 230 * math.sin(angle))
        acting = not self.state["over"] and self.state["to_act"] == i
        box = Box(x - 50, y - 30, 100, 60)
        return Seat(box, p["name"], p["stack"], p["bet"], not p["folded"], self.button == i, acting=acting)
