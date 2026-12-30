"""Entrena una de las dos redes durante un tiempo fijo.

    python entrenar.py DATOS buscador --minutos 30
    python entrenar.py DATOS lector --minutos 30

El ritmo de aprendizaje depende del reloj y no del número de pasos: así el entrenamiento termina
cuando se le dice aunque el ordenador esté ocupado con otra cosa.
"""

from __future__ import annotations

import argparse
import copy
import math
import queue
import threading
import time
from pathlib import Path

import numpy as np
import torch
from preparar import IGNORE, POSITIVE, STATE_FACE, STATE_NONE, TILE
from redes import Finder, Reader, macs, normalize
from torch.nn import functional as F

from farol.vision.cards import CROP_H, CROP_W, STRIDE

GRID = TILE // STRIDE


class Shards:
    """Trozos de datos en disco que se leen como si fueran una sola lista."""

    def __init__(self, folder: Path, images: str, labels: str):
        names = sorted(p.name.removesuffix(f"_{images}.npy") for p in folder.glob(f"*_{images}.npy"))
        self.images = [np.load(folder / f"{n}_{images}.npy", mmap_mode="r") for n in names]
        self.labels = np.concatenate([np.load(folder / f"{n}_{labels}.npy") for n in names])
        sizes = np.array([len(a) for a in self.images])
        self.shard = np.repeat(np.arange(len(sizes)), sizes)
        self.row = np.concatenate([np.arange(s) for s in sizes])
        #: De qué tanda de datos es cada muestra (la semilla con la que se prepararon).
        self.round = np.repeat([int(n.split("_")[0]) for n in names], sizes)

    def __len__(self) -> int:
        return len(self.labels)

    def take(self, idx: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        return np.stack([self.images[self.shard[i]][self.row[i]] for i in idx]), self.labels[idx]


def stream(data: Shards, batch: int, seed: int, weights: np.ndarray | None = None, prepare=None):
    """Lotes al azar preparados en otro hilo, sin fin."""
    q: queue.Queue = queue.Queue(maxsize=6)

    def run() -> None:
        rng = np.random.default_rng(seed)
        while True:
            if weights is None:
                order = rng.permutation(len(data))
            else:
                order = rng.choice(len(data), len(data), p=weights / weights.sum())
            for k in range(0, len(order) - batch + 1, batch):
                x, y = data.take(np.sort(order[k : k + batch]))
                q.put((torch.from_numpy(x), prepare(y) if prepare else torch.from_numpy(y.astype(np.int64))))

    threading.Thread(target=run, daemon=True).start()
    while True:
        yield q.get()


# --- variaciones de color, las mismas para las dos redes -----------------------------------------


def augment(x: torch.Tensor, erase: float = 0.0) -> torch.Tensor:
    """Brillo, contraste, color y ruido al azar por imagen. Entra y sale en el rango de la red."""
    n = x.shape[0]
    if torch.rand(()) < 0.85:
        gain = 1 + 0.18 * torch.randn(n, 1, 1, 1) + 0.06 * torch.randn(n, 3, 1, 1)
        bias = 0.12 * torch.randn(n, 1, 1, 1)
        x = (x * gain.clamp(0.5, 1.6) + bias).clamp(-1, 1)
    if torch.rand(()) < 0.35:
        gray = x.mean(1, keepdim=True)
        keep = 1 - 0.9 * torch.rand(n, 1, 1, 1) * (torch.rand(n, 1, 1, 1) < 0.3)
        x = gray + (x - gray) * keep
    if torch.rand(()) < 0.3:
        x = x + torch.randn_like(x) * (0.06 * torch.rand(n, 1, 1, 1))
    if erase and torch.rand(()) < 0.6:
        h, w = x.shape[2:]
        for i in torch.nonzero(torch.rand(n) < erase).flatten().tolist():
            eh, ew = int(h * (0.1 + 0.2 * torch.rand(()))), int(w * (0.1 + 0.25 * torch.rand(())))
            # Solo se borra la mitad de abajo a la derecha: el índice suele estar arriba a la izquierda.
            y, z = int(h * 0.5 + torch.randint(0, int(h * 0.4), ())), int(w * 0.4 + torch.randint(0, int(w * 0.4), ()))
            x[i, :, y : y + eh, z : z + ew] = 2 * torch.rand(3, 1, 1) - 1
    return x


# --- buscador -------------------------------------------------------------------------------------


def finder_targets(boxes: np.ndarray):
    """De cajas a mapas: centro de cada carta, distancias a sus bordes y zonas que no cuentan."""
    n = len(boxes)
    heat = np.zeros((n, 3, GRID, GRID), np.float32)
    keep = np.ones((n, 3, GRID, GRID), np.float32)
    dist = np.zeros((n, 4, GRID, GRID), np.float32)
    weight = np.zeros((n, GRID, GRID), np.float32)
    grid = (np.arange(GRID) + 0.5) * STRIDE
    for i in range(n):
        for _, x0, y0, x1, y1, flag in boxes[i]:
            if flag == IGNORE:
                gx = (grid >= x0) & (grid <= x1)
                gy = (grid >= y0) & (grid <= y1)
                keep[i][:, gy[:, None] & gx[None]] = 0
        for c, x0, y0, x1, y1, flag in boxes[i]:
            if flag != POSITIVE:
                continue
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            sx, sy = max(2.2, (x1 - x0) / 7), max(2.2, (y1 - y0) / 7)
            g = np.exp(-(((grid - cx) / sx) ** 2) / 2)[None] * np.exp(-(((grid - cy) / sy) ** 2) / 2)[:, None]
            ix, iy = min(GRID - 1, int(cx / STRIDE)), min(GRID - 1, int(cy / STRIDE))
            g[iy, ix] = 1.0
            c = int(c)
            keep[i, c][g > 0.3] = 1
            np.maximum(heat[i, c], g, out=heat[i, c])
            here = g > np.maximum(weight[i], 0.45)
            weight[i][here] = g[here]
            for k, d in enumerate((grid[None] - x0, grid[:, None] - y0, x1 - grid[None], y1 - grid[:, None])):
                dist[i, k][here] = np.broadcast_to(d, (GRID, GRID))[here]
    return tuple(torch.from_numpy(a) for a in (heat, keep, dist, weight))


def finder_loss(out, target):
    logit, pred = (o.float() for o in out)
    heat, keep, dist, weight = target
    p = logit.sigmoid().clamp(1e-5, 1 - 1e-5)
    pos = heat.eq(1)
    n = pos.sum().clamp(min=1)
    loss_p = -((1 - p) ** 2 * p.log())[pos].sum()
    loss_n = -((1 - heat) ** 4 * p**2 * (1 - p).log() * keep * ~pos).sum()
    m = weight > 0
    w = weight[m]
    a = pred.permute(0, 2, 3, 1)[m]
    b = dist.permute(0, 2, 3, 1)[m].clamp(min=0)
    inter = (torch.minimum(a[:, 0], b[:, 0]) + torch.minimum(a[:, 2], b[:, 2])) * (
        torch.minimum(a[:, 1], b[:, 1]) + torch.minimum(a[:, 3], b[:, 3])
    )
    area = (a[:, 0] + a[:, 2]) * (a[:, 1] + a[:, 3]) + (b[:, 0] + b[:, 2]) * (b[:, 1] + b[:, 3])
    iou = inter / (area - inter).clamp(min=1)
    loss_b = ((1 - iou + 0.03 * (a - b).abs().sum(1)) * w).sum() / w.sum().clamp(min=1)
    good = (iou.detach() * w).sum() / w.sum().clamp(min=1)
    center = (loss_p + loss_n) / n
    return center + loss_b, {"centro": float(center.detach()), "iou": float(good)}


# --- lector ---------------------------------------------------------------------------------------


def reader_loss(out, y):
    state, rank, suit = (o.float() for o in out)
    face = y[:, 0] == STATE_FACE
    ok = face & (y[:, 3] == 1)
    dim = face & (y[:, 3] == 0)
    loss = F.cross_entropy(state, y[:, 0])
    lr = F.cross_entropy(rank[ok], y[ok, 1], label_smoothing=0.02)
    ls = F.cross_entropy(suit[ok], y[ok, 2], label_smoothing=0.02)
    loss = loss + lr + ls
    if dim.any():
        # Si no se ven el número o el palo, lo correcto es no estar seguro de nada.
        loss = loss + 0.15 * (-F.log_softmax(rank[dim], 1).mean() - F.log_softmax(suit[dim], 1).mean())
    good = (rank[ok].argmax(1) == y[ok, 1]) & (suit[ok].argmax(1) == y[ok, 2])
    return loss, {
        "carta": float(good.float().mean()),
        "estado": float((state.argmax(1) == y[:, 0]).float().mean()),
        "num": float(lr.detach()),
        "palo": float(ls.detach()),
    }


# --- bucle ----------------------------------------------------------------------------------------


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("datos")
    ap.add_argument("red", choices=["buscador", "lector"])
    ap.add_argument("--minutos", type=float, default=30)
    ap.add_argument("--hilos", type=int, default=2)
    ap.add_argument("--lote", type=int, default=0)
    ap.add_argument("--lr", type=float, default=2.5e-3)
    ap.add_argument("--desde", help="pesos de los que partir")
    ap.add_argument("--ultima", type=float, default=1, help="cuánto pesa la última tanda de datos frente a las demás")
    ap.add_argument("--salida")
    args = ap.parse_args()
    torch.set_num_threads(args.hilos)
    torch.manual_seed(0)
    root = Path(args.datos)
    train, val = root / "muestras" / "train", root / "muestras" / "val"
    finder = args.red == "buscador"
    if finder:
        net, batch = Finder(), args.lote or 32
        data, test = Shards(train, "tiles", "boxes"), Shards(val, "tiles", "boxes")
        feed, loss_fn, shape = stream(data, batch, 1, prepare=finder_targets), finder_loss, (TILE, TILE)
    else:
        net, batch = Reader(), args.lote or 128
        data, test = Shards(train, "crops", "codes"), Shards(val, "crops", "codes")
        # Las cartas legibles son las que hay que aprender a distinguir; el resto se enseña con menos.
        w = np.where(data.labels[:, 0] == STATE_NONE, 0.6, 1.0)
        w = np.where(data.round == data.round.max(), w * args.ultima, w)
        feed, loss_fn, shape = stream(data, batch, 1, w), reader_loss, (CROP_H, CROP_W)
    weights = sum(p.numel() for p in net.parameters()) / 1e3
    print(f"{args.red}: {weights:.0f}K pesos, {macs(net, *shape):.0f} MMAC, {len(data)} muestras", flush=True)
    if args.desde:
        net.load_state_dict(torch.load(args.desde))
    net = net.to(memory_format=torch.channels_last)
    ema = copy.deepcopy(net).eval()
    decay = [p for p in net.parameters() if p.dim() > 1]
    rest = [p for p in net.parameters() if p.dim() <= 1]
    opt = torch.optim.AdamW(
        [{"params": decay, "weight_decay": 0.03}, {"params": rest, "weight_decay": 0.0}], args.lr, betas=(0.9, 0.98)
    )
    out = Path(args.salida or root / f"{args.red}.pt")
    start, step, logs = time.time(), 0, []

    def evaluate() -> dict:
        rows = []
        with torch.no_grad():
            for k in range(0, min(len(test), 6400), batch):
                x, y = test.take(np.arange(k, min(k + batch, len(test))))
                y = finder_targets(y) if finder else torch.from_numpy(y.astype(np.int64))
                rows.append(loss_fn(ema(normalize(torch.from_numpy(x)).to(memory_format=torch.channels_last)), y)[1])
        return {k: float(np.mean([r[k] for r in rows])) for k in rows[0]}

    next_eval = 0.2
    while True:
        t = (time.time() - start) / (args.minutos * 60)
        if t >= 1:
            break
        lr = (
            args.lr * (min(1.0, step / 200) if t < 0.3 else 1.0) * (0.5 + 0.5 * math.cos(math.pi * t) if t > 0 else 1)
            + 1e-6
        )
        for g in opt.param_groups:
            g["lr"] = lr
        x, y = next(feed)
        x = augment(normalize(x), 0.0 if finder else 0.25).to(memory_format=torch.channels_last)
        with torch.autocast("cpu", dtype=torch.bfloat16):
            pred = net(x)
        loss, info = loss_fn(pred, y)
        opt.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(net.parameters(), 5.0)
        opt.step()
        step += 1
        with torch.no_grad():
            k = min(0.999, (1 + step) / (20 + step))
            for a, b in zip(ema.state_dict().values(), net.state_dict().values()):
                if a.dtype.is_floating_point:
                    a.lerp_(b, 1 - k)
                else:
                    a.copy_(b)
        logs.append(info)
        if step % 200 == 0:
            m = {k: round(float(np.mean([r[k] for r in logs[-200:]])), 4) for k in info}
            print(f"{step} t={t:.2f} lr={lr:.5f} {step * batch / (time.time() - start):.0f}/s {m}", flush=True)
        if t > next_eval:
            next_eval += 0.2
            print("  val", {k: round(v, 4) for k, v in evaluate().items()}, flush=True)
            torch.save(ema.state_dict(), out)
    print("  final", {k: round(v, 4) for k, v in evaluate().items()}, step, "pasos")
    torch.save(ema.state_dict(), out)


if __name__ == "__main__":
    main()
