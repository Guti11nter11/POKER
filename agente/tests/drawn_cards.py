"""Cartas dibujadas con formas sencillas: ninguna baraja ajena, ningún archivo que guardar."""

from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont

RED, BLACK = (196, 30, 40), (24, 24, 28)


def draw_suit(draw: ImageDraw.ImageDraw, suit: str, cx: float, cy: float, size: float, ink) -> None:
    """Pinta el palo centrado en (cx, cy), con `size` de alto."""
    r = size / 2
    if suit == "d":
        draw.polygon([(cx, cy - r), (cx + 0.75 * r, cy), (cx, cy + r), (cx - 0.75 * r, cy)], fill=ink)
        return

    def disc(x: float, y: float, k: float) -> None:
        draw.ellipse([x - k, y - k, x + k, y + k], fill=ink)

    if suit == "h":
        for side in (-1, 1):
            disc(cx + side * 0.46 * r, cy - 0.4 * r, 0.5 * r)
        draw.polygon([(cx - 0.9 * r, cy - 0.2 * r), (cx + 0.9 * r, cy - 0.2 * r), (cx, cy + r)], fill=ink)
        return
    if suit == "s":
        for side in (-1, 1):
            disc(cx + side * 0.46 * r, cy + 0.2 * r, 0.48 * r)
        draw.polygon([(cx - 0.88 * r, cy + 0.02 * r), (cx + 0.88 * r, cy + 0.02 * r), (cx, cy - r)], fill=ink)
    else:
        for dx, dy in ((0, -0.5), (-0.5, 0.18), (0.5, 0.18)):
            disc(cx + dx * r, cy + dy * r, 0.44 * r)
    draw.polygon([(cx, cy - 0.1 * r), (cx + 0.36 * r, cy + r), (cx - 0.36 * r, cy + r)], fill=ink)


def draw_card(code: str, height: int) -> Image.Image:
    """Carta boca arriba con índice en la esquina y el palo grande en el centro. `??` da un dorso."""
    k = 4  # se dibuja a cuatro veces su tamaño y se reduce, para que los bordes salgan suaves
    w, h = round(height * 0.7) * k, height * k
    image = Image.new("RGBA", (w, h))
    draw = ImageDraw.Draw(image)
    face = code != "??"
    edge = max(1, h // 90)
    paper = (252, 252, 250) if face else (238, 238, 240)
    draw.rounded_rectangle([0, 0, w - 1, h - 1], h // 14, fill=paper, outline=(120, 120, 120), width=edge)
    if face:
        ink = RED if code[1] in "hd" else BLACK
        font = ImageFont.load_default(h * 0.3)
        at = 0.25 if code[0] == "T" else 0.2
        draw.text((w * at, h * 0.17), code[0].replace("T", "10"), font=font, fill=ink, anchor="mm")
        draw_suit(draw, code[1], w * 0.2, h * 0.4, h * 0.17, ink)
        draw_suit(draw, code[1], w * 0.62, h * 0.66, h * 0.42, ink)
    else:
        m = h // 16
        draw.rounded_rectangle([m, m, w - m, h - m], h // 24, fill=(36, 62, 140))
        for x in range(2 * m, w - 3 * m, 2 * m):
            for y in range(2 * m, h - 3 * m, 2 * m):
                draw.polygon([(x + m, y), (x + 2 * m, y + m), (x + m, y + 2 * m), (x, y + m)], fill=(90, 120, 200))
    return image.resize((w // k, h // k), Image.LANCZOS)
