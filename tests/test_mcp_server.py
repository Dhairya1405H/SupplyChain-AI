"""Tests for the isolated SupplyChain-AI MCP server (Phase 1)."""

import os
from pathlib import Path
import tempfile
import unittest

import anyio
from fastapi.testclient import TestClient

from backend.config import DEFAULT_PICKUPS_PATH
from backend.main import app
from backend.mcp_server import (
    MCPValidationError,
    compare_recovery_alternatives,
    generate_recovery_plan,
    get_at_risk_pickups,
    get_inventory_status,
    get_scenario,
    get_supplier_status,
    get_warehouse_stock,
    mcp,
)
from backend.persistence import save_session_state


def _sample_uploaded_scenario() -> dict:
    return {
        "name": "Uploaded Excel Scenario A",
        "start": "2026-04-01",
        "days": 5,
        "product": "Industrial Sensor",
        "supplier": "Alpha Sensors Ltd",
        "budget": 500,
        "locations": [
            {"id": "depot_x", "name": "Depot X", "kind": "warehouse", "stock": 8},
            {"id": "shop_x", "name": "Shop X", "kind": "shop", "stock": 1},
        ],
        "orders": [
            {"id": "EX-901", "location": "shop_x", "units": 5, "due": "2026-04-02T12:00"},
        ],
        "deliveries": [
            {
                "id": "DEL-901",
                "supplier": "Alpha Sensors Ltd",
                "location": "shop_x",
                "units": 4,
                "dispatch": "2026-04-01T08:00",
                "eta": "2026-04-02T09:00",
                "status": "scheduled",
            }
        ],
        "quotes": [
            {
                "id": "Q-X1",
                "kind": "warehouse_transfer",
                "source": "depot_x",
                "destinations": ["shop_x"],
                "capacity": 8,
                "costPerUnit": 10,
                "eta": "2026-04-02T10:00",
            }
        ],
    }


class MCPServerPhase1Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._prev_db = os.environ.get("SUPPLYCHAIN_DB_PATH")
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        self.db_path = Path(tmp.name)
        os.environ["SUPPLYCHAIN_DB_PATH"] = str(self.db_path)

    def tearDown(self) -> None:
        if self._prev_db is None:
            os.environ.pop("SUPPLYCHAIN_DB_PATH", None)
        else:
            os.environ["SUPPLYCHAIN_DB_PATH"] = self._prev_db
        self.db_path.unlink(missing_ok=True)

    def test_mcp_tool_registry_and_no_mutating_tools(self) -> None:
        tools = anyio.run(mcp.list_tools)
        names = {t.name for t in tools}
        expected = {
            "get_scenario",
            "get_inventory_status",
            "get_at_risk_pickups",
            "get_supplier_status",
            "get_warehouse_stock",
            "compare_recovery_alternatives",
            "generate_recovery_plan",
        }
        self.assertEqual(names, expected)
        for forbidden in ("approve", "reject", "dispatch", "reset", "confirm"):
            self.assertFalse(any(forbidden in n for n in names), f"Unexpected mutating tool matching: {forbidden}")

    def test_get_scenario_and_inventory_status(self) -> None:
        raw_before = DEFAULT_PICKUPS_PATH.read_text(encoding="utf-8")
        sc = get_scenario()
        self.assertEqual(sc["scenario_name"], "Seven Days Without a Supplier")
        self.assertEqual(sc["data_source"], "original")
        self.assertTrue(sc["simulated_data"])
        self.assertEqual(len(sc["orders"]), 6)

        inv = get_inventory_status(cancelled=True)
        self.assertTrue(inv["simulated_data"])
        self.assertEqual(inv["product_summary"]["warehouse_stock"], 12)
        self.assertEqual(inv["product_summary"]["total_shop_shortage"], 14)
        self.assertEqual(inv["product_summary"]["alarm_level"], "RED")
        self.assertEqual(DEFAULT_PICKUPS_PATH.read_text(encoding="utf-8"), raw_before)

    def test_get_at_risk_pickups_supplier_and_warehouse_stock(self) -> None:
        normal_pickups = get_at_risk_pickups(cancelled=False)
        self.assertEqual(normal_pickups["at_risk_count"], 0)
        self.assertEqual(normal_pickups["total_orders"], 6)

        disrupted_pickups = get_at_risk_pickups(cancelled=True)
        self.assertEqual(disrupted_pickups["at_risk_count"], 3)

        sup = get_supplier_status(cancelled=True)
        self.assertEqual(sup["primary_supplier"], "Central Cable Supply")
        self.assertEqual(sorted(sup["cancelled_delivery_ids"]), ["PO-461", "PO-462"])
        self.assertTrue(all(d["status"] == "Cancelled" for d in sup["deliveries"]))

        save_session_state({"manual_dispatches": [{"id": "TX-MCP", "source": "depot", "location": "rau", "units": 2, "eta": "2027-03-26T10:00", "cost": 40}]})
        wh = get_warehouse_stock(cancelled=True)
        self.assertEqual(wh["warehouses"][0]["available_stock"], 10)
        self.assertEqual(wh["warehouses"][0]["opening_stock"], 12)
        self.assertEqual(wh["warehouse_quotes"][0]["id"], "Q-17")

    def test_compare_and_recovery_plan_match_rest_optimizer(self) -> None:
        cmp = compare_recovery_alternatives(supplier_disruption=True)
        self.assertTrue(cmp["simulated_data"])
        self.assertEqual(cmp["recommended_strategy_id"], "mixed_ortools")

        mcp_plan = generate_recovery_plan(supplier_disruption=True)
        client = TestClient(app)
        rest_resp = client.post("/api/recovery/plan", json={"supplier_disruption": True})
        self.assertEqual(rest_resp.status_code, 200)
        rest_plan = rest_resp.json()

        self.assertEqual(mcp_plan["solver_status"], rest_plan["solver_status"])
        self.assertEqual(mcp_plan["total_recovery_cost"], rest_plan["total_recovery_cost"])
        self.assertEqual(mcp_plan["remaining_budget"], rest_plan["remaining_budget"])
        self.assertEqual(mcp_plan["pickup_summary"], rest_plan["pickup_summary"])
        self.assertEqual(len(mcp_plan["recovery_actions"]), len(rest_plan["recovery_actions"]))

        # Verify FastMCP call_tool invocation works end-to-end
        call_res = anyio.run(mcp.call_tool, "generate_recovery_plan", {"supplier_disruption": True})
        self.assertFalse(call_res.is_error)
        self.assertEqual(call_res.structured_content["total_recovery_cost"], rest_plan["total_recovery_cost"])

    def test_scenario_separation_and_input_validation(self) -> None:
        with self.assertRaises(MCPValidationError):
            get_scenario(scenario_source="uploaded")
        with self.assertRaises(MCPValidationError):
            get_scenario(scenario_source="invalid_source")  # type: ignore[arg-type]
        with self.assertRaises(MCPValidationError):
            generate_recovery_plan(supplier_disruption=True, budget=-10)

        uploaded = _sample_uploaded_scenario()
        save_session_state({"active_scenario_source": "uploaded", "uploaded_scenario": uploaded, "cancelled": True})

        active_sc = get_scenario(scenario_source="active")
        self.assertEqual(active_sc["scenario_name"], "Uploaded Excel Scenario A")
        self.assertEqual(active_sc["data_source"], "uploaded")

        # Original remains untouched and isolated
        orig_sc = get_scenario(scenario_source="original")
        self.assertEqual(orig_sc["scenario_name"], "Seven Days Without a Supplier")
        self.assertEqual(orig_sc["data_source"], "original")

        # Optimizer runs cleanly on uploaded scenario without mixing original data
        up_plan = generate_recovery_plan(scenario_source="active", supplier_disruption=True)
        self.assertEqual(up_plan["scenario_name"], "Uploaded Excel Scenario A")
        self.assertEqual(up_plan["solver_status"], "optimal")
        self.assertEqual(up_plan["total_recovery_cost"], 40)

        # Original REST health & pickups endpoints remain intact
        client = TestClient(app)
        self.assertEqual(client.get("/api/health").status_code, 200)
        self.assertEqual(client.get("/api/pickups").status_code, 200)
