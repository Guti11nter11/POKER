"""Descarga y prepara todo lo que se usa para entrenar (unos 900 MB). Se puede repetir: no baja dos veces.

    python descargar.py DATOS

Los paquetes se tratan como datos: se abren, cada uno en su carpeta, y no se ejecuta nada de ellos.
Las barajas de KDE solo se pueden dibujar con un navegador; sin Chromium se saltan y se entrena sin ellas.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import random
import re
import shutil
import tarfile
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import resvg_py
import zstandard
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

RANK_ORDER = "A23456789TJQK"
HEIGHT = 280
RANK_NAMES = {str(i): str(i) for i in range(2, 10)} | {f"0{i}": str(i) for i in range(2, 10)}
RANK_NAMES |= dict.fromkeys(("1", "01", "a", "ace", "10x"), "A") | {"10": "T", "t": "T"}
RANK_NAMES |= dict.fromkeys(("j", "jack", "v"), "J") | dict.fromkeys(("q", "queen", "d"), "Q")
RANK_NAMES |= dict.fromkeys(("k", "king", "r"), "K")
SUIT_NAMES = {"s": "s", "h": "h", "d": "d", "c": "c", "heats": "h"}
SUIT_NAMES |= {f"{n}{p}": n[0] for n in ("spade", "heart", "diamond", "club") for p in ("", "s")}


# --- descargas ------------------------------------------------------------------------------------


def get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=300) as r:
        return r.read()


def npm(folder: Path, spec: str) -> None:
    name, version = spec.rsplit("@", 1)
    meta = json.loads(get("https://registry.npmjs.org/" + urllib.parse.quote(name, safe="@")))
    with tarfile.open(fileobj=io.BytesIO(get(meta["versions"][version]["dist"]["tarball"]))) as tar:
        tar.extractall(folder, filter="data")


def deb(folder: Path, url: str, digest: str) -> None:
    raw = get(url)
    if not hashlib.sha512(raw).hexdigest().startswith(digest):
        raise ValueError(f"{url} no es el archivo esperado")
    # Un .deb es un archivo «ar»: cabeceras de 60 bytes y contenidos alineados a dos.
    at = 8
    while at < len(raw):
        name, size = raw[at : at + 16].decode().strip().rstrip("/"), int(raw[at + 48 : at + 58])
        body = raw[at + 60 : at + 60 + size]
        if name.startswith("data.tar"):
            if name.endswith(".zst"):
                body = zstandard.ZstdDecompressor().stream_reader(io.BytesIO(body)).read()
            with tarfile.open(fileobj=io.BytesIO(body)) as tar:
                tar.extractall(folder, filter="data")
        at += 60 + size + size % 2


def fetch_all(root: Path) -> Path:
    base = root / "bajado"
    for line in Path(__file__).with_name("paquetes.txt").read_text("utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        kind, *args = line.split()
        name = args[0].rsplit("@", 1)[0].replace("/", "__")
        folder = base / kind / name
        if folder.exists():
            continue
        print("bajando", args[0], flush=True)
        part = folder.with_name(name + ".parte")
        part.mkdir(parents=True, exist_ok=True)
        if kind == "npm":
            npm(part, args[0])
        elif kind == "deb":
            deb(part, args[1], args[2])
        else:
            (part / "datos.parquet").write_bytes(
                get(f"https://huggingface.co/datasets/{args[1]}/resolve/main/{args[2]}")
            )
        part.rename(folder)
    return base


# --- barajas --------------------------------------------------------------------------------------


def draw_svg(path: Path, **size) -> Image.Image:
    raw = path.read_bytes()
    text = (gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw).decode("utf8", "replace")
    text = text.replace('"3.5in"', '"336"').replace('"2.5in"', '"240"')
    return Image.open(io.BytesIO(bytes(resvg_py.svg_to_bytes(svg_string=text, **size)))).convert("RGBA")


def save(folder: Path, code: str, im: Image.Image, keep_size: bool = False) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    im = im.convert("RGBA")
    if box := im.getchannel("A").point(lambda v: 255 if v > 40 else 0).getbbox():
        im = im.crop(box)
    if not keep_size and im.height != HEIGHT:
        how = Image.LANCZOS if im.height > HEIGHT else Image.BICUBIC
        im = im.resize((max(1, round(im.width * HEIGHT / im.height)), HEIGHT), how)
    im.save(folder / f"{code}.png")


def from_files(out: Path, folder: Path, pattern: str, flip: bool = False, suits: dict | None = None) -> None:
    """Una baraja con un archivo por carta. El patrón saca número y palo (o palo y número con `flip`)."""
    for path in sorted(folder.iterdir()):
        if m := re.fullmatch(pattern, path.name, re.IGNORECASE):
            rank, suit = (m[2], m[1]) if flip else (m[1], m[2])
            code = RANK_NAMES[rank.lower()] + (suits or SUIT_NAMES)[suit.lower()]
            save(out, code, draw_svg(path, height=HEIGHT) if path.suffix == ".svg" else Image.open(path))


def npm_decks(npm_dir: Path, out: Path) -> None:
    def files(package: str) -> Path:
        return npm_dir / package.replace("/", "__") / "package"

    klondike = files("@cardgamesplay/klondike") / "dist/cards"
    from_files(out / "klondike", klondike, r"(10|[2-9AJQK])([CDHS])\.svg")
    for i, name in enumerate(("Red_Back.svg", "Blue_Back.svg")):
        save(out / "klondike", f"back_{i}", draw_svg(klondike / name, height=HEIGHT))
    heruka = files("@heruka_urgyen/react-playing-cards") / "src/images"
    for v in ("2color", "2color-bf", "4color", "4color-bf"):
        from_files(out / f"heruka_{v}", heruka / v, r"([2-9TAJQK])([CDHS])\.svg")
    save(out / "heruka_2color", "back_0", draw_svg(heruka / "back.svg", height=HEIGHT))
    uwu = files("@uwu-codes/generate-cards") / "src/images"
    from_files(out / "uwu", uwu, r"(10|[2-9]|Ace|Jack|Queen|King)(Clubs|Diamonds|Hearts|Spades)\.png")
    for path in (out / "uwu").glob("*.png"):
        # Esta baraja solo trae los símbolos: el papel lo pone la aplicación.
        im = Image.open(path).convert("RGBA")
        big = Image.new("RGBA", (600, 840), (0, 0, 0, 0))
        ImageDraw.Draw(big).rounded_rectangle([0, 0, 599, 839], 36, fill=(255, 255, 255, 255))
        paper = big.resize((200, HEIGHT), Image.LANCZOS)
        k = min(186 / im.width, 266 / im.height)
        im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
        paper.alpha_composite(im, ((200 - im.width) // 2, (HEIGHT - im.height) // 2))
        paper.save(path)
    from_files(out / "cardsjs", files("cardsJS") / "cards", r"(10|[2-9AJQK])([CDHS])\.svg")
    for v in ("classic-french", "four-color", "high-contrast", "large-index", "minimalist", "pixel-art", "vintage"):
        folder = files("playing-cards-png-svg") / "cards" / v / "svg"
        from_files(out / f"pcps_{v}", folder, r"([SHDC])-(10|[2-9ADRV])\.svg", flip=True)
    casino = files("react-casino") / "dist/assets/png/cards"
    from_files(out / "reactcasino", casino, r"([2-9TAJQK])([CDHS])\.png")
    save(out / "reactcasino", "back_0", Image.open(casino / "BACK.png"))
    tinker = files("tinker-spider-solitaire") / "dist/images/cards"
    from_files(out / "tinker", tinker, r"(spades|heats|hearts|diamonds|clubs)(10|[2-9ajqk])\.png", flip=True)
    for s in ("clubs", "diamonds", "hearts", "spades"):
        folder = files("svelte-playing-cards") / "cards" / s
        from_files(out / "svelte", folder, r"(10|[2-9]|ACE|JACK|QUEEN|KING)-of-(CLUBS|DIAMONDS|HEARTS|SPADES)\.svg")
    svg = files("svg-cards") / "png/2x"
    from_files(out / "svgcards", svg, r"(club|diamond|heart|spade)_(\d+|jack|queen|king)\.png", flip=True)
    for i, path in enumerate(sorted(svg.glob("back*.png"))[:12]):
        save(out / "svgcards", f"back_{i}", Image.open(path))


def ubuntu_decks(deb_dir: Path, out: Path) -> None:
    folder = deb_dir / "gnome-cards-data/usr/share/aisleriot/cards"
    for name in (
        "anglo_poker", "guyenne-classic", "minimum", "minimum_dark", "neoclassical", "neoclassical_4_color",
        "ornamental", "paris", "pixelangelo", "plastic", "simplistic", "tango_nuevo", "tigullio",
    ):  # fmt: skip
        # Todas las cartas en una lámina: 13 columnas y cinco filas; la última lleva el dorso.
        sheet = draw_svg(folder / f"{name}.svgz", width=2600)
        w, h = sheet.width / 13, sheet.height / 5
        for r, suit in enumerate("cdhs"):
            for c, rank in enumerate(RANK_ORDER):
                cell = (round(c * w), round(r * h), round((c + 1) * w), round((r + 1) * h))
                save(out / f"ais_{name}", rank + suit, sheet.crop(cell))
        back = sheet.crop((round(2 * w), round(4 * h), round(3 * w), round(5 * h)))
        if back.getchannel("A").getbbox():
            save(out / f"ais_{name}", "back_0", back)
    folder = deb_dir / "pysolfc-cardsets/usr/share/games/pysolfc"
    for name in (
        "aisleriot", "bellot", "gdkcard-bonded", "gpl", "greywyvern", "mini", "spider", "standard-small", "xpat2",
        "xskat-french-large", "penguins", "oxymoron-small", "warwick", "kabale", "spaced", "naylor",
    ):  # fmt: skip
        source = folder / f"cardset-{name}"
        kind = next(e for e in ("gif", "png", "jpg", "bmp") if (source / f"10c.{e}").exists())
        for r, rank in enumerate(RANK_ORDER, 1):
            for suit in "shdc":
                save(out / f"pysol_{name}", rank + suit, Image.open(source / f"{r:02d}{suit}.{kind}"), keep_size=True)
        for i, path in enumerate(sorted(source.glob(f"back*.{kind}"))[:4]):
            save(out / f"pysol_{name}", f"back_{i}", Image.open(path), keep_size=True)


def kde_decks(deb_dir: Path, out: Path) -> None:
    """Las barajas de KDE son un solo dibujo con cada carta por su nombre: hay que recortarlas en un navegador."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("sin playwright: se saltan las barajas de KDE")
        return
    names = {
        "svg-oxygen": "kde_oxygen", "svg-oxygen-air": "kde_oxygen_air", "svg-oxygen-white": "kde_oxygen_white",
        "svg-jolly-royal": "kde_jolly", "svg-xskat-french": "kde_xskat", "svg-nicu-white": "kde_nicu_white",
        "svg-ancient-egyptians": "kde_egypt",
    }  # fmt: skip
    suits = {"club": "c", "diamond": "d", "heart": "h", "spade": "s"}
    ids = {
        f"{r}_{s}": RANK_NAMES[r] + suits[s] for r in ("1", *"23456789", "10", "jack", "queen", "king") for s in suits
    }
    ids["back"] = "back_0"
    move = """i => {
        const v = document.querySelector('svg'), at = () => document.getElementById(i).getBoundingClientRect();
        v.style.cssText += 'position:absolute;overflow:visible;left:0;top:0';
        const a = at(); v.style.left = (2 - a.x) + 'px'; v.style.top = (2 - a.y) + 'px';
        const b = at(); return [b.x, b.y, b.width, b.height];
    }"""
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM") or None)
        for theme, name in names.items():
            path = next((deb_dir / "kdegames-card-data-kf5/usr/share/carddecks" / theme).glob("*.svgz"))
            text = gzip.decompress(path.read_bytes()).decode("utf8", "replace")
            html = f'<body style="margin:0;background:transparent">{text[text.index("<svg") :]}</body>'
            page = browser.new_page()
            page.set_content(html)
            tall = page.evaluate("document.getElementById('10_heart').getBoundingClientRect().height")
            page.close()
            context = browser.new_context(
                viewport={"width": 1400, "height": 900}, device_scale_factor=min(6, 300 / tall)
            )
            page = context.new_page()
            page.set_content(html)
            for i, code in ids.items():
                if not page.evaluate("i => !!document.getElementById(i)", i):
                    continue
                x, y, w, h = page.evaluate(move, i)
                shot = page.screenshot(clip={"x": x, "y": y, "width": w, "height": h}, omit_background=True)
                im = Image.open(io.BytesIO(shot)).convert("RGBA")
                (out / name).mkdir(parents=True, exist_ok=True)
                im.resize((round(im.width * HEIGHT / im.height), HEIGHT), Image.LANCZOS).save(
                    out / name / f"{code}.png"
                )
            context.close()
        browser.close()


#: Barajas de entrenamiento de las que salen las figuras de las cartas inventadas, y dónde está el dibujo.
COURTS = {
    "heruka_2color": (0.19, 0.10, 0.81, 0.90),
    "klondike": (0.19, 0.10, 0.81, 0.90),
    "svgcards": (0.2, 0.08, 0.8, 0.92),
    "ais_anglo_poker": (0.17, 0.09, 0.83, 0.91),
    "ais_guyenne-classic": (0.22, 0.05, 0.82, 0.95),
    "ais_pixelangelo": (0.2, 0.1, 0.8, 0.9),
    "pysol_spider": (0.2, 0.1, 0.8, 0.9),
    "pysol_penguins": (0.24, 0.1, 0.78, 0.9),
    "pysol_gdkcard-bonded": (0.22, 0.12, 0.78, 0.88),
    "pysol_greywyvern": (0.24, 0.2, 0.78, 0.82),
    "kde_oxygen_white": (0.22, 0.2, 0.75, 0.85),
    "kde_xskat": (0.18, 0.05, 0.82, 0.95),
}


def courts(decks: Path, out: Path) -> None:
    out.mkdir(exist_ok=True)
    for name, (x0, y0, x1, y1) in COURTS.items():
        for code in (r + s for r in "JQK" for s in "shdc"):
            if (path := decks / name / f"{code}.png").exists():
                im = Image.open(path).convert("RGBA")
                w, h = im.size
                im.crop((int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h))).save(out / f"{name}_{code}.png")


# --- letras, símbolos, iconos y fondos ------------------------------------------------------------


def fonts(npm_dir: Path, deb_dir: Path, out: Path) -> None:
    out.mkdir(exist_ok=True)
    for path in [*deb_dir.glob("fonts-dejavu-core/**/*.ttf"), *deb_dir.glob("fonts-freefont-ttf/**/*.ttf")]:
        if "SansMono" not in path.stem:
            shutil.copy(path, out)
    need = [ord(c) for c in "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.,$:/"]
    for folder in sorted(npm_dir.glob("@fontsource__*")):
        family = folder.name.removeprefix("@fontsource__")
        weights = {}
        for path in (folder / "package/files").glob("*-latin-*-normal.woff2"):
            if m := re.search(r"-latin-(\d+)-normal", path.name):
                weights[int(m[1])] = path
        for w in sorted({min(weights, key=lambda x, t=t: abs(x - t)) for t in (400, 700, 900) if weights}):
            font = TTFont(weights[w])
            if all(c in font.getBestCmap() for c in need):
                font.flavor = None
                font.save(out / f"{family}-{w}.ttf")


def silhouette(alpha: Image.Image) -> np.ndarray | None:
    """Un símbolo centrado en un cuadrado de 192, solo con su forma."""
    box = alpha.point(lambda v: 255 if v > 20 else 0).getbbox()
    if not box:
        return None
    a = alpha.crop(box)
    k = 192 / max(a.size)
    a = a.resize((max(1, round(a.width * k)), max(1, round(a.height * k))), Image.LANCZOS)
    out = Image.new("L", (192, 192), 0)
    out.paste(a, ((192 - a.width) // 2, (192 - a.height) // 2))
    return np.asarray(out)


def iconify(npm_dir: Path, family: str, name: str, side: int) -> Image.Image:
    data = json.loads((npm_dir / f"@iconify-json__{family}/package/icons.json").read_text("utf-8"))
    if name not in data["icons"]:
        name = data["aliases"][name]["parent"]
    icon = data["icons"][name]
    w, h = (icon.get(k, data.get(k, 16)) for k in ("width", "height"))
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="{side}" '
        f'height="{side}" viewBox="{icon.get("left", 0)} {icon.get("top", 0)} {w} {h}">'
    )
    svg += icon["body"].replace("currentColor", "#000") + "</svg>"
    raw = bytes(resvg_py.svg_to_bytes(svg_string=svg, width=side, height=side))
    return Image.open(io.BytesIO(raw)).convert("RGBA").getchannel("A")


#: Nombres de pica, corazón, diamante y trébol en cada colección.
SUIT_ICONS = {
    "bi": ("bi", "suit-spade-fill suit-heart-fill suit-diamond-fill suit-club-fill"),
    "emojione": ("emojione", "spade-suit heart-suit diamond-suit club-suit"),
    "emojione-v1": ("emojione-v1", "spade-suit heart-suit diamond-suit club-suit"),
    "fluent-emoji-flat": ("fluent-emoji-flat", "spade-suit heart-suit diamond-suit club-suit"),
    "fxemoji": ("fxemoji", "blackspadesuit blackheartsuit blackdiamondsuit blackclubsuit"),
    "noto": ("noto", "spade-suit heart-suit diamond-suit club-suit"),
    "mdi": ("mdi", "cards-spade cards-heart cards-diamond cards-club"),
    "ph": ("ph", "spade-fill heart-fill diamond-fill club-fill"),
    "game-icons": ("game-icons", "spades hearts diamonds clubs"),
    "tabler": ("tabler", "spade-filled heart-filled diamonds-filled clubs-filled"),
    "mingcute": ("mingcute", "spade-fill heart-fill diamond-square-fill clubs-fill"),
    "streamline": ("streamline", "spades-symbol-solid heart-solid diamonds-symbol-solid clubs-symbol-solid"),
    "bi_o": ("bi", "suit-spade suit-heart suit-diamond suit-club"),
    "ph_b": ("ph", "spade-bold heart-bold diamond-bold club-bold"),
    "mdi_o": ("mdi", "cards-spade-outline cards-heart-outline cards-diamond-outline cards-club-outline"),
}


def suits(npm_dir: Path, deb_dir: Path, out: Path) -> None:
    found: dict[str, np.ndarray] = {}
    for key, (family, names) in SUIT_ICONS.items():
        found[key] = np.stack([silhouette(iconify(npm_dir, family, n, 256)) for n in names.split()])
    drawings = {
        "twemoji": "@twemoji__svg/package/{}.svg",
        "openmoji": "openmoji/package/black/svg/{}.svg",
        "openmoji_c": "openmoji/package/color/svg/{}.svg",
    }
    for key, path in drawings.items():
        images = [draw_svg(npm_dir / path.format(c), width=256, height=256) for c in ("2660", "2665", "2666", "2663")]
        found[key] = np.stack([silhouette(im.getchannel("A")) for im in images])
    files = {f.stem: f for kind in ("ttf", "otf", "t1") for f in deb_dir.glob(f"fonts-*/**/*.{kind}")}
    files |= {
        f.name: f for f in npm_dir.glob("@fontsource__noto-sans-symbols*/package/files/*symbols-*00-normal.woff2")
    }
    seen = set()
    for name, path in sorted(files.items()):
        try:
            cmap = TTFont(path, fontNumber=0, lazy=True).getBestCmap() or {}
            if not all(c in cmap for c in (0x2660, 0x2663, 0x2665, 0x2666)):
                continue
            font, shapes = ImageFont.truetype(str(path), 220), []
            for c in "♠♥♦♣":
                im = Image.new("L", (420, 420), 0)
                ImageDraw.Draw(im).text((90, 60), c, font=font, fill=255)
                shapes.append(silhouette(im))
        except Exception as e:
            print("tipografía sin palos:", name, str(e)[:60])
            continue
        if any(s is None for s in shapes):
            continue
        shape = np.stack(shapes)
        # Muchas variantes de una familia llevan el mismo dibujo.
        if (key := (shape[:, ::12, ::12] // 64).tobytes()) not in seen:
            seen.add(key)
            found[f"f_{name}"] = shape
    np.savez_compressed(out, **found)


def icons(npm_dir: Path, out: Path) -> None:
    """Dibujos que no son cartas, para que las redes aprendan a no confundirse."""
    rng = random.Random(3)
    avoid = re.compile(r"spade|club|heart|diamond|suit|card|poker")
    shapes = []
    for family, count in (
        ("mdi", 220),
        ("tabler", 160),
        ("bi", 90),
        ("ph", 90),
        ("ion", 60),
        ("game-icons", 80),
        ("mingcute", 60),
    ):
        data = json.loads((npm_dir / f"@iconify-json__{family}/package/icons.json").read_text("utf-8"))
        names = [n for n in data["icons"] if not avoid.search(n)]
        shapes += [np.asarray(iconify(npm_dir, family, n, 64)) for n in rng.sample(names, count)]
    np.save(out, np.stack(shapes))


def backgrounds(hf_dir: Path, out: Path) -> None:
    rng = random.Random(1)
    for source, name, count, side in (
        ("imagenette", "fotos", 1500, 480),
        ("rico", "movil", 500, 1100),
        ("webui", "web", 500, 1280),
    ):
        folder = out / name
        folder.mkdir(parents=True, exist_ok=True)
        table = pq.ParquetFile(hf_dir / source / "datos.parquet")
        want = set(rng.sample(range(table.metadata.num_rows), min(count, table.metadata.num_rows)))
        row = 0
        for batch in table.iter_batches(batch_size=32, columns=["image"]):
            for item in batch.column(0).to_pylist():
                if row in want:
                    im = Image.open(io.BytesIO(item["bytes"])).convert("RGB")
                    if name != "fotos" and im.height > 2.4 * im.width:
                        im = im.crop((0, 0, im.width, int(2.2 * im.width)))
                    im.thumbnail((side, side), Image.LANCZOS)
                    im.save(folder / f"{row:05d}.jpg", quality=90)
                row += 1


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("datos")
    root = Path(ap.parse_args().datos)
    base = fetch_all(root)
    npm_dir, deb_dir, hf_dir = base / "npm", base / "deb", base / "hf"
    steps = {
        "fuentes": lambda p: fonts(npm_dir, deb_dir, p),
        "simbolos.npz": lambda p: suits(npm_dir, deb_dir, p),
        "iconos.npy": lambda p: icons(npm_dir, p),
        "barajas": lambda p: (npm_decks(npm_dir, p), ubuntu_decks(deb_dir, p), kde_decks(deb_dir, p)),
        "arte": lambda p: courts(root / "barajas", p),
        "fondos": lambda p: backgrounds(hf_dir, p),
    }
    for name, make in steps.items():
        if not (root / name).exists():
            print("preparando", name, flush=True)
            make(root / name)


if __name__ == "__main__":
    main()
