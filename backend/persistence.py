"""SQLite persistence, role-based access control, and audit logging for SupplyChain-AI."""

from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from typing import Any

from backend.config import ROOT_DIR

DEFAULT_DB_PATH = ROOT_DIR / "out" / "supplychain_state.db"

ALLOWED_ROLES = ("manager", "purchasing", "shop", "warehouse")

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "recovery_approve": {"manager"},
    "recovery_plan": {"manager", "purchasing"},
    "recovery_compare": {"manager", "purchasing"},
    "workbook_upload": {"manager", "purchasing"},
    "warehouse_excel_upload": {"manager", "warehouse"},
    "manual_dispatch": {"manager", "warehouse"},
    "receiving_update": {"manager", "shop"},
    "stock_monitor": {"manager", "purchasing", "shop", "warehouse"},
    "delivery_tracker": {"manager", "purchasing", "shop", "warehouse"},
    "staff_documents": {"manager", "purchasing", "shop", "warehouse"},
    "state_read": {"manager", "purchasing", "shop", "warehouse"},
    "state_write": {"manager", "purchasing", "shop", "warehouse"},
    "audit_read": {"manager", "purchasing", "shop", "warehouse"},
}


class RolePermissionError(PermissionError):
    """Raised when an actor's role is invalid or not permitted for an action."""


def get_db_path() -> Path:
    override = os.environ.get("SUPPLYCHAIN_DB_PATH")
    return Path(override) if override else DEFAULT_DB_PATH


def _connect() -> sqlite3.Connection:
    db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS session_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            state_json TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            demo_clock TEXT,
            actor_role TEXT NOT NULL,
            action TEXT NOT NULL,
            entity TEXT NOT NULL,
            before_state TEXT,
            after_state TEXT,
            details TEXT
        )
        """
    )
    conn.commit()
    return conn


def default_session_state() -> dict[str, Any]:
    return {
        "cancelled": False,
        "active_scenario_source": "original",
        "uploaded_scenario": None,
        "imported_workbook": None,
        "demo_clock": None,
        "manual_dispatches": [],
        "imported_excel_dispatches": [],
        "delivery_updates": {},
        "stock_delay_updates": {},
        "receiving_counts": {},
        "decision_history": [],
    }


def load_session_state() -> dict[str, Any]:
    """Load persisted session state from SQLite, returning defaults if uninitialized."""
    conn = _connect()
    try:
        row = conn.execute("SELECT state_json FROM session_state WHERE id = 1").fetchone()
        if row is None:
            return default_session_state()
        loaded = json.loads(row["state_json"])
        base = default_session_state()
        base.update(loaded)
        return base
    finally:
        conn.close()


def save_session_state(updates: dict[str, Any]) -> dict[str, Any]:
    """Merge updates into persisted SQLite session state and return the full state."""
    current = load_session_state()
    for key, value in updates.items():
        if key in current:
            current[key] = deepcopy(value)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = _connect()
    try:
        conn.execute(
            """
            INSERT INTO session_state (id, state_json, updated_at)
            VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET state_json = excluded.state_json, updated_at = excluded.updated_at
            """,
            (json.dumps(current), now_iso),
        )
        conn.commit()
    finally:
        conn.close()
    return current


def reset_session_state(actor_role: str = "manager") -> dict[str, Any]:
    """Reset persisted session state to defaults and record an audit entry."""
    before = load_session_state()
    fresh = save_session_state(default_session_state())
    record_audit_event(
        actor_role=actor_role,
        action="session_state_reset",
        entity="session_state",
        demo_clock=before.get("demo_clock"),
        before_state={"cancelled": before.get("cancelled"), "source": before.get("active_scenario_source")},
        after_state={"cancelled": False, "source": "original"},
        details="Persisted session state reset to defaults.",
    )
    return fresh


def record_audit_event(
    *,
    actor_role: str,
    action: str,
    entity: str,
    demo_clock: str | None = None,
    before_state: Any = None,
    after_state: Any = None,
    details: str = "",
) -> dict[str, Any]:
    """Append an immutable audit-log entry to SQLite."""
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    before_str = json.dumps(before_state) if before_state is not None else None
    after_str = json.dumps(after_state) if after_state is not None else None
    conn = _connect()
    try:
        cur = conn.execute(
            """
            INSERT INTO audit_log (timestamp, demo_clock, actor_role, action, entity, before_state, after_state, details)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ts, demo_clock, actor_role, action, entity, before_str, after_str, details),
        )
        conn.commit()
        entry_id = cur.lastrowid
    finally:
        conn.close()
    return {
        "id": entry_id,
        "timestamp": ts,
        "demo_clock": demo_clock,
        "actor_role": actor_role,
        "action": action,
        "entity": entity,
        "before_state": before_str,
        "after_state": after_str,
        "details": details,
    }


def query_audit_log(
    *,
    role: str | None = None,
    action: str | None = None,
    search: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Query audit-log entries newest-first with optional role, action, and text search."""
    clauses: list[str] = []
    params: list[Any] = []
    if role and role.strip():
        clauses.append("actor_role = ?")
        params.append(role.strip().lower())
    if action and action.strip():
        clauses.append("action = ?")
        params.append(action.strip())
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        clauses.append("(entity LIKE ? OR details LIKE ? OR action LIKE ? OR before_state LIKE ? OR after_state LIKE ?)")
        params.extend([pattern, pattern, pattern, pattern, pattern])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"SELECT * FROM audit_log {where_sql} ORDER BY id DESC LIMIT ?"
    params.append(max(1, min(limit, 500)))

    conn = _connect()
    try:
        rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def enforce_role(role_header: str | None, permission: str) -> str:
    """Validate actor role (defaulting to 'manager' when omitted) and enforce endpoint permission."""
    role = role_header.strip().lower() if isinstance(role_header, str) and role_header.strip() else "manager"
    if role not in ALLOWED_ROLES:
        raise RolePermissionError(f"Unknown role '{role}'. Allowed roles: {', '.join(ALLOWED_ROLES)}.")
    allowed = ROLE_PERMISSIONS.get(permission, set())
    if role not in allowed:
        record_audit_event(
            actor_role=role,
            action="role_permission_denied",
            entity=permission,
            details=f"Role '{role}' is not permitted to perform '{permission}'.",
        )
        raise RolePermissionError(f"Role '{role}' is not authorized to perform '{permission}'.")
    return role
