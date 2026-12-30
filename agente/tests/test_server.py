"""El servidor local: quién puede hablar con él y qué hace el piloto cuando se lo piden desde la página."""

import asyncio
import json

import pytest
from aiohttp import ClientSession, WSServerHandshakeError
from fake_app import FakeApp
from test_pilot import FakeSource

from farol import service as service_module
from farol.server import Server, serve
from farol.service import Service, clean_settings


def run(tmp_path, scenario, **service_changes):
    """Arranca un servidor de verdad en un puerto libre y ejecuta el guion."""

    async def main():
        service = Service(folder=tmp_path)
        for name, value in service_changes.items():
            setattr(service, name, value)
        runner, port = await serve(18787, Server(service))
        try:
            async with ClientSession(f"http://127.0.0.1:{port}") as http:
                await asyncio.wait_for(scenario(http, service, port), 30)
        finally:
            await runner.cleanup()

    asyncio.run(main())


def test_serves_the_page_and_the_brain(tmp_path):
    async def scenario(http, _service, _port):
        async with http.get("/") as r:
            assert r.status == 200 and "Farol" in await r.text()
            assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
        async with http.get("/js/app.js") as r:
            assert r.status == 200 and "javascript" in r.content_type
        async with http.get("/modelos/farol.wasm") as r:
            assert r.status == 200 and r.content_type == "application/wasm"
        for hidden in ("/modelos/cartas.onnx", "/../brain.py", "/%2e%2e/brain.py", "/api/captura.jpg"):
            async with http.get(hidden) as r:
                assert r.status == 404, hidden

    run(tmp_path, scenario)


def test_rejects_other_pages(tmp_path):
    async def scenario(http, _service, port):
        async with http.get("/api/estado") as r:
            assert r.status == 200
        # Otra web que apunte su dominio a este ordenador, o que lo llame desde el navegador.
        for headers in (
            {"Host": f"malo.example:{port}"},
            {"Origin": "https://malo.example"},
            {"Origin": "null"},
            {"Sec-Fetch-Site": "cross-site"},
        ):
            async with http.get("/api/estado", headers=headers) as r:
                assert r.status == 403, headers
        with pytest.raises(WSServerHandshakeError):
            await http.ws_connect("/api/ws", headers={"Origin": "https://malo.example"})

    run(tmp_path, scenario)


async def until(ws, wanted, seconds=10):
    """Lee mensajes hasta encontrar uno que cumpla la condición."""

    async def read():
        while True:
            message = await ws.receive_json()
            if wanted(message):
                return message

    return await asyncio.wait_for(read(), seconds)


def test_plays_from_the_page(brain, tmp_path, monkeypatch):
    source = FakeSource(FakeApp(brain, 4, seed=8))
    source.advance()
    monkeypatch.setattr(service_module, "open_source", lambda settings: source)

    class Reader:
        def interpret(self, img, profile):
            return source.interpret(img)

    async def scenario(http, service, _port):
        ws = await http.ws_connect("/api/ws")
        first = await until(ws, lambda m: m["type"] == "estado")
        assert not first["running"]
        await ws.send_json({"do": "ajustes", "settings": {"blinds": [10, 20], "margin": 0}})
        assert (await until(ws, lambda m: m["type"] == "estado"))["settings"]["blinds"] == [10, 20]
        await ws.send_json({"do": "empezar"})
        advice = await until(ws, lambda m: m["type"] == "piloto" and m["pilot"]["phase"] == "consejo")
        assert advice["pilot"]["analysis"]["choices"] and source.clicks == []
        async with http.get("/api/captura.jpg") as r:
            assert r.status == 200 and (await r.read())[:2] == b"\xff\xd8"
        await ws.send_json({"do": "jugar", "on": True})
        await until(ws, lambda m: m["type"] == "piloto" and m["pilot"]["phase"] == "pulsando")
        assert source.clicks
        # Al cerrar la página nadie podría frenarlo: deja de jugar.
        await ws.close()
        await asyncio.sleep(0.1)
        assert not service.pilot.options.play

    run(tmp_path, scenario, _tools=(Reader(), brain))


def test_answers_nonsense_politely(tmp_path):
    async def scenario(http, _service, _port):
        ws = await http.ws_connect("/api/ws")
        await until(ws, lambda m: m["type"] == "estado")
        for text in ("{", "[]", '{"do": "borrar_todo"}', '{"do": "ajustes"}', '{"do": "jugar"}', '"x"'):
            await ws.send_str(text)
            assert "no entiendo" in (await until(ws, lambda m: m["type"] == "error"))["message"]

    run(tmp_path, scenario)


def test_settings_are_cleaned():
    odd = {
        "source": {"kind": "rm -rf", "monitor": -3, "region": [0, 0, 5, 1]},
        "blinds": [20, 10],
        "margin": "x",
        "max_hands": True,
    }
    clean = clean_settings(odd)
    assert clean == clean_settings({})
    good = {
        "source": {"kind": "android", "serial": "abc", "region": [0, 0.1, 0.5, 0.5]},
        "blinds": [0.5, 1],
        "margin": 0,
        "max_hands": 40,
    }
    clean = clean_settings(json.loads(json.dumps(good)))
    assert clean["source"] == {"kind": "android", "monitor": 1, "serial": "abc", "region": [0, 0.1, 0.5, 0.5]}
    assert clean["blinds"] == [0.5, 1] and clean["margin"] == 0 and clean["max_hands"] == 40


def test_playing_style_is_cleaned():
    odd = clean_settings({"style": {"risk": 7, "bluffs": True, "hands": -1, "friends": "raros"}})["style"]
    assert odd == {"risk": 0, "bluffs": 0, "hands": -1, "friends": "normales"}
    assert clean_settings({"style": "x"}) == clean_settings({})
