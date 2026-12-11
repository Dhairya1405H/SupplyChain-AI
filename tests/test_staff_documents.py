"""Tests for Staff Action Documents (Pick Slips, Receiving Notes, Call List, Instructions)."""

from copy import deepcopy
import json
import unittest

from fastapi.testclient import TestClient

from backend.config import DEFAULT_PICKUPS_PATH
from backend.main import app
from backend.optimizer import OptimizationError
from backend.schemas import StaffDocumentsResponse
from backend.staff_documents import generate_staff_documents


class StaffDocumentsUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.scenario = json.loads(DEFAULT_PICKUPS_PATH.read_text(encoding="utf-8"))

    def test_draft_vs_manager_approved_and_no_backup_in_pick_slips(self) -> None:
        draft = generate_staff_documents(
            self.scenario,
            strategy_id="mixed_ortools",
            supplier_disruption=True,
            demo_clock="2027-03-25T10:15",
        )
        self.assertFalse(draft["is_manager_approved"])
        self.assertEqual(draft["approval_status"], "Draft — not manager approved")
        self.assertEqual(draft["demo_clock"], "2027-03-25T10:15")

        # Pick slips must ONLY include warehouse stock (depot / Q-17), never backup supplier Q-22.
        self.assertTrue(len(draft["pick_slips"]) >= 1)
        for slip in draft["pick_slips"]:
            self.assertEqual(slip["source_warehouse_id"], "depot")
            self.assertEqual(slip["quote_id"], "Q-17")
            self.assertEqual(slip["created_at"], "2027-03-25T10:15")

        # Receiving notes include both warehouse transfer and backup supplier arrivals.
        sources = {rn["expected_source"] for rn in draft["receiving_notes"]}
        self.assertIn("Indore warehouse", sources)
        self.assertIn("Palasia Electrical Wholesale", sources)
        for rn in draft["receiving_notes"]:
            self.assertIsNone(rn["received_quantity"])
            self.assertIsNone(rn["difference_shortage"])

        approved = generate_staff_documents(
            self.scenario,
            strategy_id="mixed_ortools",
            supplier_disruption=True,
            approved_strategy_id="mixed_ortools",
            approval_status="approved_advisory",
        )
        self.assertTrue(approved["is_manager_approved"])
        self.assertEqual(approved["approval_status"], "Manager Approved (Advisory)")

    def test_call_list_never_invents_contact_details(self) -> None:
        docs = generate_staff_documents(
            self.scenario,
            strategy_id="warehouse_transfer",
            supplier_disruption=True,
        )
        self.assertEqual(len(docs["customer_call_list"]), 2)
        for item in docs["customer_call_list"]:
            self.assertEqual(item["customer_contact"], "Contact details not provided")

        custom = deepcopy(self.scenario)
        for o in custom["orders"]:
            if o["id"] == "PU-218":
                o["customer_name"] = "Asha Patel"
                o["phone"] = "98765-00000"
        docs_custom = generate_staff_documents(
            custom,
            strategy_id="warehouse_transfer",
            supplier_disruption=True,
        )
        by_id = {c["order_id"]: c for c in docs_custom["customer_call_list"]}
        self.assertEqual(by_id["PU-218"]["customer_contact"], "Asha Patel (98765-00000)")
        self.assertEqual(by_id["PU-219"]["customer_contact"], "Contact details not provided")

    def test_invalid_strategy_raises_error(self) -> None:
        with self.assertRaises(OptimizationError):
            generate_staff_documents(self.scenario, strategy_id="unknown_plan")


class StaffDocumentsApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def test_post_staff_documents_endpoint(self) -> None:
        resp = self.client.post(
            "/api/staff/documents",
            json={
                "strategy_id": "mixed_ortools",
                "supplier_disruption": True,
                "demo_clock": "2027-03-25T10:30",
            },
        )
        self.assertEqual(resp.status_code, 200)
        parsed = StaffDocumentsResponse(**resp.json())
        self.assertEqual(parsed.approval_status, "Draft — not manager approved")
        self.assertEqual(parsed.customer_call_list, [])
        self.assertTrue(len(parsed.pick_slips) >= 1)
        self.assertTrue(len(parsed.receiving_notes) >= 2)

    def test_post_staff_documents_invalid_strategy_returns_400(self) -> None:
        resp = self.client.post(
            "/api/staff/documents",
            json={"strategy_id": "bad_id", "supplier_disruption": True},
        )
        self.assertEqual(resp.status_code, 400)


if __name__ == "__main__":
    unittest.main()
