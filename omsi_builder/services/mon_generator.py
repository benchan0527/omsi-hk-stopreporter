"""Generate 6-word (672x224) and 8-word (896x224) LED stop-reporter mon BMPs,
matching ImageGenerator.java, ImageGenerator8.java, and GPShoilun*.osc.
Also outputs Terminus_1.bmp ('巴士總站') and Terminus_2.bmp ('多謝乘搭').
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .txt_parser import HANDRAIL_ID, HANDRAIL_ID_CF, HANDRAIL_ZH, ParsedStop

SPECIAL_CHARACTERS = [
    "邨", "青", "館", "麗", "福", "平", "春", "將", "柏", "脷",
    "都", "晴", "祥", "清", "頓", "担", "窰",
]
AZ09_CHARACTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


class MonGenerator:
    def __init__(self, bin_dir: Path, data_dir: Path | None = None):
        self.bin_dir = bin_dir
        self.data_dir = data_dir or (Path(__file__).resolve().parent.parent / "data")
        win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        font_candidates = [
            bin_dir / "mingliu.ttc",
            win_fonts / "mingliu.ttc",
            win_fonts / "msjh.ttc",
        ]
        self.font_path = next((p for p in font_candidates if p.exists()), bin_dir / "mingliu.ttc")
        self.font = (
            ImageFont.truetype(str(self.font_path), 16)
            if self.font_path.exists()
            else ImageFont.load_default()
        )
        self.base6 = self._load_img(bin_dir / "base.png", (672, 112))
        self.base8 = self._load_img(bin_dir / "base8.png", (896, 112))
        self.special_chars: dict[str, Image.Image] = {}
        for ch in SPECIAL_CHARACTERS:
            p = bin_dir / f"{ch}.bmp"
            if p.exists():
                self.special_chars[ch] = Image.open(p).convert("RGB")
        self.az_chars: dict[str, Image.Image] = {}
        for ch in AZ09_CHARACTERS:
            p = bin_dir / f"{ch}.bmp"
            if p.exists():
                self.az_chars[ch] = Image.open(p).convert("RGB")

        self.dbcs_glyphs: dict[str, Image.Image] = self._load_dispdbcs(self.data_dir / "dispdbcs.bin")
        self.sbcs_glyphs: dict[str, Image.Image] = self._load_dispsbcs(self.data_dir / "DispSBCS.bin")

    @staticmethod
    def _load_dispdbcs(path: Path) -> dict[str, Image.Image]:
        """Load 16x16 custom LED glyphs from dispdbcs.bin (35 bytes per record: 3B ASCII key + 32B LE bitmap)."""
        glyphs: dict[str, Image.Image] = {}
        if not path.exists():
            return glyphs
        buf = path.read_bytes()
        for i in range(len(buf) // 35):
            rec = buf[i * 35 : (i + 1) * 35]
            key = "#" + rec[0:3].decode("ascii", errors="ignore")
            if len(key) != 4:
                continue
            img = Image.new("RGB", (16, 16), (0, 0, 0))
            px = img.load()
            for row in range(16):
                word = rec[3 + row * 2] | (rec[3 + row * 2 + 1] << 8)
                for col in range(16):
                    if (word >> col) & 1:
                        px[col, row] = (255, 255, 255)
            glyphs[key] = img
        return glyphs

    @staticmethod
    def _load_dispsbcs(path: Path) -> dict[str, Image.Image]:
        """Load 5x7 (6x8 cell) half-width ASCII LED glyphs from DispSBCS.bin (5 bytes per char, chr(32)..chr(96))."""
        glyphs: dict[str, Image.Image] = {}
        if not path.exists():
            return glyphs
        buf = path.read_bytes()
        for idx in range(len(buf) // 5):
            ch = chr(32 + idx)
            img = Image.new("RGB", (6, 8), (0, 0, 0))
            px = img.load()
            for col in range(5):
                col_byte = buf[idx * 5 + col]
                for row in range(7):
                    if (col_byte >> (6 - row)) & 1:
                        px[col, row] = (255, 255, 255)
            glyphs[ch] = img
        return glyphs

    @staticmethod
    def _load_img(path: Path, fallback_size: tuple[int, int]) -> Image.Image:
        if path.exists():
            return Image.open(path).convert("RGB")
        return Image.new("RGB", fallback_size, (255, 140, 0))

    def _tokenize_led(self, text: str) -> list[str]:
        tokens: list[str] = []
        i = 0
        n = len(text)
        while i < n:
            if text[i] == "#" and i + 4 <= n and text[i : i + 4] in self.dbcs_glyphs:
                tokens.append(text[i : i + 4])
                i += 4
            else:
                tokens.append(text[i])
                i += 1
        return tokens

    def _render_crisp_tile(self, ch: str, width: int, height: int = 16) -> Image.Image:
        """Render a character onto a crisp 1-bit white-on-black tile of exact (width, height)."""
        gray = Image.new("L", (width, height), 0)
        gdraw = ImageDraw.Draw(gray)
        bbox = self.font.getbbox(ch)
        if bbox:
            ink_w = bbox[2] - bbox[0]
            x_off = max(0, (width - ink_w) // 2 - bbox[0])
        else:
            x_off = 0
        gdraw.text((x_off, -1), ch, font=self.font, fill=255)
        tile = Image.new("RGB", (width, height), (0, 0, 0))
        gpx = gray.load()
        tpx = tile.load()
        for yy in range(height):
            for xx in range(width):
                if gpx[xx, yy] > 127:
                    tpx[xx, yy] = (255, 255, 255)
        return tile

    def _token_width(self, tok: str, two_line: bool = False) -> int:
        if two_line:
            return 6
        if tok in self.dbcs_glyphs:
            return 16
        if len(tok) == 1 and tok in self.special_chars:
            return self.special_chars[tok].width
        if len(tok) == 1 and tok in self.az_chars:
            return 8
        if len(tok) == 1 and ord(tok) < 128:
            return 8
        # Full-width ASCII (０-９, Ａ-Ｚ) and CJK characters are always 16px wide on LED
        return 16

    def _measure_width(self, tokens: list[str], two_line: bool = False) -> int:
        return sum(self._token_width(tok, two_line=two_line) for tok in tokens)

    def _draw_text_line(
        self,
        img: Image.Image,
        text: str,
        canvas_w: int,
        y: int,
        two_line: bool = False,
    ) -> None:
        tokens = self._tokenize_led(text)
        total_w = self._measure_width(tokens, two_line=two_line)
        cur_x = (canvas_w - total_w) // 2
        for tok in tokens:
            if two_line:
                ch_up = tok.upper() if len(tok) == 1 else " "
                glyph = self.sbcs_glyphs.get(ch_up)
                if glyph is not None:
                    img.paste(glyph, (cur_x, y))
                cur_x += 6
                continue

            if tok in self.dbcs_glyphs:
                img.paste(self.dbcs_glyphs[tok], (cur_x, y))
                cur_x += 16
            elif len(tok) == 1 and tok in self.special_chars:
                glyph = self.special_chars[tok]
                img.paste(glyph, (cur_x, y))
                cur_x += glyph.width
            elif len(tok) == 1 and tok in self.az_chars:
                img.paste(self.az_chars[tok], (cur_x, y))
                cur_x += 8
            elif len(tok) == 1 and ord(tok) < 128:
                tile = self._render_crisp_tile(tok, 8, 16)
                img.paste(tile, (cur_x, y))
                cur_x += 8
            else:
                tile = self._render_crisp_tile(tok, 16, 16)
                img.paste(tile, (cur_x, y))
                cur_x += 16

    def render_led_bmp(self, text: str, words: int = 6) -> Image.Image:
        if words == 8:
            out_w, out_h, canvas_w = 896, 224, 128
            base = self.base8
            text = text.replace("歡迎乘坐 九龍巴士", "歡迎乘坐九龍巴士")
        else:
            out_w, out_h, canvas_w = 672, 224, 96
            base = self.base6

        half_h = out_h // 2
        text_img = Image.new("RGB", (canvas_w, 16), (0, 0, 0))
        if "@" in text:
            for idx, part in enumerate(text.split("@")[:2]):
                self._draw_text_line(text_img, part.strip(), canvas_w, idx * 8, two_line=True)
        else:
            self._draw_text_line(text_img, text, canvas_w, 0, two_line=False)

        rgba = text_img.convert("RGBA")
        px = rgba.load()
        for x in range(canvas_w):
            for y in range(16):
                r, g, b, _ = px[x, y]
                if r > 250 and g > 250 and b > 250:
                    px[x, y] = (0, 0, 0, 0)
                else:
                    px[x, y] = (r, g, b, 255)

        scaled = rgba.resize((out_w, half_h), Image.NEAREST)
        canvas = Image.new("RGB", (out_w, out_h), (0, 0, 0))
        canvas.paste(base.resize((out_w, half_h)), (0, half_h))
        canvas.paste(scaled, (0, half_h), scaled)
        return canvas

    def _save_to_dirs(self, img: Image.Image, dirs: list[Path], fname: str) -> None:
        for d in dirs:
            d.mkdir(parents=True, exist_ok=True)
            img.save(d / fname, "BMP")

    def generate_for_route(
        self,
        sections: dict[str, list[ParsedStop]],
        out_dir_6w: Path | None,
        out_dir_8w: Path | None,
        is_cf: bool = False,
        extra_dir_6w: Path | None = None,
    ) -> dict[str, Any]:
        generated_6w: list[str] = []
        generated_8w: list[str] = []

        dirs_6w = [d for d in (out_dir_6w, extra_dir_6w) if d is not None]
        dirs_8w = [out_dir_8w] if out_dir_8w is not None else []

        # Standard Terminus_1.bmp / Terminus_2.bmp required by GPShoilun.osc line 1966
        if dirs_6w:
            self._save_to_dirs(self.render_led_bmp("巴士總站", words=6), dirs_6w, "Terminus_1.bmp")
            self._save_to_dirs(self.render_led_bmp("多謝乘搭", words=6), dirs_6w, "Terminus_2.bmp")
        if dirs_8w:
            self._save_to_dirs(self.render_led_bmp("巴士總站", words=8), dirs_8w, "Terminus_1.bmp")
            self._save_to_dirs(self.render_led_bmp("多謝乘搭", words=8), dirs_8w, "Terminus_2.bmp")

        handrail_done = False
        seen_6w: set[str] = set()
        seen_8w: set[str] = set()

        for sec_key in ("Y", "Z"):
            stops = sections.get(sec_key, [])
            for idx, stop in enumerate(stops):
                if stop.is_section_fare:
                    continue
                if stop.is_handrail:
                    if handrail_done:
                        continue
                    handrail_done = True
                    fname = f"{HANDRAIL_ID_CF if is_cf else HANDRAIL_ID}.bmp"
                    if dirs_6w:
                        self._save_to_dirs(self.render_led_bmp(HANDRAIL_ZH, words=6), dirs_6w, fname)
                        generated_6w.append(fname)
                    if dirs_8w:
                        self._save_to_dirs(self.render_led_bmp(HANDRAIL_ZH, words=8), dirs_8w, fname)
                        generated_8w.append(fname)
                    continue

                is_second_last = (idx == len(stops) - 1) and len(stops) >= 2 and not stop.is_welcome

                if dirs_6w and stop.led_pages_6w:
                    base6 = stop.stop_id(words=6, is_cf=is_cf, is_second_last=is_second_last)
                    for p_idx, page_text in enumerate(stop.led_pages_6w):
                        fname = f"{base6}.bmp" if p_idx == 0 else f"{base6}_{p_idx + 1}.bmp"
                        if fname not in seen_6w:
                            seen_6w.add(fname)
                            self._save_to_dirs(self.render_led_bmp(page_text, words=6), dirs_6w, fname)
                            generated_6w.append(fname)

                if dirs_8w and stop.led_pages_8w:
                    base8 = stop.stop_id(words=8, is_cf=False, is_second_last=is_second_last)
                    for p_idx, page_text in enumerate(stop.led_pages_8w):
                        fname = f"{base8}.bmp" if p_idx == 0 else f"{base8}_{p_idx + 1}.bmp"
                        if fname not in seen_8w:
                            seen_8w.add(fname)
                            self._save_to_dirs(self.render_led_bmp(page_text, words=8), dirs_8w, fname)
                            generated_8w.append(fname)

        return {
            "count_6w": len(generated_6w),
            "count_8w": len(generated_8w),
            "sample_6w": generated_6w[:15],
            "sample_8w": generated_8w[:15],
        }
