"""Fabrica los datos de entrenamiento: recortes de escenas inventadas con su etiqueta.

python preparar.py DATOS --escenas 12000 --procesos 2
"""

from __future__ import annotations

import argparse
import multiprocessing as mp
import os
import time
from pathlib import Path

import numpy as np
from cartas import RANKS, SUITS
from escenas import BACK, DEALER, FACE, Label, Scene
from recursos import load_decks, load_icons, load_library, ui_images

from farol.vision.cards import LEVEL_MAX, LEVEL_MIN, card_crop, pyramid

TILE = 160
MAX_BOXES = 40
#: Estados que distingue el lector.
STATE_FACE, STATE_BACK, STATE_NONE = 0, 1, 2
POSITIVE, IGNORE = 1, 2


def _size(label: Label) -> float:
    return max(label.box[2] - label.box[0], label.box[3] - label.box[1])


def tile_boxes(labels: list[Label], scale: float, ox: float, oy: float) -> np.ndarray:
    """Etiquetas de una baldosa: clase, caja y si cuenta como positivo o se ignora."""
    out = np.zeros((MAX_BOXES, 6), np.float32)
    n = 0
    for lab in labels:
        size = _size(lab) * scale
        lo, hi = (LEVEL_MIN, LEVEL_MAX) if lab.kind != DEALER else (13.0, 28.0)
        x0, y0, x1, y1 = (v * scale for v in lab.box)
        x0, x1, y0, y1 = x0 - ox, x1 - ox, y0 - oy, y1 - oy
        if x1 <= 0 or y1 <= 0 or x0 >= TILE or y0 >= TILE or n >= MAX_BOXES:
            continue
        inside = 0 <= (x0 + x1) / 2 < TILE and 0 <= (y0 + y1) / 2 < TILE
        if lo * 0.92 <= size <= hi * 1.08 and not lab.ignore and inside:
            flag = POSITIVE
        elif lo * 0.72 <= size <= hi * 1.35:
            flag = IGNORE
        else:
            continue
        out[n] = (lab.kind, x0, y0, x1, y1, flag)
        n += 1
    return out


def tiles(rng: np.random.Generator, img: np.ndarray, labels: list[Label], count: int):
    levels = pyramid(img)
    usable = [lab for lab in labels if not lab.ignore]
    for _ in range(count):
        level = levels[rng.integers(len(levels))]
        cx = cy = None
        if usable and rng.random() < 0.82:
            lab = usable[rng.integers(len(usable))]
            lo, hi = (LEVEL_MIN, LEVEL_MAX) if lab.kind != DEALER else (13.0, 28.0)
            fit = [lv for lv in levels if lo <= _size(lab) * lv[0] <= hi]
            if fit:
                level = fit[rng.integers(len(fit))]
                cx = (lab.box[0] + lab.box[2]) / 2 * level[0] + rng.uniform(-60, 60)
                cy = (lab.box[1] + lab.box[3]) / 2 * level[0] + rng.uniform(-60, 60)
        scale, arr = level
        h, w = arr.shape[:2]
        if cx is None:
            cx, cy = rng.uniform(0, w), rng.uniform(0, h)
        ox = int(np.clip(cx - TILE / 2, 0, max(0, w - TILE)))
        oy = int(np.clip(cy - TILE / 2, 0, max(0, h - TILE)))
        tile = np.full((TILE, TILE, 3), 114, np.uint8)
        part = arr[oy : oy + TILE, ox : ox + TILE]
        tile[: part.shape[0], : part.shape[1]] = part
        yield tile, tile_boxes(labels, scale, ox, oy)


def _jitter(rng: np.random.Generator, box, sigma: float):
    x0, y0, x1, y1 = box
    size = max(x1 - x0, y1 - y0)
    d = np.clip(rng.normal(0, sigma, 4), -2.2 * sigma, 2.2 * sigma) * size
    return x0 + d[0], y0 + d[1], x1 + d[2], y1 + d[3]


def _overlap(a, b) -> float:
    """Qué parte de la caja más pequeña comparten las dos."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    return w * h / min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))


def crops(rng: np.random.Generator, img: np.ndarray, labels: list[Label], per_card: int, slots=()):
    H, W = img.shape[:2]
    cards = [lab for lab in labels if lab.kind != DEALER]
    for lab in cards:
        size = _size(lab)
        if size < 20 or min(lab.box[2] - lab.box[0], lab.box[3] - lab.box[1]) < 6:
            continue
        times = per_card if lab.kind == FACE and lab.readable else 1
        if lab.kind == BACK and rng.random() < 0.4:
            continue
        for _ in range(times):
            box = _jitter(rng, lab.box, 0.018 if rng.random() < 0.75 else 0.04)
            if lab.kind == FACE:
                yield (
                    card_crop(img, box),
                    (STATE_FACE, RANKS.index(lab.code[0]), SUITS.index(lab.code[1]), int(lab.readable)),
                )
            else:
                yield card_crop(img, box), (STATE_BACK, 0, 0, 0)
    # Regiones sin carta: huecos de la mesa, botones, avatares y cartas a medio encuadrar.
    for slot in slots:
        if rng.random() < 0.4 and all(_overlap(slot, lab.box) < 0.1 for lab in cards):
            yield card_crop(img, _jitter(rng, slot, 0.02)), (STATE_NONE, 0, 0, 0)
    ref = [_size(lab) for lab in cards] or [float(np.exp(rng.uniform(np.log(30), np.log(200))))]
    todo = 5
    for _ in range(30):
        if not todo:
            break
        h = float(np.clip(ref[rng.integers(len(ref))] * np.exp(rng.normal(0, 0.3)), 22, 280))
        w = h * rng.uniform(0.35, 0.95)
        r = rng.random()
        if r < 0.25 and cards:
            b = cards[rng.integers(len(cards))].box
            a = rng.uniform(0, 2 * np.pi)
            cx = (b[0] + b[2]) / 2 + np.cos(a) * (b[2] - b[0]) * rng.uniform(0.85, 1.3)
            cy = (b[1] + b[3]) / 2 + np.sin(a) * (b[3] - b[1]) * rng.uniform(0.85, 1.3)
            w, h = b[2] - b[0], b[3] - b[1]
        elif r < 0.35 and len(cards) < len(labels):
            b = next(lab for lab in labels if lab.kind == DEALER).box
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            h = (b[3] - b[1]) * rng.uniform(1.0, 2.2)
            w = h * rng.uniform(0.5, 1.0)
        else:
            cx, cy = rng.uniform(0, W), rng.uniform(0, H)
        box = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
        if any(_overlap(box, lab.box) > 0.22 for lab in cards):
            continue
        todo -= 1
        yield card_crop(img, box), (STATE_NONE, 0, 0, 0)


_ctx: tuple | None = None


def _init(root: str, split: str) -> None:
    global _ctx
    os.nice(10)
    base = Path(root)
    _ctx = (load_library(base, split), load_decks(base, split), load_icons(base), ui_images(base, split))


def make_scene(seed: int):
    rng = np.random.default_rng(seed)
    lib, decks, icons, ui = _ctx
    scene = Scene(rng, lib, decks, icons, ui)
    return rng, *scene.compose(), scene.slots


def _chunk(job) -> tuple[int, int]:
    out, name, seeds, per_card = job
    ti, tl, ci, cl = [], [], [], []
    for seed in seeds:
        rng, img, labels, slots = make_scene(seed)
        for tile, lab in tiles(rng, img, labels, 5):
            ti.append(tile)
            tl.append(lab)
        for crop, lab in crops(rng, img, labels, per_card, slots):
            ci.append(crop)
            cl.append(lab)
    np.save(Path(out) / f"{name}_tiles.npy", np.stack(ti))
    np.save(Path(out) / f"{name}_boxes.npy", np.stack(tl))
    np.save(Path(out) / f"{name}_crops.npy", np.stack(ci))
    np.save(Path(out) / f"{name}_codes.npy", np.array(cl, np.int16))
    return len(ti), len(ci)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("datos", help="carpeta con los recursos (ver recursos.py)")
    ap.add_argument("--escenas", type=int, default=12000)
    ap.add_argument("--procesos", type=int, default=2)
    ap.add_argument("--parte", default="train", choices=["train", "val"])
    ap.add_argument("--semilla", type=int, default=0)
    ap.add_argument("--por-carta", type=int, default=2)
    args = ap.parse_args()
    out = Path(args.datos) / "muestras" / args.parte
    out.mkdir(parents=True, exist_ok=True)
    base = {"train": 10_000_000, "val": 90_000_000}[args.parte] + args.semilla * 1_000_000
    step = 200
    jobs = [
        (str(out), f"{args.semilla:02d}_{k:05d}", range(base + k, base + min(k + step, args.escenas)), args.por_carta)
        for k in range(0, args.escenas, step)
    ]
    start = time.time()
    with mp.get_context("spawn").Pool(args.procesos, _init, (args.datos, args.parte)) as pool:
        done = np.zeros(2, int)
        for k, r in enumerate(pool.imap_unordered(_chunk, jobs), 1):
            done += r
            print(f"{k}/{len(jobs)} baldosas={done[0]} recortes={done[1]} {time.time() - start:.0f}s", flush=True)


if __name__ == "__main__":
    main()
