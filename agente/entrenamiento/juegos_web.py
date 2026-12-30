"""Juega solo a juegos de póker web de otros autores y guarda capturas con lo que de verdad había.

    python juegos_web.py DATOS SALIDA --juego tren --fotos 40 --semilla 1 [--tamano 1280x800]

Sirven para medir la visión con mesas que nadie de este proyecto ha dibujado. Cada captura va con un
JSON que dice las cartas, los botones y las fichas, sacado del propio juego y no de mirar la imagen.
Los juegos se abren sin conexión en un Chromium aparte; no se instala ni se ejecuta nada en el equipo.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import random
from pathlib import Path

from descargar import npm
from playwright.sync_api import Error, Page, sync_playwright

PACKAGES = {
    "tren": "@screenjoy/night-train-poker@0.5.2",
    "motor": "@screenjoy/runtime@0.5.2",
    "bowery": "@imperialbower/bowery@0.4.0",
}
_TRAIN = """<!doctype html><script type="importmap">{"imports":{"@screenjoy/runtime":"/motor/dist/index.js"}}</script>
<style>html,body{margin:0;height:100%;background:#111}</style>
<TAG id="juego" seed="SEED" speed="6" style="height:100vh;display:block"></TAG>
<script type="module">import "/tren/dist/FILE"</script>"""
_WIRE = """<!doctype html><style>html,body{margin:0}</style><script type="module" src="/bowery/bowery.js"></script>
<bowery-table id="juego" style="display:block;width:100vw"><script type="application/yaml">
mode: play
seat: 0
table: { stakes: { small_blind: 50.0, big_blind: 100.0 } }
players:
  - { seat: 0, name: You, stack: 10000 }
  - { seat: 1, stack: 10000, bot: tight_aggressive }
  - { seat: 2, stack: 8000, bot: tight_aggressive }
  - { seat: 3, stack: 9000, bot: tight_aggressive }
  - { seat: 4, stack: 12000, bot: maniac }
</script></bowery-table>"""
PAGES = {
    "tren": _TRAIN.replace("TAG", "night-train-poker").replace("FILE", "index.js"),
    "taberna": _TRAIN.replace("TAG", "tavern-poker").replace("FILE", "tavern/index.js"),
    "alambre": _WIRE,
}

_BOXES = """
const root = document.getElementById('juego').shadowRoot;
const all = (s, r = root) => [...r.querySelectorAll(s)];
const box = e => { const b = e.getBoundingClientRect(); return [b.x, b.y, b.width, b.height].map(Math.round); };
const num = t => { const m = (t || '').replace(/,/g, '').match(/\\d+/); return m ? +m[0] : null; };
"""
#: Lo que hay en la mesa según el propio juego. Los asientos van en el orden en que corre el turno.
TRUTH = {
    "tren": """() => {
  const e = document.getElementById('juego'); if (!e?.game || e.page) return null;""" + _BOXES + """
  const code = c => '23456789TJQKA'[c % 13] + 'cdhs'[Math.floor(c / 13)];
  const h = e.game.hand, you = h.players[0], over = h.awards.length > 0;
  const buttons = {}, area = {};
  if (h.actor === 0 && !over) for (const b of all('.actions button')) {
    const t = b.textContent.trim();
    const kind = b.dataset.go === 'fold' ? 'fold' : b.dataset.go === 'raise' ? (/^Bet/.test(t) ? 'bet' : 'raise')
      : /^Check/.test(t) ? 'check' : /^All/.test(t) ? 'allin' : 'call';
    buttons[kind] = num(t); area[kind] = box(b);
  }
  const names = all('.seat .plaque strong').map(s => s.firstChild.textContent);
  return {
    over, my_turn: h.actor === 0 && !over, buttons, area,
    hole: you.hole.map(code), board: h.board.map(code), pot: num(all('.pot b')[0].textContent),
    hero_stack: you.stack, hero_dealer: h.dealer === 0, folded: you.folded,
    seats: h.players.slice(1).map((p, i) => ({
      name: names[i], stack: p.stack, in_hand: !p.folded, dealer: h.dealer === i + 1,
    })),
    cards: all('.card').map(c => {
      const w = c.getAttribute('aria-label').split(' of ');
      const r = 'Two Three Four Five Six Seven Eight Nine Ten Jack Queen King Ace'.split(' ').indexOf(w[0]);
      return {code: '23456789TJQKA'[r] + w[1][0], box: box(c)};
    }).concat(all('.back').map(c => ({code: '??', box: box(c)}))),
  };
}""",
    "alambre": """() => {
  const e = document.getElementById('juego'); if (!e?._last) return null;""" + _BOXES + """
  const s = e._last, code = t => t.replace('10', 'T').replace(/./g, c => ({'♠':'s','♥':'h','♦':'d','♣':'c'})[c] ?? c);
  const seat = i => all(`.seat[data-seat="${i}"]`)[0], text = (g, k) => g.querySelector('.' + k)?.textContent ?? '';
  const buttons = {}, area = {};
  for (const l of s.legal) {
    const kind = l.action === 'all_in' ? 'allin' : l.action;
    buttons[kind] = l.action === 'call' ? l.amount : null;
    area[kind] = box(all(`[data-control="${l.action}"]`)[0]);
  }
  const me = seat(0), deck = r => all('.card[data-card]', r).map(c => code(c.dataset.card));
  return {
    over: s.hand_over, my_turn: s.legal.length > 0, buttons, area,
    hole: deck(me), board: deck(all('.board')[0]), pot: num(all('.pot')[0]?.textContent),
    hero_stack: num(text(me, 'stack')), hero_dealer: /D/.test(text(me, 'marks')), folded: !s.seats[0].live,
    seats: s.seats.slice(1).map(p => {
      const g = seat(p.seat);
      return {name: text(g, 'name'), stack: num(text(g, 'stack')), in_hand: p.live, dealer: /D/.test(text(g, 'marks'))};
    }),
    cards: all('.card').map(c => ({code: c.dataset.card ? code(c.dataset.card) : '??', box: box(c)})),
  };
}""",
}  # fmt: skip
TRUTH["taberna"] = TRUTH["tren"]


def serve(root: Path, html: str):
    """Contesta a la página desde el disco: nada sale a internet."""

    def answer(route) -> None:
        path = route.request.url.removeprefix("http://mesa.local").split("?")[0]
        if path == "/":
            return route.fulfill(body=html, content_type="text/html; charset=utf-8")
        name, _, rest = path.lstrip("/").partition("/")
        base = (root / name / "package").resolve()
        file = (base / rest).resolve()
        if name not in PACKAGES or not file.is_relative_to(base) or not file.is_file():
            return route.fulfill(status=404, body="")
        kinds = {".js": "text/javascript", ".wasm": "application/wasm", ".webp": "image/webp"}
        kind = kinds.get(file.suffix) or mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        return route.fulfill(body=file.read_bytes(), content_type=kind)

    return answer


def act(page: Page, game: str, truth: dict, rng: random.Random) -> None:
    """Una jugada cualquiera, para que haya variedad: casi siempre seguir, a veces subir o tirar."""
    click = "s => document.getElementById('juego').shadowRoot.querySelector(s)?.click()"
    if game == "alambre":
        if truth["over"]:
            return page.evaluate(click, '[data-control="next-hand"], [data-control="shuffle"]')
        kinds = list(truth["buttons"])
        easy = next(k for k in ("check", "call", "allin", "fold") if k in kinds)
        kind = rng.choice([easy] * 6 + [k for k in kinds if k != "allin"])
        return page.evaluate(click, f'[data-control="{"all_in" if kind == "allin" else kind}"]')
    if truth["over"]:
        return page.evaluate(click, '[data-go="deal"]')
    kinds = list(truth["buttons"])
    if {"bet", "raise"} & set(kinds) and rng.random() < 0.25:
        page.evaluate(click, '[data-go="raise"]')
        page.wait_for_timeout(300)
        return page.evaluate(click, '[data-go="confirm"]')
    return page.evaluate(click, '[data-go="fold"]' if "fold" in kinds and rng.random() < 0.12 else '[data-go="call"]')


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("datos", type=Path)
    ap.add_argument("salida", type=Path)
    ap.add_argument("--juego", choices=sorted(PAGES), default="tren")
    ap.add_argument("--fotos", type=int, default=40)
    ap.add_argument("--semilla", type=int, default=1)
    ap.add_argument("--tamano", default="1280x800")
    ap.add_argument("--escala", type=float, default=1.0, help="píxeles por punto, como en una pantalla de móvil")
    args = ap.parse_args()
    root = args.datos / "juegos"
    for name, spec in PACKAGES.items():
        if not (root / name).exists():
            npm(root / name, spec)
    args.salida.mkdir(parents=True, exist_ok=True)
    width, height = map(int, args.tamano.split("x"))
    rng = random.Random(args.semilla)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM") or None)
        view = {"width": width, "height": height}
        page = browser.new_context(viewport=view, device_scale_factor=args.escala).new_page()
        page.route("**/*", serve(root, PAGES[args.juego].replace("SEED", str(args.semilla))))
        page.goto("http://mesa.local/")
        page.wait_for_function(TRUTH[args.juego], timeout=60000)
        taken, last, stuck = 0, None, 0
        while taken < args.fotos and stuck < 400:
            try:
                truth = page.evaluate(TRUTH[args.juego])
            except Error:
                # Alguien se ha quedado sin fichas y la mesa se deshace: se empieza otra.
                page.reload()
                page.wait_for_timeout(2000)
                continue
            stuck += 1
            if truth is None or truth == last:
                page.wait_for_timeout(100)
                if truth and (truth["my_turn"] or truth["over"]):
                    act(page, args.juego, truth, rng)
                continue
            # La captura solo vale si nada ha cambiado mientras se hacía.
            page.wait_for_timeout(700 if truth["my_turn"] or truth["over"] else 60)
            picture = page.screenshot()
            if page.evaluate(TRUTH[args.juego]) != truth:
                continue
            last, stuck = truth, 0
            # De los turnos ajenos basta una muestra.
            if truth["my_turn"] or truth["over"] or rng.random() < 0.3:
                (args.salida / f"{taken:03d}.png").write_bytes(picture)
                scaled = json.loads(json.dumps(truth))
                for c in scaled["cards"]:
                    c["box"] = [round(v * args.escala) for v in c["box"]]
                scaled["area"] = {k: [round(v * args.escala) for v in b] for k, b in scaled["area"].items()}
                (args.salida / f"{taken:03d}.json").write_text(json.dumps(scaled, ensure_ascii=False), "utf-8")
                taken += 1
            if truth["my_turn"] or truth["over"]:
                act(page, args.juego, truth, rng)
        browser.close()
    print(taken, "capturas en", args.salida)


if __name__ == "__main__":
    main()
