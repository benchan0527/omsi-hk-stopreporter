"""Generate full DPIP V2.1 texture suite under:
  Vehicles/GX7767Electronics/GX7767_GPSHoilun/DPIP_data_Microsoft_JhengHei/

Exact folder & image specifications verified from DPIP V2.1 manual, GPShoilun.osc, and official textures:
  1. 8_words_chi/<stop_id>[_2].png          (1080 x 181, plus Terminus_1.png & Terminus_2.png)
  2. 3_stop_mon/<welcome_ident>/02.png..    (2598 x 558, welcome_ident has NO '_' and NO '!')
  3. LONG_5_stop/<welcome_ident>/02.png..   (1094 x 934, last stop shows 尾站)
  4. LONG_route/<welcome_ident>.png         (3073 x 676)
  5. LONG_stop_list/<welcome_ident>[_2].png (1906 x 3002)
  6. LONG_base_color/<welcome_ident>[_2].png(200 x 42)
  7. LONG_dot/<welcome_ident>[_2].png       (2048 x 7128)
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .txt_parser import HANDRAIL_ID, HANDRAIL_ZH, ParsedStop

BG_LIGHT = (225, 230, 237, 255)
BG_BLACK = (0, 0, 0, 255)
TEXT_BLACK = (15, 18, 22, 255)
TEXT_WHITE = (255, 255, 255, 255)
KMB_RED = (191, 38, 19, 255)
GREY_PASSED = (116, 120, 119, 255)


def _find_jhenghei_font(bold: bool = True, bin_dir: Path | None = None) -> str:
    candidates = []
    if bin_dir:
        candidates.append(bin_dir / ("msjhbd.ttc" if bold else "msjh.ttc"))
    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    candidates.extend([
        win_fonts / ("msjhbd.ttc" if bold else "msjh.ttc"),
        win_fonts / "msjh.ttc",
        win_fonts / "msyhbd.ttc",
        win_fonts / "mingliu.ttc",
    ])
    for p in candidates:
        if p.exists():
            return str(p)
    return ""


def _load_font(path: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if path:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            pass
    return ImageFont.load_default()


def _draw_fitted_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font_path: str,
    max_size: int,
    max_width: int,
    x: int,
    y: int,
    fill: tuple[int, int, int, int],
    anchor: str = "la",
) -> None:
    if not text:
        return
    size = max_size
    font = _load_font(font_path, size)
    while size > 18:
        bbox = draw.textbbox((0, 0), text, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            break
        size = max(18, int(size * 0.9))
        font = _load_font(font_path, size)
    draw.text((x, y), text, font=font, fill=fill, anchor=anchor)


def _valid_stops(stops: list[ParsedStop]) -> list[ParsedStop]:
    """Filter to '有效數站' (valid route stops excluding welcome, handrail, section-fare, and auto-chained duplicates)."""
    valid: list[ParsedStop] = []
    prev_stop_num: str | None = None
    for idx, st in enumerate(stops):
        if idx == 0 or st.is_welcome:
            continue
        if st.is_handrail or st.is_section_fare:
            continue
        if not st.display_chinese() and not st.display_english():
            continue
        # Group audio + static display rows belonging to the same stop_number into 1 valid stop
        if st.stop_number == prev_stop_num:
            continue
        prev_stop_num = st.stop_number
        valid.append(st)
    return valid


class DPIPGenerator:
    def __init__(self, bin_dir: Path | None = None):
        self.font_bold = _find_jhenghei_font(bold=True, bin_dir=bin_dir)
        self.font_reg = _find_jhenghei_font(bold=False, bin_dir=bin_dir)

    def render_8_words_chi(self, text: str) -> Image.Image:
        img = Image.new("RGBA", (1080, 181), BG_LIGHT)
        draw = ImageDraw.Draw(img)
        _draw_fitted_text(draw, text, self.font_bold, 132, 1020, 540, 90, TEXT_BLACK, anchor="mm")
        return img

    def render_3_stop_mon(self, tc: str, en: str) -> Image.Image:
        img = Image.new("RGBA", (2598, 558), BG_LIGHT)
        draw = ImageDraw.Draw(img)
        _draw_fitted_text(draw, tc, self.font_bold, 250, 2500, 42, 48, TEXT_BLACK, anchor="la")
        _draw_fitted_text(draw, en, self.font_reg, 102, 2500, 42, 395, TEXT_BLACK, anchor="la")
        return img

    def render_long_5_stop(self, cur_tc: str, cur_en: str, next_tc: str, next_en: str, is_last: bool) -> Image.Image:
        img = Image.new("RGBA", (1094, 934), BG_LIGHT)
        draw = ImageDraw.Draw(img)
        _draw_fitted_text(draw, cur_tc, self.font_bold, 110, 1020, 547, 240, TEXT_BLACK, anchor="mm")
        _draw_fitted_text(draw, cur_en, self.font_reg, 58, 1020, 547, 455, TEXT_BLACK, anchor="mm")
        if is_last:
            _draw_fitted_text(draw, "尾站", self.font_bold, 76, 1020, 547, 650, KMB_RED, anchor="mm")
            _draw_fitted_text(draw, "Terminus", self.font_reg, 54, 1020, 547, 815, KMB_RED, anchor="mm")
        else:
            _draw_fitted_text(draw, next_tc, self.font_bold, 68, 1020, 547, 650, TEXT_BLACK, anchor="mm")
            _draw_fitted_text(draw, next_en, self.font_reg, 48, 1020, 547, 815, TEXT_BLACK, anchor="mm")
        return img

    def render_long_route(
        self,
        route: str,
        orig_tc: str,
        orig_en: str,
        dest_tc: str,
        dest_en: str,
    ) -> Image.Image:
        img = Image.new("RGBA", (3073, 676), BG_BLACK)
        draw = ImageDraw.Draw(img)
        draw.rectangle([40, 40, 760, 636], fill=KMB_RED)
        _draw_fitted_text(draw, route, self.font_bold, 260, 680, 400, 338, TEXT_WHITE, anchor="mm")
        _draw_fitted_text(draw, f"往 {dest_tc}" if dest_tc else route, self.font_bold, 130, 2200, 840, 80, TEXT_WHITE, anchor="lm")
        _draw_fitted_text(draw, f"To {dest_en}" if dest_en else "", self.font_reg, 88, 2200, 840, 255, TEXT_WHITE, anchor="lm")
        if orig_tc:
            _draw_fitted_text(draw, f"由 {orig_tc}", self.font_reg, 84, 2200, 840, 420, (200, 205, 212, 255), anchor="lm")
        if orig_en:
            _draw_fitted_text(draw, f"From {orig_en}", self.font_reg, 72, 2200, 840, 580, (180, 185, 192, 255), anchor="lm")
        return img

    def render_long_stop_list(self, stops: list[tuple[str, str]], page_idx: int = 0, total_pages: int = 1) -> Image.Image:
        img = Image.new("RGBA", (1906, 3002), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        rows = list(stops[:40])
        if total_pages > 1 and page_idx == 0:
            rows = rows[:37] + [(".", ""), (".", ""), (".", "")]
        elif total_pages > 1 and page_idx > 0:
            rows = [(".", ""), (".", ""), (".", "")] + rows[:37]

        n = len(rows)
        slot_h = 3002 / 40.0
        start_slot = (40 - n) // 2 if (total_pages == 1 and n < 40) else 0
        for i, (tc, en) in enumerate(rows):
            y_center = int((start_slot + i + 0.5) * slot_h)
            if tc == ".":
                _draw_fitted_text(draw, "•", self.font_bold, 44, 100, 953, y_center, TEXT_BLACK, anchor="mm")
                continue
            _draw_fitted_text(draw, tc, self.font_bold, 42, 860, 48, y_center, TEXT_BLACK, anchor="lm")
            _draw_fitted_text(draw, en, self.font_reg, 30, 940, 940, y_center, TEXT_BLACK, anchor="lm")
        return img

    def render_long_base_color(self, stop_count: int) -> Image.Image:
        img = Image.new("RGBA", (200, 42), KMB_RED)
        px = img.load()
        for y in range(42):
            for step in range(100):
                x0 = step * 2
                passed = (step >= 2) and (y < min(step - 1, stop_count))
                if passed:
                    px[x0, y] = GREY_PASSED
                    px[x0 + 1, y] = GREY_PASSED
                else:
                    px[x0, y] = KMB_RED
                    px[x0 + 1, y] = (0, 0, 0, 255)
        return img

    def render_long_dot(self, stop_count: int) -> Image.Image:
        img = Image.new("RGBA", (2048, 7128), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        cols = min(max(stop_count, 1), 40)
        start_x = 172
        span_x = 1800
        step_x = span_x / max(cols, 1)
        row_h = 7128 / 100.0
        for step in range(2, min(stop_count + 2, 100)):
            col_idx = min(step - 2, cols - 1)
            cx = int(start_x + (col_idx + 0.5) * step_x)
            cy = int((step + 0.5) * row_h)
            r = 16
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=KMB_RED, outline=TEXT_WHITE, width=4)
        return img

    def generate_for_route(
        self,
        route: str,
        sections: dict[str, list[ParsedStop]],
        gov_data: dict[str, Any],
        dpip_root: Path,
    ) -> dict[str, Any]:
        dirs = {
            name: dpip_root / name
            for name in (
                "8_words_chi",
                "3_stop_mon",
                "LONG_5_stop",
                "LONG_route",
                "LONG_stop_list",
                "LONG_base_color",
                "LONG_dot",
            )
        }
        for d in dirs.values():
            d.mkdir(parents=True, exist_ok=True)

        counts = {k: 0 for k in dirs}
        # Handrail + Terminus_1 / Terminus_2 (required by GPShoilun.osc line 1600)
        self.render_8_words_chi(HANDRAIL_ZH).save(dirs["8_words_chi"] / f"{HANDRAIL_ID}.png", "PNG")
        self.render_8_words_chi("巴士總站").save(dirs["8_words_chi"] / "Terminus_1.png", "PNG")
        self.render_8_words_chi("多謝乘搭").save(dirs["8_words_chi"] / "Terminus_2.png", "PNG")
        counts["8_words_chi"] += 3

        seen_8w: set[str] = set()
        welcome_idents: list[str] = []

        for sec_key, bound_key in (("Y", "outbound"), ("Z", "inbound")):
            stops = sections.get(sec_key, [])
            if not stops:
                continue

            # Clean welcome key (guaranteed NO '_' and NO '!', matching GPShoilun.osc line 1699)
            welcome_ident = stops[0].clean_welcome_key()
            welcome_idents.append(welcome_ident)

            # 1. 8_words_chi (both 8W ident and 6W ident if they differ, e.g. 43M_Y0101 & !43M_Y0101)
            for idx, st in enumerate(stops):
                if st.is_handrail or st.is_section_fare:
                    continue
                is_second_last = (idx == len(stops) - 1) and len(stops) >= 2 and not st.is_welcome
                id8 = st.stop_id(words=8, is_cf=False, is_second_last=is_second_last)
                for p_idx, p_txt in enumerate(st.dpip_pages_8w):
                    fn = f"{id8}.png" if p_idx == 0 else f"{id8}_{p_idx + 1}.png"
                    if fn not in seen_8w:
                        seen_8w.add(fn)
                        self.render_8_words_chi(p_txt).save(dirs["8_words_chi"] / fn, "PNG")
                        counts["8_words_chi"] += 1

                id6 = st.stop_id(words=6, is_cf=False, is_second_last=is_second_last)
                if id6 != id8:
                    for p_idx, p_txt in enumerate(st.dpip_pages_6w):
                        fn = f"{id6}.png" if p_idx == 0 else f"{id6}_{p_idx + 1}.png"
                        if fn not in seen_8w:
                            seen_8w.add(fn)
                            self.render_8_words_chi(p_txt).save(dirs["8_words_chi"] / fn, "PNG")
                            counts["8_words_chi"] += 1

            # 2 & 3. 3_stop_mon & LONG_5_stop (indexed from 02, 03, ...)
            valid = _valid_stops(stops)
            mon3_dir = dirs["3_stop_mon"] / welcome_ident
            long5_dir = dirs["LONG_5_stop"] / welcome_ident
            mon3_dir.mkdir(parents=True, exist_ok=True)
            long5_dir.mkdir(parents=True, exist_ok=True)

            for v_idx, st in enumerate(valid):
                num = f"{v_idx + 2:02d}.png"
                cur_tc = st.display_chinese()
                cur_en = st.display_english()
                self.render_3_stop_mon(cur_tc, cur_en).save(mon3_dir / num, "PNG")
                counts["3_stop_mon"] += 1

                is_last = v_idx == len(valid) - 1
                next_tc = valid[v_idx + 1].display_chinese() if not is_last else ""
                next_en = valid[v_idx + 1].display_english() if not is_last else ""
                self.render_long_5_stop(cur_tc, cur_en, next_tc, next_en, is_last).save(long5_dir / num, "PNG")
                counts["LONG_5_stop"] += 1

            # 4. LONG_route
            bound = gov_data.get(bound_key, {})
            self.render_long_route(
                route=route.upper(),
                orig_tc=bound.get("orig_tc", ""),
                orig_en=bound.get("orig_en", ""),
                dest_tc=bound.get("dest_tc", valid[-1].display_chinese() if valid else ""),
                dest_en=bound.get("dest_en", valid[-1].display_english() if valid else ""),
            ).save(dirs["LONG_route"] / f"{welcome_ident}.png", "PNG")
            counts["LONG_route"] += 1

            # 5, 6, 7. LONG_stop_list, LONG_base_color, LONG_dot
            stop_pairs = [(s.display_chinese(), s.display_english()) for s in valid]
            dedup_pairs: list[tuple[str, str]] = []
            for pair in stop_pairs:
                if not dedup_pairs or dedup_pairs[-1] != pair:
                    dedup_pairs.append(pair)

            pages = (
                [dedup_pairs[i : i + 37] for i in range(0, max(len(dedup_pairs), 1), 37)]
                if len(dedup_pairs) > 40
                else [dedup_pairs]
            )
            for p_idx, page_stops in enumerate(pages):
                suffix = "" if p_idx == 0 else f"_{p_idx + 1}"
                self.render_long_stop_list(page_stops, p_idx, len(pages)).save(
                    dirs["LONG_stop_list"] / f"{welcome_ident}{suffix}.png", "PNG"
                )
                counts["LONG_stop_list"] += 1

                self.render_long_base_color(len(page_stops)).save(
                    dirs["LONG_base_color"] / f"{welcome_ident}{suffix}.png", "PNG"
                )
                counts["LONG_base_color"] += 1

                self.render_long_dot(len(page_stops)).save(
                    dirs["LONG_dot"] / f"{welcome_ident}{suffix}.png", "PNG"
                )
                counts["LONG_dot"] += 1

        return {"root": str(dpip_root), "welcome_idents": welcome_idents, "counts": counts}
