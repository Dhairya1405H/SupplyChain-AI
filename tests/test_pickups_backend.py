"""Tests verifying Phase 1 FastAPI endpoints and exact parity with operations.mjs."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from fastapi.testclient import TestClient

from backend.config import DEFAULT_PICKUPS_PATH, ROOT_DIR
from backend.main import app
from backend.operations import (
    delivery_cancelled,
    dispatch_limit,
    pickup_board,
    record_dispatch,
    timeline_days,
)


def run_js_operations(scenario: dict, cancelled: bool, dispatches: list[dict] | None = None) -> dict:
    """Execute operations.mjs in Node.js for direct Python-vs-JS parity checks."""
    ops_uri = (ROOT_DIR / "operations.mjs").as_uri()
    payload = json.dumps({
        "scenario": scenario,
        "cancelled": cancelled,
        "dispatches": dispatches or [],
    })
    script = f"""
import {{
  deliveryCancelled,
  pickupBoard,
  timelineDays,
  dispatchLimit,
}} from {json.dumps(ops_uri)};

const input = JSON.parse(process.argv[1]);
const board = pickupBoard(input.scenario, input.cancelled, input.dispatches);
const days = timelineDays(input.scenario, board);
const cancelledFlags = input.scenario.deliveries.map(
  d => deliveryCancelled(d, input.scenario, input.cancelled)
);
const limits = input.scenario.quotes
  .filter(q => input.scenario.locations.some(l => l.id === q.source))
  .map(q => ({{ id: q.id, limit: dispatchLimit(input.scenario, input.dispatches, q) }}));

console.log(JSON.stringify({{ board, days, cancelledFlags, limits }}));
"""
    completed = subprocess.run(
        ["node", "--input-type=module", "-e", script, payload],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(completed.stdout)


class OperationsParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.scenario = json.loads(DEFAULT_PICKUPS_PATH.read_text(encoding="utf-8"))

    def test_parity_without_cancellation(self) -> None:
        js = run_js_operations(self.scenario, cancelled=False)
        py_board = pickup_board(self.scenario, cancelled=False)
        py_days = timeline_days(self.scenario, py_board)
        py_flags = [
            delivery_cancelled(delivery, self.scenario, False)
            for delivery in self.scenario["deliveries"]
        ]

        self.assertEqual(py_board, js["board"])
        self.assertEqual(py_days, js["days"])
        self.assertEqual(py_flags, js["cancelledFlags"])

    def test_parity_with_cancellation(self) -> None:
        js = run_js_operations(self.scenario, cancelled=True)
        py_board = pickup_board(self.scenario, cancelled=True)
        py_days = timeline_days(self.scenario, py_board)
        py_flags = [
            delivery_cancelled(delivery, self.scenario, True)
            for delivery in self.scenario["deliveries"]
        ]

        self.assertEqual(py_board, js["board"])
        self.assertEqual(py_days, js["days"])
        self.assertEqual(py_flags, js["cancelledFlags"])

    def test_parity_with_manual_dispatch(self) -> None:
        quote_q17 = next(q for q in self.scenario["quotes"] if q["id"] == "Q-17")
        dispatch = record_dispatch(self.scenario, [], quote_q17, "rau", 6)

        js = run_js_operations(self.scenario, cancelled=True, dispatches=[dispatch])
        py_board = pickup_board(self.scenario, cancelled=True, dispatches=[dispatch])
        py_limit = dispatch_limit(self.scenario, [dispatch], quote_q17)

        self.assertEqual(py_board, js["board"])
        self.assertEqual([{"id": "Q-17", "limit": py_limit}], js["limits"])

    def test_edge_cases_in_transit_and_unfilled_order_stock_preservation(self) -> None:
        custom_scenario = {
            **self.scenario,
            "deliveries": [
                {
                    "id": "PO-IN-TRANSIT",
                    "location": "rau",
                    "units": 5,
                    "dispatch": "2027-03-25T08:00",
                    "eta": "2027-03-25T11:00",
                    "status": "in transit",
                    "supplier": self.scenario["supplier"],
                },
                {
                    "id": "PO-OUT-OF-WINDOW",
                    "location": "vijay",
                    "units": 4,
                    "dispatch": "2027-04-01T08:00",
                    "eta": "2027-04-01T11:00",
                    "status": "scheduled",
                    "supplier": self.scenario["supplier"],
                },
            ],
            "orders": [
                {"id": "O-BIG", "location": "rau", "units": 20, "due": "2027-03-25T12:00"},
                {"id": "O-SMALL", "location": "rau", "units": 12, "due": "2027-03-25T14:00"},
            ],
        }
        js = run_js_operations(custom_scenario, cancelled=True)
        py_board = pickup_board(custom_scenario, cancelled=True)
        py_flags = [
            delivery_cancelled(delivery, custom_scenario, True)
            for delivery in custom_scenario["deliveries"]
        ]

        self.assertEqual(py_board, js["board"])
        self.assertEqual(py_flags, js["cancelledFlags"])
        self.assertTrue(py_board[0]["atRisk"])
        self.assertFalse(py_board[1]["atRisk"])


class ApiEndpointTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)
        self.scenario = json.loads(DEFAULT_PICKUPS_PATH.read_text(encoding="utf-8"))

    def test_health_endpoint(self) -> None:
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "status": "ok",
                "service": "supplychain-ai-backend",
                "dataset": "pickups",
            },
        )

    def test_scenario_endpoint(self) -> None:
        response = self.client.get("/api/scenario")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), self.scenario)

    def test_pickups_endpoint_default_not_cancelled(self) -> None:
        response = self.client.get("/api/pickups")
        self.assertEqual(response.status_code, 200)
        body = response.json()

        self.assertFalse(body["cancelled"])
        self.assertEqual(body["summary"]["totalOrders"], 6)
        self.assertEqual(body["summary"]["coveredCount"], 6)
        self.assertEqual(body["summary"]["atRiskCount"], 0)
        self.assertIsNone(body["summary"]["firstShortage"])
        self.assertTrue(all(not d["cancelled"] for d in body["deliveries"]))

    def test_pickups_endpoint_with_cancellation(self) -> None:
        response = self.client.get("/api/pickups?cancelled=true")
        self.assertEqual(response.status_code, 200)
        body = response.json()

        self.assertTrue(body["cancelled"])
        self.assertEqual(body["summary"]["totalOrders"], 6)
        self.assertEqual(body["summary"]["coveredCount"], 3)
        self.assertEqual(body["summary"]["atRiskCount"], 3)
        self.assertEqual(body["summary"]["firstShortage"]["id"], "PU-216")
        self.assertEqual(body["summary"]["firstShortage"]["location"], "rau")
        self.assertEqual(body["summary"]["firstShortage"]["shortage"], 6)
        self.assertTrue(all(d["cancelled"] for d in body["deliveries"]))

    def test_missing_dataset_returns_500(self) -> None:
        previous = os.environ.get("PICKUPS_DATA_PATH")
        try:
            os.environ["PICKUPS_DATA_PATH"] = str(ROOT_DIR / "data" / "does_not_exist.json")
            response = self.client.get("/api/pickups")
            self.assertEqual(response.status_code, 500)
            self.assertIn("Could not read pickup scenario file", response.json()["detail"])
        finally:
            if previous is None:
                os.environ.pop("PICKUPS_DATA_PATH", None)
            else:
                os.environ["PICKUPS_DATA_PATH"] = previous

    def test_invalid_json_returns_500(self) -> None:
        previous = os.environ.get("PICKUPS_DATA_PATH")
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tmp:
            tmp.write("{invalid json")
            tmp_path = Path(tmp.name)
        try:
            os.environ["PICKUPS_DATA_PATH"] = str(tmp_path)
            response = self.client.get("/api/scenario")
            self.assertEqual(response.status_code, 500)
            self.assertIn("Invalid JSON", response.json()["detail"])
        finally:
            tmp_path.unlink(missing_ok=True)
            if previous is None:
                os.environ.pop("PICKUPS_DATA_PATH", None)
            else:
                os.environ["PICKUPS_DATA_PATH"] = previous


if __name__ == "__main__":
    unittest.main()
