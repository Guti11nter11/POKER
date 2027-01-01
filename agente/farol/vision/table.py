"""Convierte lo que se ve (cartas y textos sueltos) en una mesa de póker.

No hay nada escrito para una app concreta: solo costumbres que casi todas comparten. Las cartas
propias van abajo y juntas, las comunes en fila hacia el centro, los botones de jugar son varios y
van alineados. Cuando algo no encaja se dice en `problems` y se baja la confianza; adivinar sale caro.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from functools import cached_property, lru_cache
from itertools import pairwise

import numpy as np

from ..timing import clock
from .cards import CardReader
from .profile import Profile, Region, SeatRegions, away_region
from .text import Bare, TextReader, find_amounts, money_mode, set_money
from .types import Box, Button, Seat, SeenCard, SeenText, TableView

# --- geometría ------------------------------------------------------------------------------------


def _center(b: Box) -> tuple[float, float]:
    return b.x + b.w / 2, b.y + b.h / 2


def _union(boxes: list[Box]) -> Box:
    x0, y0 = min(b.x for b in boxes), min(b.y for b in boxes)
    x1, y1 = max(b.x + b.w for b in boxes), max(b.y + b.h for b in boxes)
    return Box(x0, y0, x1 - x0, y1 - y0)


def _grow(b: Box, dx: float, dy: float) -> Box:
    return Box(round(b.x - dx), round(b.y - dy), round(b.w + 2 * dx), round(b.h + 2 * dy))


def _gap(a: Box, b: Box) -> tuple[float, float]:
    """Hueco horizontal y vertical entre dos cajas. Negativo si se pisan en esa dirección."""
    return max(a.x, b.x) - min(a.x + a.w, b.x + b.w), max(a.y, b.y) - min(a.y + a.h, b.y + b.h)


def _distance(a: Box, b: Box) -> float:
    dx, dy = _gap(a, b)
    return math.hypot(max(0.0, dx), max(0.0, dy))


def _within(point: tuple[float, float], b: Box) -> bool:
    return b.x <= point[0] <= b.x + b.w and b.y <= point[1] <= b.y + b.h


def _away_score(banner: SeenText, plate: Box) -> float | None:
    """Compatibilidad geométrica entre un aviso y la placa: deben estar alineados horizontalmente."""
    bx, by = _center(banner.box)
    px, py = _center(plate)
    if by >= py:
        return None
    height = max(1, plate.h, banner.box.h)
    vertical = py - by
    if vertical > 4 * height:
        return None
    overlap = min(banner.box.x + banner.box.w, plate.x + plate.w) - max(banner.box.x, plate.x)
    if overlap < 0.75 * min(banner.box.w, plate.w):
        return None
    horizontal = abs(bx - px)
    return horizontal / max(1.0, (banner.box.w + plate.w) / 2) + 0.15 * vertical / max(1.0, 6 * height)


def _covered(a: Box, b: Box) -> float:
    """Qué parte de `a` cae dentro de `b`."""
    dx, dy = _gap(a, b)
    return dx * dy / max(1, a.w * a.h) if dx < 0 and dy < 0 else 0.0


# --- palabras -------------------------------------------------------------------------------------

_WORDS: dict[str, tuple[str, ...]] = {
    "fold": (
        "fold", "foldear", "retirarse", "retirarme", "retirar", "me retiro", "retiro", "no ir", "no voy", "tirar",
        "tirarse", "tirar cartas", "me tiro", "tiro", "abandonar", "abandono", "desistir",
    ),
    "check": ("check", "chequear", "pasar", "paso"),
    "call": ("call", "igualar", "igualo", "pagar", "pago", "ver", "veo", "ir", "voy", "cubrir"),
    "bet": ("bet", "apostar", "apuesto", "apuesta"),
    "raise": ("raise", "reraise", "re raise", "subir", "subo", "resubir", "resubo", "aumentar", "aumento", "elevar"),
    "allin": (
        "all in", "allin", "all", "todo", "con todo", "voy con todo", "ir con todo", "apostar todo", "apostarlo todo",
        "meter todo", "jugar todo", "voy all in", "ir all in", "resto", "mi resto", "ir al resto", "voy al resto",
    ),
}  # fmt: skip
_KIND = {w: kind for kind, words in _WORDS.items() for w in words}
#: Rótulos que solo salen mientras se espera: lo que se marque se jugará solo cuando toque.
_AHEAD = re.compile(r"\b(?:any|cualquiera?|auto|automatico|automaticamente|siempre|always)\b")
#: Lo que se escribe junto a un rival que ya no juega o que lo ha metido todo.
_OUT = re.compile(r"^(?:fold(?:ed|s)?|retirad[oa]|se retira|no va|abandona|fuera|out)$")
_ALL = re.compile(r"^(?:all ?in|todo|con todo|resto)\b")
#: El cartel que pone la app encima de un jugador que se ha ido de la mesa (sigue sentado, pero no juega).
_AWAY = re.compile(r"\b(?:salio ?de ?la(?: ?mesa)?|sitting out|sit ?out|sentado fuera|ausente|away)\b")
_LINK = re.compile(r"(?:\s+(?:a|al|to|hasta|up to|de|por|by|min|max))+$")
_POT = re.compile(r"\b(?:pot|bote|pozo|total)\b")
_SIDE = re.compile(r"\b(?:side|lateral|secundario|paralelo)\b")
_ROUND_BETS = re.compile(r"^(?:bets?|apuestas?)\b")
_STACK_WORDS = re.compile(r"\b(?:stack|fichas?|chips?|saldo|balance|resto|cash)\b")
_DEALER = {"d", "dealer", "btn", "bu", "button", "repartidor", "boton", "rep", "dealer button"}
_SMALL_BLIND = re.compile(r"^(?:small(?: blind)?|sb|ciega pequena|cp)(?: \d[\d ]*)?$")
#: Palabras de la mesa que nunca son el nombre de un jugador.
_NOT_NAMES = re.compile(
    r"^(?:pot|bote|pozo|total|main pot|side pot|bets?|apuestas?|ciegas?|blinds?|level|nivel|ante|hand|mano|game|"
    r"partida|small blind|big blind|small|big|blind|ciega|ciega grande|ciega pequena|sb|bb|cg|cp|dealer|repartidor|"
    r"btn|pre ?flop|your turn|tu turno|te toca|posts?|to act|"
    r"flop|turn|river|showdown|winner|ganador|gana|min|max|speed|velocidad|table|mesa|time|tiempo|rake|empty|vacio|libre|"
    r"sit here|sentarse|sientate|salio ?de ?la(?: ?mesa)?|salio|sitting out|sit ?out|sentado fuera|ausente|away|casino|"
    r"stack|fichas|chips|pasa|va|sube|no va|iguala|se retira|net|neto|history|historial|"
    r"high card|(?:one |two )?pairs?|pair of \w+|three of a kind|straight|flush|full house|four of a kind|offsuit|"
    r"suited|(?:\w+ )?(?:wins?|won|lost|gana|pierde)|"
    r"straight flush|royal flush|carta alta|(?:dobles? )?parejas?|trio|escalera|color|full|poker|escalera de color|"
    r"(?:you |tu )?(?:lose|ganas|has ganado|pierdes))$"
)
#: Los rótulos del recuadro de datos de un torneo: nada de lo que va en él es de un jugador.
_PANEL = re.compile(
    r"^(?:nivel actual|posiciones pagadas|plazas pagadas|stack (?:medio|promedio)|(?:menor|mayor) stack|"
    r"mi posicion|jugadores restantes|average stack|current level|my position|places paid|paid places)\b"
)
_PLACE = re.compile(r"^(?:mi posicion|my position)\b")
_PAID = re.compile(r"^(?:posiciones pagadas|plazas pagadas|places paid|paid places)\b")
_LEFT = re.compile(r"^(?:jugadores restantes|players left|remaining players)\b")
_FRACTION = re.compile(r"(\d{1,5}) ?[/|il] ?(\d{1,5})$")
_NUMBER = re.compile(r"(\d{1,5})$")


def read_standing(texts: list[SeenText]) -> dict | None:
    """Del recuadro de datos del torneo: tu puesto y cuántos quedan («Mi posición: 48/194») y, si la app lo
    enseña, cuántos cobran («Posiciones pagadas: 10»). La cifra va en el mismo rótulo o a su derecha."""

    def value(label: SeenText, pattern: re.Pattern) -> re.Match | None:
        inline = pattern.search(_plain(label.text))
        if inline:
            return inline
        row = [t for t in texts if t is not label and t.box.x > label.box.x + label.box.w // 2
               and abs(_center(t.box)[1] - _center(label.box)[1]) < 0.7 * label.box.h]
        for t in sorted(row, key=lambda t: t.box.x):
            if found := pattern.search(_plain(t.text).replace(" ", "") if pattern is _FRACTION else _plain(t.text)):
                return found
        return None

    found: dict = {}
    for t in texts:
        plain = _plain(t.text)
        if _PLACE.match(plain) and (m := value(t, _FRACTION)):
            rank, left = int(m[1]), int(m[2])
            if 1 <= rank <= left:
                found.update(rank=rank, left=left)
        elif _PAID.match(plain) and (m := value(t, _NUMBER)) and int(m[1]) >= 1:
            found["paid"] = int(m[1])
        elif _LEFT.match(plain) and (m := value(t, _NUMBER)) and int(m[1]) >= 2 and "left" not in found:
            found["left"] = int(m[1])
    return found if "left" in found else None


#: Lo que pone la app en el sitio propio.
_ME = re.compile(r"\b(?:you|your|yo|tu|tus|mi|mis|my|me|hero|usted)\b")


#: Palabras que delatan una frase, no un nombre: «In for 5», «Raise to 20».
_SMALL_WORDS = re.compile(r"\b(?:in|for|to|of|at|por|con|en|al|de)\b|^(?:your|tu|tus|mi|my)\b")


@lru_cache(maxsize=2000)
def _plain(text: str) -> str:
    """Minúsculas, sin tildes ni signos, para comparar palabras."""
    s = unicodedata.normalize("NFKD", text.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9/|&]+", " ", s).strip()


#: El cartel de quien se va, sin espacios ni tildes.
_AWAY_BANNER = "saliodelamesa"
#: Cifras que OCR pone en lugar de letras parecidas («SAL1Ó», «CASIN0»).
_LOOK_ALIKE = str.maketrans("01", "oi")
#: Rótulos y mandos de la app que no son nombres de nadie, con las lecturas de OCR que se han visto («CASIND»).
_UI_WORDS = {"casino", "caslno", "casind", "levantarse", "levantate", "recompra", "esperando", "min", "max", "ma", "mi"}
#: Lo que nunca se pega a un nombre partido: estados y rótulos cortos de la placa.
_NOT_PIECES = {"sb", "bb", "ai", "sit", "out", "fold", "d"}


def _piece_of(word: str, target: str, shortest: int = 6) -> bool:
    """¿Es `word` un trozo de `target` (el principio, el medio o el final), con alguna letra mal leída?"""
    n = len(word)
    if n < shortest:
        return False
    # Un trozo corto tiene que casar tal cual: con una letra de margen, nombres de verdad como «Saliou» u «Odelia»
    # se tomaban por el cartel y el jugador desaparecía.
    slack = 0 if n < 8 else 1 if n < 12 else 2
    for size in range(n - slack, min(len(target), n + slack) + 1):
        if any(_edits(word, target[i : i + size]) <= slack for i in range(len(target) - size + 1)):
            return True
    return False


@lru_cache(maxsize=2000)
def _is_away(text: str) -> bool:
    """Reconoce el aviso aunque OCR una las palabras, pierda los espacios o lo lea cortado.

    Una zona aprendida que cae sobre el cartel puede leer solo un trozo («SALIÓ DELAMES», «DELAMESA») y ese
    trozo salía como un jugador más.
    """
    plain = _plain(text)
    if _AWAY.search(plain):
        return True
    letters = re.sub(r"[^a-z]", "", plain.translate(_LOOK_ALIKE))
    return _piece_of(letters, _AWAY_BANNER)


@lru_cache(maxsize=2000)
def _is_ui_label(text: str) -> bool:
    """Elementos de interfaz conocidos, tolerando la primera letra mal leída en «CASINO» («GASINO», «OASINO»).

    Nada más suelto: «Casini», «Casimo» o «Casio» son nombres de jugadores de verdad.
    """
    for word in _plain(text).translate(_LOOK_ALIKE).split():
        if word in _UI_WORDS or (len(word) == 6 and word[1:] == "asino" and word[0] in "cgo"):
            return True
    return False


def _mark_away_seats(seats: list[Seat], texts: list[SeenText]) -> None:
    """Asocia cada cartel al asiento situado debajo; avisos duplicados no crean asientos."""
    for banner in texts:
        if not _is_away(banner.text):
            continue
        candidates = [
            (score, seat)
            for seat in seats
            if (score := _away_score(banner, seat.box)) is not None
        ]
        if not candidates:
            continue
        _, seat = min(candidates, key=lambda item: item[0])
        # El jugador puede seguir teniendo cartas en la mano actual; la salida se aplica
        # al crear la siguiente mano, no debe confundirse con un fold.
        seat.left_table = True
        previous = seat.regions.get("away")
        seat.regions["away"] = _union([previous, banner.box]) if previous else banner.box


def _clean_name(text: str) -> str:
    """«KRISUNO 15028», «Fernili8 704»: cifras sueltas detrás del nombre son restos de las fichas.

    Solo de tres cifras o más, o con separador de miles: «Rival 3» o «Ana 23» se quedan como están.
    """
    cut = re.sub(r"(?:\s+(?:\d{3,}|\d{1,3}(?:[.,]\d{3})+))+$", "", text).strip()
    return cut if sum(c.isalpha() for c in cut) >= 2 else text


def _join_pieces(texts: list[SeenText]) -> list[SeenText]:
    """Une un nombre que OCR ha partido en dos trozos pegados en el mismo renglón: «LAP» + «4A» = «LAP4A».

    Solo se pega un trozo corto y sin espacios que no sea una cantidad ni el botón de repartidor.
    """
    out = list(texts)
    changed = True
    while changed:
        changed = False
        for a in out:
            if sum(c.isalpha() for c in a.text) < 2 or pure_amount(a.text) is not None:
                continue
            for b in out:
                tail = b.text.strip()
                if b is a or not 1 <= len(tail) <= 4 or not tail.isalnum() or pure_amount(tail) is not None:
                    continue
                plain = _plain(tail)
                if plain in _DEALER or plain in _NOT_PIECES or plain in _UI_WORDS or _OUT.match(plain):
                    continue
                if _ALL.match(plain) or not 0.75 <= b.box.h / max(1, a.box.h) <= 1.33:
                    continue
                gap = b.box.x - (a.box.x + a.box.w)
                level = abs(_center(a.box)[1] - _center(b.box)[1])
                if -0.2 * a.box.h <= gap <= 0.6 * a.box.h and level <= 0.3 * a.box.h:
                    joined = SeenText(a.text.rstrip() + tail, _union([a.box, b.box]), min(a.score, b.score))
                    out = [joined if t is a else t for t in out if t is not b]
                    changed = True
                    break
            if changed:
                break
    return out


def _stacked(a: Box, b: Box) -> bool:
    """Dos asientos uno encima del otro y casi pegados son el mismo sitio: lo de arriba es un cartel o un rótulo
    sobre la placa («SALIÓ DE LA MESA»). Entre dos jugadores de verdad siempre cabe por lo menos su avatar."""
    overlap = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
    tall = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
    # Dos zonas que se pisan (una aprendida al lado de la placa leía «patame» de «pataflex»): el mismo sitio.
    if overlap > 0 and tall > 0 and overlap * tall >= 0.25 * min(a.w * a.h, b.w * b.h):
        return True
    if overlap < 0.5 * min(a.w, b.w):
        return False
    gap = max(a.y, b.y) - min(a.y + a.h, b.y + b.h)
    return gap < 0.8 * max(a.h, b.h)


def _one_per_place(seats: list[Seat]) -> list[int]:
    """Qué asientos se quedan si hay dos en el mismo sitio: el que tiene nombre y fichas y, si no, el de abajo
    (los carteles van encima de la placa). Quien se queda hereda el aviso de salida del otro."""
    def worth(i: int) -> tuple:
        s = seats[i]
        named = len(s.name or "")
        return (s.name is not None and s.stack is not None, s.stack is not None, s.name is not None, named, s.box.y)

    keep = list(range(len(seats)))
    for i in sorted(keep, key=worth):
        rivals = [j for j in keep if j != i and _stacked(seats[i].box, seats[j].box)]
        if i in keep and rivals and worth(max(rivals, key=worth)) > worth(i):
            keep.remove(i)
            winner = seats[max(rivals, key=worth)]
            winner.left_table |= seats[i].left_table
    return keep


def profile_fits(regional: TableView, whole: TableView) -> bool:
    """¿Sigue valiendo la mesa aprendida? Se compara lo leído por zonas con una lectura de la pantalla entera
    de la misma imagen: si la mesa es la misma, las dos dicen lo mismo.

    En otra mesa del torneo (o con la ventana movida) las zonas caen donde ya no hay nadie o sobre otra cosa:
    Farol veía a un solo rival de seis, tomaba el bote por tu apuesta y decía «TE TOCA» con las casillas de
    decidir por adelantado. Cada diferencia cuenta; con dos o más, la mesa ya no es la misma.
    """
    seen = [s for s in whole.seats if s.name]
    if len(seen) < 2:
        return True  # nada claro con lo que comparar

    def same(a: str, b: str) -> bool:
        a, b = _plain(a).replace(" ", ""), _plain(b).replace(" ", "")
        return a == b or _edits(a, b) <= max(1, min(len(a), len(b)) // 4)

    def close(a: float | None, b: float | None) -> bool:
        return a is None or (b is not None and abs(a - b) <= max(0.02 * max(a, b), 0.011))

    wrong = 0
    for seat in seen:
        mine = next((s for s in regional.seats if s.name and same(seat.name, s.name)), None)
        if mine is None:
            wrong += 1
            continue
        wrong += not close(seat.stack, mine.stack)
        wrong += seat.bet > 0 and not close(seat.bet, mine.bet)
    # Y al revés: un jugador que solo sale por zonas es una zona que cae donde no hay nadie (o sobre otra placa).
    wrong += sum(1 for s in regional.seats if s.name and not any(same(s.name, w.name) for w in seen))
    wrong += not close(whole.pot, regional.pot)
    wrong += 2 * (whole.my_turn != regional.my_turn)
    return wrong < 2


def _edits(a: str, b: str) -> int:
    """Letras que hay que cambiar, poner o quitar para pasar de una palabra a la otra."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        previous, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (x != y))
    return row[-1]


def _kind(word: str) -> tuple[str, bool] | None:
    """Acción que nombra una palabra y si casa exactamente. Tolera una letra mal leída, dos si es larga."""
    if word in _KIND:
        return _KIND[word], True
    best: dict[str, int] = {}
    for w, kind in _KIND.items():
        slack = 0 if len(w) < 4 else 1 if len(w) < 8 else 2
        if slack and abs(len(w) - len(word)) <= slack and (d := _edits(word, w)) <= slack:
            best[kind] = min(d, best.get(kind, 9))
    if not best:
        return None
    least = min(best.values())
    kinds = [k for k, d in best.items() if d == least]
    # «Pazar» puede ser «pasar» o «pagar»: si hay dos acciones posibles, no vale.
    return (kinds[0], False) if len(kinds) == 1 else None


def _unmix(m: re.Match) -> str:
    """«Ca11» es «Call» y «F0ld» es «Fold», pero solo si así sale una palabra conocida."""
    word = m[0].replace("1", "l").replace("0", "o")
    return word if _plain(word) in _KIND else m[0]


@dataclass(frozen=True)
class Label:
    """Lo que dice un rótulo de acción."""

    kinds: tuple[str, ...]
    amount: float | None
    #: Todas sus palabras se han leído bien.
    exact: bool
    #: Es una casilla para decidir por adelantado, no un botón de jugar.
    ahead: bool


@lru_cache(maxsize=2000)
def read_label(text: str) -> Label | None:
    """Entiende un texto como rótulo de acción, o `None` si dice cualquier otra cosa."""
    text = re.sub(r"^\W*F\d{1,2}\W+", "", text)  # tecla rápida: «F3 Raise»
    text = re.sub(r"\S*[A-Za-z][01]\S*|\S*[01][A-Za-z]\S*", _unmix, text)
    spans = find_amounts(text)
    amount = spans[0][0] if spans else None
    rest = text
    for _, start, end, _ in reversed(spans):
        rest = rest[:start] + " " + rest[end:]
    s = _plain(rest)
    if not s or len(s) > 40:
        return None
    parts = [p for p in re.split(r"\s*(?:[/|&]|\bo\b|\bor\b|\by\b|\band\b)\s*", s) if p]
    ahead = bool(_AHEAD.search(s))
    kinds, exact = [], True
    for part in parts:
        part = _LINK.sub("", re.sub(r"\s+", " ", _AHEAD.sub("", part)).strip())
        if not part and ahead:
            continue
        if ahead:
            # «Fold to any bet», «Igualar cualquier apuesta».
            part = _LINK.sub("", re.sub(r"\s+(?:bet|apuesta)$", "", part))
        known = _kind(part)
        if known is None:
            return None
        kinds.append(known[0])
        exact &= known[1]
    if not kinds:
        return None
    ahead |= "fold" in kinds and "check" in kinds
    return Label(tuple(dict.fromkeys(kinds)), amount, exact, ahead)


@lru_cache(maxsize=2000)
def pure_amount(text: str) -> float | None:
    """Valor de un texto que es solo una cantidad («$4,980», «35 BB», «Fichas: 500»)."""
    spans = find_amounts(text)
    if len(spans) != 1:
        return None
    value, start, end, _ = spans[0]
    rest = _STACK_WORDS.sub("", _plain(text[:start] + " " + text[end:])).strip()
    return value if not rest else None


def _pot_amount(t: SeenText) -> tuple[float, float] | None:
    """Cantidad de un rótulo de bote: la que va detrás de la palabra, o si no la de delante."""
    word = _POT.search(t.text.lower())
    spans = [(start, value) for value, start, *_ in find_amounts(t.text) if value is not None]
    if not spans:
        return None
    after = [value for start, value in spans if word and start >= word.end()]
    return (after[0] if after else spans[-1][1]), t.score


def _light(px: np.ndarray) -> np.ndarray:
    """Píxeles claros y grises: el dorso de las cartas de los rivales en esta mesa."""
    px = px.astype(np.int16)
    return (px.min(-1) > 150) & (px.max(-1) - px.min(-1) < 35)


def _orange(px: np.ndarray) -> np.ndarray:
    """Píxeles naranja o amarillo fuerte: las cifras del círculo que tiene cada jugador y que no hay que leer."""
    px = px.astype(np.int16)
    return (px[..., 0] > 150) & (px[..., 1] > 90) & (px[..., 2] < 90) & (px[..., 0] - px[..., 2] > 100)


def _thumb(img: np.ndarray, box: Box) -> np.ndarray | None:
    """Miniatura de lo que hay encima de una placa (la parte central), para comparar con el dorso."""
    from PIL import Image

    h, w = img.shape[:2]
    x0, x1 = box.x + box.w // 6, box.x + box.w - box.w // 6
    y0, y1 = box.y, box.y + round(0.8 * box.h)
    if x0 < 0 or y0 < 0 or x1 > w or y1 > h or x1 - x0 < 6 or y1 - y0 < 6:
        return None
    return np.asarray(Image.fromarray(img[y0:y1, x0:x1]).resize((12, 10), Image.BILINEAR), np.float32) / 255


def _has_bar(img: np.ndarray, box: Box) -> bool:
    """Barra del tiempo de quien tiene el turno: una tira de color vivo (verde, amarillo, naranja: el que
    sea) sobre un carril negro, de lado a lado bajo la placa. Vale aunque la barra esté casi gastada."""
    h, w = img.shape[:2]
    x0, y0, x1, y1 = max(0, box.x), max(0, box.y), min(w, box.x + box.w), min(h, box.y + box.h)
    if x1 - x0 < 10 or y1 - y0 < 2:
        return False
    px = img[y0:y1, x0:x1].astype(np.int16)
    top, low = px.max(-1), px.min(-1)
    vivid = (top > 150) & (top - low > 110)
    dark = top < 40
    rows = 0
    for v, d in zip(vivid, dark):
        run = best = 0
        for on in v:
            run = run + 1 if on else 0
            best = max(best, run)
        # La parte llena y el carril negro juntos ocupan casi todo el ancho de la placa.
        # Recién empezada, la barra está entera y el carril no se ve.
        if best >= 0.08 * len(v) and ((v | d).mean() > 0.55 and d.any() or best > 0.5 * len(v)):
            rows += 1
    return rows >= 2


def _share(img: np.ndarray, box: Box, test) -> float | None:
    """Qué parte de una caja de la imagen cumple una prueba de color. `None` si la caja se sale."""
    h, w = img.shape[:2]
    x0, y0, x1, y1 = max(0, box.x), max(0, box.y), min(w, box.x + box.w), min(h, box.y + box.h)
    if x1 - x0 < 3 or y1 - y0 < 3 or (x1 - x0) * (y1 - y0) < 0.5 * box.w * box.h:
        return None
    return float(test(img[y0:y1, x0:x1]).mean())


def without_orange(img: np.ndarray, texts: list[SeenText]) -> list[SeenText]:
    """Quita el número de hasta tres cifras del círculo naranja de cada jugador: no son fichas ni apuestas.

    Sus cifras son gruesas y naranjas: llenan más su caja que las fichas en amarillo («436»: 0,14; «14»: 0,34).
    Con la caja holgada, que coge también el aro del círculo, una insignia baja hasta 0,195 («26» del torneo)."""

    def badge(t: SeenText) -> bool:
        b, k = t.box, max(2, t.box.h // 6)
        inner = Box(b.x + k, b.y + k, b.w - 2 * k, b.h - 2 * k)
        digits = t.text.strip()
        if not digits.isdigit() or len(digits) > 3:
            return False
        # Un «0» solo puede ser las fichas de quien va all-in (en amarillo: 0,20): se exige más naranja.
        return (_share(img, inner, _orange) or 0) >= (0.27 if len(digits) == 1 else 0.17)

    return [t for t in texts if not badge(t)]


def _to_cents(view: TableView, bare: dict[str, int]) -> None:
    """Pasa a céntimos los números solos según lo que son (fichas o apuestas)."""

    def fix(value, kind):
        return round(value * bare[kind], 2) if isinstance(value, Bare) else value

    view.pot = fix(view.pot, "bet")
    view.hero_stack = fix(view.hero_stack, "stack")
    view.hero_bet = fix(view.hero_bet, "bet")
    for seat in view.seats:
        seat.stack = fix(seat.stack, "stack")
        seat.bet = fix(seat.bet, "bet")
    for key, button in view.buttons.items():
        if isinstance(button.amount, Bare):
            view.buttons[key] = replace(button, amount=fix(button.amount, "bet"))


def _first_amount(texts: list[SeenText]) -> tuple[float, float] | None:
    """Primera cantidad de unos textos y la puntuación con la que se leyó."""
    for t in texts:
        for value, *_ in find_amounts(t.text):
            if value is not None:
                return value, t.score
    return None


# --- mesa -----------------------------------------------------------------------------------------


@dataclass
class _Plate:
    """Nombre y fichas de un jugador, juntos."""

    box: Box
    name: SeenText
    #: Las fichas, o lo que la app ponga en su sitio («All-in», «Fold»).
    stack: SeenText

    @property
    def chips(self) -> float | None:
        return 0.0 if _ALL.match(_plain(self.stack.text)) else pure_amount(self.stack.text)

    @property
    def folded(self) -> bool:
        return bool(_OUT.match(_plain(self.stack.text)))


def _touch(a: _Plate, b: _Plate) -> bool:
    return max(_gap(a.box, b.box)) < 0


@dataclass
class _Buttons:
    """Resultado de buscar los botones."""

    found: dict[str, Button] = field(default_factory=dict)
    score: float = 0.0
    #: Hay botones, pero son casillas para decidir por adelantado o están apagados.
    waiting: bool = False
    used: list[SeenText] = field(default_factory=list)


class TableReader:
    """Lee mesas con `interpret`. Los modelos se abren la primera vez que hacen falta."""

    #: Recortes ya leídos que se recuerdan: entre dos capturas casi todas las regiones salen iguales.
    CACHE = 400

    def __init__(self, threads: int = 2, cards: CardReader | None = None, texts: TextReader | None = None):
        self.cards = cards or CardReader(threads)
        self.texts = texts or TextReader(threads)
        self._crops: OrderedDict[tuple, list[SeenText]] = OrderedDict()
        #: Con la mesa calibrada, dónde se vio el botón de repartidor en la mano en curso: no se mueve hasta
        #: la mano siguiente, así que se busca en toda la imagen como mucho dos veces por mano. Guarda las
        #: cartas propias, dónde estaba y cuántas veces se ha buscado.
        self.dealer_seen: tuple[tuple[str, ...], Box | None, int] | None = None
        #: Cómo es el dorso de las cartas en esta mesa (miniaturas), aprendido cuando el detector lo ve.
        self.back_looks: list[np.ndarray] = []
        #: En esta mesa los dorsos son claros: sin claro encima de una placa, se ve un avatar.
        self.light_backs = False
        #: Mano (cartas propias) en la que ya se buscaron jugadores nuevos en toda la imagen.
        self.plates_seen: tuple[str, ...] | None = None
        #: El recuadro de datos del torneo («Nivel actual», «Mi posición»…), visto en la última lectura entera.
        self.panel: Box | None = None
        #: Lo último leído del recuadro del torneo (ver `read_standing`); se lee con la pantalla entera.
        self.standing: dict | None = None

    def interpret(self, img: np.ndarray, profile: Profile | None = None) -> TableView:
        """Lee una captura RGB. Con un perfil usa sus regiones y busca por su cuenta lo que le falte.

        Con un perfil confirmado y completo solo se miran sus regiones: nunca toda la imagen.
        """
        height, width = img.shape[:2]
        table = _Table(self, img, (width, height), profile or Profile())
        view = table.read()
        view.standing = self.standing
        if money_mode() == "centimos":
            _to_cents(view, self.bare)
            view.to_call = table._to_call()
        return view

    #: En el modo «céntimos y euros», qué son los números solos: 1 = céntimos, 100 = euros.
    #: «stack» para las fichas; «bet» para apuestas, bote y botones.
    bare = {"stack": 100, "bet": 1}

    def set_money(self, mode: str, stack_euros: bool = True, bet_euros: bool = False) -> None:
        """Cómo enseña la mesa las cantidades (ver Ajustes de la partida)."""
        self.bare = {"stack": 100 if stack_euros else 1, "bet": 100 if bet_euros else 1}
        if set_money(mode):
            pure_amount.cache_clear()
            read_label.cache_clear()
            self._crops.clear()

    def without_panel(self, texts: list[SeenText]) -> list[SeenText]:
        """Quita el recuadro de datos del torneo: de «Mi posición: 7/11» salían fichas de 11 y apuestas de 7,
        y de «Menor stack: 4.955» un asiento de más. Se reconoce en una lectura de toda la imagen por sus
        rótulos (hacen falta dos) y llega hasta las cifras que van a su derecha. Se recuerda para las lecturas
        por zonas."""
        labels = [t for t in texts if _PANEL.match(_plain(t.text))]
        self.panel = None
        self.standing = read_standing(texts) if labels else None
        if len(labels) >= 2:
            box, line = _union([t.box for t in labels]), max(t.box.h for t in labels)
            wide = max(t.box.w for t in labels)
            self.panel = Box(box.x - line // 2, box.y - line // 2, box.w + round(0.6 * wide) + line, box.h + line)
        if self.panel is None:
            return texts
        return [t for t in texts if not _within(_center(t.box), self.panel)]

    def texts_in(self, img: np.ndarray, box: Box) -> list[SeenText]:
        """Textos de un recorte. Si el recorte es idéntico a uno ya leído, se devuelve lo de entonces."""
        height, width = img.shape[:2]
        x0, y0 = max(0, min(box.x, width)), max(0, min(box.y, height))
        x1, y1 = max(x0, min(width, box.x + box.w)), max(y0, min(height, box.y + box.h))
        key = (x0, y0, x1, y1, hash(img[y0:y1, x0:x1].tobytes()))
        if (found := self._crops.get(key)) is not None:
            self._crops.move_to_end(key)
            return found
        with clock.phase("texto_region"):
            found = without_orange(img, self.texts.find(img, Box(x0, y0, x1 - x0, y1 - y0)))
        self._crops[key] = found
        if len(self._crops) > self.CACHE:
            self._crops.popitem(last=False)
        return found


class _Table:
    """Una captura mientras se interpreta."""

    def __init__(self, reader: TableReader, img: np.ndarray, size: tuple[int, int], profile: Profile):
        self.reader, self.img, self.size, self.profile = reader, img, size, profile
        self.view = TableView()
        self.board: list[SeenCard] = []
        self.hole: list[SeenCard] = []
        self.own: Box | None = None
        self.middle = (size[0] / 2, 0.42 * size[1])
        #: Las comunes están a medio salir o falta alguna por leer.
        self.torn = False
        #: Mesa calibrada y completa: se lee región por región y nunca toda la imagen.
        self.regional = profile.confirmed and not profile.missing(every_seat=False)
        self._marks: dict[Region, bool] = {}
        #: Centro vertical del nombre de cada asiento (por `id`), para no tomar una apuesta por el círculo.
        self._name_line: dict[int, float] = {}
        #: Apuestas que no salen igual al leerlas otra vez.
        self.unsure_bets: list[str] = []
        #: Fichas que solo se han podido leer con dudas: se avisa, pero no se deja de aconsejar por ellas.
        self.unsure_stacks: list[str] = []

    @cached_property
    def _everywhere(self) -> tuple[list[SeenCard], list[SeenCard]]:
        """Cartas y botones de repartidor de toda la imagen. Es lo que más tarda: solo si hace falta."""
        with clock.phase("cartas_global"):
            return self.reader.cards.scan(self.img)

    def _card(self, img: np.ndarray, box: Box):
        with clock.phase("carta_region"):
            return self.reader.cards.read(img, box)

    def read(self) -> TableView:
        view, profile = self.view, self.profile
        known = len(profile.hole) == 2 and len(profile.board) == 5
        known = self.regional or (known and bool(profile.seats) and all(s.cards for s in profile.seats))
        if not known:
            view.cards = list(self._everywhere[0])
        if not self.regional:
            with clock.phase("texto_global"):
                view.texts = self.reader.without_panel(without_orange(self.img, self.reader.texts.find(self.img)))
        faces = [c for c in view.cards if c.code != "??"]
        backs = [c for c in view.cards if c.code == "??"]
        self._find_board(faces)
        self._find_hole(faces)
        if not self.regional:
            self.torn |= self._being_dealt(faces)
        if known:
            view.cards = [*self.hole, *self.board]
            faces = list(view.cards)
        if not self.board and len(profile.board) != 5 and self.own and len(backs) >= 2:
            # Sin comunes a la vista, el centro es el de todas las cartas repartidas.
            self.middle = _center(_union([self.own, *(c.box for c in backs)]))
        free = [t for t in view.texts if not self._on_card(t, faces)]
        buttons = self._find_buttons(free, faces + backs)
        view.buttons, view.my_turn = buttons.found, bool(buttons.found)
        free = self._find_pot([t for t in free if t not in buttons.used])
        shown = [c for c in faces if c not in self.hole and c not in self.board]
        if profile.seats:
            self._known_players(free, backs + shown)
        else:
            self._find_players(free, backs + shown)
        self._known_hero()
        if any(s.acting for s in view.seats):
            # A otro le corre el tiempo: lo que parecen botones son las casillas de decidir por adelantado.
            view.my_turn = False
        view.to_call = self._to_call()
        self._judge(buttons)
        return view

    # --- regiones fijas del perfil

    def _area(self, region: Region) -> Box:
        return self.profile.to_box(region, self.size)

    def _inside(self, region: Region) -> list[SeenText]:
        """Textos de una región fija. Si en la pasada general no salió ninguno, se mira de cerca."""
        box = self._area(region)
        if self.regional:
            # Se lee con margen a los lados: una cifra más larga que la que se vio al calibrar («2» y
            # luego «16,50») se saldría de la región y se leería cortada. Vale lo que caiga sobre todo dentro.
            near = self._read_area(_grow(box, box.h, 0.15 * box.h))
            found = [t for t in near if _covered(t.box, box) > 0.5 or _within(_center(t.box), box)]
            if (panel := self.reader.panel) is not None:
                found = [t for t in found if not _within(_center(t.box), panel)]
            self.view.seen[region] = (" ".join(t.text for t in found), [t.box for t in found])
            return found
        found = [t for t in self.view.texts if _covered(t.box, box) > 0.6]
        if found:
            return found
        with clock.phase("texto_region"):
            return without_orange(self.img, self.reader.texts.find(self.img, box))

    def _read_area(self, box: Box) -> list[SeenText]:
        """Textos de un trozo de la captura. Se suman a los de la lectura, sin repetir."""
        found = self.reader.texts_in(self.img, box)
        texts = self.view.texts
        for t in found:
            if not any(o.text == t.text and _covered(t.box, o.box) > 0.7 for o in texts):
                texts.append(t)
        return found

    def _marked(self, region: Region) -> bool:
        """¿Está el botón de repartidor en esa región?"""
        if region not in self._marks:
            box = self._area(region)
            texts = self._read_area(box) if self.regional else self.view.texts
            said = any(_plain(t.text) in _DEALER for t in texts if _covered(t.box, box) > 0.6)
            self._marks[region] = said or self.reader.cards.disc(self.img, box) > 0.5
        return self._marks[region]

    # --- cartas

    @staticmethod
    def _rows(cards: list[SeenCard]) -> list[list[SeenCard]]:
        """Agrupa cartas vecinas de la misma altura en filas de izquierda a derecha."""
        rows: list[list[SeenCard]] = []
        for c in sorted(cards, key=lambda c: c.box.x + c.box.w / 2):
            for row in rows:
                last = row[-1].box
                ratio = c.box.h / last.h
                dy = abs(_center(c.box)[1] - _center(last)[1])
                if 0.78 < ratio < 1.28 and dy < 0.35 * last.h and _gap(last, c.box)[0] < 0.75 * last.h:
                    row.append(c)
                    break
            else:
                rows.append([c])
        return rows

    def _find_board(self, faces: list[SeenCard]) -> None:
        width, height = self.size
        if len(self.profile.board) == 5:
            slots = [self._area(r) for r in self.profile.board]
            self.middle = _center(_union(slots))
            seen = [self._card(self.img, box) for box in slots]
            shown = [c is not None and c.code != "??" for c in seen]
            self.board = [c for c, ok in zip(seen, shown) if ok]
            # Se reparten de izquierda a derecha: un hueco antes de una carta es una carta sin leer.
            self.torn = shown != sorted(shown, reverse=True)
        else:
            rows = [r for r in self._rows(faces) if 3 <= len(r) <= 5]

            def rank(row: list[SeenCard]) -> float:
                box = _union([c.box for c in row])
                x, y = _center(box)
                return 3 * box.h / height - abs(x / width - 0.5) - abs(y / height - 0.45)

            if rows:
                self.board = self._complete(max(rows, key=rank), faces)
        self.view.board = [c.code for c in self.board]
        if self.board:
            self.view.regions["board"] = [c.box for c in self.board]
            self.middle = _center(_union([c.box for c in self.board]))

    def _complete(self, row: list[SeenCard], faces: list[SeenCard]) -> list[SeenCard]:
        """Mira en los huecos de la fila y a sus lados: una carta común sin ver lo cambia todo."""
        step = min(b.box.x - a.box.x for a, b in pairwise(row))
        wide, tall = (round(float(np.median([getattr(c.box, k) for c in row]))) for k in "wh")
        if step < 0.5 * wide:
            return row
        slots = []
        for a, b in pairwise(row):
            missing = round((b.box.x - a.box.x) / step) - 1
            slots += [a.box.x + (k + 1) * (b.box.x - a.box.x) / (missing + 1) for k in range(missing)]
        between = len(slots)
        slots += [row[-1].box.x + step, row[0].box.x - step]
        y = round(float(np.median([c.box.y for c in row])))
        found = list(row)
        for k, x in enumerate(slots):
            box = Box(round(x), y, wide, tall)
            if len(found) == 5 or box.x < 0 or box.x + wide > self.size[0]:
                continue
            if any(_covered(c.box, box) > 0.3 for c in faces):
                continue
            card = self._card(self.img, box)
            if card is not None and card.code != "??":
                found.append(card)
            elif k < between:
                self.torn = True
        return sorted(found, key=lambda c: c.box.x)

    def _being_dealt(self, faces: list[SeenCard]) -> bool:
        """Una o dos cartas en medio de la mesa: están saliendo las comunes y todavía no se ven todas."""
        width, height = self.size
        for c in faces:
            x, y = _center(c.box)
            if c not in self.hole and c not in self.board and self.hole and not self.board:
                level = abs(y - self.middle[1]) < 0.12 * height and abs(x - self.middle[0]) < 0.25 * width
                if level and c.box.y + c.box.h < min(h.box.y for h in self.hole):
                    return True
        return False

    def _other_hole_card(self) -> None:
        """Con la mesa calibrada solo ha salido una de tus cartas: la zona de la otra ya no encaja.

        Pasa si la mesa se calibró en otra sala o la ventana ha cambiado de tamaño o de sitio. La de la izquierda
        queda medio tapada y su zona es una tira estrecha: un poco de desvío basta para perderla. Se busca en
        toda la imagen la pareja que lleva la carta que sí se ha visto, y se avisa de que conviene recalibrar.
        """
        one = self.hole[0]
        board = {c.code for c in self.board}
        faces = [c for c in self._everywhere[0] if c.code != "??" and c.code not in board]
        for row in self._rows(faces):
            if len(row) == 2 and any(c.code == one.code and _covered(c.box, one.box) > 0.3 for c in row):
                self.hole = row
                self.view.problems.append(
                    "La zona de una de tus cartas no encaja con la mesa: conviene volver a calibrarla."
                )
                return

    def _find_hole(self, faces: list[SeenCard]) -> None:
        width, height = self.size
        if len(self.profile.hole) == 2:
            seen = [self._card(self.img, self._area(r)) for r in self.profile.hole]
            self.hole = [c for c in seen if c is not None and c.code != "??"]
            if len(self.hole) == 1:
                self._other_hole_card()
        else:
            top = min((c.box.y for c in self.board), default=0)
            rows = self._rows([c for c in faces if c not in self.board])

            def rank(row: list[SeenCard]) -> float:
                box = _union([c.box for c in row])
                x, y = _center(box)
                return y / height - 0.8 * abs(x / width - 0.5) + 0.8 * box.h / height

            pairs = [r for r in rows if len(r) == 2]
            pairs = [p for p in pairs if _union([c.box for c in p]).y > top] or pairs
            # Las propias están en la mitad de abajo. Arriba, una pareja boca arriba es de un rival que
            # enseña al final de la mano: si tú no tienes cartas, no se toman por las tuyas.
            pairs = [p for p in pairs if _center(_union([c.box for c in p]))[1] > 0.5 * height]
            # Sin pareja se acepta una carta sola, pero solo donde estarían las propias.
            alone = []
            for row in rows:
                x, y = _center(row[0].box)
                if len(row) == 1 and y > 0.55 * height and abs(x / width - 0.5) < 0.2:
                    alone.append(row)
            self.hole = max(pairs or alone, key=rank, default=[])
        self.view.hole = [c.code for c in self.hole]
        if self.hole:
            self.view.regions["hole"] = [c.box for c in self.hole]
            self.own = _union([c.box for c in self.hole])

    @staticmethod
    def _on_card(text: SeenText, faces: list[SeenCard]) -> bool:
        """El número impreso en una carta también es texto, pero no dice nada de la mesa."""
        enough = 0.5 if len(_plain(text.text)) <= 2 else 0.9
        return any(_covered(text.box, c.box) > enough for c in faces) and read_label(text.text) is None

    # --- botones

    def _find_buttons(self, texts: list[SeenText], cards: list[SeenCard]) -> _Buttons:
        height = self.size[1]
        floor = min(self.own.y, 0.72 * height) if self.own else 0.42 * height
        if self.profile.buttons:
            # Con dos botones no salen donde con tres: de lo aprendido vale la zona, no el sitio de cada uno.
            zone = _union([self._area(r) for r in self.profile.buttons.values()])
            zone = _grow(zone, 1.5 * zone.h, 0.5 * zone.h)
            if self.regional:
                texts = [t for t in self._read_area(zone) if not self._on_card(t, cards)]
            texts, floor = [t for t in texts if _covered(t.box, zone) > 0.6], 0
        labels: list[tuple[SeenText, Label]] = []
        for t in texts:
            label = read_label(t.text)
            # Encima de una carta no hay botones: es la última jugada de ese jugador.
            if label and _center(t.box)[1] > floor and all(_covered(t.box, _grow(c.box, 3, 3)) < 0.6 for c in cards):
                labels.append((t, label))

        def kinds(group: list[tuple[SeenText, Label]]) -> int:
            return len({k for _, lab in group for k in lab.kinds})

        groups = [g for g in self._aligned(labels) if kinds(g) >= 2]
        if not groups:
            return _Buttons()
        group = max(groups, key=lambda g: (kinds(g), _union([t.box for t, _ in g]).y))
        framed = [g for g in group if self._framed(g[0].box)]
        if kinds(framed) >= 2:
            # «Marta: Fold» escrito cerca de los botones no es un botón: ni recuadro ni a la misma altura.
            level = [_center(t.box)[1] for t, _ in framed]
            group = [g for g in group if g in framed or min(abs(_center(g[0].box)[1] - y) for y in level) < g[0].box.h]
        out, sures = _Buttons(), {}
        rotulos = [t for t, _ in group]
        numbers = [t for t in texts if pure_amount(t.text) is not None]
        for t, label in sorted(group, key=lambda g: g[1].amount is None):
            text, box, amount, score = t.text, t.box, label.amount, t.score
            out.used.append(t)
            if amount is None and (other := self._amount_for(t, numbers, rotulos)):
                amount, box, text = pure_amount(other.text), _union([box, other.box]), f"{text} {other.text}"
                score = other.score
                numbers.remove(other)
                out.used.append(other)
            # Una palabra que está en la lista ya se confirma sola.
            sure = 0.75 + 0.25 * t.score if label.exact else 0.4 + 0.4 * t.score
            if amount is not None and {"call", "allin"} & set(label.kinds):
                # En las cifras lo que cuenta es que salga lo mismo leyéndolas de otra manera.
                same = score > 0.4 and self._twice(t if label.amount is not None else other, amount)
                sure = min(sure, max(score, 0.9) if same else 0.4)
            for kind in label.kinds:
                if kind not in out.found:
                    out.found[kind] = Button(kind, text, box, amount)
                    sures[kind] = sure
        needed = [k for k in ("fold", "check", "call") if k in sures]
        if "check" not in sures and "call" not in sures and "allin" in sures:
            needed.append("allin")
        out.score = min((sures[k] for k in needed), default=0.6)
        tall = max(t.box.h for t in rotulos)
        near = _grow(_union([t.box for t in rotulos]), 6 * tall, 3 * tall)
        ahead = any(lab.ahead and _covered(t.box, near) > 0.5 for t in texts if (lab := read_label(t.text)))
        if ahead or self._dimmed(rotulos, out.found):
            return _Buttons(waiting=True, used=out.used)
        self.view.regions["buttons"] = [b.box for b in out.found.values()]
        return out

    def _framed(self, box: Box) -> bool:
        """¿Está el rótulo dentro de un recuadro, como en un botón?"""

        def edges(strip: np.ndarray) -> np.ndarray:
            # Cada línea contra la de dos más allá: en un borde recto cambian casi todos sus puntos a la vez.
            change = np.abs(strip[2:] - strip[:-2]).mean(2)
            return np.flatnonzero(np.quantile(change, 0.25, axis=1) > 5) + 1

        img, h, margin = self.img, box.h, round(0.3 * box.h)
        y0, x0 = max(0, box.y - 3 * h), max(0, box.x - 12 * h)
        column = img[y0 : box.y + 4 * h, box.x : box.x + box.w].astype(np.int16)
        row = img[max(0, box.y - margin) : box.y + h + margin, x0 : box.x + box.w + 12 * h].astype(np.int16)
        ys, xs = edges(column) + y0, edges(row.transpose(1, 0, 2)) + x0
        return bool(
            (ys <= box.y + 0.2 * h).any()
            and (ys >= box.y + 0.8 * h).any()
            and (xs <= box.x + 0.2 * h).any()
            and (xs >= box.x + box.w - 0.2 * h).any()
        )

    def _twice(self, text: SeenText, amount: float) -> bool:
        """Lee otra vez una cantidad con más margen y estirada: una cifra mal leída rara vez sale igual."""
        width, height = self.size
        b, d = text.box, max(1, round(0.08 * text.box.h))
        wide = (max(0, b.x - d), max(0, b.y - d), min(width, b.x + b.w + d), min(height, b.y + b.h + d))
        again = self.reader.texts.recognize(self.img, [wide])
        again += self.reader.texts.recognize(self.img, [(b.x, b.y, b.x + b.w, b.y + b.h)], 1.25)
        return all((lab.amount if (lab := read_label(s)) else pure_amount(s)) == amount for s, _ in again)

    def _aligned(self, labels: list[tuple[SeenText, Label]]) -> list[list[tuple[SeenText, Label]]]:
        """Junta rótulos en fila o en columna, de letra parecida y no muy separados."""
        groups: list[list[tuple[SeenText, Label]]] = []
        for item in labels:
            merged = [item]
            for g in [g for g in groups if any(self._side_by_side(item[0].box, t.box) for t, _ in g)]:
                merged += g
                groups.remove(g)
            groups.append(merged)
        return groups

    def _side_by_side(self, a: Box, b: Box) -> bool:
        h = max(a.h, b.h)
        dx, dy = _gap(a, b)
        # En un móvil de pie dos botones se reparten todo el ancho: se mide con el lado largo.
        row = abs(_center(a)[1] - _center(b)[1]) < 1.1 * h and dx < 0.28 * max(self.size)
        column = dx < 1.5 * h and dy < 4.5 * h
        return (row or column) and h < 1.8 * min(a.h, b.h)

    @staticmethod
    def _amount_for(label: SeenText, numbers: list[SeenText], labels: list[SeenText]) -> SeenText | None:
        """Cantidad escrita junto a un rótulo: en el renglón de al lado o a su derecha."""
        a = label.box
        best, least = None, 1.3
        for n in numbers:
            b = n.box
            dx, dy = _gap(a, b)
            h = max(a.h, b.h)
            if abs(_center(a)[0] - _center(b)[0]) < 0.5 * max(a.w, b.w) + h and dy < 1.1 * h:
                far = max(0.0, dy) / h
            elif abs(_center(a)[1] - _center(b)[1]) < 0.5 * h and dx < 1.5 * h:
                far = max(0.0, dx) / h
            else:
                continue
            if far < least and all(o is label or _distance(o.box, b) >= _distance(a, b) for o in labels):
                best, least = n, far
        return best

    def _dimmed(self, labels: list[SeenText], found: dict[str, Button]) -> bool:
        """¿Están apagados? Muchas apps enseñan los botones siempre y solo los encienden en tu turno."""
        if self.profile.look:
            # Se sabe cómo son encendidos. Se apagan todos a la vez: con que uno siga igual, es el turno.
            now = np.array([look(self.img, b.box) for b in found.values()], np.float32)
            lit = np.array(list(self.profile.look.values()), np.float32)
            gap = np.abs(now[:, None] - lit[None]).reshape(len(now), len(lit), 2, 3).mean(3)
            return not bool(((gap[..., 0] < 32) & (gap[..., 1] < 40)).any())
        contrast, hues, tinted = [], [], 0
        for t in labels:
            colors = np.array(look(self.img, t.box), np.float32)
            ink, back = colors[:3], colors[3:]
            contrast.append(abs(float(ink.mean() - back.mean())) / 255)
            a, b = ink - ink.mean(), back - back.mean()
            strong, size = float(np.linalg.norm(a)), float(np.linalg.norm(b))
            if size < 25:
                continue
            hues.append(b / size)
            # Letra teñida del color de su propio botón: está a medio encender.
            tinted += strong > 45 and float(a @ b) / (strong * size) > 0.8
        varied = any(float(x @ y) < 0.5 for x in hues for y in hues)
        return max(contrast) < 0.2 or (varied and tinted >= max(2, 0.67 * len(hues)))

    # --- bote

    def _by_hero(self, box: Box) -> bool:
        """¿Está a la altura de las cartas propias, o por debajo? Entonces no es cosa del centro de la mesa."""
        if not self.own or _center(self.own)[1] < self.middle[1]:
            return False
        return _center(box)[1] > self.own.y and abs(_center(box)[0] - _center(self.own)[0]) < 0.25 * self.size[0]

    def _find_pot(self, texts: list[SeenText]) -> list[SeenText]:
        """Bote de la mesa. Devuelve los textos que no son del bote."""
        width, height = self.size
        view = self.view
        if self.profile.pot:
            box = self._area(self.profile.pot)
            view.regions["pot"] = [box]
            if seen := _first_amount(self._inside(self.profile.pot)):
                view.pot = seen[0]
            return [t for t in texts if _covered(t.box, box) < 0.5]
        numbers = [t for t in texts if pure_amount(t.text) is not None]
        pots: list[tuple[float, float, list[SeenText], bool]] = []
        bets: list[tuple[float, SeenText]] = []
        gone: list[SeenText] = []
        for t in texts:
            x, y = _center(t.box)
            dx, dy = abs(x - self.middle[0]), abs(y - self.middle[1])
            if dx > 0.34 * width or dy > 0.35 * height or self._by_hero(t.box):
                continue
            s = _plain(t.text)
            is_pot = bool(_POT.search(s)) and len(s) < 34
            if not is_pot and not _ROUND_BETS.match(s):
                continue
            used, seen = [t], _pot_amount(t) if is_pot else _first_amount([t])
            if seen is None:
                near = self._amount_for(t, numbers, [t])
                if near is None:
                    gone.append(t)
                    continue
                seen = _first_amount([near])
                used.append(near)
            if seen and is_pot:
                pots.append((math.hypot(dx, dy), seen[0], used, bool(_SIDE.search(s))))
            elif seen:
                bets.append((seen[0], t))
        if pots:
            main = min([p for p in pots if not p[3]] or pots, key=lambda p: p[0])
            gone += [t for p in pots for t in p[2]]
            total = main[1] + sum(p[1] for p in pots if p[3] and p is not main)
            for bet, t in bets:
                # «Total 120 · Apuestas 40»: lo de esta ronda va aparte y también está en juego.
                dx, dy = _gap(t.box, main[2][0].box)
                if dx < 0 and dy < 2 * t.box.h:
                    total += bet
                    gone.append(t)
            view.pot = total
            view.regions["pot"] = [_union([t.box for t in main[2]])]
        else:
            # Sin rótulo solo vale si hay una única cantidad junto a las comunes.
            close = []
            for t in numbers:
                x, y = _center(t.box)
                near = abs(x - self.middle[0]) < 0.1 * width and abs(y - self.middle[1]) < 0.16 * height
                if near and not self._by_hero(t.box):
                    close.append(t)
            if len(close) == 1:
                view.pot = pure_amount(close[0].text)
                view.regions["pot"] = [close[0].box]
                gone += close
        return [t for t in texts if t not in gone]

    # --- jugadores

    @staticmethod
    def _name_words(found: list[SeenText], box: Box) -> list[SeenText]:
        """Lo leído en la zona del nombre, sin el trozo de arriba de las fichas que asoma por debajo.

        La zona se lee con un poco de margen, y de «2.269» puede colarse la parte de arriba de las últimas
        cifras («69»), o por arriba el «10 %» de la mesa que enseña quién va ganando. Una cantidad que no va a
        la altura del centro de la zona no es parte del nombre.
        """
        middle = box.y + box.h / 2
        found = [
            t
            for t in found
            if not (pure_amount(t.text) is not None and abs(t.box.y + t.box.h / 2 - middle) > 0.15 * box.h)
        ]
        # Lo que asoma de las fichas no siempre se lee como cifras («10.054» salía «1O.oE4» y «5.880», «E 880»),
        # ni lo de arriba (el dorso de las cartas salía «X0»). El nombre es un solo renglón: el que va más
        # cerca del centro de la zona. Lo que no está a su altura se deja fuera.
        if len(found) < 2:
            return found
        names = [t for t in found if pure_amount(t.text) is None] or found
        line = min(names, key=lambda t: (abs(t.box.y + t.box.h / 2 - middle), -t.box.h))
        level = line.box.y + line.box.h / 2
        return [t for t in found if abs(t.box.y + t.box.h / 2 - level) <= 0.5 * line.box.h]

    @staticmethod
    def _badge(t: SeenText, plate: Box, line: float | None = None) -> bool:
        """El círculo con el nivel de cada jugador («23», «62»), pegado a una esquina de arriba de su placa.
        Casi siempre lo quita su color (`without_orange`), pero en una captura con menos calidad el dorado no
        llega y salían apuestas de 23 con la ciega grande a 1.000. Ninguna apuesta va justo en esa esquina.

        `line` es la altura (el centro) del nombre de esa placa: el círculo va más arriba, en la esquina, y una
        apuesta puesta al lado de la placa va a la altura del nombre. Sin mirarlo, la apuesta de 75 de KRISUNO,
        justo a la derecha del círculo, se tiraba como si fuera él.
        """
        digits = t.text.strip()
        if not digits.isdigit() or len(digits) > 3:
            return False
        if line is not None and _center(t.box)[1] > line - 0.35 * t.box.h:
            return False
        x, y = _center(t.box)
        side = min(abs(x - plate.x), abs(x - plate.x - plate.w))
        # La placa leída va justo por el nombre y las fichas: con un nombre corto («RMVie») queda más estrecha
        # que la de verdad y el círculo se ve algo más lejos de su esquina. Pero no mucho más: el círculo es del
        # tamaño de sus cifras. La apuesta de 200 de Diogo2675, encima y a la derecha de su placa, quedaba a
        # 1,4 anchos de cifra de la esquina y se tiraba; a 2,5 alturas ya no es el círculo.
        return abs(y - plate.y) <= t.box.h and side <= 1.5 * min(t.box.w, t.box.h)

    def _stack_in(self, inside: list[SeenText], box: Box, name: str | None = None) -> float | None:
        """Las fichas de una zona fija. La zona puede pillar también el nombre, y de «Anemona69» salía 69:
        primero lo que es solo una cantidad (la más cerca del centro de la zona), y nunca un texto con pinta de
        nombre."""
        middle = _center(box)
        numbers = sorted(
            (t for t in inside if pure_amount(t.text) is not None),
            key=lambda t: math.dist(_center(t.box), middle),
        )
        rest = [t for t in inside if not self._is_name(t) and (not name or t.text not in name)]
        return (_first_amount(numbers or rest) or (None,))[0]

    @staticmethod
    def _is_name(t: SeenText) -> bool:
        s = _plain(t.text)
        if sum(c.isalpha() for c in s) < 2 or len(s) > 22 or len(s.split()) > 3 or pure_amount(t.text) is not None:
            return False
        if _is_away(t.text) or _is_ui_label(t.text):
            return False
        # «1. Escalera» es una lista y «Ana · Sube a 20», el resumen de lo que va pasando.
        if re.match(r"\d+[.)]\s", t.text) or re.search(r"[·•|:;!?]", t.text):
            return False
        if _OUT.match(s) or _ALL.match(s) or read_label(t.text):
            return False
        for _, start, end, _ in reversed(find_amounts(t.text)):
            s = _plain(t.text[:start] + " " + t.text[end:])
        return not _NOT_NAMES.match(re.sub(r"\s*\d+$", "", s))

    def _plates(self, texts: list[SeenText]) -> tuple[list[_Plate], list[_Plate]]:
        """Parejas de nombre y fichas. Primero las que parecen de rivales y después todas las posibles.

        Los rivales de una mesa llevan todos la misma placa: o las fichas debajo del nombre o en su mismo
        renglón. Se busca de las dos maneras y gana la que casa a más jugadores.
        """
        names = [t for t in _join_pieces(texts) if self._is_name(t)]
        # Un dibujo suelto se lee a veces como una cifra, pero con dudas.
        numbers = [t for t in texts if pure_amount(t.text) is not None and t.score > (0.45 if len(t.text) > 1 else 0.8)]
        # Quien no enseña sus fichas puede tener en su lugar «Fold» o «All-in».
        states = [t for t in texts if _OUT.match(_plain(t.text)) or _ALL.match(_plain(t.text))]
        # Y si sus fichas solo se leen con dudas («4.577:»), mejor esas que quedarse sin placa: van al final.
        shaky = [t for t in texts if pure_amount(t.text) is not None and t not in numbers and len(t.text.strip()) > 2]
        styles = []
        for in_row in (False, True):
            plates = [p for t in texts if (p := self._split(t))] if in_row else []
            for others in (numbers, states, shaky):
                if others is not numbers and not plates:
                    break
                links = [(cost, n, a) for n in names for a in others if (cost := self._link(n.box, a.box, in_row))]
                used: list[SeenText] = [t for p in plates for t in (p.name, p.stack)]
                for _, n, a in sorted(links, key=lambda k: k[0]):
                    if n not in used and a not in used:
                        used += [n, a]
                        plates.append(_Plate(_union([n.box, a.box]), n, a))
            styles.append(plates)
        stacked, row = styles

        def counted(plates: list[_Plate]) -> int:
            return sum(pure_amount(p.stack.text) is not None for p in plates)

        best = row if counted(row) > counted(stacked) else stacked
        return best + self._same_height(names, best), stacked + row

    @staticmethod
    def _same_height(names: list[SeenText], plates: list[_Plate]) -> list[_Plate]:
        """Nombres a la altura de otros jugadores y con la misma letra: son placas cuyas fichas no se han leído."""
        out = []
        for n in names:
            if len(plates) < 2 or any(_covered(n.box, p.box) > 0.5 for p in plates):
                continue
            for p in plates:
                a, b = n.box, p.name.box
                if abs(_center(a)[1] - _center(b)[1]) < 0.3 * b.h and 0.8 < a.h / b.h < 1.25:
                    out.append(_Plate(n.box, n, SeenText("", n.box, 0.0)))
                    break
        return out

    @staticmethod
    def _link(name: Box, other: Box, in_row: bool) -> float | None:
        """Cómo de lejos están un nombre y lo que podría ser su cantidad; `None` si no van juntos."""
        h = max(name.h, other.h)
        dx, dy = _gap(name, other)
        apart = abs(_center(name)[1] - _center(other)[1])
        if h > 2.2 * min(name.h, other.h):
            return None
        if in_row:
            # En medio puede haber un dibujo de fichas.
            return 0.1 + max(0.0, dx) / h if apart < 0.4 * h and dx < 3.2 * h and other.x > name.x else None
        # Las fichas van debajo del nombre, nunca encima: lo de encima es el círculo del nivel («50» de Pavita1955
        # cuando sus fichas se leían con dudas).
        if dy < 0.75 * h and dx < 0.2 * h and apart > 0.5 * h and _center(other)[1] > _center(name)[1]:
            shift = min(abs(name.x - other.x), abs(_center(name)[0] - _center(other)[0]))
            return 0.1 + max(0.0, dy) / h + 0.15 * shift / h
        return None

    def _split(self, t: SeenText) -> _Plate | None:
        """«Felix 198»: nombre y fichas leídos de un tirón."""
        spans = find_amounts(t.text)
        if len(spans) != 1 or spans[0][0] is None or spans[0][1] < 2 or t.text[spans[0][2] :].strip():
            return None
        start = spans[0][1]
        name = re.sub(r"(?:\s+\W*\w?\W*)+$", "", t.text[:start])
        if not t.text[start - 1].isspace() and not re.search(r"[A-Za-zÀ-ÿ]{3}\W?$", name):
            return None  # «2V.J4»: es la descripción de una mano
        cut = round(t.box.w * start / len(t.text))
        left = SeenText(name, Box(t.box.x, t.box.y, cut, t.box.h), t.score)
        if not self._is_name(left) or _SMALL_WORDS.search(_plain(name)) or _POT.search(_plain(name)):
            return None
        return _Plate(
            t.box, left, SeenText(t.text[start:], Box(t.box.x + cut, t.box.y, t.box.w - cut, t.box.h), t.score)
        )

    def _own_plate(self, plates: list[_Plate], candidates: list[_Plate]) -> _Plate | None:
        """El sitio propio es el que está pegado a las cartas propias."""
        width, height = self.size
        if own := self.own:
            close = [p for p in candidates if _distance(p.box, own) < 0.9 * own.h]
            return min(close, key=lambda p: (not _ME.search(_plain(p.name.text)), _distance(p.box, own)), default=None)
        low = [p for p in plates if _center(p.box)[1] > 0.6 * height and abs(_center(p.box)[0] / width - 0.5) < 0.2]
        return max(low, key=lambda p: _center(p.box)[1], default=None)

    def _deal(self, others: list[SeenCard], places: dict[int, Box], out: set[int]) -> tuple[dict[int, Box], list[Box]]:
        """De quién es cada mano de los rivales (la placa más cercana) y las que se quedan sin dueño.

        `out`: los que llevan escrito que se han retirado.
        """
        # Cada rival tiene dos cartas: una fila más larga son huecos de la mesa o un mazo.
        rows = [r for r in self._rows([c for c in others if not self._beside_board(c)]) if len(r) <= 2]
        hands = [_union([c.box for c in r]) for r in rows]
        single = [len(r) == 1 for r in rows]
        # Primero las parejas: un adorno que parece un dorso no le quita el sitio a una mano de verdad.
        near = sorted((single[k], _distance(b, h), k, i) for k, h in enumerate(hands) for i, b in places.items())
        holders: dict[int, Box] = {}
        owned = set()
        for alone, far, k, i in near:
            if k not in owned and i not in holders and far < 1.1 * hands[k].h and not (alone and i in out):
                holders[i] = hands[k]
                owned.add(k)
        lonely = []
        for k, hand in enumerate(hands):
            # Un dorso suelto y lejos de todos, cuando los demás tienen dos, también es un adorno.
            if k in owned or (single[k] and not all(single)):
                continue
            if not self.own or _distance(hand, self.own) > 0.3 * self.own.h:
                lonely.append(hand)
        return holders, lonely

    def _rescue_names(self, texts: list[SeenText]) -> list[SeenText]:
        """Fichas sin nombre encima: el nombre (gris y fino) a veces no sale en la lectura de toda la pantalla y el
        jugador desaparecía con sus 150 apostados («CAMALEON838 5.015»). Se mira de cerca justo encima de ellas."""
        names = [t for t in texts if self._is_name(t)]
        found: list[SeenText] = []
        lonely = [
            t
            for t in texts
            if (v := pure_amount(t.text)) is not None
            and v >= 100
            and t.score > 0.45
            and not any(self._link(n.box, t.box, False) or self._link(n.box, t.box, True) for n in names)
        ]
        # Primero las que parecen fichas (las más grandes); las apuestas sueltas del centro, después.
        lonely.sort(key=lambda t: -(pure_amount(t.text) or 0))
        for t in lonely[:6]:
            b = t.box
            # Dos recortes: el texto gris sale en uno y no en el otro según por dónde se corte.
            # El primero, justo el renglón del nombre: con más alrededor, el detector a veces no lo ve.
            for left, wide, top, tall in ((0.8, 2.6, 1.2, 1.05), (1.2, 3.4, 1.9, 1.85)):
                above = Box(
                    round(b.x - left * b.w), round(b.y - top * b.h), round(wide * b.w), round(tall * b.h)
                )
                names_here = [
                    n for n in self._read_area(above) if self._is_name(n) and self._link(n.box, b, False)
                ]
                if names_here:
                    if all(n.text != m.text for n in names_here for m in texts + found):
                        found.append(max(names_here, key=lambda n: n.score))
                    break
        return texts + found if found else texts

    def _find_players(self, texts: list[SeenText], others: list[SeenCard]) -> None:
        view, own = self.view, self.own
        texts = self._rescue_names(texts)
        plates, candidates = self._plates(texts)
        mine = self._own_plate(plates, candidates)
        rivals = [p for p in plates if p is not mine and self._alike(p, mine) and not (mine and _touch(p, mine))]
        hero = [b for b in (own, mine.box if mine else None) if b]
        used = [p.box for p in rivals] + ([mine.box] if mine else [])
        rest = [t for t in texts if _plain(t.text) in _DEALER or all(_covered(t.box, b) < 0.8 for b in used)]
        places = {i: p.box for i, p in enumerate(rivals)}
        out = self._said_out(rest, places, hero) | {i for i, p in enumerate(rivals) if p.folded}
        holders, lonely = self._deal(others, places, out)
        seats = []
        for i, p in enumerate(rivals):
            known = holders or lonely or i in out
            seat = Seat(p.box, _clean_name(p.name.text), p.chips, in_hand=(i in holders) if known else None)
            if p.chips == 0 and i not in holders:
                # Fichas a 0 sin cartas a la vista: all-in si encima hay cartas boca abajo; si no, no juega.
                self._look_at_plate(seat)
                if not seat.in_hand:
                    continue
            seat.regions = {"name": p.name.box, "stack": p.stack.box}
            if p.stack.score <= 0.45 and pure_amount(p.stack.text) is not None:
                self.unsure_stacks.append(f"Las fichas de {seat.name} se leen con dudas ({p.stack.text}).")
            if p.stack.box.x <= 2 or p.stack.box.x + p.stack.box.w >= self.size[0] - 2:
                # Cortadas en el borde de la zona capturada («4.90» salía 4,9): no se dan por buenas.
                seat.stack = None
                self.unsure_stacks.append(
                    f"Las fichas de {seat.name} quedan cortadas en el borde: amplía un poco la zona de la pantalla."
                )
            self._name_line[id(seat)] = _center(p.name.box)[1]
            if i in holders:
                seat.regions["cards"] = holders[i]
            seats.append(seat)
        # Una mano sin placa cerca es de un rival del que no se lee ni el nombre. Si los demás enseñan su
        # nombre, no: serán las cartas de alguien separadas de su placa por un rótulo («Salió de la mesa»).
        if not any(s.name for s in seats):
            seats += [Seat(hand, in_hand=True, regions={"cards": hand}) for hand in lonely]
        seats = [seats[i] for i in _one_per_place(seats)]
        for seat in seats:
            if seat.name is not None:
                self._look_at_plate(seat)
        _mark_away_seats(seats, texts)
        if mine:
            view.hero_stack = mine.chips
            view.regions["hero_stack"] = [mine.stack.box]
        self._bets(rest, seats, hero, mine)
        self._dealer(rest, seats, hero)
        view.seats = self._clockwise(seats, own or (mine.box if mine else None))
        self._dealer_from_blind(texts, hero)

    def _known_players(self, texts: list[SeenText], others: list[SeenCard]) -> None:
        """Rivales de un perfil: cada dato está siempre en el mismo sitio. Lo que no tenga sitio, se busca."""
        view, profile = self.view, self.profile
        seats: list[Seat] = []
        fixed: list[SeatRegions] = []
        away: list[SeenText] = []
        for seat_index, regions in enumerate(profile.seats):
            areas = {f: self._area(r) for f, r in vars(regions).items() if r}
            if not areas:
                continue
            plate = [areas[f] for f in ("name", "stack") if f in areas]
            seat = Seat(_union(plate or list(areas.values())), regions={k: areas[k] for k in areas if k != "dealer"})
            if regions.name:
                raw_name = self._inside(regions.name)
                # No reutilizar como jugador una región de un perfil antiguo que cubra «Casino».
                if any(_is_ui_label(t.text) for t in raw_name):
                    continue
                words = _join_pieces(self._name_words(raw_name, areas["name"]))
                if any(_is_away(t.text) for t in words):
                    # El cartel indica que el jugador de la placa de debajo abandona la mesa para las manos
                    # siguientes. Si la zona solo tenía el cartel, este asiento no es de nadie.
                    away += [t for t in words if _is_away(t.text)]
                    seat.left_table = True
                    words = [t for t in words if not _is_away(t.text)]
                if words:
                    candidate = _clean_name(" ".join(t.text for t in words))
                    name_box = _union([t.box for t in words])
                    if self._is_name(SeenText(candidate, name_box, min(t.score for t in words))):
                        seat.name = candidate
                        self._name_line[id(seat)] = _center(name_box)[1]
            if regions.stack:
                inside = self._inside(regions.stack)
                seat.stack = self._stack_in(inside, areas["stack"], seat.name)

                if any(_OUT.match(_plain(t.text)) for t in inside):
                    seat.in_hand = False
                elif seat.stack is None and any(_ALL.match(_plain(t.text)) for t in inside):
                    seat.stack = 0.0
            if regions.bet:
                line = self._name_line.get(id(seat))
                found = [t for t in self._inside(regions.bet) if not self._badge(t, seat.box, line)]
                seat.bet = self._bet(found, areas["bet"], f"la apuesta de {seat.name or 'un rival'}")
            if regions.cards and seat.in_hand is None:
                seat.in_hand = self._card(self.img, areas["cards"]) is not None
            if regions.dealer and self._marked(regions.dealer):
                seat.dealer = True
                seat.regions["dealer"] = areas["dealer"]
            state_region = regions.away or away_region(regions.name)
            if state_region:
                state_texts = self._inside(state_region)
                banners = [
                    t for t in state_texts
                    if _is_away(t.text) and _away_score(t, seat.box) is not None
                ]
                if banners:
                    seat.left_table = True
                    banner_box = _union([t.box for t in banners])
                    seat.regions["away"] = banner_box
                    if regions.away is None:
                        view.learned[f"seats.{seat_index}.away"] = Profile.to_region(banner_box, self.size, 0.1)
            seats.append(seat)
            fixed.append(regions)

        lacking = {i: s.box for i, (s, r) in enumerate(zip(seats, fixed)) if not r.cards and s.in_hand is None}
        if lacking and self.regional:
            self._guess_cards(seats, fixed, lacking)
        elif lacking:
            taken = [self._area(r.cards) for r in fixed if r.cards]
            free = [c for c in others if all(_covered(c.box, b) < 0.5 for b in taken)]
            out = self._said_out(texts, lacking, [self.own] if self.own else [])
            holders = self._deal(free, lacking, out)[0]
            for i in lacking:
                if i in holders:
                    seats[i].regions["cards"] = holders[i]
                if i in out or holders or any(s.in_hand for s in seats):
                    seats[i].in_hand = i in holders
        for seat in seats:
            self._look_at_plate(seat)
        # Lo que no tiene ni nombre, ni fichas, ni cartas es una silla vacía. Si los demás enseñan su nombre,
        # un asiento sin nombre tampoco es un jugador (se leería un trozo de mesa como si lo fuera).
        named = any(s.name for s in seats)
        kept = [
            (s, r)
            for s, r in zip(seats, fixed)
            if (s.name is not None or s.stack is not None or s.in_hand) and (s.name is not None or not named)
        ]
        seats, fixed = [s for s, _ in kept], [r for _, r in kept]
        if self.regional:
            for seat in self._newcomers(seats):
                seats.append(seat)
                fixed.append(SeatRegions())
        # Dos zonas aprendidas una encima de la otra (un cartel sobre la placa) son un solo jugador.
        keep = _one_per_place(seats)
        seats, fixed = [seats[i] for i in keep], [fixed[i] for i in keep]
        # El aviso leído en la zona de un nombre es del jugador de la placa de debajo. Afecta a la mano
        # siguiente: no equivale a retirarse de la actual.
        _mark_away_seats(seats, away)

        mine = None if profile.hero_stack else self._own_plate(*self._plates(texts))
        if mine:
            view.hero_stack = mine.chips
            view.regions["hero_stack"] = [mine.stack.box]
        stack = (
            view.regions["hero_stack"][0] if mine else self._area(profile.hero_stack) if profile.hero_stack else None
        )
        hero = [b for b in (self.own, stack) if b]
        if self.regional:
            self._missing_bets(seats, fixed, hero)
            self._regional_dealer(seats, fixed, hero)
            # En el orden en que corre el turno, no en el que se aprendieron (los que se sientan después van
            # al final de la lista del perfil y desordenaban la mesa).
            view.seats = self._clockwise(seats, stack or self.own)
            return
        used = [*hero, *(b for s in seats for b in s.regions.values())]
        rest = [t for t in texts if _plain(t.text) in _DEALER or all(_covered(t.box, b) < 0.6 for b in used)]
        self._bets(rest, seats, hero, mine)
        places = [profile.hero_dealer, *(r.dealer for r in fixed)]
        if not any(s.dealer for s in seats) and not all(places):
            self._dealer(rest, seats, hero)
        view.seats = self._clockwise(seats, stack or self.own)

    def _newcomers(self, seats: list[Seat]) -> list[Seat]:
        """Jugadores que no están en la mesa aprendida (se sentaron después). Se buscan en toda la imagen como
        mucho una vez por mano y nunca en tu turno; los que salgan se apuntan para el perfil."""
        view, hand = self.view, tuple(self.view.hole)
        if len(hand) != 2 or view.my_turn or self.reader.plates_seen == hand:
            return []
        self.reader.plates_seen = hand
        with clock.phase("buscar_jugadores"):
            texts = self.reader.without_panel(without_orange(self.img, self.reader.texts.find(self.img)))
        mine = [self._area(self.profile.hero_stack)] if self.profile.hero_stack else []
        taken = [b for s in seats for b in s.regions.values()] + mine + [s.box for s in seats]
        out = []
        for plate in self._plates(texts)[0]:
            if plate.chips is None or any(_covered(plate.box, b) > 0.3 or _covered(b, plate.box) > 0.3 for b in taken):
                continue
            seat = Seat(
                plate.box,
                _clean_name(plate.name.text),
                plate.chips,
                regions={"name": plate.name.box, "stack": plate.stack.box},
            )
            self._look_at_plate(seat)
            k = len(out)
            view.learned[f"newseat.{k}.name"] = self.profile.to_region(plate.name.box, self.size, 0.3)
            view.learned[f"newseat.{k}.stack"] = self.profile.to_region(plate.stack.box, self.size, 0.4)
            taken.append(plate.box)
            out.append(seat)
        return out

    def _look_at_plate(self, seat: Seat) -> None:
        """Lo que se ve alrededor de la placa sin leer nada: dos cartas claras boca abajo encima (sigue en la
        mano; si se ha retirado se ve su avatar) y la barra verde del tiempo debajo (le toca)."""
        b = seat.box
        if b.w <= 0 or b.h <= 0 or seat.box is seat.regions.get("cards"):
            return
        if seat.bet > 0:
            # Con una apuesta delante sigue en la mano aunque no se vean cartas (all-in incluido). Con 0 fichas
            # y nada delante puede estar esperando a recomprar: eso lo dicen sus cartas o su avatar.
            seat.in_hand = True
        above = Box(b.x, round(b.y - 1.3 * b.h), b.w, round(1.05 * b.h))
        light = _share(self.img, above, _light)
        if light is not None and light > 0.3:
            self.reader.light_backs = True
        thumb = _thumb(self.img, above)
        looks = self.reader.back_looks
        like = min((float(np.abs(thumb - t).mean()) for t in looks), default=None) if thumb is not None else None
        cards = seat.regions.get("cards")
        if (
            seat.in_hand
            and cards
            and _covered(cards, above) > 0.5
            and thumb is not None
            and (like is None or like > 0.04)
        ):
            # El detector ha visto sus cartas: así es el dorso en esta mesa (sea del color que sea).
            looks.append(thumb)
            del looks[:-6]
        if (light is not None and light > 0.3) or (like is not None and like < 0.07):
            seat.in_hand = True
        elif seat.in_hand:
            pass
        elif (like is not None and like > 0.2) or (light is not None and light < 0.08 and self.reader.light_backs):
            # Encima de la placa no hay un dorso: se ve su avatar (se ha retirado o espera a recomprar).
            seat.in_hand = False
        seat.acting = _has_bar(self.img, Box(round(b.x - 0.2 * b.w), b.y + b.h, round(1.4 * b.w), round(0.8 * b.h)))

    def _guess_cards(self, seats: list[Seat], fixed: list[SeatRegions], lacking: dict[int, Box]) -> None:
        """Con la mesa calibrada, las cartas de quien no tiene sitio para ellas se miran donde las tienen los
        demás respecto a su placa. Si salen, ese sitio se apunta para el perfil."""
        shifts = []
        for seat, regions in zip(seats, fixed):
            if regions.cards:
                c, b = self._area(regions.cards), seat.box
                shifts.append(((c.x - b.x) / b.h, (c.y - b.y) / b.h, c.w / b.h, c.h / b.h))
        if not shifts:
            return
        dx, dy, w, h = (float(np.median(v)) for v in zip(*shifts))
        width, height = self.size
        for i in lacking:
            b = seats[i].box
            box = Box(round(b.x + dx * b.h), round(b.y + dy * b.h), round(w * b.h), round(h * b.h))
            if box.x < 0 or box.y < 0 or box.x + box.w > width or box.y + box.h > height:
                continue
            seats[i].in_hand = self._card(self.img, box) is not None
            if seats[i].in_hand:
                seats[i].regions["cards"] = box
                if (k := self._profile_index(fixed[i])) is not None:
                    self.view.learned[f"seats.{k}.cards"] = self.profile.to_region(box, self.size)

    def _bet(self, texts: list[SeenText], box: Box, what: str) -> float:
        """Apuesta de una región fija: la cantidad sola que mejor cae dentro, comprobada leyéndola otra vez.

        Una cifra mal leída rara vez sale igual de las tres maneras. Si no hay mayoría, se avisa: mejor
        dudar que apuntarle a alguien una apuesta que no ha hecho.
        """
        amounts = [(t, v) for t in texts if (v := pure_amount(t.text)) is not None and v > 0]
        if not amounts:
            # «Apuesta 40»: si no hay ninguna cantidad sola, vale la primera que se lea.
            return (_first_amount(texts) or (0.0,))[0]
        t, value = max(amounts, key=lambda a: _covered(a[0].box, box))
        if not self.regional:
            return value
        b, d = t.box, max(1, round(0.08 * t.box.h))
        width, height = self.size
        wide = (max(0, b.x - d), max(0, b.y - d), min(width, b.x + b.w + d), min(height, b.y + b.h + d))
        again = self.reader.texts.recognize(self.img, [wide])
        again += self.reader.texts.recognize(self.img, [(b.x, b.y, b.x + b.w, b.y + b.h)], 1.25)
        votes = [value, *(pure_amount(s) for s, _ in again)]
        best = max(set(votes), key=votes.count)
        if best is None or votes.count(best) < 2:
            self.unsure_bets.append(f"No leo bien {what} ({t.text}).")
            return value
        return best

    def _known_hero(self) -> None:
        """Lo propio que tenga sitio fijo en el perfil manda sobre lo que se haya encontrado."""
        view, profile = self.view, self.profile
        if profile.hero_stack:
            view.regions["hero_stack"] = [self._area(profile.hero_stack)]
            # Igual que en los rivales: de «Gutinter12» (leído «GutinterT2») salía 2 y la página ponía «Tú 12».
            view.hero_stack = self._stack_in(self._inside(profile.hero_stack), self._area(profile.hero_stack))
        if profile.hero_bet:
            view.regions["hero_bet"] = [self._area(profile.hero_bet)]
            view.hero_bet = self._bet(self._inside(profile.hero_bet), self._area(profile.hero_bet), "tu apuesta")
        if profile.hero_dealer:
            view.regions["hero_dealer"] = [self._area(profile.hero_dealer)]
            view.hero_dealer = self._marked(profile.hero_dealer) or (self.regional and view.hero_dealer)

    def _beside_board(self, back: SeenCard) -> bool:
        """Una carta boca abajo en la fila de las comunes no es de nadie."""
        return any(
            abs(_center(back.box)[1] - _center(c.box)[1]) < 0.25 * c.box.h and _gap(back.box, c.box)[0] < c.box.h
            for c in self.board
        )

    @staticmethod
    def _alike(plate: _Plate, mine: _Plate | None) -> bool:
        """Las placas de una mesa se parecen entre sí: así no se cuela una línea del chat."""
        return mine is None or 0.55 < plate.stack.box.h / mine.stack.box.h < 1.8

    @staticmethod
    def _nearest(box: Box, areas: list[list[Box]], hero: list[Box], limit: float) -> int | None:
        """Índice del sitio más cercano, -1 si es el propio y `None` si no hay ninguno claro."""
        far = [(min(_distance(box, b) for b in area), i) for i, area in enumerate(areas)]
        if hero:
            far.append((min(_distance(box, b) for b in hero), -1))
        far.sort()
        if not far or far[0][0] > limit:
            return None
        if len(far) > 1 and far[1][0] < 1.25 * far[0][0] + 2:
            return None
        return far[0][1]

    @staticmethod
    def _areas(seats: list[Seat]) -> list[list[Box]]:
        """Lo que ocupa cada rival: su placa y sus cartas."""
        return [[s.box, *(b for k, b in s.regions.items() if k == "cards")] for s in seats]

    def _said_out(self, texts: list[SeenText], places: dict[int, Box], hero: list[Box]) -> set[int]:
        """Rivales con un «Fold» al lado: ya no juegan esta mano."""
        out = set()
        for t in texts:
            if _OUT.match(_plain(t.text)):
                k = self._nearest(t.box, [[b] for b in places.values()], hero, 2.5 * t.box.h)
                if k is not None and k >= 0:
                    out.add(list(places)[k])
        return out

    def _bets(self, texts: list[SeenText], seats: list[Seat], hero: list[Box], mine: _Plate | None) -> None:
        """Cantidades sueltas delante de cada jugador."""
        areas = self._areas(seats)
        for t in texts:
            value = pure_amount(t.text)
            if value is None or value <= 0 or (mine and not 0.5 < t.box.h / mine.stack.box.h < 2):
                continue
            if t.score < (0.45 if len(t.text.strip()) > 1 else 0.8):
                continue  # un trozo de un dibujo (un avatar) se lee a veces como una cifra, pero con dudas
            i = self._nearest(t.box, areas, hero, 0.10 * self.size[0])
            # Lo apostado se pone hacia el centro; lo que queda más afuera es otra cosa (la casilla de apostar).
            if i is None or not self._inwards(t.box, areas[i] if i >= 0 else hero):
                continue
            if i >= 0 and self._badge(t, seats[i].box, self._name_line.get(id(seats[i]))):
                continue
            if i < 0 and not self.view.hero_bet:
                self.view.hero_bet = value
                self.view.regions["hero_bet"] = [t.box]
            elif i >= 0 and "bet" not in seats[i].regions:
                seats[i].bet = value
                seats[i].regions["bet"] = t.box

    def _missing_bets(self, seats: list[Seat], fixed: list[SeatRegions], hero: list[Box]) -> None:
        """Con la mesa calibrada, la apuesta de quien no tiene sitio para ella se busca solo a su alrededor."""
        who = [i for i, r in enumerate(fixed) if not r.bet]
        places = [_union(self._areas(seats)[i]) for i in who]
        if not self.profile.hero_bet and hero:
            places.append(_union(hero))
        if not places:
            return
        found: list[SeenText] = []
        for box in places:
            found += [t for t in self._read_area(_grow(box, box.h, 0.6 * box.h)) if t not in found]
        used = [*hero, *(b for s in seats for b in s.regions.values())]
        self._bets([t for t in found if all(_covered(t.box, b) < 0.6 for b in used)], seats, hero, None)

    def _regional_dealer(self, seats: list[Seat], fixed: list[SeatRegions], hero: list[Box]) -> None:
        """Botón de repartidor con la mesa calibrada, sin mirar toda la imagen en cada lectura.

        No se mueve en toda la mano: si no está en ningún sitio aprendido, se busca en toda la imagen como
        mucho dos veces por mano, y nunca en tu turno (el seguidor lo deduce de las ciegas). Donde aparezca, se
        apunta para el perfil y la próxima vez basta con mirar ahí.
        """
        view, profile = self.view, self.profile
        if any(s.dealer for s in seats) or (profile.hero_dealer and self._marked(profile.hero_dealer)):
            return
        hand = tuple(view.hole)
        if len(hand) != 2 or (profile.hero_dealer and all(r.dealer for r in fixed)):
            return
        memo = self.reader.dealer_seen
        fresh = memo is None or memo[0] != hand
        if fresh or (memo[1] is None and memo[2] < 2):
            # Si no se vio, se prueba una vez más: puede que aún estuviera llegando a su sitio.
            if view.my_turn:
                return
            tries = 1 if fresh else memo[2] + 1
            memo = self.reader.dealer_seen = (hand, self._dealer([], seats, hero), tries)
        box = memo[1]
        i = None if box is None else self._nearest(box, self._areas(seats), hero, 0.12 * self.size[0])
        if i is None:
            return
        if i < 0:
            view.hero_dealer = True
            view.regions["hero_dealer"] = [box]
            if not profile.hero_dealer:
                view.learned["hero_dealer"] = profile.to_region(box, self.size, 0.2)
            return
        seats[i].dealer = True
        seats[i].regions["dealer"] = box
        # Quien se sentó después de calibrar todavía no está en el perfil: su sitio se aprende con sus datos.
        # Buscarlo a la fuerza paraba Farol entero (StopIteration) cuando era él quien repartía.
        if not fixed[i].dealer and (k := self._profile_index(fixed[i])) is not None:
            view.learned[f"seats.{k}.dealer"] = profile.to_region(box, self.size, 0.2)

    def _profile_index(self, regions: SeatRegions) -> int | None:
        """Qué asiento del perfil es este; `None` si no está en él (alguien que se sentó después)."""
        return next((k for k, r in enumerate(self.profile.seats) if r is regions), None)

    def _inwards(self, box: Box, area: list[Box]) -> bool:
        """¿Está más cerca del centro de la mesa que el jugador al que pertenece?"""

        def far(b: Box) -> float:
            return math.dist(_center(b), self.middle)

        return far(box) < min(far(b) for b in area) + 0.25 * box.h

    def _dealer(self, texts: list[SeenText], seats: list[Seat], hero: list[Box]) -> Box | None:
        """Botón de repartidor. Redondeles hay muchos: el bueno suele llevar una D o la palabra entera."""
        discs, areas = self._everywhere[1], self._areas(seats)
        marks = [SeenCard("D", t.box, 0.9 * t.score) for t in texts if _plain(t.text) in _DEALER]
        inside = [_grow(d.box, -0.16 * d.box.w, -0.16 * d.box.h) for d in discs]
        said = self.reader.texts.recognize(self.img, [(b.x, b.y, b.x + b.w, b.y + b.h) for b in inside])
        for d, (text, _) in zip(discs, said):
            marks.append(SeenCard("D", d.box, 0.95 if _plain(text) in _DEALER else 0.6 * d.score))
        for d in sorted(marks, key=lambda d: -d.score):
            if d.score < 0.5:
                return None
            i = self._nearest(d.box, areas, hero, 0.12 * self.size[0])
            if i is None:
                continue
            if i < 0:
                self.view.hero_dealer = True
                self.view.regions["hero_dealer"] = [d.box]
            else:
                seats[i].dealer = True
                seats[i].regions["dealer"] = d.box
            return d.box
        return None

    def _dealer_from_blind(self, texts: list[SeenText], hero: list[Box]) -> None:
        """Sin botón a la vista, reparte el que va justo antes de la ciega pequeña."""
        view = self.view
        if view.hero_dealer or any(s.dealer for s in view.seats) or len(view.seats) < 2:
            return
        for t in texts:
            if _SMALL_BLIND.match(_plain(t.text)):
                i = self._nearest(t.box, [[s.box, *s.regions.values()] for s in view.seats], hero, 0.12 * self.size[0])
                if i == 0:
                    view.hero_dealer = True
                elif i is not None:
                    view.seats[i - 1 if i > 0 else -1].dealer = True
                return

    def _clockwise(self, seats: list[Seat], hero: Box | None) -> list[Seat]:
        """Ordena los rivales como corre el turno: del de la izquierda del héroe en adelante."""
        boxes = [s.box for s in seats] + ([hero] if hero else [])
        cx, cy = _center(_union(boxes)) if len(boxes) > 2 else self.middle
        if len(self.profile.board) == 5:
            # Con la mesa calibrada, el centro es el de las comunes: no se tuerce si hay sillas vacías a un lado.
            cx, cy = _center(_union([self._area(r) for r in self.profile.board]))

        def angle(b: Box) -> float:
            x, y = _center(b)
            return math.atan2(y - cy, x - cx)

        start = angle(hero) if hero else math.pi / 2
        return sorted(seats, key=lambda s: (angle(s.box) - start) % (2 * math.pi))

    # --- cuentas finales

    def _to_call(self) -> float | None:
        view, buttons = self.view, self.view.buttons
        if not view.my_turn:
            return None
        if "check" in buttons and "call" not in buttons:
            return 0.0
        if "call" in buttons and buttons["call"].amount is not None:
            return buttons["call"].amount
        most = max((s.bet for s in view.seats), default=0.0)
        if most > 0:
            return max(0.0, most - view.hero_bet)
        if "check" in buttons:
            return 0.0
        if "allin" in buttons and "call" not in buttons:
            return buttons["allin"].amount or view.hero_stack
        return None

    def _judge(self, buttons: _Buttons) -> None:
        """Pone la confianza y cuenta, en español, lo que no se ha visto bien."""
        view, seen = self.view, [*self.hole, *self.board]
        scores = [c.score for c in seen]
        say = view.problems.append
        if len(self.hole) < 2:
            scores.append(0.2 if self.hole else 0.0)
            say("Solo veo una de tus cartas." if self.hole else "No veo tus dos cartas.")
        for c in seen:
            if c.score < 0.8:
                say(f"No estoy seguro de la carta {_pretty(c.code)} ({c.score:.0%}).")
        codes = view.hole + view.board
        if len(set(codes)) < len(codes):
            scores.append(0.1)
            say("Veo dos veces la misma carta: alguna está mal leída.")
        if self.torn or len(self.board) not in (0, 3, 4, 5):
            scores.append(0.2)
            say("Las cartas comunes están a medio salir o falta alguna por leer.")
        if view.my_turn:
            scores.append(buttons.score)
            if buttons.score < 0.8:
                say("No leo bien los botones.")
            if view.to_call is None:
                scores.append(0.3)
                say("No sé cuánto cuesta igualar.")
        elif buttons.waiting:
            say("Hay botones, pero todavía no es tu turno.")
        for note in self.unsure_bets:
            scores.append(0.5)
            say(note)
        for note in self.unsure_stacks:
            say(note)
        if view.pot is None:
            say("No encuentro el bote.")
        if view.hero_stack is None:
            say("No veo cuántas fichas tienes.")
        if not view.seats:
            say("No distingo a los rivales.")
        elif missing := sum(s.stack is None for s in view.seats):
            say(f"No veo las fichas de {missing} de tus rivales.")
        if view.seats and not view.hero_dealer and not any(s.dealer for s in view.seats):
            say("No veo quién reparte.")
        view.confidence = round(float(min(scores, default=0.0)), 3)


def look(img: np.ndarray, box: Box) -> list[int]:
    """Color de la letra y del fondo de un rótulo (r, g, b, r, g, b)."""
    # Solo la franja central: en los bordes de la caja puede asomar lo que hay detrás del botón.
    dx, dy = min(round(0.3 * box.h), box.w // 4), round(0.22 * box.h)
    x0, y0 = max(0, box.x + dx), max(0, box.y + dy)
    p = img[y0 : box.y + box.h - dy, x0 : box.x + box.w - dx].reshape(-1, 3).astype(np.float32)
    if not len(p):
        return [0] * 6
    back = np.median(p, 0)
    far = np.abs(p - back).sum(1)
    ink = p[far >= np.quantile(far, 0.94)].mean(0)
    return [round(float(v)) for v in (*ink, *back)]


_SUIT_SIGNS = {"s": "♠", "h": "♥", "d": "♦", "c": "♣"}


def _pretty(code: str) -> str:
    return code[0].replace("T", "10") + _SUIT_SIGNS.get(code[1], code[1])


@lru_cache(maxsize=1)
def _default() -> TableReader:
    return TableReader()


def interpret(img: np.ndarray, profile: Profile | None = None) -> TableView:
    """Lee una mesa entera. Para muchas capturas seguidas conviene guardar un `TableReader`."""
    return _default().interpret(img, profile)
