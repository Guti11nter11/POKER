"""Abre los modelos que viajan dentro del paquete."""

from __future__ import annotations

from pathlib import Path

import onnxruntime as ort

MODEL_DIR = Path(__file__).resolve().parent.parent / "modelos"


def open_model(name: str, threads: int = 2) -> ort.InferenceSession:
    """Sesión de onnxruntime en procesador, sin acaparar la máquina: a la vez está jugando la partida."""
    path = MODEL_DIR / name
    if not path.is_file():
        raise FileNotFoundError(f"Falta el modelo {path.name}. Vuelve a instalar Farol o genera los modelos.")
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    options.log_severity_level = 3
    # Sin esto los hilos se quedan dando vueltas entre un modelo y el siguiente y se estorban.
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
