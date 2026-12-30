"""Mide el acierto con barajas que las redes no han visto, usando el mismo código que el programa.

    python evaluar.py DATOS --calibrar          ajusta las probabilidades (escribe calibracion.json)
    python evaluar.py DATOS --escenas 25        mide, baraja a baraja, con los modelos exportados

Para calibrar se usan unas barajas y para informar de la confianza, otras: si no, el resultado saldría
mejor de lo que es.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
from escenas import BACK, DEALER, FACE, Scene
from recursos import TEST_DECKS, load_decks, load_icons, load_library, ui_images

from farol.vision.cards import CardReader, _shared

#: Barajas reservadas con las que se ajustan las probabilidades. El resto solo sirve para medir.
CALIBRATION_DECKS = {
    "ais_plastic",
    "ais_tigullio",
    "kde_jolly",
    "svelte",
    "pysol_warwick",
    "pcps_four-color",
    "pcps_vintage",
}


def calibrate(root: Path) -> None:
    """Busca la temperatura que hace creíbles las probabilidades del lector en barajas nuevas."""
    import torch
    from preparar import crops
    from redes import Reader, normalize
    from torch.nn import functional as F

    net = Reader()
    net.load_state_dict(torch.load(root / "lector.pt"))
    net.eval()
    lib, icons, ui = load_library(root, "val"), load_icons(root), ui_images(root, "val")
    decks = {d.folder.name: d for d in load_decks(root, "val")}
    chosen = [decks[n] for n in sorted(CALIBRATION_DECKS)]
    outs, labels = [], []
    for k in range(260):
        rng = np.random.default_rng(700_000_000 + k)
        img, labs = Scene(rng, lib, chosen, icons, ui, chosen[k % len(chosen)] if k % 3 else None).compose()
        got = list(crops(rng, img, labs, 1))
        if not got:
            continue
        with torch.no_grad():
            o = net(normalize(torch.from_numpy(np.stack([g[0] for g in got]))))
        outs.append([p.float() for p in o])
        labels += [g[1] for g in got]
    y = torch.tensor(labels)
    state, rank, suit = (torch.cat([o[i] for o in outs]) for i in range(3))
    ok = (y[:, 0] == 0) & (y[:, 3] == 1)
    temperature = []
    for logit, target in ((state, y[:, 0]), (rank[ok], y[ok, 1]), (suit[ok], y[ok, 2])):
        grid = np.exp(np.linspace(np.log(0.4), np.log(4), 80))
        losses = [float(F.cross_entropy(logit / t, target)) for t in grid]
        temperature.append(round(float(grid[int(np.argmin(losses))]), 3))
    (root / "calibracion.json").write_text(json.dumps({"temperatura": temperature}))
    print(f"{len(y)} recortes, temperaturas (estado, número, palo): {temperature}")


def match(labels, seen, minimum: float = 0.5):
    """Casa cada carta de verdad con la detección que más se le parece."""
    pairs, taken = [], set()
    for lab in labels:
        best, k = minimum, None
        for i, s in enumerate(seen):
            b = (s.box.x, s.box.y, s.box.x + s.box.w, s.box.y + s.box.h)
            iou = _shared(lab.box, b)[0]
            if i not in taken and iou > best:
                best, k = iou, i
        if k is not None:
            taken.add(k)
        pairs.append((lab, None if k is None else seen[k]))
    free = []
    for i, s in enumerate(seen):
        b = (s.box.x, s.box.y, s.box.x + s.box.w, s.box.y + s.box.h)
        if i not in taken and all(_shared(lab.box, b)[0] < 0.2 for lab in labels):
            free.append(s)
    return pairs, free


def measure(root: Path, scenes: int, seed: int) -> dict:
    reader = CardReader()
    lib, icons, ui = load_library(root, "val"), load_icons(root), ui_images(root, "val")
    decks = {d.folder.name: d for d in load_decks(root, "val")}
    rows, readings, times = {}, [], []
    for d, name in enumerate([*TEST_DECKS, "inventadas"]):
        n = dict.fromkeys(
            ("cartas", "vistas", "num", "palo", "carta", "dorsos", "dorsos_vistos", "sobran", "imagenes"), 0
        )
        for k in range(scenes):
            rng = np.random.default_rng(800_000_000 + seed * 1_000_000 + d * 10_000 + k)
            img, labels = Scene(rng, lib, [], icons, ui, decks.get(name)).compose()
            start = time.perf_counter()
            seen = reader.find(img)
            times.append(time.perf_counter() - start)
            cards = [lab for lab in labels if lab.kind != DEALER]
            pairs, extra = match(cards, seen)
            n["imagenes"] += 1
            n["sobran"] += sum(s.score >= 0.5 for s in extra)
            for lab, s in pairs:
                size = max(lab.box[2] - lab.box[0], lab.box[3] - lab.box[1])
                if lab.ignore or size < 28:
                    continue
                if lab.kind == BACK:
                    n["dorsos"] += 1
                    n["dorsos_vistos"] += s is not None and s.code == "??"
                elif lab.kind == FACE and lab.readable:
                    n["cartas"] += 1
                    face = s is not None and s.code != "??"
                    n["vistas"] += face
                    if face:
                        n["num"] += s.code[0] == lab.code[0]
                        n["palo"] += s.code[1] == lab.code[1]
                        n["carta"] += s.code == lab.code
                        readings.append((name, s.score, s.code == lab.code))
                elif lab.kind == FACE and s is not None and s.code != "??":
                    readings.append((name, s.score, s.code == lab.code))
        rows[name] = n
        found = max(1, n["vistas"])
        parts = [
            f"{name:26s} cartas {n['cartas']:4d}",
            f"vistas {n['vistas'] / max(1, n['cartas']):6.1%}",
            f"número {n['num'] / found:6.1%}",
            f"palo {n['palo'] / found:6.1%}",
            f"carta {n['carta'] / found:6.1%}",
            f"dorsos {n['dorsos_vistos'] / max(1, n['dorsos']):6.1%}",
            f"sobran/imagen {n['sobran'] / n['imagenes']:.2f}",
        ]
        print("  ".join(parts), flush=True)
    return {"barajas": rows, "lecturas": readings, "ms": 1000 * float(np.median(times))}


def summary(result: dict) -> None:
    def total(names, key):
        return sum(result["barajas"][n][key] for n in names)

    for title, names in (("barajas reservadas", TEST_DECKS), ("barajas inventadas", ["inventadas"])):
        cards, seen = total(names, "cartas"), max(1, total(names, "vistas"))
        backs, images = max(1, total(names, "dorsos")), max(1, total(names, "imagenes"))
        print(f"\n{title}: {cards} cartas y {backs} dorsos en {images} imágenes")
        print(f"  encontradas {seen / max(1, cards):.2%}, dorsos {total(names, 'dorsos_vistos') / backs:.2%}")
        print(f"  número {total(names, 'num') / seen:.2%}, palo {total(names, 'palo') / seen:.2%}", end="")
        print(f", carta entera {total(names, 'carta') / seen:.2%}")
        print(f"  detecciones de más por imagen {total(names, 'sobran') / images:.3f}")
    rows = [(s, ok) for n, s, ok in result["lecturas"] if n not in CALIBRATION_DECKS]
    score, good = np.array([r[0] for r in rows]), np.array([r[1] for r in rows])
    print(f"\nconfianza en {len(rows)} lecturas de barajas no usadas para calibrar (también índices tapados)")
    for lo, hi in ((0, 0.3), (0.3, 0.5), (0.5, 0.7), (0.7, 0.8), (0.8, 0.9), (0.9, 0.95), (0.95, 0.99), (0.99, 1.01)):
        m = (score >= lo) & (score < hi)
        if m.any():
            print(f"  {lo:.2f}-{min(hi, 1):.2f} {m.sum():6d} media {score[m].mean():.3f} acierto {good[m].mean():.3f}")
    for t in (0.8, 0.9, 0.95):
        m = score >= t
        wrong = int((~good[m]).sum())
        print(f"  con {t:.2f} o más: {m.mean():.1%} de las lecturas y {wrong} mal de {m.sum()} ({wrong / m.sum():.2%})")
    print(f"\nfind: {result['ms']:.0f} ms de mediana")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("datos")
    ap.add_argument("--calibrar", action="store_true")
    ap.add_argument("--escenas", type=int, default=25, help="imágenes por baraja")
    ap.add_argument("--semilla", type=int, default=0)
    ap.add_argument("--salida", help="guarda el detalle en JSON")
    args = ap.parse_args()
    root = Path(args.datos)
    if args.calibrar:
        calibrate(root)
        return
    result = measure(root, args.escenas, args.semilla)
    summary(result)
    if args.salida:
        Path(args.salida).write_text(json.dumps(result))


if __name__ == "__main__":
    main()
