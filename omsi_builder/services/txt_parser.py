"""Parse StopReporter route TXT files (<route>$3.txt and <route>$4.txt)
for BOTH:
  - GPS New format (報站: 3 rows per announcement _A.mp3/_B.mp3/_C.mp3 + static row)
  - CF Card Old format (舊版: 1 row per item with single pre-combined .WAV/.MP3,
    col 3 = Cantonese sec -> Engsec, col 5 = English sec -> Pthsec, exact half-up rounding)

Matches OMSI 2 GPShoilun.osc / GPShoilun_6.osc / GPShoilun_8.osc / ddu_pos.osc rules:
  - Stop 1 (Welcome Onboard) MUST NEVER start with '_' (is_auto forced False).
  - 6W Welcome: ["歡迎乘坐", "九龍巴士"] (2 pages -> '!' prefix, no '_').
  - 8W Welcome: ["歡迎乘坐九龍巴士"] (1 page -> no '!', no '_').
  - String 1 timing = '<Engsec:02d> <Pthsec:02d>' (NOT duplicated max timing).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

DBCS_TO_UNICODE = {
    # 43 custom HK Chinese glyphs from dispdbcs.bin
    "#TWO": "二",
    "#TSN": "邨",
    "#CHI": "青",
    "#YEN": "養",
    "#YIU": "窰",
    "#KEK": "乪",
    "#LAP": "鱲",
    "#KNG": "麖",
    "#QUA": "鰂",
    "#MAI": "蔴",
    "#PO_": "埗",
    "#PAK": "栢",
    "#FUG": "峯",
    "#CH3": "菁",
    "#KIG": "琼",
    "#TAM": "担",
    "#LEI": "脷",
    "#WU1": "匯",
    "#WUI": "滙",
    "#COR": "旋",
    "#FAT": "發",
    "#JEE": "靖",
    "#YAM": "欽",
    "#PIN": "平",
    "#LAI": "麗",
    "#KAU": "球",
    "#CHN": "春",
    "#FOK": "福",
    "#KON": "館",
    "#TON": "頓",
    "#CH1": "晴",
    "#CHE": "祥",
    "#CIN": "清",
    "#DO_": "都",
    "#CHG": "將",
    "#CH2": "場",
    "#LAM": "覽",
    "#TIP": "疊",
    "#MAU": "貿",
    "#TIN": "天",
    "#HEN": "恒",
    "#KO1": "高",
    "#SAN": "散",
    # Alphanumeric / price / promo ligatures from dispdbcs.bin
    "#_AP": "AP",
    "#_P1": "P1",
    "#_93": "93",
    "#3__": "3",
    "#_CL": "cl",
    "#_UB": "ub",
    "#_19": "19",
    "#_33": "33",
    "#_B1": "B1",
    "#$13": "$1",
    "#$42": "$4",
    "#4$2": ".2",
    "#LWA": "A",
    "#_13": "13",
    "#_2": "2",
    "#_7": "7",
}
SPECIAL_WORD_MAP = DBCS_TO_UNICODE

_DBCS_TOKEN_RE = re.compile(r"#[A-Za-z0-9_$]{3}")

HANDRAIL_ID = "_PleaseHoldTheHandrails_HKBTS_KMB"
HANDRAIL_ID_CF = "_PleaseHoldTheHandrails_HKBTS_KMB_CF"
HANDRAIL_EN = "PLEASE HOLD THE@HANDRAIL"
HANDRAIL_ZH = "請緊握扶手"
SECTION_FARE_MP3 = "_分段收費.mp3"
SECTION_FARE_ID = "_SectionFare"
OCTOPUS_REMIND_MP3 = "_請調校八達通.mp3"
OCTOPUS_REMIND_ID = "_PleaseAdjustOctopus"


def round_half_up(val: float, minimum: int = 1) -> int:
    return max(minimum, int(math.floor(val + 0.5)))


def to_fullwidth_ascii(text: str) -> str:
    """Convert ASCII printable chars (0x21..0x7E) to full-width (e.g. '51' -> '５１')."""
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if 0x21 <= code <= 0x7E:
            out.append(chr(code + 0xFEE0))
        elif ch == " ":
            out.append("\u3000")
        else:
            out.append(ch)
    return "".join(out)


def to_halfwidth_ascii(text: str) -> str:
    """Convert full-width ASCII chars (0xFF01..0xFF5E) to half-width (e.g. '５１' -> '51')."""
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:
            out.append(chr(code - 0xFEE0))
        elif ch == "\u3000":
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def decode_for_dpip(text: str) -> str:
    """Decode all #XXX LED custom glyph codes to normal Unicode for DPIP V2.1 / DDU,
    and strip any remaining graphical banner tiles (#X00, #B00, #P01, etc.)."""
    out = text
    for k in sorted(DBCS_TO_UNICODE.keys(), key=len, reverse=True):
        if k in out:
            out = out.replace(k, DBCS_TO_UNICODE[k])
    out = _DBCS_TOKEN_RE.sub("", out)
    return out.strip()


def process_special_word(text: str) -> str:
    return decode_for_dpip(text)


def led_char_count(text: str) -> int:
    """Count full-width LED character units, treating each #XXX token as 1 unit."""
    return len(_DBCS_TOKEN_RE.sub("X", text))


def contains_chinese(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def is_numeric(s: str) -> bool:
    try:
        float(s.strip())
        return True
    except ValueError:
        return False


def is_english_text(s: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9\s@./&'()\-?!>]+", s))


def determine_prefix(is_auto: bool, page_count: int, text_joined: str = "") -> str:
    if HANDRAIL_ZH in text_joined:
        return ""
    if page_count <= 1:
        return "_" if is_auto else ""
    if page_count == 2:
        return "_!" if is_auto else "!"
    return "_!!" if is_auto else "!!"


def _compact_pages_8w(pages_6w: list[str]) -> list[str]:
    """Convert 6-word Chinese pages to 8-word pages (e.g. '歡迎乘坐'+'九龍巴士' -> 1 page)."""
    if not pages_6w:
        return []
    if len(pages_6w) == 2 and pages_6w[0] == "歡迎乘坐" and pages_6w[1] == "九龍巴士":
        return ["歡迎乘坐九龍巴士"]
    if len(pages_6w) == 2 and led_char_count(pages_6w[0]) + led_char_count(pages_6w[1]) <= 8:
        return [pages_6w[0] + pages_6w[1]]
    return list(pages_6w)


@dataclass
class ParsedStop:
    route: str
    section: str  # "Y" ($3 outbound) or "Z" ($4 inbound)
    stop_number: str
    seq: int
    raw_line: str
    is_auto: bool = False
    is_welcome: bool = False
    is_section_fare: bool = False
    is_octopus_remind: bool = False
    is_single_clip: bool = False
    is_handrail: bool = False
    eng_need_scroll: bool = False
    eng_sec: int = 4  # String 1 left 2 digits (Cantonese duration / English start sec)
    pth_sec: int = 4  # String 1 right 2 digits (English duration; Putonghua = Pthsec + 1)
    english_name: str = ""
    # LED pages preserve #XXX tokens for dispdbcs.bin rendering
    led_pages_6w: list[str] = field(default_factory=list)
    led_pages_8w: list[str] = field(default_factory=list)
    # DPIP pages contain clean normal Unicode text (all #XXX decoded)
    dpip_pages_6w: list[str] = field(default_factory=list)
    dpip_pages_8w: list[str] = field(default_factory=list)
    # Audio parts
    main_audio: str = ""
    b_audio: str = ""
    c_audio: str = ""

    def __post_init__(self) -> None:
        if self.led_pages_6w and not self.dpip_pages_6w:
            self.dpip_pages_6w = [decode_for_dpip(p) for p in self.led_pages_6w]
        if self.led_pages_8w and not self.dpip_pages_8w:
            self.dpip_pages_8w = [decode_for_dpip(p) for p in self.led_pages_8w]
        if self.dpip_pages_6w and not self.led_pages_6w:
            self.led_pages_6w = list(self.dpip_pages_6w)
        if self.dpip_pages_8w and not self.led_pages_8w:
            self.led_pages_8w = list(self.dpip_pages_8w)

    @property
    def chinese_pages_6w(self) -> list[str]:
        return self.dpip_pages_6w

    @property
    def chinese_pages_8w(self) -> list[str]:
        return self.dpip_pages_8w

    @property
    def chinese_pages(self) -> list[str]:
        return self.dpip_pages_6w

    def pages_for_words(self, words: int = 6) -> list[str]:
        if words == 8:
            return self.led_pages_8w or self.led_pages_6w
        return self.led_pages_6w

    def stop_id(self, words: int = 6, is_cf: bool = False, is_second_last: bool = False) -> str:
        if self.is_handrail:
            return HANDRAIL_ID_CF if is_cf else HANDRAIL_ID
        if self.is_section_fare:
            return SECTION_FARE_ID
        if self.is_octopus_remind:
            return OCTOPUS_REMIND_ID

        pages = self.pages_for_words(words)
        # CRITICAL OMSI DPIP 2.1 rule: first stop (Welcome) MUST NEVER have '_'
        effective_auto = False if self.is_welcome else self.is_auto

        if is_second_last:
            prefix = "#"
        else:
            prefix = determine_prefix(effective_auto, len(pages), "".join(pages))

        num_str = f"{int(self.stop_number):02d}" if self.stop_number.isdigit() else self.stop_number
        ident = f"{prefix}{self.route}_{self.section}{num_str}{self.seq:02d}"
        if self.eng_need_scroll and not self.is_welcome and not is_second_last:
            ident += "!"
        return ident

    def clean_welcome_key(self) -> str:
        """Return base ident without leading '_' or '!' (shared by DPIP 2.1 & DDU)."""
        num_str = f"{int(self.stop_number):02d}" if self.stop_number.isdigit() else self.stop_number
        return f"{self.route}_{self.section}{num_str}{self.seq:02d}"

    def display_english(self) -> str:
        return self.english_name.replace("@", " ").strip()

    def display_chinese(self) -> str:
        pages = self.dpip_pages_8w or self.dpip_pages_6w
        if not pages:
            return ""
        return "".join(pages).replace("歡迎乘坐 九龍巴士", "歡迎乘坐九龍巴士").replace("歡迎乘坐  九龍巴士", "歡迎乘坐九龍巴士").strip()


def _find_route_txt(folder: Path, filename: str) -> Path | None:
    direct = folder / filename
    if direct.exists():
        return direct
    target_lower = filename.lower()
    matches = [p for p in folder.rglob("*.txt") if p.name.lower() == target_lower]
    if not matches:
        return None
    matches.sort(key=lambda p: str(p).lower(), reverse=True)
    return matches[0]


def _classify_txt_file(txt_file: Path) -> str | None:
    raw = txt_file.read_bytes().decode("cp950", errors="replace")
    gps_hits = 0
    cf_hits = 0
    for line in raw.splitlines():
        s = line.strip()
        if not s or "," not in s:
            continue
        parts = s.split(",")
        if not parts[0].strip().isdigit():
            continue
        audio = parts[1].strip().lower() if len(parts) > 1 else ""
        if audio.endswith("_a.mp3") or audio.endswith("_b.mp3") or audio.endswith("_c.mp3"):
            gps_hits += 1
        elif (audio.endswith(".wav") or audio.endswith(".mp3")) and len(parts) >= 6:
            if is_numeric(parts[3]) and is_numeric(parts[5]):
                cf_hits += 1

    if gps_hits > 0:
        return "GPS"
    if cf_hits > 0:
        return "CF"
    return None


def find_best_pack_subfolder(root_folder: Path, route: str, wanted_type: str) -> Path | None:
    """Scan root_folder and all subfolders containing <route>$3.txt or <route>$4.txt,
    classify each directly as 'CF' or 'GPS', filter to `wanted_type`,
    and pick the latest dated/named subfolder descending (e.g. 20130127 over 20040702)."""
    if not root_folder.exists():
        return None
    r = route.strip().upper()
    wanted = wanted_type.strip().upper()
    targets = {f"{r}$3.txt".lower(), f"{r}$4.txt".lower()}

    candidate_dirs: dict[Path, Path] = {}
    for p in root_folder.rglob("*.txt"):
        if p.name.lower() in targets:
            candidate_dirs.setdefault(p.parent, p)

    if not candidate_dirs:
        for p in list(root_folder.rglob("*$3.txt")) + list(root_folder.rglob("*$4.txt")):
            candidate_dirs.setdefault(p.parent, p)

    matched: list[Path] = []
    for d, sample_txt in candidate_dirs.items():
        if _classify_txt_file(sample_txt) == wanted:
            matched.append(d)

    if not matched:
        return None

    matched.sort(key=lambda d: str(d.relative_to(root_folder)).lower(), reverse=True)
    return matched[0]


def detect_available_pack_types(route_folder: Path, route: str) -> set[str]:
    types: set[str] = set()
    for t in ("GPS", "CF"):
        if find_best_pack_subfolder(route_folder, route, t) is not None:
            types.add(t)
    return types


def detect_folder_pack_type(route_folder: Path, route: str) -> str | None:
    """Inspect <route>$3.txt / <route>$4.txt in `route_folder`:
      - 'GPS' if lines use _A.mp3 / _B.mp3 / _C.mp3 split-language format
      - 'CF'  if lines use single pre-combined .WAV/.MP3 with col3 & col5 durations
    """
    r = route.strip().upper()
    for fname in (f"{r}$3.txt", f"{r}$4.txt"):
        direct = route_folder / fname
        if direct.exists():
            res = _classify_txt_file(direct)
            if res:
                return res
    if find_best_pack_subfolder(route_folder, r, "GPS") is not None:
        return "GPS"
    if find_best_pack_subfolder(route_folder, r, "CF") is not None:
        return "CF"
    return None


# ===================== GPS New Format Parser =====================
def _process_single_gps_txt(path: Path, header: str) -> list[str]:
    grouped: dict[str, list[str]] = {}
    raw = path.read_bytes().decode("cp950", errors="replace")
    for line in raw.splitlines():
        line = line.strip().replace("|", "@")
        if not line:
            continue
        key = line.split(",")[0]
        grouped.setdefault(key, []).append(line)

    out = [header]
    for key, group in grouped.items():
        for i in range(0, len(group), 3):
            chunk = group[i : i + 3]
            parts = [key]
            for item in chunk:
                idx = item.find(",")
                parts.append(item[idx + 1 :] if idx >= 0 else "")
            out.append(",".join(parts))
    return out


def merge_txt_files(route: str, route_folder: Path, output_txt_path: Path) -> str:
    route = route.upper()
    file3 = _find_route_txt(route_folder, f"{route}$3.txt")
    file4 = _find_route_txt(route_folder, f"{route}$4.txt")

    lines_out: list[str] = []
    if file3:
        lines_out.extend(_process_single_gps_txt(file3, f"{route}$3"))
        lines_out.append("main")
    if file4:
        lines_out.extend(_process_single_gps_txt(file4, f"{route}$4"))
        lines_out.append("main")

    merged_text = "\r\n".join(lines_out) + ("\r\n" if lines_out else "")
    output_txt_path.parent.mkdir(parents=True, exist_ok=True)
    output_txt_path.write_bytes(merged_text.encode("cp950", errors="replace"))
    return merged_text


def _extract_audio(parts: list[str], start_idx: int, suffix1: str, suffix2: str) -> str:
    for i in range(start_idx, min(len(parts), start_idx + 8)):
        p = parts[i].strip()
        if p and (p.lower().endswith(suffix1.lower()) or p.lower().endswith(suffix2.lower())):
            return p
    return ""


def _parse_gps_timings(parts: list[str], is_audio_line: bool) -> tuple[int, int]:
    """Extract distinct (Engsec, Pthsec) from a merged GPS line.
    In merged GPS format:
      - Audio line: segment 0 (cols 1..8) = _A.mp3 (Cantonese), segment 1 (cols 9..16) = _B.mp3 (English)
      - Static line (no audio): col 1 empty -> English duration in cols 2..5 (used for both Engsec & Pthsec)
    """
    if not is_audio_line:
        nums = [float(p.strip()) for p in parts[1:] if is_numeric(p) and float(p.strip()) > 0]
        val = round_half_up(max(nums)) if nums else 5
        return val, val

    # Split merged line by '*' markers into A, B, C sub-rows
    subrows: list[list[str]] = []
    cur: list[str] = []
    for p in parts[1:]:
        if p.strip() == "*":
            subrows.append(cur)
            cur = []
        else:
            cur.append(p.strip())
    if cur:
        subrows.append(cur)

    a_nums = [float(x) for x in (subrows[0][1:] if len(subrows) > 0 else []) if is_numeric(x) and float(x) > 0]
    b_nums = [float(x) for x in (subrows[1][1:] if len(subrows) > 1 else []) if is_numeric(x) and float(x) > 0]

    a_sum = sum(a_nums) if a_nums else 4.0
    b_sum = sum(b_nums) if b_nums else a_sum

    eng_sec = round_half_up(a_sum)
    # On some welcome lines, _B duration is slightly longer than _A (e.g. 22.5 vs 19.5) -> both are standalone durations
    pth_sec = round_half_up(b_sum)
    return eng_sec, pth_sec


def parse_gps_route(route: str, route_folder: Path, output_txt_path: Path) -> dict[str, list[ParsedStop]]:
    """Parse GPS new-format route folder into outbound ('Y') & inbound ('Z') stops.
    Enforces DPIP V2.1 rule: first stop (Welcome) has NO '_' prefix and drops redundant 0102 static row.
    """
    merged_text = merge_txt_files(route, route_folder, output_txt_path)
    return parse_merged_txt(route, merged_text)


def parse_merged_txt(route: str, merged_text: str) -> dict[str, list[ParsedStop]]:
    route = route.upper()
    sections: dict[str, list[ParsedStop]] = {"Y": [], "Z": []}
    current_section = "Y"
    stop_seq: dict[str, int] = {}

    for raw_line in merged_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("//$"):
            continue
        if "$" in line and (line.upper().endswith("$3") or line.upper().endswith("$4")):
            current_section = "Y" if "$3" in line else "Z"
            stop_seq.clear()
            continue
        if line == "main":
            continue

        parts = line.split(",")
        if len(parts) < 2:
            continue
        stop_num = parts[0].strip()
        if not stop_num.isdigit():
            continue

        seq = stop_seq.get(stop_num, 0) + 1
        stop_seq[stop_num] = seq

        # Drop redundant static welcome row (0102) when 0101 already exists
        if int(stop_num) == 1 and seq > 1 and not parts[1].strip():
            stop_seq[stop_num] -= 1
            continue

        is_welcome = (int(stop_num) == 1 and seq == 1)
        is_auto = False if is_welcome else line.endswith("*")
        is_section_fare = SECTION_FARE_MP3 in line
        is_octopus_remind = OCTOPUS_REMIND_MP3 in line
        is_audio_line = bool(parts[1].strip() and parts[1].strip().lower().endswith(".mp3"))

        # Drop redundant trailing static terminus duplicate row (e.g. 3402) when 3401 already has audio
        if (
            not is_audio_line
            and seq > 1
            and ("巴士總站" in line or "多謝乘搭" in line or "THANK YOU" in line.upper())
            and any(s.stop_number == stop_num and bool(s.main_audio) for s in sections[current_section])
        ):
            stop_seq[stop_num] -= 1
            continue

        led_pages_6w: list[str] = []
        english_name = ""
        for i in range(1, len(parts)):
            part = parts[i].strip()
            if not part or part in ("0", "*"):
                continue
            if part.lower().endswith(".mp3"):
                continue
            if is_numeric(part):
                continue
            if not english_name and ("@" in part or is_english_text(part)):
                english_name = part
            elif contains_chinese(part) or "#" in part:
                if part not in led_pages_6w:
                    led_pages_6w.append(part)

        main_audio = parts[1].strip() if is_audio_line else ""
        b_audio = _extract_audio(parts, 8, "_B.mp3", "Blank.mp3")
        c_audio = _extract_audio(parts, 16, "_C.mp3", ".mp3")

        non_blank_audios = [a for a in (main_audio, b_audio, c_audio) if a and a.lower() != "blank.mp3"]
        # Skip pure silent Blank.mp3 filler rows with no real audio and no display text
        if not non_blank_audios and not english_name and not led_pages_6w:
            stop_seq[stop_num] -= 1
            continue

        is_single_clip = False
        if (
            is_section_fare
            or is_octopus_remind
            or (main_audio.lower() in ("", "blank.mp3") and len(non_blank_audios) == 1 and not english_name and not led_pages_6w)
        ):
            main_audio = non_blank_audios[0] if non_blank_audios else ""
            b_audio = ""
            c_audio = ""
            is_single_clip = True

        led_pages_8w = _compact_pages_8w(led_pages_6w)
        dpip_pages_6w = [decode_for_dpip(p) for p in led_pages_6w]
        dpip_pages_8w = [decode_for_dpip(p) for p in led_pages_8w]
        is_handrail = (english_name == HANDRAIL_EN) or any(HANDRAIL_ZH in c for c in dpip_pages_6w)
        eng_sec, pth_sec = (3, 4) if (is_section_fare or is_octopus_remind) else _parse_gps_timings(parts, is_audio_line)

        stop = ParsedStop(
            route=route,
            section=current_section,
            stop_number=stop_num,
            seq=seq,
            raw_line=line,
            is_auto=is_auto,
            is_welcome=is_welcome,
            is_section_fare=is_section_fare,
            is_octopus_remind=is_octopus_remind,
            is_single_clip=is_single_clip,
            is_handrail=is_handrail,
            eng_sec=eng_sec,
            pth_sec=pth_sec,
            english_name=english_name,
            led_pages_6w=led_pages_6w,
            led_pages_8w=led_pages_8w,
            dpip_pages_6w=dpip_pages_6w,
            dpip_pages_8w=dpip_pages_8w,
            main_audio=main_audio,
            b_audio=b_audio,
            c_audio=c_audio,
        )
        sections[current_section].append(stop)

    return sections


# ===================== CF Card Old Format Parser =====================
def _parse_single_cf_txt(route: str, section: str, path: Path) -> list[ParsedStop]:
    """Parse old CF card TXT where 1 line = 1 stop item:
      col0=stopNum, col1=audio(.WAV/.MP3), col2=chiTxt, col3=chiSec,
      col4=engTxt, col5=engSec, col6=pthTxt, col7=pthSec [, col8='*']
    """
    raw = path.read_bytes().decode("cp950", errors="replace")
    stops: list[ParsedStop] = []
    stop_seq: dict[str, int] = {}

    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line or "," not in line:
            continue
        parts = [p.strip() for p in line.split(",")]
        stop_num = parts[0]
        if not stop_num.isdigit():
            continue

        audio = parts[1] if len(parts) > 1 else ""
        chi_raw = parts[2] if len(parts) > 2 else ""
        chi_sec_s = parts[3] if len(parts) > 3 else ""
        eng_raw = parts[4] if len(parts) > 4 else ""
        eng_sec_s = parts[5] if len(parts) > 5 else ""
        pth_raw = parts[6] if len(parts) > 6 else ""

        # Skip trailing blank dummy stop (e.g. "20,, ,0.1, ,0.1, ,0.1")
        if not audio and not chi_raw and not eng_raw and not pth_raw:
            continue

        seq = stop_seq.get(stop_num, 0) + 1
        stop_seq[stop_num] = seq

        is_welcome = (len(stops) == 0)
        is_auto = False if is_welcome else line.endswith("*")

        chi_raw_led = (chi_raw or pth_raw).strip()
        led_pages_6w = [p.strip() for p in chi_raw_led.split(">") if p.strip()] if chi_raw_led else []

        eng_need_scroll = ">" in eng_raw
        eng_text = eng_raw.replace("|", "@").replace(">", "@").strip()

        # CF Card Stop 1 (頭站) rule:
        # Chinese = full-width route name (e.g. '５１', '４３Ｍ')
        # English = half-width route name (e.g. '51', '43M')
        if is_welcome:
            route_up = route.upper()
            joined_hw = to_halfwidth_ascii("".join(led_pages_6w)).strip().upper()
            if not led_pages_6w or joined_hw == route_up:
                led_pages_6w = [to_fullwidth_ascii(route_up)]
            eng_text = to_halfwidth_ascii(eng_text or route_up).strip().upper()

        dpip_pages_6w = [decode_for_dpip(p) for p in led_pages_6w]
        chi_decoded = "".join(dpip_pages_6w)

        is_handrail = (HANDRAIL_ZH in chi_decoded) or ("請緊握扶手" in audio)
        is_section_fare = ("分段收費" in audio) or ("分段收費" in chi_decoded)

        # Exact half-up rounding from TXT col 3 (Engsec) & col 5 (Pthsec)
        eng_sec = round_half_up(float(chi_sec_s)) if is_numeric(chi_sec_s) and float(chi_sec_s) >= 0.5 else 3
        pth_sec = round_half_up(float(eng_sec_s)) if is_numeric(eng_sec_s) and float(eng_sec_s) >= 0.5 else eng_sec

        stops.append(ParsedStop(
            route=route.upper(),
            section=section,
            stop_number=stop_num,
            seq=seq,
            raw_line=line,
            is_auto=is_auto,
            is_welcome=is_welcome,
            is_section_fare=is_section_fare,
            is_handrail=is_handrail,
            eng_need_scroll=eng_need_scroll,
            eng_sec=eng_sec,
            pth_sec=pth_sec,
            english_name=eng_text,
            led_pages_6w=led_pages_6w,
            led_pages_8w=list(led_pages_6w),
            dpip_pages_6w=dpip_pages_6w,
            dpip_pages_8w=list(dpip_pages_6w),
            main_audio=audio,
        ))

    return stops


def parse_cf_route(route: str, route_folder: Path) -> dict[str, list[ParsedStop]]:
    """Parse old CF card route folder (6-word only)."""
    r = route.upper()
    sections: dict[str, list[ParsedStop]] = {"Y": [], "Z": []}
    file3 = _find_route_txt(route_folder, f"{r}$3.txt")
    file4 = _find_route_txt(route_folder, f"{r}$4.txt")
    if file3:
        sections["Y"] = _parse_single_cf_txt(r, "Y", file3)
    if file4:
        sections["Z"] = _parse_single_cf_txt(r, "Z", file4)
    return sections


def build_stops_from_gov(route: str, gov_data: dict) -> dict[str, list[ParsedStop]]:
    """Fallback when no stopreporter2003 TXT is available."""
    route = route.upper()
    sections: dict[str, list[ParsedStop]] = {"Y": [], "Z": []}

    for sec_key, bound_key in (("Y", "outbound"), ("Z", "inbound")):
        bound = gov_data.get(bound_key, {})
        stops = bound.get("stops") or []
        dest_tc = bound.get("dest_tc", "")
        dest_en = bound.get("dest_en", "")
        if not stops and not dest_tc:
            continue

        welcome_en = f"WELCOME ONBOARD"
        sections[sec_key].append(ParsedStop(
            route=route,
            section=sec_key,
            stop_number="01",
            seq=1,
            raw_line="",
            is_auto=False,
            is_welcome=True,
            eng_sec=6,
            pth_sec=6,
            english_name=welcome_en,
            led_pages_6w=["歡迎乘坐", "九龍巴士"],
            led_pages_8w=["歡迎乘坐九龍巴士"],
        ))

        for idx, st in enumerate(stops, start=2):
            en = (st.get("name_en") or "").strip().upper()
            tc = (st.get("name_tc") or "").strip()
            pages_6w = [tc] if len(tc) <= 6 else [tc[:6], tc[6:]]
            pages_8w = [tc] if len(tc) <= 8 else [tc[:8], tc[8:]]
            sections[sec_key].append(ParsedStop(
                route=route,
                section=sec_key,
                stop_number=f"{idx:02d}",
                seq=1,
                raw_line="",
                is_auto=False,
                eng_sec=5,
                pth_sec=5,
                english_name=en,
                led_pages_6w=pages_6w,
                led_pages_8w=pages_8w,
            ))

    return sections
