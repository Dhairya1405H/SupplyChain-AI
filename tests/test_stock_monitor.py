"""Tests for Stock Monitor and Need-by calculation."""

from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from backend.config import DEFAULT_PICKUPS_PATH
from backend.main import app
from backend.schemas import StockMonitorResponse
from backend.stock_monitor import StockMonitorError, compute_stock_monitor


class StockMonitorUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.scenario = json.loads(DEFAULT_PICKUPS_PATH.read_text(encoding="utf-8"))

    def test_normal_stock_with_scheduled_deliveries(self) -> None:
        result = compute_stock_monitor(self.scenario, cancelled=False)
        summary = result["product_summary"]

        self.assertEqual(summary["product"], "USB-C cable · 1 m")
        self.assertEqual(summary["shop_opening_stock"], 20)
        self.assertEqual(summary["warehouse_stock"], 12)
        self.assertEqual(summary["total_network_stock"], 32)
        self.assertEqual(summary["total_required_units"], 44)
        self.assertTrue(summary["at_risk"])
        self.assertEqual(summary["need_by"], "2027-03-26T12:00")
        self.assertEqual(summary["need_by_order_id"], "PU-216")
        self.assertEqual(summary["first_shortage_units"], 6)

        by_loc = {loc["location_id"]: loc for loc in result["locations"]}
        self.assertEqual(by_loc["rau"]["current_at_risk_count"], 0)
        self.assertEqual(by_loc["rau"]["disrupted_at_risk_count"], 2)
        self.assertEqual(by_loc["rau"]["dependent_pickups"], ["PU-214", "PU-216", "PU-218"])
        self.assertEqual(by_loc["vijay"]["need_by"], "2027-03-27T16:00")
        self.assertEqual(by_loc["depot"]["at_risk"], False)

    def test_12_warehouse_units_and_14_units_shortage_no_double_counting(self) -> None:
        result = compute_stock_monitor(self.scenario, cancelled=False)
        summary = result["product_summary"]
        by_loc = {loc["location_id"]: loc for loc in result["locations"]}

        # Verified scenario: Rau shortage 6, Vijay shortage 8 -> 14 total; depot reserve 12.
        self.assertEqual(by_loc["rau"]["first_shortage_units"], 6)
        self.assertEqual(by_loc["vijay"]["first_shortage_units"], 8)
        self.assertEqual(summary["total_shop_shortage"], 14)
        self.assertEqual(summary["warehouse_stock"], 12)

        # Warehouse transfers never exceed reserve and are never double-counted.
        wh_transferred = (
            by_loc["rau"]["proposed_warehouse_transfer"]
            + by_loc["vijay"]["proposed_warehouse_transfer"]
        )
        self.assertEqual(wh_transferred, summary["total_warehouse_transferred"])
        self.assertLessEqual(wh_transferred, 12)
        self.assertEqual(wh_transferred, 12)
        self.assertEqual(by_loc["depot"]["remaining_warehouse_stock"], 12 - wh_transferred)
        self.assertEqual(summary["remaining_warehouse_stock"], 0)
        self.assertEqual(summary["total_remaining_shortage"], 2)
        self.assertEqual(by_loc["rau"]["backup_supplier_units"], 12)
        self.assertEqual(summary["recovery_linkage"]["covered_after_recovery"], 6)
        self.assertEqual(summary["recovery_linkage"]["total_recovery_cost"], 720)

    def test_insufficient_warehouse_stock_shows_remaining_shortage(self) -> None:
        fixture = deepcopy(self.scenario)
        for loc in fixture["locations"]:
            if loc["id"] == "depot":
                loc["stock"] = 4
        fixture["quotes"] = [q for q in fixture["quotes"] if q["id"] == "Q-17"]

        result = compute_stock_monitor(fixture, cancelled=True)
        summary = result["product_summary"]
        self.assertLessEqual(summary["total_warehouse_transferred"], 4)
        self.assertEqual(summary["remaining_warehouse_stock"], 4 - summary["total_warehouse_transferred"])
        self.assertGreater(summary["total_remaining_shortage"], 0)

    def test_sufficient_warehouse_stock_clears_shortage(self) -> None:
        fixture = deepcopy(self.scenario)
        for loc in fixture["locations"]:
            if loc["id"] == "depot":
                loc["stock"] = 30
        fixture["quotes"] = [q for q in fixture["quotes"] if q["id"] == "Q-17"]
        fixture["quotes"][0]["capacity"] = 30

        result = compute_stock_monitor(fixture, cancelled=True)
        summary = result["product_summary"]
        self.assertEqual(summary["total_remaining_shortage"], 0)
        self.assertEqual(summary["total_warehouse_transferred"], 24)
        self.assertEqual(summary["remaining_warehouse_stock"], 6)
        self.assertEqual(summary["recovery_linkage"]["covered_after_recovery"], 6)

    def test_alarm_green_amber_red_transitions_and_supplier_delay(self) -> None:
        # GREEN: PO-461 arrives 2027-03-25T11:00, safely before PU-216 Need-by (2027-03-26T12:00).
        green = compute_stock_monitor(self.scenario, cancelled=False, demo_clock="2027-03-25T09:00")
        green_rau = next(loc for loc in green["locations"] if loc["location_id"] == "rau")
        self.assertEqual(green_rau["alarm_level"], "GREEN")

        # AMBER: Delay PO-461 by 24h (1440 min) -> projected ETA 2027-03-26T11:00 (60 min before Need-by).
        amber = compute_stock_monitor(
            self.scenario,
            cancelled=False,
            delivery_updates={"PO-461": {"delay_minutes": 1440}},
        )
        amber_rau = next(loc for loc in amber["locations"] if loc["location_id"] == "rau")
        self.assertEqual(amber_rau["alarm_level"], "AMBER")
        self.assertEqual(amber["deliveries"][0]["original_eta"], "2027-03-25T11:00")
        self.assertEqual(amber["deliveries"][0]["projected_eta"], "2027-03-26T11:00")

        # RED: Delay PO-461 by 26h (1560 min) -> projected ETA 2027-03-26T13:00 (after Need-by 12:00).
        red_late = compute_stock_monitor(
            self.scenario,
            cancelled=False,
            delivery_updates={"PO-461": {"delay_minutes": 1560}},
        )
        red_rau = next(loc for loc in red_late["locations"] if loc["location_id"] == "rau")
        self.assertEqual(red_rau["alarm_level"], "RED")
        self.assertIn("after need-by", red_rau["alarm_reason"].lower())

        # RED: Supplier cancellation consistency.
        red_cancelled = compute_stock_monitor(self.scenario, cancelled=True)
        self.assertEqual(red_cancelled["product_summary"]["alarm_level"], "RED")

    def test_demo_clock_and_negative_delay_validation(self) -> None:
        with self.assertRaises(StockMonitorError):
            compute_stock_monitor(self.scenario, demo_clock="invalid-clock")
        with self.assertRaises(StockMonitorError):
            compute_stock_monitor(self.scenario, delivery_updates={"PO-461": {"delay_minutes": -30}})
        with self.assertRaises(StockMonitorError):
            compute_stock_monitor(self.scenario, delivery_updates={"PO-461": {"eta": "bad-eta"}})

    def test_shortage_when_disruption_active(self) -> None:
        result = compute_stock_monitor(self.scenario, cancelled=True)
        by_loc = {loc["location_id"]: loc for loc in result["locations"]}
        self.assertEqual(by_loc["rau"]["current_at_risk_count"], 2)
        self.assertIn("disruption active", by_loc["rau"]["reason"].lower())

    def test_sufficient_stock_has_no_risk_or_need_by(self) -> None:
        fixture = deepcopy(self.scenario)
        for loc in fixture["locations"]:
            if loc["kind"] == "shop":
                loc["stock"] = 100
        result = compute_stock_monitor(fixture, cancelled=False)
        summary = result["product_summary"]
        self.assertFalse(summary["at_risk"])
        self.assertIsNone(summary["need_by"])
        self.assertIsNone(summary["need_by_order_id"])
        self.assertEqual(summary["first_shortage_units"], 0)
        self.assertIn("covers all", summary["reason"].lower())

    def test_multiple_pickups_need_by_tracks_earliest_shortage(self) -> None:
        fixture = deepcopy(self.scenario)
        fixture["locations"] = [
            {"id": "rau", "name": "Rau shop", "stock": 14, "kind": "shop"},
        ]
        fixture["deliveries"] = []
        fixture["quotes"] = []
        fixture["orders"] = [
            {"id": "O-1", "location": "rau", "units": 6, "due": "2027-03-25T10:00"},
            {"id": "O-2", "location": "rau", "units": 8, "due": "2027-03-25T14:00"},
            {"id": "O-3", "location": "rau", "units": 5, "due": "2027-03-26T09:00"},
        ]
        result = compute_stock_monitor(fixture, cancelled=False)
        summary = result["product_summary"]
        self.assertTrue(summary["at_risk"])
        self.assertEqual(summary["need_by"], "2027-03-26T09:00")
        self.assertEqual(summary["need_by_order_id"], "O-3")
        self.assertEqual(summary["first_shortage_units"], 5)
        self.assertEqual(summary["dependent_pickups"], ["O-1", "O-2", "O-3"])

    def test_missing_or_invalid_data_raises_stock_monitor_error(self) -> None:
        missing_product = deepcopy(self.scenario)
        missing_product["product"] = ""
        with self.assertRaises(StockMonitorError):
            compute_stock_monitor(missing_product)

        negative_stock = deepcopy(self.scenario)
        negative_stock["locations"][0]["stock"] = -1
        with self.assertRaises(StockMonitorError):
            compute_stock_monitor(negative_stock)


class StockMonitorApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def test_stock_monitor_endpoint(self) -> None:
        response = self.client.get("/api/stock-monitor")
        self.assertEqual(response.status_code, 200)
        parsed = StockMonitorResponse(**response.json())
        self.assertEqual(parsed.product_summary.product, "USB-C cable · 1 m")
        self.assertEqual(parsed.product_summary.need_by, "2027-03-26T12:00")
        self.assertIn("data/pickups.json", parsed.data_disclaimer)

    def test_post_stock_monitor_with_delay_and_invalid_delay_400(self) -> None:
        ok_resp = self.client.post(
            "/api/stock-monitor",
            json={
                "cancelled": False,
                "demo_clock": "2027-03-26T10:30",
                "delivery_updates": {"PO-461": {"delay_minutes": 1560}},
            },
        )
        self.assertEqual(ok_resp.status_code, 200)
        parsed = StockMonitorResponse(**ok_resp.json())
        self.assertEqual(parsed.demo_clock, "2027-03-26T10:30")
        self.assertEqual(parsed.product_summary.alarm_level, "RED")

        bad_resp = self.client.post(
            "/api/stock-monitor",
            json={"cancelled": False, "delivery_updates": {"PO-461": {"delay_minutes": -10}}},
        )
        self.assertEqual(bad_resp.status_code, 400)

    def test_stock_monitor_invalid_dataset_returns_400(self) -> None:
        scenario = json.loads(DEFAULT_PICKUPS_PATH.read_text(encoding="utf-8"))
        scenario["orders"][0]["due"] = "bad-due"
        previous = os.environ.get("PICKUPS_DATA_PATH")
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tmp:
            json.dump(scenario, tmp)
            tmp_path = Path(tmp.name)
        try:
            os.environ["PICKUPS_DATA_PATH"] = str(tmp_path)
            response = self.client.get("/api/stock-monitor")
            self.assertEqual(response.status_code, 400)
            self.assertIn("Invalid ISO timestamp", response.json()["detail"])
        finally:
            tmp_path.unlink(missing_ok=True)
            if previous is None:
                os.environ.pop("PICKUPS_DATA_PATH", None)
            else:
                os.environ["PICKUPS_DATA_PATH"] = previous


if __name__ == "__main__":
    unittest.main()
