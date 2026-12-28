"""Fetch Hong Kong Government bus route, stop, and section-fare data for DDU.

Sources:
1. KMB / LWB Open Data API (https://data.etabus.gov.hk/v1/transport/kmb/)
   - Fast JSON endpoints for route list, route-stops, and stop names (EN + TC).
2. Transport Department Routes & Fares XML (https://static.data.gov.hk/td/routes-fares-xml/)
   - ROUTE_BUS.xml, RSTOP_BUS.xml, FARE_BUS.xml for official full fares & section fares.
"""
from __future__ import annotations

import json
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import requests

KMB_BASE = "https://data.etabus.gov.hk/v1/transport/kmb"
TD_BASE = "https://static.data.gov.hk/td/routes-fares-xml"
CACHE_TTL_SEC = 3600 * 24


class HKGovDataClient:
    def __init__(self, cache_dir: Path):
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._kmb_routes: list[dict[str, Any]] | None = None
        self._kmb_stops: dict[str, dict[str, Any]] | None = None
        self._td_routes: dict[str, list[dict[str, Any]]] | None = None
        self._td_fares: dict[tuple[str, str], list[dict[str, Any]]] | None = None
        self._td_rstops: dict[tuple[str, str], list[dict[str, Any]]] | None = None

    def _fetch_cached_json(self, name: str, url: str, force: bool = False) -> Any:
        p = self.cache_dir / name
        if not force and p.exists() and (time.time() - p.stat().st_mtime) < CACHE_TTL_SEC:
            return json.loads(p.read_text(encoding="utf-8"))
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data

    def _fetch_cached_xml(self, name: str, url: str, force: bool = False) -> Path:
        p = self.cache_dir / name
        if not force and p.exists() and (time.time() - p.stat().st_mtime) < CACHE_TTL_SEC:
            return p
        resp = requests.get(url, timeout=60)
        resp.raise_for_status()
        p.write_bytes(resp.content)
        return p

    # --- KMB/LWB API ---
    def get_kmb_routes(self) -> list[dict[str, Any]]:
        if self._kmb_routes is None:
            raw = self._fetch_cached_json("kmb_routes.json", f"{KMB_BASE}/route/")
            self._kmb_routes = raw.get("data", [])
        return self._kmb_routes

    def get_kmb_stops_map(self) -> dict[str, dict[str, Any]]:
        if self._kmb_stops is None:
            raw = self._fetch_cached_json("kmb_stops.json", f"{KMB_BASE}/stop")
            self._kmb_stops = {s["stop"]: s for s in raw.get("data", [])}
        return self._kmb_stops

    def get_kmb_route_stops(self, route: str, direction: str, service_type: str = "1") -> list[dict[str, Any]]:
        url = f"{KMB_BASE}/route-stop/{route.upper()}/{direction}/{service_type}"
        resp = requests.get(url, timeout=20)
        if resp.status_code != 200:
            return []
        rows = resp.json().get("data", [])
        stops_map = self.get_kmb_stops_map()
        out = []
        for row in rows:
            sid = row.get("stop", "")
            info = stops_map.get(sid, {})
            out.append({
                "seq": int(row.get("seq", 0)),
                "stop_id": sid,
                "name_en": info.get("name_en", ""),
                "name_tc": info.get("name_tc", ""),
                "lat": info.get("lat", ""),
                "long": info.get("long", ""),
            })
        return out

    # --- Transport Department XML (official fares & section fares) ---
    def _ensure_td_loaded(self) -> None:
        if self._td_routes is not None:
            return
        route_xml = self._fetch_cached_xml("TD_ROUTE_BUS.xml", f"{TD_BASE}/ROUTE_BUS.xml")
        fare_xml = self._fetch_cached_xml("TD_FARE_BUS.xml", f"{TD_BASE}/FARE_BUS.xml")

        routes_by_name: dict[str, list[dict[str, Any]]] = {}
        for _, elem in ET.iterparse(route_xml, events=("end",)):
            if elem.tag == "ROUTE":
                rname = (elem.findtext("ROUTE_NAMEE") or "").strip().upper()
                if rname:
                    routes_by_name.setdefault(rname, []).append({
                        "route_id": (elem.findtext("ROUTE_ID") or "").strip(),
                        "company": (elem.findtext("COMPANY_CODE") or "").strip(),
                        "route_name": rname,
                        "service_mode": (elem.findtext("SERVICE_MODE") or "").strip(),
                        "special_type": (elem.findtext("SPECIAL_TYPE") or "").strip(),
                        "orig_en": (elem.findtext("LOC_START_NAMEE") or "").strip(),
                        "orig_tc": (elem.findtext("LOC_START_NAMEC") or "").strip(),
                        "dest_en": (elem.findtext("LOC_END_NAMEE") or "").strip(),
                        "dest_tc": (elem.findtext("LOC_END_NAMEC") or "").strip(),
                        "full_fare": (elem.findtext("FULL_FARE") or "").strip(),
                    })
                elem.clear()
        self._td_routes = routes_by_name

        # Parse FARE_BUS.xml -> keyed by (route_id, route_seq)
        # In TD FARE_BUS.xml: ON_SEQ is the boarding stop seq, OFF_SEQ is alighting stop seq, PRICE is fare
        fares_by_key: dict[tuple[str, str], dict[int, float]] = {}
        for _, elem in ET.iterparse(fare_xml, events=("end",)):
            if elem.tag == "FARE":
                rid = (elem.findtext("ROUTE_ID") or "").strip()
                rseq = (elem.findtext("ROUTE_SEQ") or "").strip()
                on_seq_s = (elem.findtext("ON_SEQ") or "").strip()
                price_s = (elem.findtext("PRICE") or "").strip()
                if rid and rseq and on_seq_s.isdigit():
                    try:
                        price = float(price_s)
                        on_seq = int(on_seq_s)
                        key = (rid, rseq)
                        bucket = fares_by_key.setdefault(key, {})
                        # Highest price from boarding stop ON_SEQ = section fare to terminus
                        if on_seq not in bucket or price > bucket[on_seq]:
                            bucket[on_seq] = price
                    except ValueError:
                        pass
                elem.clear()

        # Convert per-boarding-stop prices into distinct section fare transitions
        sections_by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for key, seq_prices in fares_by_key.items():
            sections: list[dict[str, Any]] = []
            prev_price: float | None = None
            for seq in sorted(seq_prices.keys()):
                p = round(seq_prices[seq], 1)
                if prev_price is None or abs(p - prev_price) > 0.01:
                    sections.append({"start_seq": seq, "fare": p})
                    prev_price = p
            sections_by_key[key] = sections
        self._td_fares = sections_by_key

    def get_route_ddu_data(self, route: str, company_prefer: str = "KMB") -> dict[str, Any]:
        """Return comprehensive HK Gov data for `route`:
        - outbound & inbound destinations (EN + TC)
        - stop lists (from KMB API when available)
        - full fares & section fares (from TD XML)
        """
        r = route.strip().upper()
        kmb_matches = [
            x for x in self.get_kmb_routes()
            if x.get("route", "").upper() == r and str(x.get("service_type", "1")) == "1"
        ]
        outbound_meta = next((x for x in kmb_matches if x.get("bound") == "O"), None)
        inbound_meta = next((x for x in kmb_matches if x.get("bound") == "I"), None)

        outbound_stops = self.get_kmb_route_stops(r, "outbound", "1") if outbound_meta else []
        inbound_stops = self.get_kmb_route_stops(r, "inbound", "1") if inbound_meta else []

        td_info: dict[str, Any] | None = None
        td_sections_out: list[dict[str, Any]] = []
        td_sections_in: list[dict[str, Any]] = []
        td_error: str | None = None

        try:
            self._ensure_td_loaded()
            candidates = (self._td_routes or {}).get(r, [])
            if candidates:
                # Prefer matching company & normal service (special_type == '0')
                candidates_sorted = sorted(
                    candidates,
                    key=lambda x: (
                        0 if company_prefer in x.get("company", "") else 1,
                        0 if x.get("special_type") == "0" else 1,
                    ),
                )
                td_info = candidates_sorted[0]
                rid = td_info["route_id"]
                td_sections_out = (self._td_fares or {}).get((rid, "1"), [])
                td_sections_in = (self._td_fares or {}).get((rid, "2"), [])
        except Exception as exc:
            td_error = str(exc)

        # Fallback fares if TD didn't return section breakdown
        if not td_sections_out and td_info and td_info.get("full_fare"):
            try:
                td_sections_out = [{"start_seq": 1, "fare": round(float(td_info["full_fare"]), 1)}]
            except ValueError:
                pass
        if not td_sections_in and td_sections_out:
            # Circular routes only have route_seq=1 in TD; mirror for DDU
            td_sections_in = list(td_sections_out)

        dest_out_en = (outbound_meta or {}).get("dest_en") or (td_info or {}).get("dest_en", "")
        dest_out_tc = (outbound_meta or {}).get("dest_tc") or (td_info or {}).get("dest_tc", "")
        dest_in_en = (inbound_meta or {}).get("dest_en") or (td_info or {}).get("orig_en", "")
        dest_in_tc = (inbound_meta or {}).get("dest_tc") or (td_info or {}).get("orig_tc", "")

        return {
            "route": r,
            "company": (td_info or {}).get("company", "KMB" if kmb_matches else ""),
            "is_circular": inbound_meta is None and outbound_meta is not None,
            "outbound": {
                "orig_en": (outbound_meta or {}).get("orig_en", (td_info or {}).get("orig_en", "")),
                "orig_tc": (outbound_meta or {}).get("orig_tc", (td_info or {}).get("orig_tc", "")),
                "dest_en": dest_out_en,
                "dest_tc": dest_out_tc,
                "stops": outbound_stops,
                "sections": td_sections_out,
                "full_fare": td_sections_out[0]["fare"] if td_sections_out else 0.0,
            },
            "inbound": {
                "orig_en": (inbound_meta or {}).get("orig_en", (td_info or {}).get("dest_en", "")),
                "orig_tc": (inbound_meta or {}).get("orig_tc", (td_info or {}).get("dest_tc", "")),
                "dest_en": dest_in_en,
                "dest_tc": dest_in_tc,
                "stops": inbound_stops,
                "sections": td_sections_in,
                "full_fare": td_sections_in[0]["fare"] if td_sections_in else 0.0,
            },
            "td_error": td_error,
        }
