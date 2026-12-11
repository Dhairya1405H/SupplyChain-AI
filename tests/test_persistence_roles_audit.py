"""Tests for SQLite persistence, role-based access control, and audit logging."""

import json
import os
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from backend.config import DEFAULT_PICKUPS_PATH
from backend.main import app
from backend.persistence import load_session_state


class PersistenceRolesAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self._prev_db = os.environ.get("SUPPLYCHAIN_DB_PATH")
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        self.db_path = Path(tmp.name)
        os.environ["SUPPLYCHAIN_DB_PATH"] = str(self.db_path)
        self.client = TestClient(app)

    def tearDown(self) -> None:
        if self._prev_db is None:
            os.environ.pop("SUPPLYCHAIN_DB_PATH", None)
        else:
            os.environ["SUPPLYCHAIN_DB_PATH"] = self._prev_db
        self.db_path.unlink(missing_ok=True)

    def test_state_persists_across_restarts_without_touching_pickups_json(self) -> None:
        original_raw = DEFAULT_PICKUPS_PATH.read_text(encoding="utf-8")

        put_resp = self.client.put(
            "/api/state",
            headers={"X-User-Role": "purchasing"},
            json={
                "cancelled": True,
                "audit_action": "supplier_status_changed",
                "audit_entity": "Central Cable Supply",
                "audit_before": {"cancelled": False},
                "audit_after": {"cancelled": True},
                "audit_details": "Supplier cancellation recorded.",
            },
        )
        self.assertEqual(put_resp.status_code, 200)

        dispatch_resp = self.client.put(
            "/api/state",
            headers={"X-User-Role": "warehouse"},
            json={
                "manual_dispatches": [{"id": "TX-001", "location": "rau", "units": 6}],
                "audit_action": "manual_dispatch_recorded",
                "audit_entity": "TX-001",
            },
        )
        self.assertEqual(dispatch_resp.status_code, 200)

        app_resp = self.client.post(
            "/api/recovery/approve",
            headers={"X-User-Role": "manager"},
            json={"strategy_id": "mixed_ortools", "supplier_disruption": True, "manager_note": "Approved"},
        )
        self.assertEqual(app_resp.status_code, 200)

        # Simulate server restart by creating a fresh TestClient + reading SQLite directly.
        fresh_client = TestClient(app)
        loaded = fresh_client.get("/api/state").json()
        self.assertTrue(loaded["cancelled"])
        self.assertEqual(len(loaded["manual_dispatches"]), 1)
        self.assertEqual(loaded["manual_dispatches"][0]["id"], "TX-001")
        self.assertEqual(len(loaded["decision_history"]), 1)
        self.assertEqual(loaded["decision_history"][0]["approved_strategy_id"], "mixed_ortools")

        # Confirm direct SQLite read matches and data/pickups.json was untouched.
        direct = load_session_state()
        self.assertTrue(direct["cancelled"])
        self.assertEqual(DEFAULT_PICKUPS_PATH.read_text(encoding="utf-8"), original_raw)

    def test_role_permissions_enforced_on_backend_with_403(self) -> None:
        # Purchasing cannot approve/reject (403)
        r_purch = self.client.post(
            "/api/recovery/approve",
            headers={"X-User-Role": "purchasing"},
            json={"strategy_id": "mixed_ortools", "supplier_disruption": True},
        )
        self.assertEqual(r_purch.status_code, 403)

        # Shop cannot run recovery plan (403)
        r_shop = self.client.post(
            "/api/recovery/plan",
            headers={"X-User-Role": "shop"},
            json={"supplier_disruption": True},
        )
        self.assertEqual(r_shop.status_code, 403)

        # Warehouse cannot run recovery plan or approve (403)
        r_wh = self.client.post(
            "/api/recovery/compare",
            headers={"X-User-Role": "warehouse"},
            json={"supplier_disruption": True},
        )
        self.assertEqual(r_wh.status_code, 403)

        # Unknown role rejected (403)
        r_unknown = self.client.get("/api/audit-log", headers={"X-User-Role": "hacker"})
        self.assertEqual(r_unknown.status_code, 403)

        # Manager succeeds (200)
        r_mgr = self.client.post(
            "/api/recovery/approve",
            headers={"X-User-Role": "manager"},
            json={"strategy_id": "mixed_ortools", "supplier_disruption": True},
        )
        self.assertEqual(r_mgr.status_code, 200)

    def test_audit_log_records_and_filters_entries(self) -> None:
        self.client.post(
            "/api/recovery/plan",
            headers={"X-User-Role": "purchasing"},
            json={"supplier_disruption": True},
        )
        self.client.post(
            "/api/recovery/approve",
            headers={"X-User-Role": "manager"},
            json={"strategy_id": "mixed_ortools", "supplier_disruption": True, "manager_note": "Signed off"},
        )
        self.client.post(
            "/api/recovery/approve",
            headers={"X-User-Role": "shop"},
            json={"strategy_id": "mixed_ortools", "supplier_disruption": True},
        )

        all_logs = self.client.get("/api/audit-log").json()
        self.assertGreaterEqual(all_logs["count"], 3)
        actions = {e["action"] for e in all_logs["entries"]}
        self.assertIn("recovery_plan_generated", actions)
        self.assertIn("manager_approved", actions)
        self.assertIn("role_permission_denied", actions)

        mgr_only = self.client.get("/api/audit-log?role=manager").json()
        self.assertTrue(all(e["actor_role"] == "manager" for e in mgr_only["entries"]))

        search_res = self.client.get("/api/audit-log?search=Signed%20off").json()
        self.assertEqual(search_res["count"], 1)
        self.assertEqual(search_res["entries"][0]["action"], "manager_approved")

    def test_cors_allows_x_user_role_header(self) -> None:
        resp = self.client.options(
            "/api/state",
            headers={
                "Origin": "http://127.0.0.1:8000",
                "Access-Control-Request-Method": "PUT",
                "Access-Control-Request-Headers": "Content-Type, X-User-Role",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("x-user-role", resp.headers.get("access-control-allow-headers", "").lower())


if __name__ == "__main__":
    unittest.main()
