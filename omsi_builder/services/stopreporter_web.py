"""Scrape and download route stop-reporter packages (CF 舊版 / GPS 新版) from
https://sites.google.com/view/stopreporter2003/路線列表.
"""
from __future__ import annotations

import html
import io
import json
import re
import time
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

SITE_BASE = "https://sites.google.com/view/stopreporter2003/路線列表"
CATEGORIES = [
    ("九巴九龍區路線", "KMB Kowloon"),
    ("九巴新界區路線", "KMB NT"),
    ("九巴過海路線", "KMB Cross-Harbour"),
    ("九巴馬場及通宵路線", "KMB Racecourse & Night"),
    ("龍運路線", "LWB"),
    ("城巴港島路線", "CTB HK Island"),
    ("城巴九龍及新界路線", "CTB KLN & NT"),
    ("城巴過海路線", "CTB Cross-Harbour"),
    ("城巴機場及口岸路線", "CTB Airport & Port"),
    ("城巴通宵及特別路線", "CTB Night & Special"),
    ("港鐵巴士路線", "MTR Bus"),
]
CACHE_TTL_SEC = 3600 * 12


def classify_pack_type(label: str, category: str = "") -> str:
    """Classify a stopreporter2003 link as 'CF' (舊版 CF card) or 'GPS' (新版)."""
    combined = f"{label} {category}".upper()
    if "舊版" in combined or "CF" in combined or "OLD" in combined:
        return "CF"
    return "GPS"


class StopReporterWebClient:
    def __init__(self, cache_dir: Path):
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.cache_dir / "stopreporter2003_index.json"
        self._index: dict[str, list[dict[str, Any]]] | None = None

    def get_index(self, force_refresh: bool = False) -> dict[str, list[dict[str, Any]]]:
        if self._index is not None and not force_refresh:
            return self._index
        if not force_refresh and self.index_path.exists():
            if (time.time() - self.index_path.stat().st_mtime) < CACHE_TTL_SEC:
                data = json.loads(self.index_path.read_text(encoding="utf-8"))
                # Ensure pack_type exists even for older cached index files
                for items in data.values():
                    for item in items:
                        if "pack_type" not in item:
                            item["pack_type"] = classify_pack_type(item.get("label", ""), item.get("category", ""))
                self._index = data
                return self._index

        index: dict[str, list[dict[str, Any]]] = {}
        for cat_zh, _cat_en in CATEGORIES:
            url = f"{SITE_BASE}/{quote(cat_zh)}"
            try:
                resp = requests.get(url, timeout=25)
                if resp.status_code != 200:
                    continue
                entries = _parse_google_sites_route_table(resp.text, cat_zh)
                for item in entries:
                    key = item["route"].upper()
                    index.setdefault(key, []).append(item)
            except Exception:
                continue

        self.index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
        self._index = index
        return index

    def find_route(self, route: str, force_refresh: bool = False) -> list[dict[str, Any]]:
        idx = self.get_index(force_refresh=force_refresh)
        return idx.get(route.strip().upper(), [])

    def find_route_by_type(self, route: str, pack_type: str, force_refresh: bool = False) -> list[dict[str, Any]]:
        """Return only packs matching `pack_type` ('GPS' or 'CF')."""
        wanted = pack_type.strip().upper()
        return [
            p for p in self.find_route(route, force_refresh=force_refresh)
            if p.get("pack_type", classify_pack_type(p.get("label", ""), p.get("category", ""))).upper() == wanted
        ]

    def download_drive_pack(self, file_id: str, dest_dir: Path) -> dict[str, Any]:
        """Download a public Google Drive archive (ZIP) and extract into `dest_dir`."""
        dest_dir.mkdir(parents=True, exist_ok=True)
        session = requests.Session()
        base_url = "https://drive.google.com/uc?export=download"
        resp = session.get(base_url, params={"id": file_id}, timeout=60)
        resp.raise_for_status()

        if "text/html" in resp.headers.get("Content-Type", ""):
            m = re.search(r'name="confirm"\s+value="([^"]+)"', resp.text)
            u = re.search(r'name="uuid"\s+value="([^"]+)"', resp.text)
            if m:
                params = {"id": file_id, "export": "download", "confirm": m.group(1)}
                if u:
                    params["uuid"] = u.group(1)
                resp = session.get("https://drive.usercontent.google.com/download", params=params, timeout=120)
                resp.raise_for_status()

        raw = resp.content
        if raw[:2] == b"PK":
            extracted = []
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    fname = info.filename
                    if not (info.flag_bits & 0x800):
                        try:
                            fname = fname.encode("cp437").decode("cp950")
                        except Exception:
                            pass
                    out_p = dest_dir / Path(fname)
                    out_p.parent.mkdir(parents=True, exist_ok=True)
                    out_p.write_bytes(zf.read(info))
                    extracted.append(fname)
            return {"ok": True, "format": "zip", "files": extracted}

        arch_path = dest_dir / f"{file_id}.archive"
        arch_path.write_bytes(raw)
        return {"ok": False, "format": "unknown", "saved_path": str(arch_path), "size": len(raw)}


def _parse_google_sites_route_table(page_html: str, category: str) -> list[dict[str, Any]]:
    unescaped = html.unescape(html.unescape(page_html))
    results: list[dict[str, Any]] = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", unescaped, flags=re.IGNORECASE | re.DOTALL):
        drive_links = re.findall(
            r'href="(https://drive\.google\.com/file/d/([A-Za-z0-9_-]+)/[^"]*)"[^>]*>(.*?)</a>',
            row,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if not drive_links:
            continue
        cells = [
            re.sub(r"<[^>]+>", " ", c).strip()
            for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, flags=re.IGNORECASE | re.DOTALL)
        ]
        route_token = ""
        for cell in cells[:3]:
            m = re.search(r"\b([A-Z]{0,2}\d{1,3}[A-Z]{0,2})\b", cell.upper())
            if m:
                route_token = m.group(1)
                break
        if not route_token:
            continue
        desc = " / ".join(c for c in cells[1:3] if c and "報站" not in c)
        for url, fid, label_html in drive_links:
            label = re.sub(r"<[^>]+>", "", label_html).strip() or "報站"
            results.append({
                "route": route_token,
                "category": category,
                "description": desc[:120],
                "label": label,
                "pack_type": classify_pack_type(label, category),
                "drive_id": fid,
                "url": url,
            })
    return results
