"""Tests for Phase 1 geospatial raw-material sourcing backend (mocked HTTP only)."""

import io
import json
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

from fastapi.testclient import TestClient

from backend.config import DEFAULT_PICKUPS_PATH
from backend.main import app
from backend.raw_sourcing import (
    ALLOWED_MATERIALS,
    NOMINATIM_SEARCH_URL,
    OSRM_ROUTE_BASE_URL,
    OVERPASS_URL,
    SourcingRateLimitError,
    SourcingUpstreamError,
    SourcingUpstreamTimeoutError,
    SourcingValidationError,
    _TTLCache,
    build_overpass_query,
    calculate_osrm_route,
    clear_sourcing_cache,
    geocode_location,
    search_nearby_suppliers,
)


class _FakeHTTPResponse:
    def __init__(self, payload: object) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None


class RawSourcingUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_sourcing_cache()

    def tearDown(self) -> None:
        clear_sourcing_cache()

    def test_geocode_manual_location_and_cache(self) -> None:
        calls = 0

        def fake_get(url: str, *, allowed_prefix: str, timeout: float):
            nonlocal calls
            calls += 1
            self.assertEqual(allowed_prefix, NOMINATIM_SEARCH_URL)
            self.assertGreater(timeout, 0)
            return [
                {
                    "display_name": "Indore, Madhya Pradesh, India",
                    "lat": "22.719568",
                    "lon": "75.857727",
                    "osm_type": "relation",
                    "osm_id": "1953240",
                    "type": "city",
                }
            ]

        first = geocode_location("Indore", http_get=fake_get)
        self.assertEqual(first["count"], 1)
        self.assertFalse(first["cached"])
        self.assertAlmostEqual(first["results"][0]["lat"], 22.719568)
        self.assertEqual(calls, 1)

        second = geocode_location("indore", http_get=fake_get)
        self.assertTrue(second["cached"])
        self.assertEqual(calls, 1)

    def test_nominatim_rate_limiting_enforces_one_second_gap(self) -> None:
        t = 100.0
        sleeps: list[float] = []

        def fake_clock() -> float:
            return t

        def fake_sleep(dt: float) -> None:
            nonlocal t
            sleeps.append(dt)
            t += dt

        def fake_get(url: str, *, allowed_prefix: str, timeout: float):
            return [{"display_name": "City", "lat": "22.7", "lon": "75.8"}]

        geocode_location("Indore", http_get=fake_get, clock_fn=fake_clock, sleep_fn=fake_sleep)
        t += 0.25  # Advance only 0.25s before next distinct query
        geocode_location("Bhopal", http_get=fake_get, clock_fn=fake_clock, sleep_fn=fake_sleep)
        self.assertEqual(len(sleeps), 1)
        self.assertAlmostEqual(sleeps[0], 0.75, places=2)

    def test_all_material_filters_and_unverified_data_integrity(self) -> None:
        seen_queries: dict[str, str] = {}

        def fake_post(url: str, *, form_data: dict[str, str], allowed_prefix: str, timeout: float):
            self.assertEqual(allowed_prefix, OVERPASS_URL)
            seen_queries[url] = form_data["data"]
            return {
                "elements": [
                    {
                        "type": "way",
                        "id": 1001,
                        "center": {"lat": 22.73, "lon": 75.88},
                        "tags": {
                            "name": "Central Cement Godown",
                            "building": "warehouse",
                            "shop": "trade",
                            "addr:city": "Indore",
                            "phone": "+91-731-0000000",
                        },
                    },
                    {
                        # Minimal OSM node without address, contact, or name
                        "type": "node",
                        "id": 2002,
                        "lat": 22.74,
                        "lon": 75.89,
                        "tags": {"building": "warehouse"},
                    },
                    {
                        # Missing coordinates should be skipped cleanly
                        "type": "node",
                        "id": 3003,
                        "tags": {"name": "Broken Node"},
                    },
                ]
            }

        for mat in ALLOWED_MATERIALS:
            res = search_nearby_suppliers(
                lat=22.7196,
                lon=75.8577,
                radius_km=10.0,
                material=mat,
                http_post=fake_post,
            )
            self.assertEqual(res["material"], mat)
            self.assertEqual(res["count"], 2)
            ql = build_overpass_query(22.7196, 75.8577, 10.0, mat, 50)
            self.assertIn("around:10000,22.719600,75.857700", ql)

            s0 = res["suppliers"][0]
            self.assertEqual(s0["verification_status"], "unverified_osm")
            self.assertEqual(s0["stock_status"], "unknown_not_verified")
            self.assertEqual(s0["delivery_availability"], "unknown_not_verified")
            self.assertIsNone(s0["bulk_capacity"])
            self.assertIsNone(s0["price_per_unit"])
            self.assertIsNone(s0["moq"])
            self.assertEqual(s0["contact"]["phone"], "+91-731-0000000")
            self.assertEqual(s0["address"], "Indore")

            # Missing optional fields are never fabricated
            unnamed = next(s for s in res["suppliers"] if s["osm_id"] == "node/2002")
            self.assertEqual(unnamed["name"], "Unnamed OSM node (node/2002)")
            self.assertIsNone(unnamed["address"])
            self.assertIsNone(unnamed["contact"]["phone"])
            self.assertIsNone(unnamed["contact"]["website"])
            self.assertEqual(unnamed["verification_status"], "unverified_osm")

    def test_osrm_route_returns_estimate_without_live_traffic(self) -> None:
        def fake_get(url: str, *, allowed_prefix: str, timeout: float):
            self.assertEqual(allowed_prefix, OSRM_ROUTE_BASE_URL)
            return {
                "code": "Ok",
                "routes": [
                    {
                        "distance": 14250.0,
                        "duration": 1380.0,
                        "geometry": {
                            "type": "LineString",
                            "coordinates": [[75.8577, 22.7196], [75.88, 22.73]],
                        },
                    }
                ],
            }

        route = calculate_osrm_route(
            origin_lat=22.7196,
            origin_lon=75.8577,
            dest_lat=22.73,
            dest_lon=75.88,
            http_get=fake_get,
        )
        self.assertEqual(route["distance_km"], 14.25)
        self.assertEqual(route["duration_minutes"], 23.0)
        self.assertTrue(route["is_estimate"])
        self.assertFalse(route["live_traffic_included"])
        self.assertIn("live traffic and temporary road closures are not included", route["disclaimer"])

    def test_ttl_cache_expiration(self) -> None:
        cache = _TTLCache(ttl_seconds=60.0)
        cache.set("k", {"v": 1}, now=10.0)
        self.assertEqual(cache.get("k", now=50.0), {"v": 1})
        self.assertIsNone(cache.get("k", now=70.0))

    def test_validation_rejects_invalid_inputs_and_autocomplete(self) -> None:
        with self.assertRaises(SourcingValidationError):
            geocode_location("I")  # No 1-char autocomplete
        with self.assertRaises(SourcingValidationError):
            search_nearby_suppliers(lat=91.0, lon=75.8)
        with self.assertRaises(SourcingValidationError):
            search_nearby_suppliers(lat=22.7, lon=float("nan"))
        with self.assertRaises(SourcingValidationError):
            search_nearby_suppliers(lat=22.7, lon=75.8, radius_km=80.0)
        with self.assertRaises(SourcingValidationError):
            search_nearby_suppliers(lat=22.7, lon=75.8, material="uranium")

    def test_upstream_429_504_timeout_and_bad_json_errors(self) -> None:
        def raise_429(req, timeout=10):
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b""))

        def raise_504(req, timeout=10):
            raise urllib.error.HTTPError(req.full_url, 504, "Gateway Timeout", {}, io.BytesIO(b""))

        def raise_timeout(req, timeout=10):
            raise TimeoutError("timed out")

        def bad_json(req, timeout=10):
            class BadResp:
                def read(self):
                    return b"{not-json"
                def __enter__(self):
                    return self
                def __exit__(self, *a):
                    return None
            return BadResp()

        with patch("backend.raw_sourcing.urllib.request.urlopen", side_effect=raise_429):
            with self.assertRaises(SourcingRateLimitError):
                search_nearby_suppliers(lat=22.7, lon=75.8, material="cement")

        with patch("backend.raw_sourcing.urllib.request.urlopen", side_effect=raise_504):
            with self.assertRaises(SourcingUpstreamTimeoutError):
                search_nearby_suppliers(lat=22.7, lon=75.8, material="wheat")

        with patch("backend.raw_sourcing.urllib.request.urlopen", side_effect=raise_timeout):
            with self.assertRaises(SourcingUpstreamTimeoutError):
                calculate_osrm_route(origin_lat=22.7, origin_lon=75.8, dest_lat=22.8, dest_lon=75.9)

        with patch("backend.raw_sourcing.urllib.request.urlopen", side_effect=bad_json):
            with self.assertRaises(SourcingUpstreamError):
                geocode_location("Indore")


class RawSourcingApiTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_sourcing_cache()
        self.client = TestClient(app)

    def tearDown(self) -> None:
        clear_sourcing_cache()

    def test_sourcing_endpoints_and_dataset_isolation(self) -> None:
        raw_before = DEFAULT_PICKUPS_PATH.read_text(encoding="utf-8")

        def fake_urlopen(req, timeout=10):
            url = req.full_url
            if url.startswith(NOMINATIM_SEARCH_URL):
                return _FakeHTTPResponse([{"display_name": "Indore", "lat": "22.72", "lon": "75.86", "osm_type": "node", "osm_id": "10", "type": "city"}])
            if url.startswith(OVERPASS_URL):
                return _FakeHTTPResponse({"elements": [{"type": "way", "id": 555, "center": {"lat": 22.73, "lon": 75.87}, "tags": {"name": "Narmada Steel Yard", "industrial": "steel"}}]})
            if url.startswith(OSRM_ROUTE_BASE_URL):
                return _FakeHTTPResponse({"code": "Ok", "routes": [{"distance": 3200.0, "duration": 420.0, "geometry": {"type": "LineString", "coordinates": [[75.86, 22.72], [75.87, 22.73]]}}]})
            raise AssertionError(f"Unexpected URL: {url}")

        with patch("backend.raw_sourcing.urllib.request.urlopen", side_effect=fake_urlopen):
            g = self.client.post("/api/sourcing/geocode", json={"query": "Indore"})
            self.assertEqual(g.status_code, 200)
            self.assertEqual(g.json()["results"][0]["osm_id"], "10")

            s = self.client.post("/api/sourcing/search", json={"lat": 22.72, "lon": 75.86, "radius_km": 10, "material": "steel"})
            self.assertEqual(s.status_code, 200)
            sup = s.json()["suppliers"][0]
            self.assertEqual(sup["verification_status"], "unverified_osm")
            self.assertIsNone(sup["price_per_unit"])

            r = self.client.post("/api/sourcing/route", json={"origin_lat": 22.72, "origin_lon": 75.86, "dest_lat": 22.73, "dest_lon": 75.87})
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.json()["is_estimate"])

        # Upstream 429 & 504 surface cleanly with HTTP 429 / 504 (no fake businesses)
        clear_sourcing_cache()
        with patch(
            "backend.raw_sourcing.urllib.request.urlopen",
            side_effect=urllib.error.HTTPError(OVERPASS_URL, 429, "Rate limited", {}, io.BytesIO(b"")),
        ):
            r429 = self.client.post("/api/sourcing/search", json={"lat": 22.72, "lon": 75.86, "radius_km": 10, "material": "cement"})
            self.assertEqual(r429.status_code, 429)

        # Invalid role rejected (403) and original OR-Tools optimizer remains completely isolated
        r403 = self.client.post("/api/sourcing/search", headers={"X-User-Role": "hacker"}, json={"lat": 22.72, "lon": 75.86})
        self.assertEqual(r403.status_code, 403)

        opt = self.client.post("/api/recovery/plan", json={"supplier_disruption": True})
        self.assertEqual(opt.status_code, 200)
        self.assertEqual(opt.json()["scenario_name"], "Seven Days Without a Supplier")
        self.assertEqual(DEFAULT_PICKUPS_PATH.read_text(encoding="utf-8"), raw_before)
