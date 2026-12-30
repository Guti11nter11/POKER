"""Las dos redes: el buscador (¿dónde hay cartas?) y el lector (¿qué carta es?).

Convoluciones normales y pocas capas: en procesador rinden más que las redes de móvil y se
entrenan en minutos sin tarjeta gráfica.
"""

from __future__ import annotations

import torch
from torch import nn
from torch.nn import functional as F

from farol.vision.cards import CROP_H, CROP_W


def conv(i: int, o: int, k: int = 3, s: int = 1) -> nn.Sequential:
    return nn.Sequential(nn.Conv2d(i, o, k, s, k // 2, bias=False), nn.BatchNorm2d(o), nn.ReLU(inplace=True))


class Residual(nn.Module):
    def __init__(self, c: int):
        super().__init__()
        self.a = conv(c, c)
        self.b = nn.Sequential(nn.Conv2d(c, c, 3, 1, 1, bias=False), nn.BatchNorm2d(c))

    def forward(self, x):
        return F.relu(x + self.b(self.a(x)), inplace=True)


class Finder(nn.Module):
    """Mapa de centros por clase (carta, dorso, repartidor) y distancia a los cuatro bordes."""

    def __init__(self, c=(16, 32, 64, 96)):
        super().__init__()
        self.stem = nn.Sequential(conv(3, c[0], s=2), conv(c[0], c[1], s=2))
        self.s4 = Residual(c[1])
        self.s8 = nn.Sequential(conv(c[1], c[2], s=2), Residual(c[2]), Residual(c[2]))
        self.s16 = nn.Sequential(conv(c[2], c[3], s=2), Residual(c[3]), Residual(c[3]))
        self.up8 = nn.Conv2d(c[3], c[2], 1)
        self.mix8 = conv(c[2], c[2])
        self.up4 = nn.Conv2d(c[2], c[1], 1)
        self.mix4 = conv(c[1], c[1])
        self.heat = nn.Conv2d(c[1], 3, 1)
        self.dist = nn.Conv2d(c[1], 4, 1)
        nn.init.constant_(self.heat.bias, -4.0)

    def forward(self, x):
        a = self.s4(self.stem(x))
        b = self.s8(a)
        c = self.s16(b)
        b = self.mix8(b + F.interpolate(self.up8(c), scale_factor=2.0, mode="nearest"))
        a = self.mix4(a + F.interpolate(self.up4(b), scale_factor=2.0, mode="nearest"))
        return self.heat(a), F.softplus(self.dist(a)) * 16.0


class Reader(nn.Module):
    """Tres respuestas por recorte: qué hay (carta, dorso, nada), número y palo."""

    def __init__(self, c=(24, 48, 96, 128), hidden: int = 128, drop: float = 0.2):
        super().__init__()
        self.body = nn.Sequential(
            conv(3, c[0], s=2),
            conv(c[0], c[1], s=2),
            Residual(c[1]),
            conv(c[1], c[2], s=2),
            Residual(c[2]),
            Residual(c[2]),
            conv(c[2], c[3], s=2),
            Residual(c[3]),
            conv(c[3], 48, k=1),
        )
        cells = -(-CROP_H // 16) * -(-CROP_W // 16)
        self.head = nn.Sequential(nn.Flatten(), nn.Dropout(drop), nn.Linear(48 * cells, hidden), nn.ReLU(inplace=True))
        self.drop = nn.Dropout(drop)
        self.state = nn.Linear(hidden, 3)
        self.rank = nn.Linear(hidden, 13)
        self.suit = nn.Linear(hidden, 4)

    def forward(self, x):
        h = self.drop(self.head(self.body(x)))
        return self.state(h), self.rank(h), self.suit(h)


def normalize(x: torch.Tensor) -> torch.Tensor:
    """De bytes RGB (N, alto, ancho, 3) a lo que esperan las redes."""
    return x.permute(0, 3, 1, 2).float() / 127.5 - 1.0


def macs(net: nn.Module, h: int, w: int) -> float:
    total = 0

    def hook(m, _, out):
        nonlocal total
        total += m.weight.numel() * (out.shape[2] * out.shape[3] if out.dim() == 4 else 1)

    hooks = [m.register_forward_hook(hook) for m in net.modules() if isinstance(m, (nn.Conv2d, nn.Linear))]
    training = net.training
    net.eval()
    with torch.no_grad():
        net(torch.zeros(1, 3, h, w))
    net.train(training)
    for k in hooks:
        k.remove()
    return total / 1e6
