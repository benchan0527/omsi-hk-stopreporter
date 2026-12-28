"""Fetch KMB/LWB LED destination displays (電牌) and [addterminus] HOF blocks
from https://display-collection.presbc.com/.
"""
from __future__ import annotations

import io
import json
import os
import time
import zipfile
from pathlib import Path
from typing import Any

import requests

CATALOG_URL = "https://display-collection.presbc.com/api/catalog"
CACHE_TTL_SEC = 3600 * 6


class PresbcClient:
    def __init__(self, cache_dir: Path):
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.catalog_path = self.cache_dir / "presbc_catalog.json"
        self._catalog: dict[str, Any] | None = None

    def get_catalog(self, force_refresh: bool = False) -> dict[str, Any]:
        if self._catalog is not None and not force_refresh:
            return self._catalog
        if not force_refresh and self.catalog_path.exists():
            age = time.time() - self.catalog_path.stat().st_mtime
            if age < CACHE_TTL_SEC:
                self._catalog = json.loads(self.catalog_path.read_text(encoding="utf-8"))
                return self._catalog
        resp = requests.get(CATALOG_URL, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        self.catalog_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self._catalog = data
        return data

    def list_routes(self) -> list[dict[str, Any]]:
        cat = self.get_catalog()
        by_route: dict[str, list[dict[str, Any]]] = {}
        for s in cat.get("signs", []):
            r = str(s.get("r", "")).strip()
            if not r:
                continue
            by_route.setdefault(r, []).append(s)
        result = []
        for route, signs in sorted(by_route.items()):
            result.append({
                "route": route,
                "sign_count": len(signs),
                "signs": [
                    {
                        "code": s.get("c", ""),
                        "dir": s.get("d", ""),
                        "dest_en": s.get("m", ""),
                        "dest_zh": s.get("a", ""),
                        "pack_key": s.get("k", ""),
                        "size": s.get("s", 0),
                    }
                    for s in signs
                ],
            })
        return result

    def find_signs(self, route: str) -> list[dict[str, Any]]:
        target = route.strip().upper()
        cat = self.get_catalog()
        packs_base = cat.get("packsBase", "https://display-files.presbc.com/").rstrip("/") + "/"
        matches = []
        for s in cat.get("signs", []):
            if str(s.get("r", "")).strip().upper() == target:
                matches.append({
                    "code": s.get("c", ""),
                    "route": s.get("r", ""),
                    "dir": s.get("d", ""),
                    "dest_en": s.get("m", ""),
                    "dest_zh": s.get("a", ""),
                    "pack_url": packs_base + s.get("k", "").lstrip("/"),
                    "size": s.get("s", 0),
                })
        return matches

    def download_route_displays(
        self,
        route: str,
        output_dir: Path,
        selected_codes: list[str] | None = None,
    ) -> dict[str, Any]:
        """Download all display packs for `route`, extract display images into
        `output_dir` (preserving Vehicles/Anzeigen/... structure), and collect
        [addterminus] HOF blocks per HOF variant.
        """
        signs = self.find_signs(route)
        if selected_codes:
            wanted = {c.upper() for c in selected_codes}
            signs = [s for s in signs if s["code"].upper() in wanted]

        output_dir.mkdir(parents=True, exist_ok=True)
        extracted_files: list[str] = []
        hof_blocks: dict[str, list[str]] = {}
        errors: list[str] = []

        for sign in signs:
            url = sign["pack_url"]
            try:
                resp = requests.get(url, timeout=45)
                resp.raise_for_status()
                with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
                    links_map: list[tuple[str, str]] = []
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        name = info.filename
                        if name == "__links__.txt":
                            raw = zf.read(info).decode("utf-8", errors="replace")
                            for line in raw.splitlines():
                                if "\t" in line:
                                    dst, src = line.split("\t", 1)
                                    links_map.append((dst.strip(), src.strip()))
                            continue
                        if name.startswith("__hof__/"):
                            hof_name = name[len("__hof__/"):]
                            text = zf.read(info).decode("utf-8", errors="replace")
                            blocks = _extract_terminus_blocks(text)
                            hof_blocks.setdefault(hof_name, []).extend(blocks)
                            continue
                        # Regular display file
                        dest_path = output_dir / Path(name)
                        dest_path.parent.mkdir(parents=True, exist_ok=True)
                        dest_path.write_bytes(zf.read(info))
                        extracted_files.append(name)

                    # Materialize deduplicated links
                    for dst_rel, src_rel in links_map:
                        src_path = output_dir / Path(src_rel)
                        dst_path = output_dir / Path(dst_rel)
                        if src_path.exists():
                            dst_path.parent.mkdir(parents=True, exist_ok=True)
                            dst_path.write_bytes(src_path.read_bytes())
                            extracted_files.append(dst_rel)
            except Exception as exc:
                errors.append(f"{sign['code']}: {exc}")

        return {
            "route": route.upper(),
            "sign_count": len(signs),
            "signs": signs,
            "extracted_count": len(extracted_files),
            "extracted_sample": extracted_files[:25],
            "hof_blocks": hof_blocks,
            "errors": errors,
        }


def _extract_terminus_blocks(text: str) -> list[str]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[str] = []
    i = 0
    while i < len(lines):
        if lines[i].strip() == "[addterminus]":
            block = "\n".join(lines[i : i + 10])
            blocks.append(block)
            i += 10
        else:
            i += 1
    return blocks
