"""Local Web App & REST API for OMSI 2 HK Bus StopReporter All-in-One Builder.

Strictly separates:
  - GPS New pipeline (6W All, 6W(GS) All, 8W All, 8W(HR) All + DPIP V2.1 + merged audio)
  - CF Card Old pipeline (6W CF ONLY, requires 舊版 CF source, NO audio merging!)
"""
from __future__ import annotations

import os
import threading
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from services.ddu_generator import generate_ddu_destinations
from services.dpip_generator import DPIPGenerator
from services.hk_gov import HKGovDataClient
from services.hof_builder import write_hofs_for_routes
from services.mon_generator import MonGenerator
from services.presbc import PresbcClient
from services.sound_generator import SoundGenerator
from services.stopreporter_web import StopReporterWebClient
from services.txt_parser import (
    build_stops_from_gov,
    detect_available_pack_types,
    find_best_pack_subfolder,
    parse_cf_route,
    parse_gps_route,
)

APP_DIR = Path(__file__).resolve().parent
WORKSPACE_DIR = APP_DIR.parent
BIN_DIR = WORKSPACE_DIR / "bin"
CACHE_DIR = APP_DIR / ".cache"
DEFAULT_OUTPUT_DIR = WORKSPACE_DIR / "builder_output"

presbc_client = PresbcClient(CACHE_DIR)
gov_client = HKGovDataClient(CACHE_DIR)
sr_client = StopReporterWebClient(CACHE_DIR)
mon_gen = MonGenerator(BIN_DIR)
sound_gen = SoundGenerator(BIN_DIR)
dpip_gen = DPIPGenerator(BIN_DIR)

app = FastAPI(title="OMSI 2 香港巴士報站及電牌一鍵生成器")
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")


class BuildRequest(BaseModel):
    route: str = ""
    routes: list[str] | None = None
    route_overrides: dict[str, dict[str, Any]] | None = None
    map_name: str = "ProjectHK"
    output_dir: str = str(DEFAULT_OUTPUT_DIR)
    modes: list[str] = Field(default_factory=lambda: ["6WGPS", "8WGPS", "6WCF"])
    download_presbc: bool = True
    selected_sign_codes: list[str] | None = None
    stopreporter_source: str = "auto"  # "auto" | "local" | "drive" | "gov_only"
    local_route_folder: str | None = None
    local_cf_folder: str | None = None
    drive_file_id: str | None = None
    cf_drive_file_id: str | None = None
    generate_mon: bool = True
    generate_sound: bool = True
    generate_dpip: bool = True
    generate_ddu_zh: bool = True
    generate_hof: bool = True


def _find_local_route_folders(route: str) -> list[dict[str, str]]:
    r_up = route.strip().upper()
    found: list[dict[str, str]] = []
    search_roots = [
        WORKSPACE_DIR / "hof creator" / "conver",
        WORKSPACE_DIR / "ProjectTY",
        WORKSPACE_DIR,
    ]
    seen: set[str] = set()
    for base in search_roots:
        if not base.exists():
            continue
        for p in base.iterdir():
            if not p.is_dir():
                continue
            name_up = p.name.upper()
            if name_up == r_up or name_up == f"{r_up}OLD":
                resolved = str(p.resolve())
                if resolved in seen:
                    continue
                for pack_type in sorted(detect_available_pack_types(p, r_up)):
                    sub = find_best_pack_subfolder(p, r_up, pack_type)
                    if sub is not None:
                        sub_resolved = str(sub.resolve())
                        key = f"{pack_type}:{sub_resolved}"
                        if key not in seen:
                            seen.add(key)
                            found.append({"path": sub_resolved, "pack_type": pack_type})
    return found


@app.get("/")
def index() -> FileResponse:
    return FileResponse(APP_DIR / "static" / "index.html")


@app.get("/simulator")
def simulator() -> FileResponse:
    return FileResponse(APP_DIR / "static" / "simulator.html")


@app.get("/api/routes")
def list_routes() -> dict[str, Any]:
    routes_set: set[str] = set()
    try:
        for item in presbc_client.list_routes():
            routes_set.add(item["route"].upper())
    except Exception:
        pass
    try:
        for item in gov_client.get_kmb_routes():
            r = str(item.get("route", "")).strip().upper()
            if r:
                routes_set.add(r)
    except Exception:
        pass
    return {
        "routes": sorted(routes_set),
        "default_output_dir": str(DEFAULT_OUTPUT_DIR),
        "bin_dir": str(BIN_DIR),
    }


@app.get("/api/route/{route}/inspect")
def inspect_route(route: str, refresh_sr: bool = False) -> dict[str, Any]:
    r = route.strip().upper()
    if not r:
        raise HTTPException(status_code=400, detail="Route is required")

    with ThreadPoolExecutor(max_workers=4) as ex:
        f_presbc = ex.submit(presbc_client.find_signs, r)
        f_gov = ex.submit(gov_client.get_route_ddu_data, r)
        f_sr = ex.submit(sr_client.find_route, r, refresh_sr)
        f_local = ex.submit(_find_local_route_folders, r)

        signs = f_presbc.result()
        gov_data = f_gov.result()
        sr_packs = f_sr.result()
        local_folders = f_local.result()

    return {
        "route": r,
        "presbc_signs": signs,
        "gov_data": gov_data,
        "stopreporter_packs": sr_packs,
        "local_folders": local_folders,
    }


def _normalize_routes(req: BuildRequest) -> list[str]:
    raw_list: list[str] = []
    if req.routes:
        raw_list.extend(req.routes)
    if req.route:
        raw_list.extend(req.route.replace(",", " ").split())
    seen: set[str] = set()
    out: list[str] = []
    for item in raw_list:
        r = str(item).strip().upper()
        if r and r not in seen:
            seen.add(r)
            out.append(r)
    return out


@app.post("/api/build")
def build_route(req: BuildRequest) -> dict[str, Any]:
    routes = _normalize_routes(req)
    if not routes:
        raise HTTPException(status_code=400, detail="At least one route is required")

    map_name = req.map_name.strip() or "ProjectHK"
    is_multi = len(routes) > 1
    out_root = Path(req.output_dir or DEFAULT_OUTPUT_DIR) / (map_name if is_multi else routes[0])
    out_root.mkdir(parents=True, exist_ok=True)

    gps_modes = [m for m in req.modes if m.upper() in ("6WGPS", "8WGPS")]
    want_cf = any(m.upper() == "6WCF" for m in req.modes)

    gx_root = out_root / "Vehicles" / "GX7767Electronics"
    gps_root = gx_root / "GX7767_GPSHoilun"
    cf_root = gx_root / "GX7767_Hoilun"

    overrides = {k.strip().upper(): v for k, v in (req.route_overrides or {}).items()}
    gps_hof_entries: list[dict[str, Any]] = []
    cf_hof_entries: list[dict[str, Any]] = []
    per_route_steps: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []

    for route in routes:
        ov = overrides.get(route, {})
        r_steps: dict[str, Any] = {}
        r_selected_signs = ov.get("selected_sign_codes", req.selected_sign_codes if not is_multi else None)
        r_local_folder = ov.get("local_route_folder", req.local_route_folder if not is_multi else None)
        r_local_cf = ov.get("local_cf_folder", req.local_cf_folder if not is_multi else None)
        r_drive_id = ov.get("drive_file_id", req.drive_file_id if not is_multi else None)
        r_cf_drive_id = ov.get("cf_drive_file_id", req.cf_drive_file_id if not is_multi else None)

        # 1. HK Gov Data (DDU destinations, fares, section fares, stops)
        gov_data = gov_client.get_route_ddu_data(route)
        r_steps["gov_data"] = {
            "outbound_dest": gov_data["outbound"]["dest_tc"] or gov_data["outbound"]["dest_en"],
            "inbound_dest": gov_data["inbound"]["dest_tc"] or gov_data["inbound"]["dest_en"],
            "outbound_sections": gov_data["outbound"]["sections"],
            "inbound_sections": gov_data["inbound"]["sections"],
            "outbound_stop_count": len(gov_data["outbound"]["stops"]),
            "inbound_stop_count": len(gov_data["inbound"]["stops"]),
        }

        # 2. Presbc 電牌 & [addterminus]
        presbc_hof_blocks: dict[str, list[str]] = {}
        if req.download_presbc:
            presbc_res = presbc_client.download_route_displays(
                route=route,
                output_dir=out_root,
                selected_codes=r_selected_signs,
            )
            presbc_hof_blocks = presbc_res.get("hof_blocks", {})
            r_steps["presbc"] = {
                "sign_count": presbc_res["sign_count"],
                "extracted_count": presbc_res["extracted_count"],
                "hof_variants": list(presbc_hof_blocks.keys()),
                "errors": presbc_res["errors"],
            }

        locals_found = _find_local_route_folders(route)
        dl_gps_dir = (out_root / "_downloads" / route / "gps") if is_multi else (out_root / "_downloaded_gps")
        dl_cf_dir = (out_root / "_downloads" / route / "cf") if is_multi else (out_root / "_downloaded_cf")

        # ==================== A. GPS PIPELINE (6W GPS / 8W GPS / DPIP V2.1) ====================
        gps_sections = None
        gps_folder: Path | None = None
        gps_search_root: Path | None = None
        gps_source_used = "gov_only"

        if gps_modes or req.generate_dpip or req.generate_ddu_zh:
            if req.stopreporter_source in ("auto", "local"):
                if r_local_folder and Path(r_local_folder).exists():
                    root_p = Path(r_local_folder)
                    sub = find_best_pack_subfolder(root_p, route, "GPS")
                    if sub is not None:
                        gps_folder = sub
                        gps_search_root = root_p
                        gps_source_used = "local_gps"
                if gps_folder is None and req.stopreporter_source == "auto":
                    for lf in locals_found:
                        if lf["pack_type"] == "GPS":
                            gps_folder = Path(lf["path"])
                            gps_search_root = gps_folder.parent
                            gps_source_used = "local_gps"
                            break

            if gps_folder is None and req.stopreporter_source in ("auto", "drive"):
                fid = r_drive_id
                if not fid:
                    gps_packs = sr_client.find_route_by_type(route, "GPS")
                    if gps_packs:
                        fid = gps_packs[0]["drive_id"]
                if fid:
                    dl_res = sr_client.download_drive_pack(fid, dl_gps_dir)
                    r_steps["gps_download"] = dl_res
                    if dl_res.get("ok"):
                        sub = find_best_pack_subfolder(dl_gps_dir, route, "GPS")
                        if sub is not None:
                            gps_folder = sub
                            gps_search_root = dl_gps_dir
                            gps_source_used = "drive_gps"

            if gps_folder is not None:
                gps_sections = parse_gps_route(route, gps_folder, out_root / f"merged_{route}.txt")

            if gps_sections is None or (not gps_sections.get("Y") and not gps_sections.get("Z")):
                gps_sections = build_stops_from_gov(route, gov_data)
                gps_source_used = "gov_only"

            r_steps["gps_source"] = {
                "source": gps_source_used,
                "folder": str(gps_folder) if gps_folder else None,
                "stops_Y": len(gps_sections.get("Y", [])),
                "stops_Z": len(gps_sections.get("Z", [])),
            }

            # Run GPS Sound FIRST so measured Engsec/Pthsec update gps_sections before HOF generation!
            if req.generate_sound and gps_modes:
                r_steps["gps_sound"] = sound_gen.generate_for_route(
                    sections=gps_sections,
                    route_folder=gps_folder,
                    output_sound_dir=gps_root / "sound",
                    mode="GPS",
                    extra_roots=[gps_search_root] if gps_search_root else None,
                )

            if req.generate_mon and gps_modes:
                want_6w = any(m.upper() == "6WGPS" for m in gps_modes)
                want_8w = any(m.upper() == "8WGPS" for m in gps_modes)
                r_steps["gps_mon"] = mon_gen.generate_for_route(
                    sections=gps_sections,
                    out_dir_6w=(gps_root / "6mon") if want_6w else None,
                    out_dir_8w=(gps_root / "mon") if want_8w else None,
                    is_cf=False,
                    extra_dir_6w=(cf_root / "mon") if (want_6w and not want_cf) else None,
                )

            if req.generate_dpip and gps_modes:
                r_steps["dpip_v21"] = dpip_gen.generate_for_route(
                    route=route,
                    sections=gps_sections,
                    gov_data=gov_data,
                    dpip_root=gps_root / "DPIP_data_Microsoft_JhengHei",
                )

            if req.generate_ddu_zh:
                ddu_items: list[tuple[str, str]] = []
                for sec_key, bound_key in (("Y", "outbound"), ("Z", "inbound")):
                    stops = gps_sections.get(sec_key, [])
                    if not stops:
                        continue
                    welcome_ident = stops[0].clean_welcome_key()
                    zh_dest = gov_data.get(bound_key, {}).get("dest_tc") or stops[-1].display_chinese()
                    if zh_dest:
                        ddu_items.append((welcome_ident, zh_dest))
                r_steps["ddu_chinese"] = generate_ddu_destinations(
                    gx_root / "GX7767_DDUDestination", ddu_items
                )

            if gps_modes:
                gps_hof_entries.append({
                    "route": route,
                    "sections": gps_sections,
                    "gov_data": gov_data,
                    "presbc_hof_blocks": presbc_hof_blocks,
                })

        # ==================== B. CF CARD PIPELINE (6W CF ONLY, 舊版 REQUIRED) ====================
        if want_cf:
            cf_folder: Path | None = None
            cf_search_root: Path | None = None
            cf_source_used: str | None = None

            if r_local_cf and Path(r_local_cf).exists():
                root_p = Path(r_local_cf)
                sub = find_best_pack_subfolder(root_p, route, "CF")
                if sub is not None:
                    cf_folder = sub
                    cf_search_root = root_p
                    cf_source_used = "local_cf"

            if cf_folder is None and r_local_folder and Path(r_local_folder).exists():
                root_p = Path(r_local_folder)
                sub = find_best_pack_subfolder(root_p, route, "CF")
                if sub is not None:
                    cf_folder = sub
                    cf_search_root = root_p
                    cf_source_used = "local_cf"

            if cf_folder is None and req.stopreporter_source in ("auto", "local"):
                for lf in locals_found:
                    if lf["pack_type"] == "CF":
                        cf_folder = Path(lf["path"])
                        cf_search_root = cf_folder.parent
                        cf_source_used = "local_cf"
                        break

            if cf_folder is None and req.stopreporter_source in ("auto", "drive"):
                cf_fid = r_cf_drive_id
                if not cf_fid:
                    cf_packs = sr_client.find_route_by_type(route, "CF")
                    if cf_packs:
                        cf_fid = cf_packs[0]["drive_id"]
                if cf_fid:
                    dl_res = sr_client.download_drive_pack(cf_fid, dl_cf_dir)
                    r_steps["cf_download"] = dl_res
                    if dl_res.get("ok"):
                        sub = find_best_pack_subfolder(dl_cf_dir, route, "CF")
                        if sub is not None:
                            cf_folder = sub
                            cf_search_root = dl_cf_dir
                            cf_source_used = "drive_cf"

            if cf_folder is None:
                warnings.append(
                    f"[{route}] 沒有舊版（CF卡）報站資料，CF卡只有舊版6字，已略過此路線的 6W CF 生成（不會以新版 GPS 假冒 CF 卡）。"
                )
                r_steps["cf_source"] = {"source": None, "skipped": True}
            else:
                cf_sections = parse_cf_route(route, cf_folder)
                r_steps["cf_source"] = {
                    "source": cf_source_used,
                    "folder": str(cf_folder),
                    "stops_Y": len(cf_sections.get("Y", [])),
                    "stops_Z": len(cf_sections.get("Z", [])),
                }
                if req.generate_mon:
                    r_steps["cf_mon"] = mon_gen.generate_for_route(
                        sections=cf_sections,
                        out_dir_6w=cf_root / "mon",
                        out_dir_8w=None,
                        is_cf=True,
                    )
                if req.generate_sound:
                    r_steps["cf_sound"] = sound_gen.generate_for_route(
                        sections=cf_sections,
                        route_folder=cf_folder,
                        output_sound_dir=cf_root / "sound",
                        mode="CF",
                        extra_roots=[cf_search_root] if cf_search_root else None,
                    )
                cf_hof_entries.append({
                    "route": route,
                    "sections": cf_sections,
                    "gov_data": gov_data,
                    "presbc_hof_blocks": presbc_hof_blocks,
                })

        per_route_steps[route] = r_steps

    # ==================== C. COMBINED HOF GENERATION (ALL ROUTES IN ONE PACK) ====================
    hof_written: dict[str, str] = {}
    if req.generate_hof:
        if gps_modes and gps_hof_entries:
            hof_written.update(
                write_hofs_for_routes(
                    output_dir=out_root,
                    map_name=map_name,
                    modes=gps_modes,
                    route_entries=gps_hof_entries,
                )
            )
        if want_cf and cf_hof_entries:
            hof_written.update(
                write_hofs_for_routes(
                    output_dir=out_root,
                    map_name=map_name,
                    modes=["6WCF"],
                    route_entries=cf_hof_entries,
                )
            )

    if not is_multi:
        single_steps = per_route_steps[routes[0]]
        if hof_written:
            single_steps["hof"] = hof_written
        return {
            "route": routes[0],
            "routes": routes,
            "output_root": str(out_root),
            "steps": single_steps,
            "warnings": warnings,
        }

    return {
        "route": ",".join(routes),
        "routes": routes,
        "route_count": len(routes),
        "output_root": str(out_root),
        "hof": hof_written,
        "per_route": per_route_steps,
        "warnings": warnings,
    }


def main() -> None:
    port = int(os.environ.get("OMSI_BUILDER_PORT", "8765"))
    url = f"http://127.0.0.1:{port}"
    threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    print(f"OMSI 2 StopReporter Builder running at {url}")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")


if __name__ == "__main__":
    main()
