"""Arranca Farol: `farol` (o `python -m farol`) abre la página en el navegador."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import sys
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

    from .vision.table import TableReader

    view = TableReader().interpret(np.asarray(Image.open(path).convert("RGB")))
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
    args = parser.parse_args()
    if args.leer:
        _read(args.leer)
        return
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_run(args.puerto, not args.sin_navegador))


if __name__ == "__main__":
    main()
