"""Convierte las redes entrenadas en los modelos que usa Farol.

    python exportar.py DATOS --salida ../farol/modelos

Dentro del modelo van también el ajuste de colores y las probabilidades ya calibradas, para que el
programa solo tenga que darle bytes. Los pesos se guardan con 16 bits: ocupan la mitad y al abrir el
modelo vuelven a 32, así que no se pierde ni velocidad ni acierto.
"""

from __future__ import annotations

import argparse
import json
import warnings
from pathlib import Path

import numpy as np
import onnx
import torch
from onnx import TensorProto, helper, numpy_helper
from redes import Finder, Reader, normalize
from torch import nn

from farol.vision.cards import CROP_H, CROP_W


class FinderGraph(nn.Module):
    def __init__(self, net: Finder):
        super().__init__()
        self.net = net

    def forward(self, x):
        heat, dist = self.net(normalize(x))
        return heat.sigmoid(), dist


class ReaderGraph(nn.Module):
    """Una sola salida: 3 estados, 13 números y 4 palos, cada grupo con probabilidades que suman 1."""

    def __init__(self, net: Reader, temperature: list[float]):
        super().__init__()
        self.net, self.temperature = net, temperature

    def forward(self, x):
        parts = [(o / t).softmax(1) for o, t in zip(self.net(normalize(x)), self.temperature)]
        return torch.cat(parts, 1)


def shrink(model: onnx.ModelProto) -> onnx.ModelProto:
    """Pasa los pesos a 16 bits con una conversión delante de cada uno."""
    casts = []
    for init in list(model.graph.initializer):
        a = numpy_helper.to_array(init)
        if a.dtype != np.float32 or a.size < 32:
            continue
        name = init.name
        init.CopyFrom(numpy_helper.from_array(a.astype(np.float16), f"{name}_16"))
        casts.append(helper.make_node("Cast", [f"{name}_16"], [name], to=TensorProto.FLOAT))
    nodes = list(model.graph.node)
    del model.graph.node[:]
    model.graph.node.extend(casts + nodes)
    return model


def export(net: nn.Module, sample: torch.Tensor, path: Path, outputs: list[str], axes: dict) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        torch.onnx.export(
            net.eval(),
            (sample,),
            str(path),
            input_names=["x"],
            output_names=outputs,
            dynamic_axes=axes,
            opset_version=17,
            dynamo=False,
        )
    model = shrink(onnx.load(path))
    onnx.checker.check_model(model)
    onnx.save(model, path)
    print(path.name, f"{path.stat().st_size / 1e6:.2f} MB")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("datos")
    ap.add_argument("--salida", default="../farol/modelos")
    args = ap.parse_args()
    root, out = Path(args.datos), Path(args.salida)
    out.mkdir(parents=True, exist_ok=True)
    if (root / "buscador.pt").exists():
        finder = Finder()
        finder.load_state_dict(torch.load(root / "buscador.pt"))
        axes = {
            "x": {0: "n", 1: "alto", 2: "ancho"},
            "centros": {0: "n", 2: "a", 3: "b"},
            "bordes": {0: "n", 2: "a", 3: "b"},
        }
        export(
            FinderGraph(finder),
            torch.zeros(1, 160, 160, 3, dtype=torch.uint8),
            out / "cartas_buscar.onnx",
            ["centros", "bordes"],
            axes,
        )
    if (root / "lector.pt").exists():
        reader = Reader()
        reader.load_state_dict(torch.load(root / "lector.pt"))
        # Lo escribe evaluar.py --calibrar. Sin él, las probabilidades salen tal cual.
        cal = root / "calibracion.json"
        temperature = json.loads(cal.read_text())["temperatura"] if cal.exists() else [1.0, 1.0, 1.0]
        sample = torch.zeros(1, CROP_H, CROP_W, 3, dtype=torch.uint8)
        export(
            ReaderGraph(reader, temperature),
            sample,
            out / "cartas.onnx",
            ["probabilidades"],
            {"x": {0: "n"}, "probabilidades": {0: "n"}},
        )


if __name__ == "__main__":
    main()
