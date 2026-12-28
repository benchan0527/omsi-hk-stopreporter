"""Assemble OMSI 2 KMB GX HOF files matching Cherryland V6 KMB GX HOF pack format
and GPShoilun.osc / ddu_pos.osc rules:
  - 6W All / 6W(GS) All: words=6 (Stop 1 welcome e.g. '!43M_Y0101', NEVER '_')
  - 8W All / 8W(HR) All: words=8 (Stop 1 welcome e.g. '43M_Y0101', NEVER '_' or '!')
  - 6W CF: words=6, is_cf=True (ONLY built from old CF data!)
  - String 1 = '<Engsec:02d> <Pthsec:02d>' (distinct Cantonese & English durations!)
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .txt_parser import HANDRAIL_EN, HANDRAIL_ID, HANDRAIL_ID_CF, ParsedStop

CODE_MAP = {
    "A": "11", "B": "12", "C": "13", "D": "21", "E": "22", "F": "23",
    "G": "31", "H": "32", "I": "33", "J": "41", "K": "42", "L": "43",
    "M": "51", "N": "52", "O": "53", "P": "61", "Q": "62", "R": "63",
    "S": "71", "T": "72", "U": "73", "V": "81", "W": "82", "X": "83",
    "Y": "91", "Z": "92",
}

# mode -> list of (variant_label, presbc_hof_prefs, words, is_cf)
CHERRYLAND_VARIANTS = {
    "6WGPS": [
        ("6W All", ("hof_Double.txt", "hof_Single_OS.txt"), 6, False),
        ("6W(GS) All", ("hof_Single_GS.txt", "hof_Single_OS.txt", "hof_Double.txt"), 6, False),
    ],
    "8WGPS": [
        ("8W All", ("hof_Double.txt", "hof_LongSide.txt"), 8, False),
        ("8W(HR) All", ("hof_HighRes.txt", "hof_Double.txt"), 8, False),
    ],
    "6WCF": [
        ("6W CF", ("hof_Double.txt", "hof_Single_OS.txt"), 6, True),
    ],
}


def get_destination_code(route_with_suffix: str) -> str:
    return "".join(CODE_MAP.get(ch, ch) for ch in route_with_suffix.upper())


def _title_en(text: str) -> str:
    return " ".join(w.capitalize() for w in text.replace("@", " ").split())


def _pick_presbc_blocks(presbc_hof_blocks: dict[str, list[str]], prefs: tuple[str, ...]) -> list[str]:
    for name in prefs:
        if presbc_hof_blocks.get(name):
            return presbc_hof_blocks[name]
    if presbc_hof_blocks:
        return next(iter(presbc_hof_blocks.values()))
    return []


def _format_busstop_cherryland(
    stop: ParsedStop,
    words: int,
    is_cf: bool,
    is_second_last: bool,
    section_fare_out: float | None = None,
    section_fare_ret: float | None = None,
) -> str:
    sid = stop.stop_id(words=words, is_cf=is_cf, is_second_last=is_second_last)
    lines = ["[addbusstop]", sid]

    if stop.is_section_fare or stop.is_octopus_remind:
        label = "SectionFare" if stop.is_section_fare else "AdjustOctopus"
        lines.extend(["", f"{stop.eng_sec:02d} {stop.pth_sec:02d}", label, label, "........................."])
        return "\n".join(lines)

    lines.append(stop.english_name or sid)
    lines.append(f"{stop.eng_sec:02d} {stop.pth_sec:02d}")

    if section_fare_out is not None or section_fare_ret is not None:
        lines.append(f"${section_fare_out:.1f}" if section_fare_out is not None else f"${section_fare_ret:.1f}")
        lines.append(f"${section_fare_ret:.1f}" if section_fare_ret is not None else f"${section_fare_out:.1f}")
    elif stop.is_welcome:
        lines.append("No_PHTH")
        lines.append("No_PHTH")
    else:
        lines.append(sid)
        lines.append(sid)

    lines.append(".........................")
    return "\n".join(lines)


def build_hof_text(
    map_name: str,
    route: str,
    variant_label: str,
    words: int,
    is_cf: bool,
    sections: dict[str, list[ParsedStop]],
    gov_data: dict[str, Any],
    presbc_terminus_blocks: list[str] | None = None,
) -> str:
    route = route.upper()
    out_meta = gov_data.get("outbound", {})
    in_meta = gov_data.get("inbound", {})

    y_stops = sections.get("Y") or []
    z_stops = sections.get("Z") or []
    # Circular route without $4.txt: mirror Y for trip 2 so DDU's even/odd trip pairing stays valid
    effective_z = z_stops if z_stops else y_stops

    dest_out_en = _title_en(out_meta.get("dest_en", "")) or (
        _title_en(y_stops[-1].english_name) if y_stops else f"{route} Outbound"
    )
    dest_in_en = _title_en(in_meta.get("dest_en", "")) or (
        _title_en(effective_z[-1].english_name) if effective_z else dest_out_en
    )

    sec_out = out_meta.get("sections") or [{"start_seq": 1, "fare": 0.0}]
    sec_in = in_meta.get("sections") or sec_out
    fare_out = sec_out[0]["fare"]
    fare_in = sec_in[0]["fare"]
    sec_count_out = max(1, min(5, len(sec_out)))
    sec_count_in = max(1, min(5, len(sec_in)))

    extra_fare_out = {s["start_seq"]: s["fare"] for s in sec_out[1:]}
    extra_fare_in = {s["start_seq"]: s["fare"] for s in sec_in[1:]}

    out: list[str] = [
        "[name]",
        f"{map_name}(GX) {variant_label}",
        "",
        "[servicetrip]",
        "Not In Service",
        "",
        "",
        "stringcount_terminus",
        "6",
        "",
        "stringcount_busstop",
        "4",
        "",
        "",
        "",
        "",
        "[addterminus]",
        "00000",
        "Blank",
        "", "", "", "", "",
        "00000",
        ".........................",
        "",
        "",
    ]

    if presbc_terminus_blocks:
        for blk in presbc_terminus_blocks:
            out.append(blk.strip())
            out.append("")
            out.append("")
    else:
        for suffix, dest_en in (("Y", dest_out_en), ("Z", dest_in_en)):
            out.extend([
                "[addterminus]",
                get_destination_code(route + suffix),
                f"{route} {dest_en}",
                "", "", "", "", "",
                f"{map_name}\\{route}{suffix}.bmp",
                ".........................",
                "",
                "",
            ])

    # DDU Info busstop (Stop 0, Cherryland V6 style)
    out.extend([
        "[addbusstop]",
        route,
        f"{dest_out_en}        {sec_count_out}",
        f"{dest_in_en}       {sec_count_in}",
        f"${fare_out:.1f}",
        f"${fare_in:.1f}",
        ".........................",
        "",
        "",
    ])

    # Only add handrail [addbusstop] if any stop in this route actually uses it (CF routes may not!)
    hr_stops = [st for st in (y_stops + z_stops) if st.is_handrail]
    seen_ids: set[str] = {route}
    if hr_stops:
        hr_id = HANDRAIL_ID_CF if is_cf else HANDRAIL_ID
        hr_eng = hr_stops[0].eng_sec
        hr_pth = hr_stops[0].pth_sec
        seen_ids.add(hr_id)
        out.extend([
            "[addbusstop]",
            hr_id,
            HANDRAIL_EN,
            f"{hr_eng:02d} {hr_pth:02d}",
            hr_id,
            hr_id,
            ".........................",
            "",
            "",
        ])

    for sec_key, stops in (("Y", y_stops), ("Z", z_stops)):
        valid_counter = 0
        prev_stop_num: str | None = None
        for idx, st in enumerate(stops):
            if st.is_handrail:
                continue
            is_second_last = (idx == len(stops) - 1) and len(stops) >= 2 and not st.is_welcome
            sid = st.stop_id(words=words, is_cf=is_cf, is_second_last=is_second_last)
            if sid in seen_ids:
                continue
            seen_ids.add(sid)

            sf_out = None
            sf_ret = None
            if not st.is_welcome and not st.is_section_fare and st.stop_number != prev_stop_num:
                prev_stop_num = st.stop_number
                valid_counter += 1
                if sec_key == "Y" and valid_counter in extra_fare_out:
                    sf_out = extra_fare_out[valid_counter]
                elif sec_key == "Z" and valid_counter in extra_fare_in:
                    sf_ret = extra_fare_in[valid_counter]

            out.append(_format_busstop_cherryland(
                st,
                words=words,
                is_cf=is_cf,
                is_second_last=is_second_last,
                section_fare_out=sf_out,
                section_fare_ret=sf_ret,
            ))
            out.append("")
            out.append("")

    # [infosystem_trip] & [infosystem_busstop_list]
    for trip_num, sec_key, stops in (("1", "Y", y_stops), ("2", "Z", effective_z)):
        if not stops:
            continue
        dest_label = dest_out_en if sec_key == "Y" else dest_in_en
        term_code = get_destination_code(route + sec_key)
        # Count = 1 (route DDU stop 0) + len(stops) + 1 (Blank terminator)
        out.extend([
            "[infosystem_trip]",
            trip_num,
            dest_label,
            term_code,
            "XXX",
            "",
            "[infosystem_busstop_list]",
            str(len(stops) + 2),
            route,
        ])
        for idx, st in enumerate(stops):
            is_second_last = (idx == len(stops) - 1) and len(stops) >= 2 and not st.is_welcome
            out.append(st.stop_id(words=words, is_cf=is_cf, is_second_last=is_second_last))
        out.append("Blank")
        out.append("")
        out.append("")

    return "\r\n".join(out)


def write_hofs_for_modes(
    output_dir: Path,
    map_name: str,
    route: str,
    modes: list[str],
    sections: dict[str, list[ParsedStop]],
    gov_data: dict[str, Any],
    presbc_hof_blocks: dict[str, list[str]],
) -> dict[str, str]:
    hof_dir = output_dir / "Documents" / f"{map_name} KMB GX HOF"
    hof_dir.mkdir(parents=True, exist_ok=True)

    written: dict[str, str] = {}
    for mode in modes:
        variants = CHERRYLAND_VARIANTS.get(mode.upper(), [(mode, ("hof_Double.txt",), 6, mode.upper() == "6WCF")])
        for variant_label, prefs, words, is_cf in variants:
            blocks = _pick_presbc_blocks(presbc_hof_blocks, prefs)
            txt = build_hof_text(map_name, route, variant_label, words, is_cf, sections, gov_data, blocks)
            fname = f"{map_name}(GX) {variant_label}.hof"
            p = hof_dir / fname
            p.write_bytes(txt.encode("cp950", errors="replace"))
            written[variant_label] = str(p)
    return written
