"""Compara lo que entiende la visión con lo que de verdad había en cada captura.

    python medir_mesa.py CARPETA... [--umbral 0.8] [--detalle] [--perfil]

Cada captura `x.png` lleva al lado un `x.json` con la verdad: puede salir de `juegos_web.py` o
escribirse a mano. Solo se comparan los datos que estén en el JSON. Con `--perfil` se aprende el sitio
de cada cosa en la primera captura de cada carpeta en la que toca jugar y se miden las demás con él.
"""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image

from farol.vision.profile import Profile
from farol.vision.table import TableReader
from farol.vision.types import TableView

#: Lo que el piloto necesita para jugar: si falla algo de esto, la confianza tiene que ser baja.
ESSENTIAL = ("hole", "board", "my_turn", "buttons", "to_call")


def compare(truth: dict, view: TableView) -> dict[str, bool]:
    """Dato a dato, si se ha leído bien."""
    out = {}
    if "hole" in truth:
        out["hole"] = sorted(view.hole) == sorted(truth["hole"])
    if "board" in truth:
        out["board"] = view.board == truth["board"]
    if "my_turn" in truth:
        out["my_turn"] = view.my_turn == truth["my_turn"]
    if truth.get("my_turn"):
        out["buttons"] = set(view.buttons) == set(truth["buttons"])
        cost = truth["buttons"].get("call", truth["buttons"].get("allin"))
        if "check" in truth["buttons"]:
            out["to_call"] = view.to_call == 0
        elif cost is not None:
            out["to_call"] = view.to_call == cost
    if truth.get("pot"):
        out["pot"] = view.pot == truth["pot"]
    if truth.get("hero_stack") is not None:
        out["hero_stack"] = view.hero_stack == truth["hero_stack"]
    if "hero_dealer" in truth:
        out["hero_dealer"] = view.hero_dealer == truth["hero_dealer"]
    if "seats" in truth:
        # Se emparejan por el nombre, que es lo que no cambia; hay juegos que lo repiten.
        out["seats"] = len(view.seats) == len(truth["seats"])
        free = list(view.seats)
        for t in truth["seats"]:
            same = [s for s in free if s.name and _same(s.name, t["name"])]
            s = next((s for s in same if s.stack == t["stack"]), same[0] if same else None)
            if s:
                free.remove(s)
            for key in ("stack", "in_hand", "dealer"):
                if t.get(key) is not None:
                    out.setdefault(f"seat_{key}", True)
                    out[f"seat_{key}"] &= s is not None and getattr(s, key) == t[key]
    return out


def _same(a: str, b: str) -> bool:
    a, b = ("".join(c for c in x.lower() if c.isalnum()) for x in (a, b))
    return a == b or (len(b) > 2 and (a.startswith(b) or b.startswith(a)))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("carpetas", type=Path, nargs="+")
    ap.add_argument("--umbral", type=float, default=0.8, help="confianza a partir de la que jugaría el piloto")
    ap.add_argument("--detalle", action="store_true", help="enseña cada captura con fallos")
    ap.add_argument("--perfil", action="store_true", help="aprende un perfil en la primera captura de su turno")
    args = ap.parse_args()
    reader = TableReader(2)
    for folder in args.carpetas:
        good, total, times = Counter(), Counter(), []
        safe, wrong, blocked, profile = 0, [], 0, None
        for path in sorted(folder.glob("*.json")):
            truth = json.loads(path.read_text("utf-8"))
            img = np.asarray(Image.open(path.with_suffix(".png")).convert("RGB"))
            if args.perfil and profile is None:
                view = reader.interpret(img)
                if view.my_turn and view.confidence >= args.umbral:
                    profile = Profile.from_view(view, img.shape[1::-1], img)
                continue
            start = time.perf_counter()
            view = reader.interpret(img, profile)
            times.append(time.perf_counter() - start)
            result = compare(truth, view)
            total.update(result.keys())
            good.update(k for k, ok in result.items() if ok)
            bad = [k for k in ESSENTIAL if not result.get(k, True)]
            if view.my_turn and view.confidence >= args.umbral:
                safe += 1
                if bad:
                    wrong.append(path.stem)
            elif truth.get("my_turn"):
                blocked += 1
            if args.detalle and not all(result.values()):
                misses = ", ".join(k for k, ok in result.items() if not ok)
                print(
                    f"  {path.stem}: {misses} | confianza {view.confidence} | {view.hole} {view.board} {view.problems}"
                )
        print(f"{folder}: {len(times)} capturas, {1000 * np.median(times):.0f} ms de mediana")
        print("  " + "  ".join(f"{k} {good[k]}/{total[k]}" for k in total))
        print(f"  jugaría en {safe}, de ellas con algo esencial mal {len(wrong)} {wrong}; se abstiene en {blocked}")


if __name__ == "__main__":
    main()
