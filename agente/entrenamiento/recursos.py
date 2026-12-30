"""Reúne lo que hace falta para inventar mesas: tipografías, palos, barajas y fondos."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from cartas import Library, RealDeck

#: Barajas reales con las que se entrena.
TRAIN_DECKS = [
    "heruka_2color", "heruka_2color-bf", "heruka_4color", "heruka_4color-bf", "klondike", "cardsjs", "svgcards", "uwu",
    "ais_anglo_poker", "ais_guyenne-classic", "ais_minimum", "ais_minimum_dark", "ais_simplistic", "ais_pixelangelo",
    "ais_paris", "kde_oxygen", "kde_oxygen_air", "kde_oxygen_white", "kde_xskat", "pysol_aisleriot", "pysol_bellot",
    "pysol_gdkcard-bonded", "pysol_gpl", "pysol_greywyvern", "pysol_mini", "pysol_spider", "pysol_standard-small",
    "pysol_xpat2", "pysol_xskat-french-large", "pysol_penguins", "pysol_oxymoron-small",
]  # fmt: skip
#: Barajas que la red no ve nunca al entrenar. Sirven para medir, y nada más.
TEST_DECKS = [
    "ais_neoclassical", "ais_neoclassical_4_color", "ais_plastic", "ais_tango_nuevo", "ais_tigullio", "ais_ornamental",
    "kde_jolly", "kde_egypt", "kde_nicu_white", "svelte", "reactcasino", "tinker", "pysol_warwick", "pysol_kabale",
    "pysol_spaced", "pysol_naylor", "pcps_classic-french", "pcps_four-color", "pcps_high-contrast", "pcps_large-index",
    "pcps_minimalist", "pcps_pixel-art", "pcps_vintage",
]  # fmt: skip
#: Barajas con las figuras en otro idioma (V, D, R...): solo valen el as y los números.
NUMBERS_ONLY = {"kde_xskat": "A23456789T", "ais_paris": "23456789T"}
NUMBERS_ONLY |= {d: "A23456789T" for d in TEST_DECKS if d.startswith("pcps_")}
#: Barajas con el número en la esquina derecha y el palo suelto.
RIGHT_INDEX = {"kde_oxygen", "kde_oxygen_air", "kde_oxygen_white", "pysol_kabale"}

#: Familias tipográficas y juegos de palos reservados para validar.
VAL_FONTS = {
    "poppins", "oswald", "merriweather", "teko", "bitter", "exo-2", "ubuntu", "patua-one", "righteous",
    "saira-condensed", "playfair-display", "cabin", "zilla-slab", "space-grotesk", "lilita-one",
    "ibm-plex-sans-condensed", "carlito", "courier-prime",
}  # fmt: skip
VAL_SUITS = {"fxemoji", "tabler", "twemoji", "f_FreeSerif", "streamline"}
#: En esta tipografía la pica y el trébol están cambiados de sitio.
BROKEN_SUITS = {"f_FreeSerifBoldItalic"}


def _split(items: list, split: str, every: int = 8) -> list:
    return [x for i, x in enumerate(items) if (i % every == 0) == (split == "val")]


def load_library(root: Path, split: str) -> Library:
    fonts = [
        f for f in sorted((root / "fuentes").glob("*.ttf"))
        if (f.stem.rsplit("-", 1)[0] in VAL_FONTS) == (split == "val") or f.stem == "DejaVuSans"
    ]  # fmt: skip
    z = np.load(root / "simbolos.npz")
    suits = [z[k] for k in z.files if k not in BROKEN_SUITS and (k in VAL_SUITS) == (split == "val")]
    photos = _split(sorted((root / "fondos" / "fotos").glob("*.jpg")), split)
    return Library(fonts, suits, sorted((root / "arte").glob("*.png")), photos)


def load_decks(root: Path, split: str) -> list[RealDeck]:
    names = TRAIN_DECKS if split == "train" else TEST_DECKS
    out = []
    for n in names:
        deck = RealDeck(root / "barajas" / n, NUMBERS_ONLY.get(n, "23456789TJQKA"))
        if n in RIGHT_INDEX:
            deck.INDEX = (0.76, 0.01, 0.99, 0.2)
        out.append(deck)
    return out


def load_icons(root: Path) -> np.ndarray:
    return np.load(root / "iconos.npy")


def ui_images(root: Path, split: str) -> list[Path]:
    return _split(
        sorted((root / "fondos" / "movil").glob("*.jpg")) + sorted((root / "fondos" / "web").glob("*.jpg")), split
    )
