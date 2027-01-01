"""Servidor local: enseña la página y la conecta con el piloto.

Solo escucha en este ordenador. Además comprueba de dónde viene cada petición, para que ninguna otra
página abierta en el navegador pueda ver la pantalla.
"""

from __future__ import annotations

import asyncio
import json
import logging
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from aiohttp import WSMsgType, web

from .brain import MODELS, BrainError
from .link import LinkError
from .screen import SourceError
from .service import Service

WEB = Path(__file__).parent / "web"
#: Únicos modelos que la página puede descargar.
SHARED = ("farol.wasm", "plan.bin")

#: Por aquí cuenta la mano la página de la partida.
LINK = "/api/mesa"

log = logging.getLogger("farol")


def _version() -> str:
    try:
        return version("farol")
    except PackageNotFoundError:
        return "desarrollo"


@web.middleware
async def _guard(request: web.Request, handler):
    """Rechaza lo que no venga de la propia página."""
    host = request.host.rsplit(":", 1)[0]
    if host not in ("127.0.0.1", "localhost"):
        raise web.HTTPForbidden(text="Farol solo atiende a este ordenador.")
    if request.path == LINK:
        # Tiene sus propias reglas: solo entra la página que el usuario ha escrito en los ajustes.
        return await handler(request)
    origin = request.headers.get("Origin")
    if origin is not None and origin != f"http://{request.host}":
        raise web.HTTPForbidden(text="Petición de otra página.")
    if request.path.startswith("/api/") and request.headers.get("Sec-Fetch-Site", "same-origin") not in (
        "same-origin",
        "none",
    ):
        raise web.HTTPForbidden(text="Petición de otra página.")
    response = await handler(request)
    if not response.prepared:
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; connect-src 'self' ws://127.0.0.1:* ws://localhost:*; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        )
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


class Server:
    def __init__(self, service: Service | None = None):
        self._clients: set[web.WebSocketResponse] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self.service = service or Service()
        self.service.notify = self._notify
        self.app = web.Application(middlewares=[_guard], client_max_size=64 * 1024)
        self.app.add_routes(
            [
                web.get("/", self._index),
                web.get("/api/estado", self._state),
                web.get("/api/captura.jpg", self._frame),
                web.get("/api/calibracion.jpg", self._calibration),
                web.get("/api/pantalla.jpg", self._preview),
                web.get("/api/ws", self._socket),
                web.post(LINK, self._link),
                web.options(LINK, self._link),
                *(web.get(f"/modelos/{name}", self._model) for name in SHARED),
                web.static("/", WEB),
            ]
        )
        self.app.on_startup.append(self._started)
        self.app.on_shutdown.append(self._ending)

    async def _started(self, _app: web.Application) -> None:
        self._loop = asyncio.get_running_loop()

    async def _ending(self, _app: web.Application) -> None:
        await asyncio.to_thread(self.service.halt)
        for ws in set(self._clients):
            await ws.close()

    # --- Páginas y archivos -----------------------------------------------------------------------

    async def _index(self, _request: web.Request) -> web.StreamResponse:
        return web.FileResponse(WEB / "index.html")

    async def _model(self, request: web.Request) -> web.StreamResponse:
        return web.FileResponse(MODELS / request.path.rsplit("/", 1)[1])

    async def _state(self, _request: web.Request) -> web.Response:
        return web.json_response({"farol": _version()})

    async def _frame(self, _request: web.Request) -> web.Response:
        data = await asyncio.to_thread(self.service.frame)
        if data is None:
            raise web.HTTPNotFound(text="Aún no hay ninguna captura.")
        return web.Response(body=data, content_type="image/jpeg", headers={"Cache-Control": "no-store"})

    async def _calibration(self, _request: web.Request) -> web.Response:
        data = await asyncio.to_thread(self.service.calibration_picture)
        if data is None:
            raise web.HTTPNotFound(text="Todavía no hay ninguna captura buena de la mesa.")
        return web.Response(body=data, content_type="image/jpeg", headers={"Cache-Control": "no-store"})

    async def _preview(self, request: web.Request) -> web.Response:
        q = request.query
        monitor = int(q["monitor"]) if q.get("monitor", "").isdigit() else 1
        source = {"kind": q.get("kind"), "serial": q.get("serial"), "monitor": monitor}
        try:
            data = await asyncio.to_thread(self.service.preview, source)
        except SourceError as e:
            return web.Response(status=503, text=str(e))
        return web.Response(body=data, content_type="image/jpeg", headers={"Cache-Control": "no-store"})

    async def _link(self, request: web.Request) -> web.Response:
        """La página de la partida, en otra dirección. Solo se le dice si se ha entendido el mensaje."""
        page = self.service.settings["source"]["page"]
        if page is None or request.headers.get("Origin") != page:
            raise web.HTTPForbidden(text="Esta página no es la que está escrita en los ajustes de Farol.")
        headers = {"Access-Control-Allow-Origin": page, "Vary": "Origin", "Cache-Control": "no-store"}
        if request.method == "OPTIONS":
            headers |= {
                "Access-Control-Allow-Methods": "POST",
                "Access-Control-Allow-Headers": "Content-Type",
                "Access-Control-Allow-Private-Network": "true",
            }
            return web.Response(status=204, headers=headers)
        try:
            await asyncio.to_thread(self.service.receive, await request.json())
        except LinkError as e:
            return web.json_response({"ok": False, "error": str(e)}, status=422, headers=headers)
        except ValueError:
            return web.json_response({"ok": False, "error": "Eso no es JSON."}, status=400, headers=headers)
        return web.json_response({"ok": True}, headers=headers)

    # --- Conversación con la página ---------------------------------------------------------------

    def _notify(self, message: dict) -> None:
        """Reparte una novedad entre las páginas abiertas. Se puede llamar desde cualquier hilo."""
        if self._loop and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(lambda: self._loop.create_task(self._broadcast(message)))

    async def _broadcast(self, message: dict) -> None:
        text = json.dumps(message, ensure_ascii=False)
        for ws in set(self._clients):
            try:
                await asyncio.wait_for(ws.send_str(text), 5)
            except (ConnectionError, asyncio.TimeoutError, RuntimeError):
                self._clients.discard(ws)

    async def _socket(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=64 * 1024)
        await ws.prepare(request)
        self._clients.add(ws)
        try:
            await ws.send_json(self.service.status())
            async for message in ws:
                if message.type == WSMsgType.TEXT:
                    await self._order(ws, message.data)
        finally:
            self._clients.discard(ws)
        return ws

    async def _order(self, ws: web.WebSocketResponse, text: str) -> None:
        s = self.service
        try:
            data = json.loads(text)
            order = data.get("do") if isinstance(data, dict) else None
            actions = {
                "fuentes": s.sources,
                "ajustes": lambda: s.change(data["settings"]),
                "empezar": s.start,
                "parar": s.stop,
                "guardar": s.save_shot,
                "olvidar": lambda: s.forget(data["what"]),
                "calibrar_ok": s.confirm_calibration,
                "calibrar_otra": s.recalibrate,
                "calibrar_anterior": s.restore_profile,
            }
            if order not in actions:
                raise ValueError("orden desconocida")
            answer = await asyncio.to_thread(actions[order])
            if order == "fuentes":
                await ws.send_json(answer)
            elif order == "guardar":
                await ws.send_json({"type": "guardada", "path": answer})
        except (SourceError, BrainError, FileNotFoundError) as e:
            await ws.send_json({"type": "error", "message": str(e)})
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning("orden no válida: %s", e)
            await ws.send_json({"type": "error", "message": "La página ha pedido algo que no entiendo. Recárgala."})


async def serve(port: int, server: Server | None = None) -> tuple[web.AppRunner, int]:
    """Arranca en el primer puerto libre a partir de `port`. Devuelve el servidor y su puerto."""
    server = server or Server()
    runner = web.AppRunner(server.app, access_log=None, shutdown_timeout=2)
    await runner.setup()
    for candidate in range(port, port + 20):
        try:
            await web.TCPSite(runner, "127.0.0.1", candidate).start()
            return runner, candidate
        except OSError:
            continue
    await runner.cleanup()
    raise OSError(f"No hay ningún puerto libre entre {port} y {port + 19}.")
