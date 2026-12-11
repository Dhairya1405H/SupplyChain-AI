"""Isolated Model Context Protocol (MCP) server for SupplyChain-AI (Phase 1).

Exposes deterministic read-only & advisory backend capabilities over MCP without
auto-starting with FastAPI, mutating state, executing orders/transfers, or
calling external AI/ML APIs.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from backend.alternatives import compare_alternatives
from backend.delivery_tracker import DeliveryTrackerError, build_delivery_tracker
from backend.loader import DataLoadError, load_pickups_scenario
from backend.operations import (
    delivery_cancelled,
    dispatch_spend,
    dispatched_units,
    pickup_board,
)
from backend.optimizer import OptimizationError, build_recovery_plan
from backend.persistence import load_session_state
from backend.stock_monitor import StockMonitorError, compute_stock_monitor

SIMULATED_DISCLAIMER = (
    "Simulated / challenge or user-uploaded planning data only — advisory read-only view; "
    "no live telemetry and no purchase, transfer, or dispatch has been executed."
)

ScenarioSource = Literal["active", "original", "uploaded"]

mcp = MCPServer("SupplyChain-AI")


class MCPValidationError(ValueError):
    """Raised when an MCP tool receives invalid arguments or unavailable scenario data."""


def _validate_scenario_source(scenario_source: str) -> str:
    if scenario_source not in ("active", "original", "uploaded"):
        raise MCPValidationError(
            "scenario_source must be one of: 'active', 'original', 'uploaded'."
        )
    return scenario_source


def _validate_budget(budget: int | float | None) -> int | float | None:
    if budget is None:
        return None
    if isinstance(budget, bool) or not isinstance(budget, (int, float)) or budget < 0:
        raise MCPValidationError("budget must be a non-negative number.")
    return budget


def _resolve_context(scenario_source: str = "active") -> tuple[dict[str, Any], str, dict[str, Any]]:
    """Load persisted session state and resolve the selected scenario without merging datasets."""
    source = _validate_scenario_source(scenario_source)
    session_state = load_session_state()

    if source == "original":
        try:
            scenario = load_pickups_scenario()
        except DataLoadError as exc:
            raise MCPValidationError(f"Could not load original scenario: {exc}") from exc
        return deepcopy(scenario), "original", session_state

    if source == "uploaded":
        uploaded = session_state.get("uploaded_scenario")
        if not isinstance(uploaded, dict):
            raise MCPValidationError("No uploaded Excel scenario is currently loaded.")
        return deepcopy(uploaded), "uploaded", session_state

    # source == "active"
    active_source = session_state.get("active_scenario_source", "original")
    uploaded = session_state.get("uploaded_scenario")
    if active_source == "uploaded":
        if not isinstance(uploaded, dict):
            raise MCPValidationError(
                "Active scenario is set to 'uploaded', but no uploaded Excel scenario is available."
            )
        return deepcopy(uploaded), "uploaded", session_state

    try:
        scenario = load_pickups_scenario()
    except DataLoadError as exc:
        raise MCPValidationError(f"Could not load active scenario: {exc}") from exc
    return deepcopy(scenario), "original", session_state


@mcp.tool(
    description="Return the currently active (or specified) Pickup Desk / Excel scenario data.",
    structured_output=True,
)
def get_scenario(scenario_source: ScenarioSource = "active") -> dict[str, Any]:
    """Return structured scenario metadata, locations, orders, deliveries, and quotes."""
    scenario, resolved_source, _ = _resolve_context(scenario_source)
    return {
        "scenario_name": scenario["name"],
        "data_source": resolved_source,
        "simulated_data": True,
        "disclaimer": SIMULATED_DISCLAIMER,
        "start": scenario["start"],
        "days": scenario["days"],
        "product": scenario["product"],
        "supplier": scenario["supplier"],
        "budget": scenario["budget"],
        "locations": scenario["locations"],
        "orders": scenario["orders"],
        "deliveries": scenario["deliveries"],
        "quotes": scenario["quotes"],
    }


@mcp.tool(
    description="Compute stock availability, warehouse transfer allocation, Need-by dates, and RED/AMBER/GREEN alarms.",
    structured_output=True,
)
def get_inventory_status(
    scenario_source: ScenarioSource = "active",
    cancelled: bool | None = None,
    demo_clock: str | None = None,
    delivery_updates: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return deterministic Stock Monitor and Need-by analysis from backend/stock_monitor.py."""
    scenario, resolved_source, session_state = _resolve_context(scenario_source)
    eff_cancelled = session_state.get("cancelled", False) if cancelled is None else bool(cancelled)
    eff_clock = session_state.get("demo_clock") if demo_clock is None else demo_clock
    eff_updates = (
        session_state.get("stock_delay_updates")
        if delivery_updates is None
        else delivery_updates
    )
    try:
        result = compute_stock_monitor(
            scenario,
            cancelled=eff_cancelled,
            demo_clock=eff_clock,
            delivery_updates=eff_updates,
        )
    except (StockMonitorError, OptimizationError, ValueError) as exc:
        raise MCPValidationError(str(exc)) from exc
    return {
        "scenario_name": scenario["name"],
        "data_source": resolved_source,
        "simulated_data": True,
        "supplier_disruption": eff_cancelled,
        **result,
    }


@mcp.tool(
    description="Identify pickup orders currently at risk of shortage using Pickup Desk rules.",
    structured_output=True,
)
def get_at_risk_pickups(
    scenario_source: ScenarioSource = "active",
    cancelled: bool | None = None,
) -> dict[str, Any]:
    """Return pickup board calculation and filtered at-risk pickup orders."""
    scenario, resolved_source, session_state = _resolve_context(scenario_source)
    eff_cancelled = session_state.get("cancelled", False) if cancelled is None else bool(cancelled)
    dispatches = session_state.get("manual_dispatches") or []
    board = pickup_board(scenario, cancelled=eff_cancelled, dispatches=dispatches)
    at_risk_orders = [order for order in board if order["atRisk"]]
    return {
        "scenario_name": scenario["name"],
        "data_source": resolved_source,
        "simulated_data": True,
        "disclaimer": SIMULATED_DISCLAIMER,
        "supplier_disruption": eff_cancelled,
        "total_orders": len(board),
        "at_risk_count": len(at_risk_orders),
        "covered_count": len(board) - len(at_risk_orders),
        "at_risk_orders": at_risk_orders,
        "orders": board,
    }


@mcp.tool(
    description="Inspect primary supplier disruption status, scheduled deliveries, and backup supplier quotes.",
    structured_output=True,
)
def get_supplier_status(
    scenario_source: ScenarioSource = "active",
    cancelled: bool | None = None,
    demo_clock: str | None = None,
    delivery_updates: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return supplier cancellation consistency, delivery tracker stages, and backup quotes."""
    scenario, resolved_source, session_state = _resolve_context(scenario_source)
    eff_cancelled = session_state.get("cancelled", False) if cancelled is None else bool(cancelled)
    eff_clock = session_state.get("demo_clock") if demo_clock is None else demo_clock
    eff_updates = (
        session_state.get("delivery_updates")
        if delivery_updates is None
        else delivery_updates
    )
    try:
        tracker = build_delivery_tracker(
            scenario,
            cancelled=eff_cancelled,
            demo_clock=eff_clock,
            updates=eff_updates,
        )
    except DeliveryTrackerError as exc:
        raise MCPValidationError(str(exc)) from exc

    backup_quotes = [
        q for q in scenario["quotes"]
        if str(q.get("kind", "")).replace("_", " ").lower() == "backup supplier"
    ]
    cancelled_delivery_ids = [
        d["id"]
        for d in scenario["deliveries"]
        if delivery_cancelled(d, scenario, eff_cancelled)
    ]
    return {
        "scenario_name": scenario["name"],
        "data_source": resolved_source,
        "simulated_data": True,
        "disclaimer": SIMULATED_DISCLAIMER,
        "primary_supplier": scenario["supplier"],
        "supplier_disruption": eff_cancelled,
        "disruption_window_days": scenario["days"],
        "cancelled_delivery_ids": cancelled_delivery_ids,
        "demo_clock": tracker["demo_clock"],
        "deliveries": tracker["deliveries"],
        "backup_quotes": backup_quotes,
    }


@mcp.tool(
    description="Return warehouse reserve inventory, manual dispatch deductions, and warehouse transfer quotes.",
    structured_output=True,
)
def get_warehouse_stock(
    scenario_source: ScenarioSource = "active",
    cancelled: bool | None = None,
) -> dict[str, Any]:
    """Return depot reserve levels and feasible transfer allocation without executing transfers."""
    scenario, resolved_source, session_state = _resolve_context(scenario_source)
    eff_cancelled = session_state.get("cancelled", False) if cancelled is None else bool(cancelled)
    dispatches = session_state.get("manual_dispatches") or []

    try:
        monitor = compute_stock_monitor(
            scenario,
            cancelled=eff_cancelled,
            demo_clock=session_state.get("demo_clock"),
            delivery_updates=session_state.get("stock_delay_updates"),
        )
    except (StockMonitorError, OptimizationError, ValueError) as exc:
        raise MCPValidationError(str(exc)) from exc

    wh_monitor_by_id = {
        loc["location_id"]: loc
        for loc in monitor.get("locations", [])
        if loc.get("kind") == "warehouse"
    }
    warehouses = []
    for loc in scenario["locations"]:
        if loc.get("kind") != "warehouse":
            continue
        sent = dispatched_units(dispatches, "source", loc["id"])
        available = max(0, int(loc["stock"]) - sent)
        mon = wh_monitor_by_id.get(loc["id"], {})
        warehouses.append({
            "location_id": loc["id"],
            "location_name": loc["name"],
            "opening_stock": loc["stock"],
            "manual_dispatched_units": sent,
            "available_stock": available,
            "proposed_warehouse_transfer": mon.get("proposed_warehouse_transfer", 0),
            "remaining_after_proposed_transfer": mon.get("remaining_warehouse_stock", available),
        })

    wh_quotes = [
        q for q in scenario["quotes"]
        if str(q.get("kind", "")).replace("_", " ").lower() == "warehouse transfer"
    ]
    spent = dispatch_spend(dispatches)
    return {
        "scenario_name": scenario["name"],
        "data_source": resolved_source,
        "simulated_data": True,
        "disclaimer": SIMULATED_DISCLAIMER,
        "supplier_disruption": eff_cancelled,
        "warehouses": warehouses,
        "warehouse_quotes": wh_quotes,
        "total_budget": scenario["budget"],
        "manual_dispatch_spend": spent,
        "remaining_budget_after_manual_dispatch": max(0, scenario["budget"] - spent),
    }


@mcp.tool(
    description="Compare all four recovery strategies (Do Nothing, Warehouse Transfer, Backup Supplier, OR-Tools Mixed Plan).",
    structured_output=True,
)
def compare_recovery_alternatives(
    scenario_source: ScenarioSource = "active",
    supplier_disruption: bool | None = None,
    budget: int | float | None = None,
    demo_clock: str | None = None,
    delivery_updates: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compare recovery alternatives using backend/alternatives.py and OR-Tools."""
    valid_budget = _validate_budget(budget)
    scenario, resolved_source, session_state = _resolve_context(scenario_source)
    eff_disruption = (
        session_state.get("cancelled", False)
        if supplier_disruption is None
        else bool(supplier_disruption)
    )
    eff_clock = session_state.get("demo_clock") if demo_clock is None else demo_clock
    eff_updates = (
        session_state.get("stock_delay_updates")
        if delivery_updates is None
        else delivery_updates
    )
    try:
        comparison = compare_alternatives(
            scenario,
            supplier_disruption=eff_disruption,
            budget=valid_budget,
            demo_clock=eff_clock,
            delivery_updates=eff_updates,
        )
    except OptimizationError as exc:
        raise MCPValidationError(str(exc)) from exc
    return {
        "data_source": resolved_source,
        "simulated_data": True,
        **comparison,
    }


@mcp.tool(
    description="Generate an advisory recovery plan using the deterministic OR-Tools CP-SAT optimizer.",
    structured_output=True,
)
def generate_recovery_plan(
    scenario_source: ScenarioSource = "active",
    supplier_disruption: bool | None = None,
    budget: int | float | None = None,
) -> dict[str, Any]:
    """Run deterministic OR-Tools CP-SAT recovery optimization via backend/optimizer.py."""
    valid_budget = _validate_budget(budget)
    scenario, resolved_source, session_state = _resolve_context(scenario_source)
    eff_disruption = (
        session_state.get("cancelled", False)
        if supplier_disruption is None
        else bool(supplier_disruption)
    )
    try:
        plan = build_recovery_plan(
            scenario,
            supplier_disruption=eff_disruption,
            budget=valid_budget,
        )
    except OptimizationError as exc:
        raise MCPValidationError(str(exc)) from exc
    return {
        "data_source": resolved_source,
        "simulated_data": True,
        **plan,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run SupplyChain-AI standalone MCP server.")
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http", "sse"),
        default="stdio",
        help="MCP transport protocol (default: stdio).",
    )
    args = parser.parse_args(argv)
    mcp.run(transport=args.transport)


if __name__ == "__main__":
    main()
