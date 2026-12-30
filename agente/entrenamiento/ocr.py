"""Prepara los modelos que leen texto (PP-OCRv6 tiny de PaddleOCR, licencia Apache 2.0).

    python ocr.py ../farol/modelos

El lector original distingue 6.900 caracteres, casi todos chinos. En una mesa de póker sobran, pesan
la mitad del modelo y a veces ganan a la letra buena, así que se quedan solo los nuestros.
"""

from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

import numpy as np
import onnx
from onnx import numpy_helper

BASE = "https://huggingface.co/PaddlePaddle/{}/resolve/main/{}"
KEEP = (
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~ áéíóúüñÁÉÍÓÚÜÑçÇàèìòùÀÈÌÒÙâêîôûäëïöÄËÏÖãõÃÕ¿€£¥¢•·×°♠♥♦♣…–—’"
)


def fetch(model: str, name: str) -> bytes:
    with urllib.request.urlopen(BASE.format(model, name), timeout=120) as r:
        return r.read()


def characters(config: str) -> list[str]:
    """Lista de caracteres del modelo, en el orden de sus salidas (la 0 es «nada»)."""
    out = []
    for line in config[config.index("character_dict") :].splitlines()[1:]:
        item = line.strip()
        if not item.startswith("-"):
            break
        c = item[2:]
        if len(c) >= 3 and c[0] == c[-1] == "'":
            c = c[1:-1].replace("''", "'")
        elif len(c) >= 3 and c[0] == c[-1] == '"':
            c = c[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        out.append(c)
    return ["", *out, " "]


def prune(model: onnx.ModelProto, chars: list[str]) -> onnx.ModelProto:
    pick = [0] + [i for i, c in enumerate(chars) if c and c in KEEP and chars.index(c) == i]
    size = len(chars)
    for init in model.graph.initializer:
        a = numpy_helper.to_array(init)
        if a.shape and a.shape[-1] == size:
            init.CopyFrom(numpy_helper.from_array(np.ascontiguousarray(a[..., pick]), init.name))
    dim = model.graph.output[0].type.tensor_type.shape.dim[2]
    dim.dim_value = len(pick)
    used = {name for node in model.graph.node for name in node.input}
    for init in [i for i in model.graph.initializer if i.name not in used]:
        model.graph.initializer.remove(init)
    entry = model.metadata_props.add()
    entry.key, entry.value = "caracteres", "".join(chars[i] for i in pick[1:])
    return model


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "../farol/modelos")
    out.mkdir(parents=True, exist_ok=True)
    (out / "texto_buscar.onnx").write_bytes(fetch("PP-OCRv6_tiny_det_onnx", "inference.onnx"))
    rec = "PP-OCRv6_tiny_rec_onnx"
    model = onnx.load_from_string(fetch(rec, "inference.onnx"))
    model = prune(model, characters(fetch(rec, "inference.yml").decode("utf8")))
    onnx.checker.check_model(model)
    onnx.save(model, out / "texto_leer.onnx")
    for f in sorted(out.glob("texto_*.onnx")):
        print(f.name, f"{f.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
