"""Arranca Farol: `farol` (o `python -m farol`) abre la página en el navegador."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import sys
import time
import webbrowser
from dataclasses import asdict
from pathlib import Path


async def _already_open(port: int) -> bool:
    """Si ya hay un Farol en marcha. Un segundo usaría otro puerto y la página del amigo no lo encontraría."""
    from aiohttp import ClientError, ClientSession, ClientTimeout

    try:
        async with (
            ClientSession(timeout=ClientTimeout(total=2)) as http,
            http.get(f"http://127.0.0.1:{port}/api/estado") as answer,
        ):
            return "farol" in await answer.json()
    except (ClientError, OSError, ValueError, TypeError, asyncio.TimeoutError):
        return False


async def _run(port: int, browser: bool) -> None:
    from .server import serve

    if await _already_open(port):
        print("Farol ya estaba abierto.")
        if browser:
            webbrowser.open(f"http://127.0.0.1:{port}/#directo")
        return
    runner, port = await serve(port)
    url = f"http://127.0.0.1:{port}/"
    print(f"Farol está en marcha: {url}\nDeja esta ventana abierta. Para cerrar Farol, ciérrala.", flush=True)
    if browser:
        webbrowser.open(f"{url}#directo")
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()


def _read(path: Path) -> None:
    """Enseña lo que se entiende de una captura guardada: sirve para comprobar una app nueva."""
    import numpy as np
    from PIL import Image

    from .timing import clock
    from .vision.table import TableReader

    img = np.asarray(Image.open(path).convert("RGB"))
    reader = TableReader()
    clock.turn_on(None)
    start = time.perf_counter()
    view = reader.interpret(img)
    first = time.perf_counter() - start
    clock.take()
    # La segunda vez los modelos ya están abiertos: es lo que tarda de verdad durante la partida.
    start = time.perf_counter()
    view = reader.interpret(img)
    again = time.perf_counter() - start
    phases = clock.take()["fases"]
    clock.turn_off()
    seen = {
        "tus cartas": view.hole,
        "mesa": view.board,
        "bote": view.pot,
        "te toca": view.my_turn,
        "botones": {k: [b.text, b.amount] for k, b in view.buttons.items()},
        "cuesta seguir": view.to_call,
        "tus fichas": view.hero_stack,
        "rivales": [{k: v for k, v in asdict(s).items() if k not in ("box", "regions")} for s in view.seats],
        "seguridad": round(view.confidence, 3),
        "problemas": view.problems,
        "tiempos_ms": {
            "primera_lectura": round(1000 * first),
            "lectura": round(1000 * again),
            **{k: round(1000 * sum(v)) for k, v in phases.items()},
        },
    }
    print(json.dumps(seen, ensure_ascii=False, indent=2))


def main() -> None:
    if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
        # La consola de Windows no siempre habla UTF-8.
        sys.stdout.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(prog="farol", description="Asistente de Texas Hold’em: analiza la mesa y recomienda; quien juega eres tú.")
    parser.add_argument("--puerto", type=int, default=8787, help="puerto de la página (8787)")
    parser.add_argument("--sin-navegador", action="store_true", help="no abrir el navegador")
    parser.add_argument(
        "--leer", type=Path, metavar="CAPTURA", help="enseñar lo que se entiende de una captura y salir"
    )
    parser.add_argument(
        "--tiempos",
        nargs="?",
        const="ver",
        choices=("ver", "borrar"),
        help="resumir los tiempos medidos y salir; con «borrar», empezar a medir de cero",
    )
    args = parser.parse_args()
    if args.tiempos:
        from .storage import data_dir
        from .timing import load, report

        path = data_dir() / "registro" / "tiempos.jsonl"
        if args.tiempos == "borrar":
            path.unlink(missing_ok=True)
            print("Tiempos borrados. Lo que juegues a partir de ahora se mide desde cero.")
            return
        print(report(load(path)))
        print(f"\n(Archivo: {path})")
        return
    if args.leer:
        _read(args.leer)
        return
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_run(args.puerto, not args.sin_navegador))


if __name__ == "__main__":
    main()
