"""Generate Chinese destination textures for the KMB Octopus DDU (280x44 24-bit BMP),
matching DDU_BCP_Remake_V.1.zip/resources/make_ddu_destination.py:
  <out>/Light/<ident>.bmp   dark-grey text (42,42,42) on lavender (218,217,255)
  <out>/Dark/<ident>.bmp    magenta text (255,0,120) on navy (3,5,42)

<ident> is the route's welcome announcement ident (route stop 1 in HOF)
with any leading '!' or '~' stripped.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT = 280, 44
FONT_SIZE = 34
STRETCH = 1.08
SPACING = 1
WEIGHT = 0.5
SS = 4
PEN_X, PEN_Y = 3, -3
RIGHT_MARGIN = 4

STYLES = {
    "light": {"folder": "Light", "bg": (218, 217, 255), "fg": (42, 42, 42)},
    "dark": {"folder": "Dark", "bg": (3, 5, 42), "fg": (255, 0, 120)},
}


def _default_font_file() -> str:
    win = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for name in ("msjh.ttc", "msjhbd.ttc", "msyh.ttc"):
        p = win / name
        if p.exists():
            return str(p)
    return ""


def render_ddu_texture(text: str, style: str = "light", font_file: str | None = None) -> Image.Image:
    ff = font_file or _default_font_file()
    font = ImageFont.truetype(ff, FONT_SIZE * SS) if ff else ImageFont.load_default()
    stroke = round(WEIGHT * SS)
    adv = [font.getlength(ch) for ch in text]
    line_w = int(sum(adv) + SPACING * SS * max(len(text) - 1, 0)) + 2 * FONT_SIZE * SS
    line = Image.new("L", (max(line_w, WIDTH * SS), HEIGHT * SS), 0)
    draw = ImageDraw.Draw(line)
    x = float(FONT_SIZE * SS // 2)
    for ch, a in zip(text, adv):
        draw.text((x, PEN_Y * SS), ch, font=font, fill=255, stroke_width=stroke, stroke_fill=255)
        x += a + SPACING * SS

    mask = Image.new("L", (WIDTH, HEIGHT), 0)
    box = line.getbbox()
    if box:
        ink = line.crop((box[0], 0, box[2], HEIGHT * SS))
        room = WIDTH - PEN_X - RIGHT_MARGIN
        w = min(room, max(1, round(ink.width / SS * STRETCH)))
        mask.paste(ink.resize((w, HEIGHT), Image.LANCZOS), (PEN_X, 0))

    s = STYLES[style]
    img = Image.new("RGB", (WIDTH, HEIGHT), s["bg"])
    img.paste(Image.new("RGB", (WIDTH, HEIGHT), s["fg"]), (0, 0), mask)
    return img


def generate_ddu_destinations(
    out_root: Path,
    items: list[tuple[str, str]],
) -> dict[str, Any]:
    """`items`: list of (ident, chinese_destination_text)."""
    created: list[str] = []
    for raw_ident, zh_text in items:
        ident = raw_ident.lstrip("!~").strip()
        if not ident or not zh_text.strip():
            continue
        for style in ("light", "dark"):
            folder = out_root / STYLES[style]["folder"]
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"{ident}.bmp"
            render_ddu_texture(zh_text.strip(), style=style).save(path, "BMP")
            created.append(f"{STYLES[style]['folder']}/{ident}.bmp")
    return {"count": len(created), "files": created}
