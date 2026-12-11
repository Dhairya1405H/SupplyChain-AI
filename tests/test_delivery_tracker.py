"""Tests for Delivery Tracker, Demo Clock, and manual supplier delay updates."""

import json
import unittest

from fastapi.testclient import TestClient

from backend.config import DEFAULT_PICKUPS_PATH
from backend.delivery_tracker import (
    DELIVERY_STAGES,
    STAGE_PROGRESS,
    TRACKER_DISCLAIMER,
    DeliveryTrackerError,
    build_delivery_tracker,
)
from backend.main import app
from backend.schemas import DeliveryTrackerResponse


class DeliveryTrackerUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.scenario = json.loads(DEFAULT_PICKUPS_PATH.read_text(encoding="utf-8"))

    def test_initial_tracker_displays_po461_and_po462_with_disclaimer(self) -> None:
        tracker = build_delivery_tracker(self.scenario, cancelled=False)
        self.assertEqual(tracker["disclaimer"], TRACKER_DISCLAIMER)
        self.assertEqual(tracker["demo_clock"], "2027-03-25T09:00")

        by_id = {d["id"]: d for d in tracker["deliveries"]}
        self.assertIn("PO-461", by_id)
        self.assertIn("PO-462", by_id)
        self.assertEqual(by_id["PO-461"]["status"], "Scheduled")
        self.assertEqual(by_id["PO-461"]["progress_pct"], 10)
        self.assertIn("within 2 hours", by_id["PO-461"]["alert_message"].lower())

    def test_all_seven_delivery_stages_supported(self) -> None:
        for stage in DELIVERY_STAGES:
            tracker = build_delivery_tracker(
                self.scenario,
                cancelled=False,
                updates={"PO-461": {"status": stage}},
            )
            po461 = next(d for d in tracker["deliveries"] if d["id"] == "PO-461")
            self.assertEqual(po461["status"], stage)
            self.assertEqual(po461["progress_pct"], STAGE_PROGRESS[stage])

    def test_manual_delay_updates_eta_and_status(self) -> None:
        tracker = build_delivery_tracker(
            self.scenario,
            cancelled=False,
            updates={"PO-461": {"delay_minutes": 120}},
        )
        po461 = next(d for d in tracker["deliveries"] if d["id"] == "PO-461")
        self.assertEqual(po461["status"], "Delayed")
        self.assertEqual(po461["effective_eta"], "2027-03-25T13:00")
        self.assertEqual(po461["delay_minutes"], 120)

    def test_demo_clock_advancement_triggers_overdue_alert(self) -> None:
        tracker = build_delivery_tracker(
            self.scenario,
            cancelled=False,
            demo_clock="2027-03-25T12:00",
        )
        po461 = next(d for d in tracker["deliveries"] if d["id"] == "PO-461")
        self.assertEqual(po461["alert_tone"], "risk")
        self.assertIn("overdue", po461["alert_message"].lower())

    def test_supplier_cancellation_consistency_overrides_to_cancelled(self) -> None:
        tracker = build_delivery_tracker(
            self.scenario,
            cancelled=True,
            updates={"PO-461": {"status": "In Transit"}},
        )
        for item in tracker["deliveries"]:
            self.assertEqual(item["status"], "Cancelled")
            self.assertTrue(item["cancelled_by_supplier"])
            self.assertEqual(item["progress_pct"], 0)

    def test_invalid_inputs_raise_delivery_tracker_error(self) -> None:
        with self.assertRaises(DeliveryTrackerError):
            build_delivery_tracker(self.scenario, demo_clock="bad-clock")
        with self.assertRaises(DeliveryTrackerError):
            build_delivery_tracker(self.scenario, updates={"PO-999": {"status": "In Transit"}})
        with self.assertRaises(DeliveryTrackerError):
            build_delivery_tracker(self.scenario, updates={"PO-461": {"status": "Teleported"}})
        with self.assertRaises(DeliveryTrackerError):
            build_delivery_tracker(self.scenario, updates={"PO-461": {"delay_minutes": -15}})


class DeliveryTrackerApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def test_get_and_post_delivery_tracker_endpoints(self) -> None:
        get_resp = self.client.get("/api/deliveries/tracker")
        self.assertEqual(get_resp.status_code, 200)
        parsed = DeliveryTrackerResponse(**get_resp.json())
        self.assertEqual(parsed.disclaimer, TRACKER_DISCLAIMER)
        self.assertEqual(len(parsed.deliveries), 2)

        post_resp = self.client.post(
            "/api/deliveries/tracker",
            json={
                "cancelled": False,
                "demo_clock": "2027-03-25T13:30",
                "updates": {"PO-461": {"status": "Delayed", "delay_minutes": 90}},
            },
        )
        self.assertEqual(post_resp.status_code, 200)
        updated = DeliveryTrackerResponse(**post_resp.json())
        po461 = next(d for d in updated.deliveries if d.id == "PO-461")
        self.assertEqual(po461.status, "Delayed")
        self.assertEqual(po461.effective_eta, "2027-03-25T12:30")
        self.assertIn("delayed past revised eta", po461.alert_message.lower())

    def test_post_invalid_stage_returns_400(self) -> None:
        resp = self.client.post(
            "/api/deliveries/tracker",
            json={"cancelled": False, "updates": {"PO-461": {"status": "InvalidStage"}}},
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Invalid delivery stage", resp.json()["detail"])


if __name__ == "__main__":
    unittest.main()
