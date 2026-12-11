"""Tests for Alternatives Comparison and Manager Approval."""

from copy import deepcopy
import json
import unittest

from fastapi.testclient import TestClient

from backend.alternatives import approve_alternative, compare_alternatives
from backend.config import DEFAULT_PICKUPS_PATH
from backend.main import app
from backend.optimizer import OptimizationError
from backend.schemas import AlternativesCompareResponse, ManagerApproveResponse


class AlternativesUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.scenario = json.loads(DEFAULT_PICKUPS_PATH.read_text(encoding="utf-8"))

    def test_compare_four_strategies_on_challenge_data(self) -> None:
        result = compare_alternatives(self.scenario, supplier_disruption=True)
        by_id = {s["strategy_id"]: s for s in result["strategies"]}

        self.assertEqual(set(by_id.keys()), {"do_nothing", "warehouse_transfer", "backup_supplier", "mixed_ortools"})

        # A. Do Nothing
        self.assertEqual(by_id["do_nothing"]["orders_fully_covered"], 3)
        self.assertEqual(by_id["do_nothing"]["orders_remaining_at_risk"], 3)
        self.assertEqual(by_id["do_nothing"]["total_recovery_cost"], 0)

        # B. Warehouse Transfer only (12 units at depot -> covers PU-216 (8 order units) with 6 transferred units for 120 INR)
        self.assertEqual(by_id["warehouse_transfer"]["orders_fully_covered"], 4)
        self.assertEqual(by_id["warehouse_transfer"]["orders_remaining_at_risk"], 2)
        self.assertEqual(by_id["warehouse_transfer"]["total_recovery_cost"], 120)

        # C. Backup Supplier only (24 units at 40 INR/unit -> 6/6 covered for 960 INR)
        self.assertEqual(by_id["backup_supplier"]["orders_fully_covered"], 6)
        self.assertEqual(by_id["backup_supplier"]["total_recovery_cost"], 960)

        # D. OR-Tools Mixed (6/6 covered for 720 INR -> recommended over backup_supplier)
        self.assertEqual(by_id["mixed_ortools"]["orders_fully_covered"], 6)
        self.assertEqual(by_id["mixed_ortools"]["total_recovery_cost"], 720)
        self.assertEqual(result["recommended_strategy_id"], "mixed_ortools")
        self.assertEqual(result["tie_disclosure"], "")
        self.assertIn("advisory", result["advisory_disclaimer"].lower())

    def test_tie_disclosure_when_strategies_tie(self) -> None:
        fixture = deepcopy(self.scenario)
        # Remove warehouse quote so Backup Supplier and OR-Tools Mixed tie identically.
        fixture["quotes"] = [q for q in fixture["quotes"] if q["id"] == "Q-22"]
        result = compare_alternatives(fixture, supplier_disruption=True)
        self.assertIn("tied", result["tie_disclosure"].lower())
        self.assertIn("Backup Supplier", result["tie_disclosure"])
        self.assertIn("OR-Tools Mixed Recovery Plan", result["tie_disclosure"])

    def test_manager_approval_advisory_and_call_list(self) -> None:
        decision = approve_alternative(
            self.scenario,
            strategy_id="warehouse_transfer",
            supplier_disruption=True,
            manager_note="Use depot stock first, call Rau customers.",
        )
        self.assertEqual(decision["approval_status"], "approved_advisory")
        self.assertEqual(decision["approved_strategy_id"], "warehouse_transfer")
        self.assertEqual(decision["orders_fully_covered"], 4)
        self.assertEqual(decision["orders_remaining_at_risk"], 2)
        self.assertEqual(len(decision["customer_call_list"]), 2)
        self.assertTrue(len(decision["staff_instructions"]) >= 1)
        self.assertIn("no real purchase", decision["advisory_disclaimer"].lower())

    def test_unknown_strategy_raises_error(self) -> None:
        with self.assertRaises(OptimizationError):
            approve_alternative(self.scenario, strategy_id="nonexistent")

    def test_rejection_requires_reason_and_uses_demo_clock(self) -> None:
        with self.assertRaises(OptimizationError):
            approve_alternative(
                self.scenario,
                strategy_id="warehouse_transfer",
                decision="rejected",
                manager_note="   ",
            )
        rejected = approve_alternative(
            self.scenario,
            strategy_id="warehouse_transfer",
            decision="rejected",
            demo_clock="2027-03-25T11:30",
            manager_note="Leaves PU-218 and PU-219 uncovered.",
        )
        self.assertEqual(rejected["approval_status"], "rejected_advisory")
        self.assertEqual(rejected["decision"], "rejected")
        self.assertEqual(rejected["decision_timestamp"], "2027-03-25T11:30")
        self.assertEqual(rejected["staff_instructions"], [])

    def test_comparison_recalculates_with_budget_disruption_and_eta(self) -> None:
        tight = compare_alternatives(self.scenario, supplier_disruption=True, budget=400)
        by_id_tight = {s["strategy_id"]: s for s in tight["strategies"]}
        self.assertEqual(by_id_tight["mixed_ortools"]["orders_fully_covered"], 5)
        self.assertEqual(by_id_tight["mixed_ortools"]["total_recovery_cost"], 400)

        normal = compare_alternatives(self.scenario, supplier_disruption=False)
        by_id_normal = {s["strategy_id"]: s for s in normal["strategies"]}
        self.assertEqual(by_id_normal["do_nothing"]["orders_fully_covered"], 6)
        self.assertEqual(by_id_normal["do_nothing"]["total_recovery_cost"], 0)

        # Even with supplier_disruption=False, delaying PO-461 past PU-216 puts PU-216 at risk (5/6 covered),
        # while PO-461 still arrives before PU-218!
        delayed = compare_alternatives(
            self.scenario,
            supplier_disruption=False,
            delivery_updates={"PO-461": {"delay_minutes": 1560}},
        )
        by_id_delayed = {s["strategy_id"]: s for s in delayed["strategies"]}
        self.assertEqual(by_id_delayed["do_nothing"]["orders_fully_covered"], 5)
        self.assertEqual(by_id_delayed["mixed_ortools"]["orders_fully_covered"], 6)

    def test_uploaded_excel_and_challenge_data_produce_separate_comparisons(self) -> None:
        uploaded = {
            "name": "Uploaded Scenario",
            "start": "2027-04-01",
            "days": 5,
            "product": "Uploaded Cable",
            "supplier": "Sup X",
            "budget": 500,
            "locations": [{"id": "s1", "name": "Shop 1", "stock": 2, "kind": "shop"}],
            "orders": [{"id": "U-1", "location": "s1", "units": 6, "due": "2027-04-01T15:00"}],
            "deliveries": [],
            "quotes": [
                {
                    "id": "Q-U1",
                    "kind": "backup supplier",
                    "source": "Backup X",
                    "destinations": ["s1"],
                    "capacity": 10,
                    "eta": "2027-04-01T10:00",
                    "costPerUnit": 25,
                }
            ],
        }
        up_cmp = compare_alternatives(uploaded, supplier_disruption=True)
        self.assertEqual(up_cmp["scenario_name"], "Uploaded Scenario")
        self.assertEqual(up_cmp["recommended_strategy_id"], "backup_supplier")
        by_id = {s["strategy_id"]: s for s in up_cmp["strategies"]}
        self.assertEqual(by_id["do_nothing"]["orders_fully_covered"], 0)
        self.assertEqual(by_id["backup_supplier"]["orders_fully_covered"], 1)
        self.assertEqual(by_id["backup_supplier"]["total_recovery_cost"], 100)


class AlternativesApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def test_compare_and_approve_endpoints(self) -> None:
        cmp_resp = self.client.post(
            "/api/recovery/compare",
            json={"supplier_disruption": True, "demo_clock": "2027-03-25T09:00"},
        )
        self.assertEqual(cmp_resp.status_code, 200)
        parsed_cmp = AlternativesCompareResponse(**cmp_resp.json())
        self.assertEqual(parsed_cmp.recommended_strategy_id, "mixed_ortools")

        app_resp = self.client.post(
            "/api/recovery/approve",
            json={"strategy_id": "mixed_ortools", "supplier_disruption": True, "manager_note": "Approved"},
        )
        self.assertEqual(app_resp.status_code, 200)
        parsed_app = ManagerApproveResponse(**app_resp.json())
        self.assertEqual(parsed_app.orders_fully_covered, 6)
        self.assertEqual(parsed_app.customer_call_list, [])

    def test_approve_invalid_strategy_and_empty_reject_return_400(self) -> None:
        resp = self.client.post(
            "/api/recovery/approve",
            json={"strategy_id": "invalid_id", "supplier_disruption": True},
        )
        self.assertEqual(resp.status_code, 400)

        reject_empty = self.client.post(
            "/api/recovery/approve",
            json={"strategy_id": "mixed_ortools", "decision": "rejected", "manager_note": ""},
        )
        self.assertEqual(reject_empty.status_code, 400)
        self.assertIn("non-empty reason", reject_empty.json()["detail"].lower())


if __name__ == "__main__":
    unittest.main()
