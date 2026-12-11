"""Geospatial raw-material sourcing integration (Nominatim, Overpass API, OSRM).

Strictly separated from the Pickup Desk challenge (data/pickups.json), the
OR-Tools recovery optimizer, uploaded Excel scenarios, and warehouse CSV files.
Every mapped OpenStreetMap business is tagged verification_status="unverified_osm"
with unknown stock, price, MOQ, capacity, and delivery availability.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
import math
import re
import threading
import time
from typing import Any, Callable, Literal
import urllib.error
import urllib.parse
import urllib.request

NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OSRM_ROUTE_BASE_URL = "https://router.project-osrm.org/route/v1/driving"

USER_AGENT = "SupplyChain-AI-ControlTower/1.0 (https://github.com/supplychain-ai; local-control-tower)"
DEFAULT_TIMEOUT_SECONDS = 12.0
DEFAULT_CACHE_TTL_SECONDS = 600.0
NOMINATIM_MIN_INTERVAL_SECONDS = 1.0
MAX_RADIUS_KM = 50.0
MAX_RESULTS_LIMIT = 100

MaterialFilter = Literal[
    "all_warehouses",
    "cement",
    "wheat",
    "rice",
    "steel",
    "aggregates",
]

ALLOWED_MATERIALS: tuple[str, ...] = (
    "all_warehouses",
    "cement",
    "wheat",
    "rice",
    "steel",
    "aggregates",
)

OSM_DATA_DISCLAIMER = (
    "Mapped OpenStreetMap features only (verification_status='unverified_osm'). "
    "Mapped categories or name matches do NOT confirm stock, price, MOQ, bulk capacity, "
    "or delivery availability."
)

OSRM_ROUTE_DISCLAIMER = (
    "Estimated driving distance and duration via OSRM / OpenStreetMap road network; "
    "live traffic and temporary road closures are not included."
)


class SourcingError(Exception):
    """Base error for raw material sourcing operations."""

    status_code: int = 400


class SourcingValidationError(SourcingError):
    status_code = 400


class SourcingRateLimitError(SourcingError):
    status_code = 429


class SourcingUpstreamTimeoutError(SourcingError):
    status_code = 504


class SourcingUpstreamError(SourcingError):
    status_code = 502


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_coordinates(lat: Any, lon: Any, label: str = "coordinates") -> tuple[float, float]:
    """Validate finite geographic latitude and longitude."""
    if isinstance(lat, bool) or isinstance(lon, bool):
        raise SourcingValidationError(f"Invalid boolean value for {label}.")
    try:
        lat_f = float(lat)
        lon_f = float(lon)
    except (TypeError, ValueError) as exc:
        raise SourcingValidationError(f"Invalid numeric {label}.") from exc
    if not (math.isfinite(lat_f) and math.isfinite(lon_f)):
        raise SourcingValidationError(f"{label} must be finite numbers.")
    if not (-90.0 <= lat_f <= 90.0):
        raise SourcingValidationError(f"Latitude out of range [-90, 90]: {lat_f}")
    if not (-180.0 <= lon_f <= 180.0):
        raise SourcingValidationError(f"Longitude out of range [-180, 180]: {lon_f}")
    return lat_f, lon_f


def validate_radius_and_limit(radius_km: Any, limit: Any) -> tuple[float, int]:
    """Validate bounded search radius (1..50 km) and Overpass limit (1..100)."""
    if isinstance(radius_km, bool) or isinstance(limit, bool):
        raise SourcingValidationError("radius_km and limit must be numeric.")
    try:
        r_km = float(radius_km)
        lim = int(limit)
    except (TypeError, ValueError) as exc:
        raise SourcingValidationError("Invalid radius_km or limit.") from exc
    if not math.isfinite(r_km) or r_km < 1.0 or r_km > MAX_RADIUS_KM:
        raise SourcingValidationError(f"radius_km must be between 1 and {MAX_RADIUS_KM}.")
    if lim < 1 or lim > MAX_RESULTS_LIMIT or lim != float(limit):
        raise SourcingValidationError(f"limit must be an integer between 1 and {MAX_RESULTS_LIMIT}.")
    return r_km, lim


def validate_material(material: Any) -> str:
    if not isinstance(material, str) or material not in ALLOWED_MATERIALS:
        allowed = ", ".join(ALLOWED_MATERIALS)
        raise SourcingValidationError(f"Invalid material '{material}'. Allowed: {allowed}.")
    return material


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute straight-line spherical distance in km between two WGS84 points."""
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a)), 2)


class _TTLCache:
    """Thread-safe in-memory TTL cache."""

    def __init__(self, ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS) -> None:
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._store: dict[str, tuple[float, Any]] = {}

    def get(self, key: str, now: float | None = None) -> Any | None:
        ts = time.monotonic() if now is None else now
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if ts >= expires_at:
                del self._store[key]
                return None
            return deepcopy(value)

    def set(self, key: str, value: Any, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else now
        with self._lock:
            self._store[key] = (ts + self.ttl_seconds, deepcopy(value))

    def clear(self) -> None:
        with self._lock:
            self._store.clear()


_CACHE = _TTLCache()
_NOMINATIM_LOCK = threading.Lock()
_LAST_NOMINATIM_TS: float = 0.0


def clear_sourcing_cache() -> None:
    """Reset in-memory geospatial caches and rate-limiter state (useful in tests)."""
    global _LAST_NOMINATIM_TS
    _CACHE.clear()
    with _NOMINATIM_LOCK:
        _LAST_NOMINATIM_TS = 0.0


def _enforce_nominatim_rate_limit(
    *,
    min_interval: float = NOMINATIM_MIN_INTERVAL_SECONDS,
    clock_fn: Callable[[], float] = time.monotonic,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> None:
    """Follow Nominatim usage policy: max 1 uncached request per second."""
    global _LAST_NOMINATIM_TS
    with _NOMINATIM_LOCK:
        now = clock_fn()
        elapsed = now - _LAST_NOMINATIM_TS
        if _LAST_NOMINATIM_TS > 0.0 and elapsed < min_interval:
            sleep_fn(min_interval - elapsed)
            now = clock_fn()
        _LAST_NOMINATIM_TS = now


def _http_get_json(
    url: str,
    *,
    allowed_prefix: str,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> Any:
    """Perform an HTTPS GET to a hardcoded upstream host and parse JSON safely."""
    if not url.startswith(allowed_prefix):
        raise SourcingValidationError("Blocked unexpected upstream URL.")
    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
    )
    return _execute_json_request(req, timeout=timeout)


def _http_post_form_json(
    url: str,
    *,
    form_data: dict[str, str],
    allowed_prefix: str,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> Any:
    """Perform an HTTPS POST form request to a hardcoded upstream host."""
    if not url.startswith(allowed_prefix):
        raise SourcingValidationError("Blocked unexpected upstream URL.")
    encoded = urllib.parse.urlencode(form_data).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=encoded,
        method="POST",
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
            "Accept": "application/json",
        },
    )
    return _execute_json_request(req, timeout=timeout)


def _execute_json_request(req: urllib.request.Request, *, timeout: float) -> Any:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise SourcingRateLimitError(
                "Upstream geospatial API rate limit reached (HTTP 429). Please retry shortly."
            ) from exc
        if exc.code == 504:
            raise SourcingUpstreamTimeoutError(
                "Upstream geospatial service timed out (HTTP 504)."
            ) from exc
        raise SourcingUpstreamError(
            f"Upstream geospatial service returned HTTP {exc.code}."
        ) from exc
    except (TimeoutError, urllib.error.URLError) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(exc, TimeoutError) or "timed out" in str(reason).lower():
            raise SourcingUpstreamTimeoutError("Upstream geospatial request timed out.") from exc
        raise SourcingUpstreamError("Could not reach upstream geospatial service.") from exc

    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SourcingUpstreamError("Upstream geospatial service returned invalid JSON.") from exc


def geocode_location(
    query: str,
    *,
    limit: int = 5,
    http_get: Callable[..., Any] | None = None,
    clock_fn: Callable[[], float] = time.monotonic,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Geocode a manual location string via Nominatim (no autocomplete allowed)."""
    if not isinstance(query, str):
        raise SourcingValidationError("query must be a string.")
    clean_query = query.strip()
    if len(clean_query) < 2 or len(clean_query) > 160:
        raise SourcingValidationError(
            "Location search query must be between 2 and 160 characters (autocomplete disabled)."
        )
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 10:
        raise SourcingValidationError("limit must be an integer between 1 and 10.")

    cache_key = f"nominatim:{clean_query.lower()}:{limit}"
    cached = _CACHE.get(cache_key)
    if cached is not None:
        cached["cached"] = True
        return cached

    _enforce_nominatim_rate_limit(clock_fn=clock_fn, sleep_fn=sleep_fn)

    params = urllib.parse.urlencode({
        "q": clean_query,
        "format": "jsonv2",
        "limit": str(limit),
        "addressdetails": "1",
    })
    url = f"{NOMINATIM_SEARCH_URL}?{params}"
    fetcher = http_get or _http_get_json
    raw = fetcher(url, allowed_prefix=NOMINATIM_SEARCH_URL, timeout=DEFAULT_TIMEOUT_SECONDS)

    if not isinstance(raw, list):
        raise SourcingUpstreamError("Unexpected response format from Nominatim geocoder.")

    results: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            lat, lon = validate_coordinates(item.get("lat"), item.get("lon"), "nominatim result")
        except SourcingValidationError:
            continue
        results.append({
            "display_name": str(item.get("display_name") or clean_query),
            "lat": lat,
            "lon": lon,
            "osm_type": str(item.get("osm_type") or "unknown"),
            "osm_id": str(item.get("osm_id") or ""),
            "place_type": str(item.get("type") or item.get("category") or "place"),
        })

    payload = {
        "query": clean_query,
        "count": len(results),
        "results": results,
        "cached": False,
        "queried_at": _utc_now_iso(),
        "source_attribution": "OpenStreetMap Nominatim Geocoder",
        "disclaimer": (
            "Nominatim manual geocoding only (cached; rate-limited to 1 req/sec per OSM policy)."
        ),
    }
    _CACHE.set(cache_key, payload)
    return payload


_MATERIAL_FILTERS: dict[str, dict[str, Any]] = {
    "all_warehouses": {
        "clauses": [
            '["building"="warehouse"]',
            '["industrial"="warehouse"]',
            '["man_made"="silo"]',
            '["shop"="wholesale"]',
            '["landuse"="industrial"]["name"~"warehouse|depot|godown",i]',
        ],
        "keywords": ("warehouse", "depot", "godown", "logistics", "wholesale"),
    },
    "cement": {
        "clauses": [
            '["shop"~"building_materials|hardware|trade"]',
            '["industrial"~"cement|building_materials"]',
            '["building"="warehouse"]["name"~"cement|building|construction|depot|godown",i]',
            '["name"~"cement|ambuja|ultratech|acc|shree|dalmia|birla",i]',
        ],
        "keywords": ("cement", "building", "hardware", "trade", "concrete"),
    },
    "wheat": {
        "clauses": [
            '["shop"~"agrarian|grain|farm|wholesale"]',
            '["craft"~"mill"]',
            '["man_made"~"silo|grain_elevator"]',
            '["building"="warehouse"]["name"~"wheat|grain|mandi|anaj|flour|godown",i]',
            '["name"~"wheat|grain|mandi|anaj|flour|atta",i]',
        ],
        "keywords": ("wheat", "grain", "mandi", "anaj", "flour", "agrarian", "silo"),
    },
    "rice": {
        "clauses": [
            '["shop"~"agrarian|grain|rice|wholesale"]',
            '["craft"~"mill"]',
            '["building"="warehouse"]["name"~"rice|paddy|chawal|basmati|mill|godown",i]',
            '["name"~"rice|paddy|chawal|basmati|rice mill",i]',
        ],
        "keywords": ("rice", "paddy", "chawal", "basmati", "mill", "agrarian"),
    },
    "steel": {
        "clauses": [
            '["shop"~"trade|hardware|metal"]',
            '["industrial"~"steel|metal|iron"]',
            '["building"="warehouse"]["name"~"steel|iron|tmt|rebar|metal|sariya|godown",i]',
            '["name"~"steel|iron|tmt|rebar|sariya|rolling mill",i]',
        ],
        "keywords": ("steel", "iron", "tmt", "rebar", "metal", "sariya"),
    },
    "aggregates": {
        "clauses": [
            '["landuse"~"quarry"]',
            '["industrial"~"quarry|aggregate|stone|sand|brick"]',
            '["shop"~"building_materials|trade"]',
            '["name"~"aggregate|crusher|gitti|sand|gravel|ballast|stone|quarry",i]',
        ],
        "keywords": ("aggregate", "crusher", "gitti", "sand", "gravel", "stone", "quarry"),
    },
}


def build_overpass_query(lat: float, lon: float, radius_km: float, material: str, limit: int) -> str:
    """Build a bounded Overpass QL query for mapped warehouses/suppliers around (lat, lon)."""
    radius_m = int(round(radius_km * 1000))
    spec = _MATERIAL_FILTERS[material]
    statements: list[str] = []
    for clause in spec["clauses"]:
        for elem_type in ("node", "way", "relation"):
            statements.append(f"  {elem_type}{clause}(around:{radius_m},{lat:.6f},{lon:.6f});")
    body = "\n".join(statements)
    return f"[out:json][timeout:15];\n(\n{body}\n);\nout center {limit};"


def _extract_address(tags: dict[str, Any]) -> str | None:
    parts = [
        str(tags[k]).strip()
        for k in ("addr:housenumber", "addr:street", "addr:suburb", "addr:city", "addr:state", "addr:postcode")
        if tags.get(k)
    ]
    if parts:
        return ", ".join(parts)
    if tags.get("addr:full"):
        return str(tags["addr:full"]).strip()
    return None


def _extract_contact(tags: dict[str, Any]) -> dict[str, str | None]:
    phone = tags.get("phone") or tags.get("contact:phone") or tags.get("mobile")
    website = tags.get("website") or tags.get("contact:website")
    email = tags.get("email") or tags.get("contact:email")
    return {
        "phone": str(phone).strip() if phone else None,
        "website": str(website).strip() if website else None,
        "email": str(email).strip() if email else None,
    }


def _describe_category_and_match(tags: dict[str, Any], material: str) -> tuple[str, str]:
    cat_bits = []
    for key in ("building", "industrial", "shop", "craft", "man_made", "landuse", "office"):
        val = tags.get(key)
        if val:
            cat_bits.append(f"{key}={val}")
    category = ", ".join(cat_bits) if cat_bits else "mapped_osm_feature"

    name_lower = str(tags.get("name") or "").lower()
    matched_kw = [kw for kw in _MATERIAL_FILTERS[material]["keywords"] if re.search(rf"\b{re.escape(kw)}", name_lower)]
    if matched_kw:
        reason = (
            f"Matched OSM tag ({category}) and name keyword '{matched_kw[0]}' for filter '{material}'. "
            "Not verified for live stock or pricing."
        )
    else:
        reason = (
            f"Matched OSM category ({category}) for filter '{material}'. "
            "Tag category alone does NOT confirm material availability."
        )
    return category, reason


def search_nearby_suppliers(
    *,
    lat: float,
    lon: float,
    radius_km: float = 10.0,
    material: str = "all_warehouses",
    limit: int = 50,
    http_post: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Discover real mapped warehouses & businesses around (lat, lon) via Overpass API."""
    lat_f, lon_f = validate_coordinates(lat, lon, "search center")
    r_km, lim = validate_radius_and_limit(radius_km, limit)
    mat = validate_material(material)

    cache_key = f"overpass:{lat_f:.4f}:{lon_f:.4f}:{r_km:.1f}:{mat}:{lim}"
    cached = _CACHE.get(cache_key)
    if cached is not None:
        cached["cached"] = True
        return cached

    ql = build_overpass_query(lat_f, lon_f, r_km, mat, lim)
    poster = http_post or _http_post_form_json
    raw = poster(
        OVERPASS_URL,
        form_data={"data": ql},
        allowed_prefix=OVERPASS_URL,
        timeout=DEFAULT_TIMEOUT_SECONDS,
    )

    if not isinstance(raw, dict) or not isinstance(raw.get("elements"), list):
        raise SourcingUpstreamError("Unexpected response format from Overpass API.")

    seen_ids: set[str] = set()
    suppliers: list[dict[str, Any]] = []
    for elem in raw["elements"]:
        if not isinstance(elem, dict):
            continue
        e_type = elem.get("type")
        e_id = elem.get("id")
        if not e_type or e_id is None:
            continue
        osm_id = f"{e_type}/{e_id}"
        if osm_id in seen_ids:
            continue
        seen_ids.add(osm_id)

        center = elem.get("center") if isinstance(elem.get("center"), dict) else {}
        raw_lat = elem.get("lat") if elem.get("lat") is not None else center.get("lat")
        raw_lon = elem.get("lon") if elem.get("lon") is not None else center.get("lon")
        try:
            el_lat, el_lon = validate_coordinates(raw_lat, raw_lon, osm_id)
        except SourcingValidationError:
            continue

        tags = elem.get("tags") if isinstance(elem.get("tags"), dict) else {}
        clean_tags = {str(k): str(v) for k, v in tags.items() if v is not None}
        category, match_reason = _describe_category_and_match(clean_tags, mat)
        name = clean_tags.get("name") or f"Unnamed OSM {e_type} ({osm_id})"

        suppliers.append({
            "osm_id": osm_id,
            "osm_type": str(e_type),
            "name": name,
            "lat": el_lat,
            "lon": el_lon,
            "distance_km": haversine_km(lat_f, lon_f, el_lat, el_lon),
            "distance_kind": "straight_line_estimate",
            "mapped_category": category,
            "tags": clean_tags,
            "address": _extract_address(clean_tags),
            "contact": _extract_contact(clean_tags),
            "verification_status": "unverified_osm",
            "match_reason": match_reason,
            "stock_status": "unknown_not_verified",
            "bulk_capacity": None,
            "price_per_unit": None,
            "moq": None,
            "delivery_availability": "unknown_not_verified",
        })
        if len(suppliers) >= lim:
            break

    suppliers.sort(key=lambda item: (item["distance_km"], item["osm_id"]))
    payload = {
        "center": {"lat": lat_f, "lon": lon_f},
        "radius_km": r_km,
        "material": mat,
        "count": len(suppliers),
        "suppliers": suppliers,
        "cached": False,
        "queried_at": _utc_now_iso(),
        "source_attribution": "OpenStreetMap Contributors via Overpass API",
        "disclaimer": OSM_DATA_DISCLAIMER,
    }
    _CACHE.set(cache_key, payload)
    return payload


def calculate_osrm_route(
    *,
    origin_lat: float,
    origin_lon: float,
    dest_lat: float,
    dest_lon: float,
    http_get: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Calculate driving distance, duration estimate, and GeoJSON polyline via OSRM."""
    olat, olon = validate_coordinates(origin_lat, origin_lon, "origin")
    dlat, dlon = validate_coordinates(dest_lat, dest_lon, "destination")

    cache_key = f"osrm:{olat:.5f}:{olon:.5f}:{dlat:.5f}:{dlon:.5f}"
    cached = _CACHE.get(cache_key)
    if cached is not None:
        cached["cached"] = True
        return cached

    coords_path = f"{olon:.6f},{olat:.6f};{dlon:.6f},{dlat:.6f}"
    url = f"{OSRM_ROUTE_BASE_URL}/{coords_path}?overview=full&geometries=geojson"
    fetcher = http_get or _http_get_json
    raw = fetcher(url, allowed_prefix=OSRM_ROUTE_BASE_URL, timeout=DEFAULT_TIMEOUT_SECONDS)

    if not isinstance(raw, dict) or raw.get("code") != "Ok" or not raw.get("routes"):
        msg = raw.get("message") if isinstance(raw, dict) else "No route returned"
        raise SourcingUpstreamError(f"OSRM routing failed: {msg}")

    route = raw["routes"][0]
    distance_m = float(route.get("distance", 0.0))
    duration_s = float(route.get("duration", 0.0))
    geometry = route.get("geometry")
    if not isinstance(geometry, dict) or not isinstance(geometry.get("coordinates"), list):
        raise SourcingUpstreamError("OSRM response missing valid route geometry.")

    payload = {
        "origin": {"lat": olat, "lon": olon},
        "destination": {"lat": dlat, "lon": dlon},
        "distance_km": round(distance_m / 1000.0, 2),
        "duration_minutes": round(duration_s / 60.0, 1),
        "geometry": geometry,
        "is_estimate": True,
        "live_traffic_included": False,
        "cached": False,
        "queried_at": _utc_now_iso(),
        "source_attribution": "OSRM Public Routing Engine / OpenStreetMap",
        "disclaimer": OSRM_ROUTE_DISCLAIMER,
    }
    _CACHE.set(cache_key, payload)
    return payload
