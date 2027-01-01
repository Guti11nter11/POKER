"""Tipos que comparten la visión y el piloto automático.

Las imágenes son matrices RGB `uint8` de numpy con forma (alto, ancho, 3). Las cajas van en
píxeles de la imagen que se analizó. Las cartas se escriben como en el motor: `As`, `Td`, `9h`, `2c`.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Box:
    x: int
    y: int
    w: int
    h: int

    @property
    def center(self) -> tuple[int, int]:
        return self.x + self.w // 2, self.y + self.h // 2


@dataclass(frozen=True)
class SeenCard:
    """Una carta boca arriba (`code` = "As") o boca abajo (`code` = "??")."""

    code: str
    box: Box
    score: float


@dataclass(frozen=True)
class SeenText:
    text: str
    box: Box
    score: float


@dataclass(frozen=True)
class Button:
    """Un botón de acción. `kind`: fold, check, call, bet, raise, allin."""

    kind: str
    text: str
    box: Box
    amount: float | None = None


@dataclass
class Seat:
    """Un rival, tal como se ve en la mesa."""

    box: Box
    name: str | None = None
    stack: float | None = None
    bet: float = 0.0
    #: Tiene cartas. `None` si no se puede saber.
    in_hand: bool | None = None
    dealer: bool = False
    #: Tiene la barra verde del tiempo debajo de la placa: le toca a él.
    acting: bool = False
    #: Dónde se ha leído cada dato (name, stack, bet, cards, dealer, away).
    regions: dict[str, Box] = field(default_factory=dict)
    #: Ha abandonado la mesa; no debe contarse como participante de manos nuevas.
    left_table: bool = False


@dataclass
class TableView:
    """Todo lo que se ha podido leer de una captura."""

    hole: list[str] = field(default_factory=list)
    board: list[str] = field(default_factory=list)
    pot: float | None = None
    #: Lo que cuesta seguir en la mano; 0 si se puede pasar, `None` si no se sabe.
    to_call: float | None = None
    buttons: dict[str, Button] = field(default_factory=dict)
    my_turn: bool = False
    hero_stack: float | None = None
    hero_bet: float = 0.0
    hero_dealer: bool = False
    #: Rivales en el sentido de las agujas del reloj, empezando por la izquierda del héroe.
    seats: list[Seat] = field(default_factory=list)
    #: De 0 a 1: la peor de las lecturas imprescindibles (cartas propias, comunes y botones).
    confidence: float = 0.0
    #: Qué no se ha podido leer, en español, para enseñárselo al usuario.
    problems: list[str] = field(default_factory=list)
    cards: list[SeenCard] = field(default_factory=list)
    texts: list[SeenText] = field(default_factory=list)
    #: Dónde se ha leído lo de la mesa: hole, board, pot, hero_stack, hero_bet, hero_dealer, buttons.
    regions: dict[str, list[Box]] = field(default_factory=dict)
    #: Con la mesa calibrada, lo leído en cada región del perfil: el texto y dónde está la letra.
    seen: dict[tuple[float, ...], tuple[str, list[Box]]] = field(default_factory=dict)
    #: Sitios nuevos que conviene apuntar en el perfil («seats.2.dealer», «hero_bet»…).
    learned: dict[str, tuple[float, ...]] = field(default_factory=dict)
    #: En torneo, del recuadro de datos: `rank` (tu puesto), `left` (cuántos quedan) y, si se ve, `paid`.
    standing: dict | None = None
