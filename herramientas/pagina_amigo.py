"""Farol en :8788 con una página de un amigo de mentira en :8790, que le cuenta una partida entera."""
import asyncio, pathlib, sys, tempfile

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "agente/tests"))
from aiohttp import web
from fake_app import BOARD, FakeApp

from farol.brain import Brain
from farol.server import Server, serve
from farol.service import Service

brain = Brain()
app = FakeApp(brain, 6, seed=8, sb=1, bb=2, stack=200)
app.step()
PAGE = """<!doctype html><meta charset=utf-8><title>Mesa del amigo</title><h1>Mesa del amigo</h1>
<p>Marcador: «Tú» juega con ayuda de Farol.</p><p id=r></p><div id=b></div><script>
async function pinta(a) {
  const m = await (await fetch('/mano' + (a ? '?a=' + a : ''))).json();
  try { r.textContent = await (await fetch('http://127.0.0.1:8788/api/mesa', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify(m.hand)})).text(); } catch (e) { r.textContent = e; }
  b.replaceChildren(...m.moves.map((x) => { const k = document.createElement('button');
    k.textContent = x; k.onclick = () => pinta(x); return k; }));
}
pinta();</script>"""


async def hand(request):
    if a := request.query.get("a"):
        if app.state["over"]:
            app.new_hand()
        else:
            app.apply(a)
        app.step()
    s, h = app.state, app.hand
    out = {**h, "id": app.hands, "help_shown": True, "board": h["board"][: BOARD.get(s["street"], 5)]}
    out["players"] = [{k: v for k, v in p.items() if k != "cards" or not i} for i, p in enumerate(h["players"])]
    if s["over"]:
        me = s["players"][0]
        out["result"] = me.get("won", 0) - me["paid"]
        moves = ["otra"]
    else:
        legal = s["legal"]
        moves = (["f", "c"] if legal["to_call"] else ["x"]) + ([f"r{legal['min_raise']:g}"] if legal["min_raise"] else [])
    return web.json_response({"hand": out, "moves": moves})


async def main():
    service = Service(folder=pathlib.Path(tempfile.mkdtemp()))
    service._brain = brain
    await serve(8788, Server(service))
    site = web.Application()
    site.add_routes([web.get("/mano", hand), web.get("/", lambda r: web.Response(text=PAGE, content_type="text/html"))])
    runner = web.AppRunner(site)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 8790).start()
    print("Farol: http://127.0.0.1:8788  Página del amigo: http://127.0.0.1:8790", flush=True)
    await asyncio.Event().wait()


asyncio.run(main())
