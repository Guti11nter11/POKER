"""Lee los textos de la mesa: cantidades, nombres y botones.

Usa los modelos pequeños de PP-OCRv6 (PaddleOCR, licencia Apache 2.0) directamente sobre onnxruntime.
Todo va dentro del paquete: no se descarga nada ni hace falta conexión.
"""

from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import dataclass
from functools import cached_property, lru_cache
from itertools import pairwise

import numpy as np
from PIL import Image

from .models import open_model
from .types import Box, SeenText

# --- cantidades -----------------------------------------------------------------------------------

_SPACES = str.maketrans(
    {"\u00a0": " ", "\u2009": " ", "\u202f": " ", "\t": " ", "\n": " ", "’": "'", "`": "'", "´": "'"}
)
_LOOKALIKE = str.maketrans("OoQlI|", "000111")

#: Letras que el lector confunde con cifras. Solo cuentan pegadas a una cifra de verdad.
_AFTER_DIGIT = re.compile(
    r"(?<=\d)([.,]?)([OoQlI]+|[OoQlI|]+(?=\d))(?=$|[\s.,'%€$£¢)\]:;/+-]|\d|[kKmM](?![a-z])|BB|bb|CG)"
)
_BEFORE_DIGIT = re.compile(r"(?<![^\s$€£¥(\[:+|-])([OoQlI]+)(?=[.,]?\d)")
_AFTER_CURRENCY = re.compile(r"(?<=[$€£])\s?([OoQlI]+)(?=$|[\s.,])")
_INSIDE = [
    (re.compile(r"(?<=\d)S(?=[\d.,])"), "5"),
    (re.compile(r"(?<=\d)B(?=\d\d|\d[.,]\d)"), "8"),
    (re.compile(r"(?<=\d)Z(?=\d)"), "2"),
]

#: Cifras unidas por puntos, comas o apóstrofos, o por un espacio si detrás van exactamente tres.
_NUMBER = re.compile(r"[.,]?\d+(?:(?:[.,']|[.,'] (?=\d{3}(?!\d)|\d\d$)| (?=\d{3}(?!\d)))\d+)*")
_SCALE = re.compile(r"\s?(KK|kk|[kKmMB](?![A-Za-z0-9])|mil(?:es)?\b|mill(?:\.|ones|ón)?(?![a-z]))")
_FACTOR = {"KK": 1e6, "K": 1e3, "M": 1e6, "B": 1e9, "MIL": 1e3, "MILES": 1e3}
#: Una cantidad que empieza por un grupo entero de tres cifras: puede que le falte el principio («002»).
_FULL_GROUP = re.compile(r"\d{3}(?:[.,]\d{3})*(?:,\d{1,2})?")
#: Lo que se le puede haber caído delante: de una a tres cifras con su punto o coma («1.», «12,»).
_CUT_FRONT = re.compile(r"[1-9]\d{0,2}[.,]")
#: Lo que puede ir pegado a un número sin que deje de ser una cantidad.
_UNIT = re.compile(
    r"\s?(BB|bb|B8|CG|cg|SB|sb|chips?|fichas?|pts|puntos|eur(?:os)?|usd|[€$£¥¢cS])(?![A-Za-zÀ-ÿ])", re.IGNORECASE
)
#: Siglas de una moneda inventada o poco común: «200 GP», «50 FT».
_CODE = re.compile(
    r"\s?(?!(?:AM|PM|MIN|SEG|SEC|VS|DE|OF|TO|UP|ALL|POT|BOTE|BET|CALL|FOLD|SEAT|MAX|LVL|LV|XP)\b)[A-Z]{2,4}(?![A-Za-z0-9])"
)
#: Números que no son dinero: porcentajes, relojes, fracciones, ordinales, «3-bet», «x2».
_NOT_MONEY_AFTER = re.compile(r"\s?%|:\d\d(?!\d)|\s?/\s?\d|-\s?[A-Za-z]|[ºª]|(?:st|nd|rd|th|x|X|×)\b")
_NOT_MONEY_BEFORE = re.compile(r"(?:#|\d:|\d\s?/\s?|(?<![A-Za-z])[xX×])$")


def _value(core: str) -> float | None:
    """Decide qué separador es de miles y cuál de decimales. `None` si la agrupación no tiene sentido."""
    first, *rest = re.split(r"[.,']\s?|\s", core)
    if not rest:
        return float(first)
    whole, last = "".join([first, *rest[:-1]]), rest[-1]
    grouped = all(len(g) == 3 for g in rest[:-1])
    if not first and len(last) == 3:
        return None  # «,900»: falta lo de delante
    if not first or (len(rest) == 1 and int(first or 0) == 0):
        return float(f"{whole or 0}.{last}") if len(rest) == 1 else None
    if len(first) <= 3 and grouped and len(last) == 3:
        return float(whole + last)
    if (len(first) <= 3 or len(rest) == 1) and grouped and len(last) <= 2:
        return float(f"{whole}.{last}")
    if len(first) <= 2 and len(last) == 3 and all(len(g) == 2 for g in rest[:-1]):
        return float(whole + last)  # agrupación india: 12,34,567
    return None


def _clean(text: str) -> str:
    s = text.translate(_SPACES)
    # «Cal1 200»: el 1 pegado a unas letras es una ele, no una cantidad.
    s = re.sub(r"(?<=[A-Za-z]{2})[01](?![\d.,])", lambda m: "l" if m[0] == "1" else "o", s)
    for _ in range(4):
        before = s
        s = _BEFORE_DIGIT.sub(lambda m: m[1].translate(_LOOKALIKE), s)
        s = _AFTER_CURRENCY.sub(lambda m: m[1].translate(_LOOKALIKE), s)
        s = _AFTER_DIGIT.sub(lambda m: m[1] + m[2].translate(_LOOKALIKE), s)
        for pattern, digit in _INSIDE:
            s = pattern.sub(digit, s)
        if s == before:
            break
    # «S500» es «$500» mal leído, no «5500».
    return re.sub(r"(?<![A-Za-z0-9])S(?=\d)", "$", s)


class Bare(float):
    """Una cantidad sin «c» ni «€» ni decimales, leída en el modo «céntimos y euros».

    Aún no se sabe si son euros o céntimos: lo decide quien sabe qué es (fichas, apuesta o bote)."""


#: Cómo enseña la mesa las cantidades: «puntos» (un solo número) o «centimos» (céntimos y euros).
_MONEY = {"mode": "puntos"}


def set_money(mode: str) -> bool:
    """Cambia la forma de entender las cantidades. Devuelve si ha cambiado."""
    mode = "centimos" if mode == "centimos" else "puntos"
    if _MONEY["mode"] == mode:
        return False
    _MONEY["mode"] = mode
    return True


def money_mode() -> str:
    return _MONEY["mode"]


def find_amounts(text: str) -> list[tuple[float | None, int, int, str]]:
    """Cantidades de un texto: valor, dónde empieza, dónde acaba y unidad («BB» o vacío).

    El valor es `None` cuando hay un número pero no se sabe interpretar.
    """
    s = _clean(text)
    out = []
    for m in _NUMBER.finditer(s):
        start, end, core = m.start(), m.end(), m[0]
        # «1000 200» son dos números; «1 200» es uno.
        if " " in core and len(re.split(r"[.,' ]", core)[0]) > 3:
            core = core.split(" ")[0]
            end = start + len(core)
        after, before = s[end:], s[:start]
        if _NOT_MONEY_AFTER.match(after) or _NOT_MONEY_BEFORE.search(before):
            continue
        value, unit = _value(core.rstrip(".,'")), ""
        if k := _SCALE.match(after):
            key = k[1].upper().rstrip(".")
            value = None if value is None else round(value * _FACTOR.get(key, 1e6), 4)
            end += k.end()
            after = s[end:]
        mark = ""
        if k := _UNIT.match(after):
            unit = "BB" if k[1].upper() in ("BB", "B8", "CG") else ""
            mark = k[1].lower()
            if k[1] == "¢" and value is not None and _MONEY["mode"] == "puntos":
                value = round(value / 100, 4)
            end += k.end()
        elif k := _CODE.match(after):
            end += k.end()
        elif re.match(r"[A-Za-zÀ-ÿ]", after):
            continue
        if _MONEY["mode"] == "centimos" and value is not None and unit != "BB":
            value = _in_cents(value, core, mark, before)
        out.append((value, start, end, unit))
    return out


def _in_cents(value: float, core: str, mark: str, before: str) -> float:
    """En el modo «céntimos y euros», todo pasa a céntimos: «4 c» son 4; «3,47 €» o «12,02» son 347 y 1202.

    Un número solo («2», «73») se devuelve como `Bare`: aún no se sabe si son euros o céntimos."""
    if mark in ("c", "¢"):
        return float(value)
    if mark in ("€", "eur", "euro", "euros") or before.rstrip().endswith("€") or re.search(r"[.,]\d{1,2}$", core):
        return round(value * 100, 2)
    return Bare(value)


def parse_amount(text: str) -> float | None:
    """La primera cantidad que aparece en un texto, o `None` si no hay ninguna clara.

    Entiende «1.234,56» y «1,234.56», «12,5K», «3M», «€2,40», «40 BB», «Pot: 1,200» y las confusiones
    típicas del lector (O por 0, l por 1). Un punto o una coma seguidos de tres cifras son miles: en una
    mesa de póker nadie apuesta milésimas.
    """
    found = find_amounts(text)
    return found[0][0] if found else None


# --- lectura --------------------------------------------------------------------------------------

_MEAN = np.array([0.485, 0.456, 0.406], np.float32) * 255
_STD = np.array([0.229, 0.224, 0.225], np.float32) * 255
_LINE = 48
_WIDTHS = (160, 240, 340, 480, 700, 1000, 1500, 2400)


def _regions(mask: np.ndarray) -> list[tuple[int, int, int, int, int]]:
    """Cajas (x0, y0, x1, y1, área) de las manchas de una máscara, uniendo tramos fila a fila."""
    h, w = mask.shape
    edges = np.zeros((h, w + 2), np.int8)
    edges[:, 1:-1] = mask
    edges = np.diff(edges, axis=1)
    ys, x0s = np.nonzero(edges == 1)
    _, x1s = np.nonzero(edges == -1)
    parent = list(range(len(ys)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    rows = np.searchsorted(ys, np.arange(h + 1)).tolist()
    x0, x1 = x0s.tolist(), x1s.tolist()
    for y in range(1, h):
        i, j = rows[y - 1], rows[y]
        end_i, end_j = rows[y], rows[y + 1]
        while i < end_i and j < end_j:
            if x0[i] < x1[j] and x0[j] < x1[i]:
                a, b = root(i), root(j)
                if a != b:
                    parent[max(a, b)] = min(a, b)
            if x1[i] < x1[j]:
                i += 1
            else:
                j += 1
    boxes: dict[int, list[int]] = {}
    for i, y in enumerate(ys.tolist()):
        r = root(i)
        b = boxes.get(r)
        if b is None:
            boxes[r] = [x0[i], y, x1[i], y + 1, x1[i] - x0[i]]
        else:
            b[0], b[2], b[3] = min(b[0], x0[i]), max(b[2], x1[i]), y + 1
            b[4] += x1[i] - x0[i]
    return [tuple(b) for b in boxes.values()]


def _join(boxes: list[tuple[int, int, int, int]]) -> list[tuple[int, int, int, int]]:
    """Une los trozos de un mismo renglón: si se pisan es que la red lo ha partido («7» y «,900»)."""
    out: list[tuple[int, int, int, int]] = []
    for b in sorted(boxes):
        while near := [a for a in out if _same_line(a, b)]:
            for a in near:
                out.remove(a)
                b = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
        out.append(b)
    return out


def _same_line(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    ha, hb = a[3] - a[1], b[3] - b[1]
    level = min(a[3], b[3]) - max(a[1], b[1]) > 0.7 * min(ha, hb)
    apart = max(a[0], b[0]) - min(a[2], b[2])
    return level and apart < 0.15 * max(ha, hb) and max(ha, hb) < 2.2 * min(ha, hb)


@dataclass(frozen=True)
class _Line:
    """Un renglón leído: cada letra, lo segura que es y dónde está (de 0 a 1 a lo ancho)."""

    letters: str
    sure: tuple[float, ...]
    at: tuple[float, ...]

    @property
    def text(self) -> str:
        return self.letters.strip()

    @property
    def score(self) -> float:
        """La de su letra más dudosa: en una cantidad, una basta para estropearla."""
        return min((p for c, p in zip(self.letters, self.sure) if c != " "), default=0.0)


class TextReader:
    """Busca renglones y los lee. Guarda lo ya leído: entre dos capturas casi nada cambia."""

    #: Lado mayor con el que se buscan los renglones.
    MAX_SIDE = 1600
    CACHE = 600

    def __init__(self, threads: int = 2):
        self._threads = threads
        self._cache: OrderedDict[tuple[bytes, int], _Line] = OrderedDict()

    # Los modelos se abren al usarlos: crear el lector no cuesta nada.
    @cached_property
    def _find(self):
        return open_model("texto_buscar.onnx", self._threads)

    @cached_property
    def _read(self):
        return open_model("texto_leer.onnx", self._threads)

    @cached_property
    def _chars(self) -> np.ndarray:
        return np.array(["", *self._read.get_modelmeta().custom_metadata_map["caracteres"]])

    def find(self, img: np.ndarray, region: Box | None = None) -> list[SeenText]:
        """Todos los textos de la imagen, o solo los de una región, de arriba abajo."""
        ox = oy = 0
        if region is not None:
            height, width = img.shape[:2]
            ox, oy = max(0, min(region.x, width)), max(0, min(region.y, height))
            img = img[oy : max(oy, min(height, region.y + region.h)), ox : max(ox, min(width, region.x + region.w))]
        if min(img.shape[:2]) < 6:
            return []
        boxes = self.lines(img)
        lines = self._recognize(img, boxes)
        for i, parts in enumerate([self._around_icon(b, line) for b, line in zip(boxes, lines)]):
            if not parts:
                continue
            # Con un dibujo en medio, cada lado se lee por separado; el dibujo no cuenta como letra. Vale si
            # sale lo mismo que antes o si ahora se lee claro.
            again = self._recognize(img, parts)
            before, least = lines[i].letters.replace(" ", ""), min(k.score for k in again)
            same = all(k.text and k.text.replace(" ", "") in before for k in again)
            if least > lines[i].score and (same or least > 0.6):
                boxes[i], lines[i] = parts[0], again[0]
                boxes += parts[1:]
                lines += again[1:]
        self._lost_front(img, boxes, lines)
        found = []
        for (x0, y0, x1, y1), line in zip(boxes, lines):
            if line.text and line.score >= 0.3:
                found.append(SeenText(line.text, Box(x0 + ox, y0 + oy, x1 - x0, y1 - y0), line.score))
        return sorted(found, key=lambda t: (t.box.y, t.box.x))

    def _lost_front(self, img: np.ndarray, boxes: list[tuple[int, int, int, int]], lines: list[_Line]) -> None:
        """Devuelve el principio que se le escapa a la búsqueda en una cantidad con punto de miles.

        En la imagen entera el «1.» fino de «1.002» se queda fuera de la caja y se lee «002». Si lo leído
        empieza por un grupo entero de tres cifras, se vuelve a leer con un poco más a la izquierda, y solo se
        acepta si aparecen pegadas delante unas cifras con su punto o coma («1.» + «002»).
        """
        suspects = [i for i, line in enumerate(lines) if _FULL_GROUP.fullmatch(line.text) and line.score >= 0.6]
        if not suspects:
            return
        wider = []
        for i in suspects:
            x0, y0, x1, y1 = boxes[i]
            wider.append((max(0, x0 - round(1.6 * (y1 - y0))), y0, x1, y1))
        for i, box, again in zip(suspects, wider, self._recognize(img, wider)):
            old, new = lines[i].text, again.text
            front = new[: len(new) - len(old)]
            if not (new.endswith(old) and _CUT_FRONT.fullmatch(front) and again.score >= 0.6):
                continue
            solid = [k for k, c in enumerate(again.letters) if c != " "]
            steps = [again.at[b] - again.at[a] for a, b in pairwise(solid)]
            step = sorted(steps)[len(steps) // 2] if steps else 0.0
            x0 = box[0] + max(0, round((again.at[solid[0]] - 0.8 * step) * (box[2] - box[0])))
            boxes[i], lines[i] = (min(x0, boxes[i][0]), *box[1:]), again

    @staticmethod
    def _around_icon(box: tuple[int, int, int, int], line: _Line) -> list[tuple[int, int, int, int]]:
        """Trozos de un renglón a los lados de un dibujo (una ficha, una moneda) que se ha leído como letra.

        Se nota en que esas «letras» son dudosas y van separadas de las demás. Si van pegadas puede ser una
        cifra borrosa, y entonces no se toca: quitarla cambiaría la cantidad.
        """
        solid = [i for i, c in enumerate(line.letters) if c != " "]
        doubt = [i for i in solid if line.sure[i] < 0.7]
        if m := re.match(r"(\S{1,2})\s+(?=\S{2})", line.letters):
            # Una o dos letras sueltas y no del todo claras al principio: «s 27» es una moneda y 27.
            if min(line.sure[: m.end(1)]) < 0.95 and not re.fullmatch(r"[\dOolI|$€£.,]+", m[1]):
                doubt = [0, m.end(1) - 1]
        if not doubt or len(doubt) > 4 or doubt[-1] - doubt[0] > 5:
            return []
        first, last = doubt[0], doubt[-1]
        # Los signos pegados a lo dudoso son parte del dibujo.
        while last + 1 < len(line.letters) and line.letters[last + 1] in ".,'-·":
            last += 1
        while first > 0 and line.letters[first - 1] in ".,'-·":
            first -= 1
        left, right = [i for i in solid if i < first], [i for i in solid if i > last]
        if len(right) < 2 or (left and len(left) < 2):
            return []
        steps = [line.at[b] - line.at[a] for a, b in pairwise(solid) if b == a + 1 and (a > last or b < first)]
        if not steps:
            return []
        step = sorted(steps)[len(steps) // 2]
        after = (line.at[right[0]] - line.at[last]) / step
        before = (line.at[first] - line.at[left[-1]]) / step if left else 9.0
        if (after < 1.4 and right[0] == last + 1) or (before < 1.4 and first == left[-1] + 1):
            return []
        # «1 200» con el 1 borroso se parece mucho a un dibujo delante de «200». Una cifra borrosa duda
        # entre dos o tres; si duda entre todas, es un dibujo.
        if (
            line.sure[last] >= 0.25
            and line.letters[last] in "0123456789OolI|"
            and re.match(r"\d{3}(?!\d)", line.letters[right[0] :])
            and after < 2.2
        ):
            return []
        x0, y0, x1, y1 = box
        wide = x1 - x0
        parts = [(round(x0 + (line.at[right[0]] - 0.8 * step) * wide), y0, x1, y1)]
        if left:
            parts.append((x0, y0, round(x0 + (line.at[left[-1]] + 0.8 * step) * wide), y1))
        return parts

    def lines(self, img: np.ndarray) -> list[tuple[int, int, int, int]]:
        """Cajas (x0, y0, x1, y1) de los renglones de texto."""
        height, width = img.shape[:2]
        side = max(height, width)
        scale = min(1.0, self.MAX_SIDE / side) if side >= 700 else 2.0
        w, h = max(1, round(width * scale)), max(1, round(height * scale))
        small = img if scale == 1.0 else np.asarray(Image.fromarray(img).resize((w, h), Image.BILINEAR))
        full = np.zeros((max(64, -(-h // 32) * 32), max(64, -(-w // 32) * 32), 3), np.float32)
        full[:h, :w] = (small[:, :, ::-1] - _MEAN) / _STD
        prob = self._find.run(None, {self._find.get_inputs()[0].name: full.transpose(2, 0, 1)[None]})[0][0, 0, :h, :w]
        out = []
        for x0, y0, x1, y1, area in _regions(prob > 0.25):
            bw, bh = x1 - x0, y1 - y0
            if bh < 3 or bw < 3 or area < 0.3 * bw * bh:
                continue
            patch = prob[y0:y1, x0:x1]
            if patch[patch > 0.25].mean() < 0.5:
                continue
            # La red marca solo el corazón del renglón: hay que devolverle los bordes.
            grow = 0.62 * bw * bh / (bw + bh)
            out.append(
                (
                    max(0, int((x0 - grow) / scale)),
                    max(0, int((y0 - grow) / scale)),
                    min(width, int(np.ceil((x1 + grow) / scale))),
                    min(height, int(np.ceil((y1 + grow) / scale))),
                )
            )
        return _join(out)

    def recognize(
        self, img: np.ndarray, boxes: list[tuple[int, int, int, int]], stretch: float = 1.0
    ) -> list[tuple[str, float]]:
        """Lee cada renglón: su texto y la seguridad de la letra más dudosa. Se puede leer estirado."""
        return [(line.text, line.score) for line in self._recognize(img, boxes, stretch)]

    def _recognize(self, img: np.ndarray, boxes: list[tuple[int, int, int, int]], stretch: float = 1.0) -> list[_Line]:
        pil = Image.fromarray(img)
        out = [_Line("", (), ())] * len(boxes)
        todo = []
        height, width = img.shape[:2]
        for i, (x0, y0, x1, y1) in enumerate(boxes):
            # Una caja que se sale de la imagen (un texto pegado al borde) se recorta al borde.
            x0, x1 = max(0, min(x0, width - 1)), max(1, min(x1, width))
            y0, y1 = max(0, min(y0, height - 1)), max(1, min(y1, height))
            if x1 <= x0 or y1 <= y0:
                continue
            w = int(np.clip(round((x1 - x0) * stretch * _LINE / max(1, y1 - y0)), 16, 2400))
            line = np.asarray(pil.resize((w, _LINE), Image.BICUBIC, box=(x0, y0, x1, y1)))
            key = (line.tobytes(), w)
            hit = self._cache.get(key)
            if hit is None:
                todo.append((w, i, line, key))
            else:
                self._cache.move_to_end(key)
                out[i] = hit
        # Los renglones van en grupos de anchos fijos: el relleno influye un poco en la lectura, y así el
        # mismo renglón se lee siempre igual, vaya con quien vaya.
        for width in _WIDTHS:
            group = [t for t in todo if t[0] <= width]
            todo = [t for t in todo if t[0] > width]
            for at in range(0, len(group), 12):
                batch = group[at : at + 12]
                x = np.zeros((len(batch), _LINE, width, 3), np.float32)
                for k, (w, _, line, _) in enumerate(batch):
                    x[k, :, :w] = line[:, :, ::-1] / 127.5 - 1.0
                probs = self._read.run(None, {self._read.get_inputs()[0].name: x.transpose(0, 3, 1, 2)})[0]
                for (w, i, _, key), p in zip(batch, probs):
                    out[i] = self._cache[key] = self._decode(p, width / w)
        while len(self._cache) > self.CACHE:
            self._cache.popitem(last=False)
        return out

    def _decode(self, probs: np.ndarray, padding: float) -> _Line:
        """Letras de un renglón. `padding`: cuánto más ancho era lo que se dio a la red que el renglón."""
        best = probs.argmax(1)
        keep = np.flatnonzero((best != 0) & np.concatenate([[True], best[1:] != best[:-1]]))
        at = (keep + 0.5) / len(probs) * padding
        return _Line("".join(self._chars[best[keep]]), tuple(probs.max(1)[keep].tolist()), tuple(at.tolist()))


@lru_cache(maxsize=1)
def _default() -> TextReader:
    return TextReader()


def read_text(img: np.ndarray, region: Box | None = None) -> list[SeenText]:
    """Textos de una imagen RGB (o de una región suya) con su caja y su puntuación."""
    return _default().find(img, region)
