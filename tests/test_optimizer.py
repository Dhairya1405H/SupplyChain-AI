"""Comprehensive Phase 2 tests for OR-Tools recovery optimization and /api/recovery/plan."""

from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from backend.config import DEFAULT_PICKUPS_PATH
from backend.main import app
from backend.operations import pickup_board
from backend.optimizer import OptimizationError, build_recovery_plan, optimize_recovery
from backend.schemas import RecoveryPlanResponse
from tests.test_pickups_backend import run_js_operations


class OptimizerUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.scenario = json.loads(DEFAULT_PICKUPS_PATH.read_text(encoding="utf-8"))

    def _assert_board_matches(self, scenario: dict, cancelled: bool, result: dict) -> None:
        py_board = pickup_board(scenario, cancelled=cancelled, dispatches=result["dispatches"])
        js = run_js_operations(scenario, cancelled=cancelled, dispatches=result["dispatches"])
        self.assertEqual(py_board, js["board"])
        self.assertEqual(
            [o["atRisk"] for o in result["orders"]],
            [o["atRisk"] for o in py_board],
        )

    def test_01_normal_scenario_without_disruption(self) -> None:
        plan = build_recovery_plan(self.scenario, supplier_disruption=False)
        self.assertEqual(plan["solver_status"], "optimal")
        self.assertEqual(plan["total_recovery_cost"], 0)
        self.assertEqual(plan["remaining_budget"], 1200)
        self.assertEqual(plan["recovery_actions"], [])
        self.assertEqual(plan["pickup_summary"]["orders_already_covered_before_recovery"], 6)
        self.assertEqual(plan["pickup_summary"]["orders_newly_recovered"], 0)
        self.assertEqual(plan["pickup_summary"]["orders_remaining_at_risk"], 0)

    def test_02_supplier_disruption_recovers_all_orders(self) -> None:
        plan = build_recovery_plan(self.scenario, supplier_disruption=True)
        self.assertEqual(plan["solver_status"], "optimal")
        self.assertEqual(plan["total_recovery_cost"], 720)
        self.assertEqual(plan["remaining_budget"], 480)
        self.assertEqual(plan["pickup_summary"]["orders_already_covered_before_recovery"], 3)
        self.assertEqual(plan["pickup_summary"]["orders_newly_recovered"], 3)
        self.assertEqual(plan["pickup_summary"]["orders_fully_covered_after_recovery"], 6)
        self.assertEqual(plan["pickup_summary"]["orders_remaining_at_risk"], 0)
        self.assertEqual(plan["pickup_summary"]["total_pickup_units_recovered"], 26)

        result = optimize_recovery(self.scenario, cancelled=True)
        self._assert_board_matches(self.scenario, True, result)

    def test_03_04_quote_capacities_respected(self) -> None:
        result = optimize_recovery(self.scenario, cancelled=True)
        q_usage = {item["id"]: item for item in result["quoteUsage"]}
        self.assertLessEqual(q_usage["Q-17"]["dispatched"], 12)
        self.assertLessEqual(q_usage["Q-22"]["dispatched"], 24)
        self.assertEqual(q_usage["Q-17"]["dispatched"], 12)
        self.assertEqual(q_usage["Q-22"]["dispatched"], 12)
        self._assert_board_matches(self.scenario, True, result)

    def test_05_shared_quote_capacity_across_multiple_orders(self) -> None:
        fixture = deepcopy(self.scenario)
        # Only Q-22 available, capacity capped at 14 -> must share across rau and vijay.
        fixture["quotes"] = [q for q in fixture["quotes"] if q["id"] == "Q-22"]
        fixture["quotes"][0]["capacity"] = 14
        result = optimize_recovery(fixture, cancelled=True)
        self.assertEqual(sum(d["units"] for d in result["dispatches"]), 14)
        self.assertEqual(result["summary"]["coveredCount"], 5)
        self._assert_board_matches(fixture, True, result)

    def test_06_shared_warehouse_inventory_across_multiple_quotes(self) -> None:
        fixture = deepcopy(self.scenario)
        # Two quotes both sourcing from depot (stock=12) with combined capacity 20.
        fixture["quotes"] = [
            {
                "id": "Q-17A",
                "kind": "warehouse transfer",
                "source": "depot",
                "destinations": ["rau"],
                "capacity": 10,
                "eta": "2027-03-26T10:00",
                "costPerUnit": 20,
            },
            {
                "id": "Q-17B",
                "kind": "warehouse transfer",
                "source": "depot",
                "destinations": ["vijay"],
                "capacity": 10,
                "eta": "2027-03-26T10:00",
                "costPerUnit": 20,
            },
        ]
        result = optimize_recovery(fixture, cancelled=True)
        wh = {item["id"]: item for item in result["warehouseUsage"]}
        self.assertLessEqual(wh["depot"]["dispatched"], 12)
        self.assertEqual(wh["depot"]["dispatched"], 6)  # PU-216 (6 units) at rau
        self._assert_board_matches(fixture, True, result)

    def test_07_recovery_budget_limit(self) -> None:
        plan = build_recovery_plan(self.scenario, supplier_disruption=True, budget=400)
        self.assertLessEqual(plan["total_recovery_cost"], 400)
        # Lexicographic Priority 2 (max recovered units) recovers PU-216 (8) + PU-218 (10)
        # for 400 INR rather than PU-216 (8) + PU-219 (8) for 320 INR.
        self.assertEqual(plan["total_recovery_cost"], 400)
        self.assertEqual(plan["remaining_budget"], 0)
        self.assertEqual(plan["pickup_summary"]["orders_fully_covered_after_recovery"], 5)
        self.assertEqual(plan["pickup_summary"]["orders_remaining_at_risk"], 1)
        self.assertEqual(plan["unrecovered_orders"][0]["order_id"], "PU-219")

    def test_08_insufficient_warehouse_stock(self) -> None:
        fixture = deepcopy(self.scenario)
        for loc in fixture["locations"]:
            if loc["id"] == "depot":
                loc["stock"] = 4
        fixture["quotes"] = [q for q in fixture["quotes"] if q["id"] == "Q-17"]
        plan = build_recovery_plan(fixture, supplier_disruption=True)
        self.assertEqual(plan["pickup_summary"]["orders_newly_recovered"], 0)
        self.assertEqual(plan["pickup_summary"]["orders_remaining_at_risk"], 3)
        self.assertIn("warehouse stock is insufficient", plan["unrecovered_orders"][0]["reason"].lower())

    def test_09_recovery_arrival_after_pickup_deadline(self) -> None:
        fixture = deepcopy(self.scenario)
        for quote in fixture["quotes"]:
            quote["eta"] = "2027-03-26T13:00"  # After PU-216 due (12:00)
        plan = build_recovery_plan(fixture, supplier_disruption=True)
        unrecovered_by_id = {o["order_id"]: o for o in plan["unrecovered_orders"]}
        self.assertIn("PU-216", unrecovered_by_id)
        self.assertIn("too late", unrecovered_by_id["PU-216"]["reason"].lower())

    def test_10_competing_orders_lexicographic_priority(self) -> None:
        # Two orders at different shops compete for 8 units of capacity:
        # Order A needs 4 units, Order B needs 6 units, Order C needs 8 units.
        # Priority 1 (max orders): A+B (2 orders) beats C (1 order).
        # If only A (4 units) and B (6 units) with cap=6: Priority 2 (max units) picks B (6 > 4).
        fixture = {
            "name": "Competition Test",
            "start": "2027-03-25",
            "days": 3,
            "product": "Cable",
            "supplier": "S1",
            "budget": 1000,
            "locations": [
                {"id": "s1", "name": "Shop 1", "stock": 0, "kind": "shop"},
                {"id": "s2", "name": "Shop 2", "stock": 0, "kind": "shop"},
            ],
            "orders": [
                {"id": "O-4", "location": "s1", "units": 4, "due": "2027-03-25T12:00"},
                {"id": "O-6", "location": "s2", "units": 6, "due": "2027-03-25T12:00"},
            ],
            "deliveries": [],
            "quotes": [
                {
                    "id": "Q-1",
                    "kind": "backup supplier",
                    "source": "Backup",
                    "destinations": ["s1", "s2"],
                    "capacity": 6,
                    "eta": "2027-03-25T10:00",
                    "costPerUnit": 10,
                }
            ],
        }
        result = optimize_recovery(fixture, cancelled=True)
        # Only 1 order can be saved with cap=6; Priority 2 maximizes units -> picks O-6 (6 units).
        covered = [o["id"] for o in result["orders"] if not o["atRisk"]]
        self.assertEqual(covered, ["O-6"])
        self._assert_board_matches(fixture, True, result)

    def test_11_12_partial_coverage_never_marked_recovered(self) -> None:
        # Budget=100 allows at most 5 units on Q-17 (₹20/unit), but PU-216 needs 6 units.
        plan = build_recovery_plan(self.scenario, supplier_disruption=True, budget=100)
        self.assertEqual(plan["pickup_summary"]["orders_already_covered_before_recovery"], 3)
        self.assertEqual(plan["pickup_summary"]["orders_newly_recovered"], 0)
        self.assertEqual(plan["pickup_summary"]["orders_remaining_at_risk"], 3)
        self.assertEqual(plan["total_recovery_cost"], 0)

    def test_13_infeasible_optimization_raises_error(self) -> None:
        with self.assertRaises(OptimizationError):
            optimize_recovery(
                self.scenario,
                cancelled=True,
                budget=0,
                protected_orders=["PU-216"],
            )

    def test_14_invalid_or_missing_dataset_fields_raises_error(self) -> None:
        bad_timestamp = deepcopy(self.scenario)
        bad_timestamp["quotes"][0]["eta"] = "not-a-timestamp"
        with self.assertRaises(OptimizationError):
            build_recovery_plan(bad_timestamp)

        negative_cap = deepcopy(self.scenario)
        negative_cap["quotes"][0]["capacity"] = -5
        with self.assertRaises(OptimizationError):
            build_recovery_plan(negative_cap)

    def test_15_16_deterministic_and_no_input_mutation(self) -> None:
        snapshot = deepcopy(self.scenario)
        plan_a = build_recovery_plan(self.scenario, supplier_disruption=True)
        plan_b = build_recovery_plan(self.scenario, supplier_disruption=True)
        self.assertEqual(plan_a, plan_b)
        self.assertEqual(self.scenario, snapshot)

    def test_17_18_recovery_plan_api_schema_and_status_distinction(self) -> None:
        client = TestClient(app)
        response = client.post("/api/recovery/plan", json={"supplier_disruption": True})
        self.assertEqual(response.status_code, 200)
        parsed = RecoveryPlanResponse(**response.json())
        self.assertEqual(parsed.solver_status, "optimal")
        self.assertEqual(parsed.pickup_summary.orders_already_covered_before_recovery, 3)
        self.assertEqual(parsed.pickup_summary.orders_newly_recovered, 3)
        self.assertEqual(parsed.pickup_summary.orders_remaining_at_risk, 0)

        statuses = {item.order_id: item.status for item in parsed.order_statuses}
        self.assertEqual(statuses["PU-214"], "already_covered")
        self.assertEqual(statuses["PU-215"], "already_covered")
        self.assertEqual(statuses["PU-217"], "already_covered")
        self.assertEqual(statuses["PU-216"], "newly_recovered")
        self.assertEqual(statuses["PU-218"], "newly_recovered")
        self.assertEqual(statuses["PU-219"], "newly_recovered")

    def test_recovery_plan_invalid_request_returns_422(self) -> None:
        client = TestClient(app)
        response = client.post("/api/recovery/plan", json={"budget": -10})
        self.assertEqual(response.status_code, 422)

    def test_recovery_plan_cors_allows_frontend_origin(self) -> None:
        client = TestClient(app)
        response = client.options(
            "/api/recovery/plan",
            headers={
                "Origin": "http://127.0.0.1:8000",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers.get("access-control-allow-origin"),
            "http://127.0.0.1:8000",
        )

    def test_empty_quotes_returns_unavailable_recovery_plan(self) -> None:
        fixture = deepcopy(self.scenario)
        fixture["quotes"] = []
        plan = build_recovery_plan(fixture, supplier_disruption=True)
        self.assertEqual(plan["solver_status"], "optimal")
        self.assertEqual(plan["recovery_actions"], [])
        self.assertEqual(plan["total_recovery_cost"], 0)
        self.assertEqual(plan["pickup_summary"]["orders_newly_recovered"], 0)
        self.assertEqual(plan["pickup_summary"]["orders_remaining_at_risk"], 3)
        self.assertTrue(
            all("no recovery quote" in o["reason"].lower() for o in plan["unrecovered_orders"])
        )

    def test_api_empty_quotes_via_temp_fixture(self) -> None:
        fixture = deepcopy(self.scenario)
        fixture["quotes"] = []
        previous = os.environ.get("PICKUPS_DATA_PATH")
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tmp:
            json.dump(fixture, tmp)
            tmp_path = Path(tmp.name)
        try:
            os.environ["PICKUPS_DATA_PATH"] = str(tmp_path)
            client = TestClient(app)
            response = client.post("/api/recovery/plan", json={"supplier_disruption": True})
            self.assertEqual(response.status_code, 200)
            parsed = RecoveryPlanResponse(**response.json())
            self.assertEqual(parsed.recovery_actions, [])
            self.assertEqual(parsed.pickup_summary.orders_remaining_at_risk, 3)
        finally:
            tmp_path.unlink(missing_ok=True)
            if previous is None:
                os.environ.pop("PICKUPS_DATA_PATH", None)
            else:
                os.environ["PICKUPS_DATA_PATH"] = previous

    def test_api_zero_budget_leaves_orders_unrecovered(self) -> None:
        client = TestClient(app)
        response = client.post(
            "/api/recovery/plan",
            json={"supplier_disruption": True, "budget": 0},
        )
        self.assertEqual(response.status_code, 200)
        parsed = RecoveryPlanResponse(**response.json())
        self.assertEqual(parsed.available_budget, 0)
        self.assertEqual(parsed.total_recovery_cost, 0)
        self.assertEqual(parsed.remaining_budget, 0)
        self.assertEqual(parsed.recovery_actions, [])
        self.assertEqual(parsed.pickup_summary.orders_newly_recovered, 0)
        self.assertEqual(parsed.pickup_summary.orders_remaining_at_risk, 3)
        self.assertTrue(
            all("budget is insufficient" in o.reason.lower() for o in parsed.unrecovered_orders)
        )

    def test_api_repeated_recovery_plan_requests_are_deterministic(self) -> None:
        client = TestClient(app)
        r1 = client.post("/api/recovery/plan", json={"supplier_disruption": True})
        r2 = client.post("/api/recovery/plan", json={"supplier_disruption": True})
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r1.json(), r2.json())

    def test_api_invalid_request_types_and_bad_dataset_return_4xx(self) -> None:
        client = TestClient(app)
        bad_bool = client.post("/api/recovery/plan", json={"supplier_disruption": "not-a-bool"})
        self.assertEqual(bad_bool.status_code, 422)

        fixture = deepcopy(self.scenario)
        fixture["quotes"][0]["eta"] = "invalid-eta"
        previous = os.environ.get("PICKUPS_DATA_PATH")
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tmp:
            json.dump(fixture, tmp)
            tmp_path = Path(tmp.name)
        try:
            os.environ["PICKUPS_DATA_PATH"] = str(tmp_path)
            bad_data = client.post("/api/recovery/plan", json={"supplier_disruption": True})
            self.assertEqual(bad_data.status_code, 400)
            self.assertIn("Invalid ISO timestamp", bad_data.json()["detail"])
        finally:
            tmp_path.unlink(missing_ok=True)
            if previous is None:
                os.environ.pop("PICKUPS_DATA_PATH", None)
            else:
                os.environ["PICKUPS_DATA_PATH"] = previous


if __name__ == "__main__":
    unittest.main()
