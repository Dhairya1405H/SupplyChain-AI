"""Alternatives Comparison and Manager Approval for the Pickup Desk."""

from copy import deepcopy
from datetime import datetime, timedelta
from typing import Any, Literal

from backend.optimizer import OptimizationError, build_recovery_plan


def _apply_delivery_updates(
    scenario: dict[str, Any],
    delivery_updates: dict[str, dict[str, Any]] | None,
) -> dict[str, Any]:
    if not delivery_updates:
        return scenario
    updated = deepcopy(scenario)
    by_id = {d["id"]: d for d in updated.get("deliveries", [])}
    for d_id, upd in delivery_updates.items():
        if d_id not in by_id:
            raise OptimizationError(f"Unknown delivery ID in delivery_updates: {d_id}")
        delivery = by_id[d_id]
        if upd.get("eta"):
            try:
                datetime.fromisoformat(str(upd["eta"]).strip())
            except ValueError as exc:
                raise OptimizationError(f"Invalid ETA for {d_id}: {upd['eta']}") from exc
            delivery["eta"] = str(upd["eta"]).strip()
        elif upd.get("delay_minutes") is not None:
            delay = upd["delay_minutes"]
            if isinstance(delay, bool) or not isinstance(delay, int) or delay < 0:
                raise OptimizationError(f"delay_minutes for {d_id} must be >= 0.")
            orig_dt = datetime.fromisoformat(delivery["eta"])
            delivery["eta"] = (orig_dt + timedelta(minutes=delay)).strftime("%Y-%m-%dT%H:%M")
    return updated


def _run_strategy(
    scenario: dict[str, Any],
    *,
    strategy_id: str,
    label: str,
    description: str,
    quotes: list[dict[str, Any]],
    supplier_disruption: bool,
    budget: int | float | None,
) -> dict[str, Any]:
    variant = deepcopy(scenario)
    variant["quotes"] = deepcopy(quotes)
    plan = build_recovery_plan(
        variant,
        supplier_disruption=supplier_disruption,
        budget=budget,
    )
    summary = plan["pickup_summary"]
    return {
        "strategy_id": strategy_id,
        "label": label,
        "description": description,
        "solver_status": plan["solver_status"],
        "available_budget": plan["available_budget"],
        "total_recovery_cost": plan["total_recovery_cost"],
        "remaining_budget": plan["remaining_budget"],
        "total_orders": summary["total_orders"],
        "orders_already_covered": summary["orders_already_covered_before_recovery"],
        "orders_newly_recovered": summary["orders_newly_recovered"],
        "orders_fully_covered": summary["orders_fully_covered_after_recovery"],
        "orders_remaining_at_risk": summary["orders_remaining_at_risk"],
        "recovered_pickup_units": summary["total_pickup_units_recovered"],
        "recovery_actions": plan["recovery_actions"],
        "order_statuses": plan["order_statuses"],
        "unrecovered_orders": plan["unrecovered_orders"],
    }


def compare_alternatives(
    scenario: dict[str, Any],
    *,
    supplier_disruption: bool = True,
    budget: int | float | None = None,
    demo_clock: str | None = None,
    delivery_updates: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compare Do Nothing, Warehouse Transfer, Backup Supplier, and OR-Tools Mixed Recovery."""
    if not isinstance(scenario, dict) or "locations" not in scenario or "quotes" not in scenario:
        raise OptimizationError("Scenario must include locations and quotes.")

    working_scenario = _apply_delivery_updates(scenario, delivery_updates)

    warehouse_ids = {
        loc["id"] for loc in working_scenario["locations"] if loc.get("kind") == "warehouse"
    }
    warehouse_quotes = [q for q in working_scenario["quotes"] if q.get("source") in warehouse_ids]
    backup_quotes = [q for q in working_scenario["quotes"] if q.get("source") not in warehouse_ids]

    strategies = [
        _run_strategy(
            working_scenario,
            strategy_id="do_nothing",
            label="Do Nothing",
            description="No new recovery actions; baseline outcome only.",
            quotes=[],
            supplier_disruption=supplier_disruption,
            budget=budget,
        ),
        _run_strategy(
            working_scenario,
            strategy_id="warehouse_transfer",
            label="Warehouse Transfer",
            description="Use available warehouse reserve stock and warehouse transfer routes only.",
            quotes=warehouse_quotes,
            supplier_disruption=supplier_disruption,
            budget=budget,
        ),
        _run_strategy(
            working_scenario,
            strategy_id="backup_supplier",
            label="Backup Supplier",
            description="Use external backup supplier quotes only.",
            quotes=backup_quotes,
            supplier_disruption=supplier_disruption,
            budget=budget,
        ),
        _run_strategy(
            working_scenario,
            strategy_id="mixed_ortools",
            label="OR-Tools Mixed Recovery Plan",
            description="Combined warehouse transfers and backup supplier quotes via OR-Tools CP-SAT.",
            quotes=working_scenario["quotes"],
            supplier_disruption=supplier_disruption,
            budget=budget,
        ),
    ]

    def rank_key(item: dict[str, Any]) -> tuple[int, int, float]:
        return (
            item["orders_fully_covered"],
            item["recovered_pickup_units"],
            -float(item["total_recovery_cost"]),
        )

    best = max(strategies, key=rank_key)
    best_tuple = rank_key(best)
    tied = [s for s in strategies if rank_key(s) == best_tuple]

    if len(tied) > 1:
        tied_names = ", ".join(s["label"] for s in tied)
        tie_disclosure = (
            f"Multiple strategies are tied on covered orders ({best['orders_fully_covered']}), "
            f"recovered units ({best['recovered_pickup_units']}), and cost ({best['total_recovery_cost']}): "
            f"{tied_names}."
        )
    else:
        tie_disclosure = ""

    recommendation_reason = (
        f"Recommended '{best['label']}' because it covers {best['orders_fully_covered']} of "
        f"{best['total_orders']} pickup orders ({best['recovered_pickup_units']} newly recovered units) "
        f"at a total recovery cost of {best['total_recovery_cost']} within the "
        f"{best['available_budget']} budget."
    )
    if tie_disclosure:
        recommendation_reason = f"{recommendation_reason} {tie_disclosure}"

    clock_val = (
        demo_clock.strip()
        if isinstance(demo_clock, str) and demo_clock.strip()
        else f"{scenario['start']}T09:00"
    )

    return {
        "scenario_name": scenario["name"],
        "supplier_disruption": supplier_disruption,
        "demo_clock": clock_val,
        "available_budget": best["available_budget"],
        "recommended_strategy_id": best["strategy_id"],
        "recommended_strategy_label": best["label"],
        "recommendation_reason": recommendation_reason,
        "tie_disclosure": tie_disclosure,
        "advisory_disclaimer": (
            "Advisory recommendation only — simulated/challenge planning data. "
            "No purchases, supplier orders, or warehouse transfers are executed."
        ),
        "strategies": strategies,
    }


def approve_alternative(
    scenario: dict[str, Any],
    *,
    strategy_id: str,
    decision: Literal["approved", "rejected"] = "approved",
    supplier_disruption: bool = True,
    budget: int | float | None = None,
    demo_clock: str | None = None,
    delivery_updates: dict[str, dict[str, Any]] | None = None,
    manager_note: str = "",
) -> dict[str, Any]:
    """Record an advisory manager approval or rejection using the Demo Clock timestamp."""
    if decision not in ("approved", "rejected"):
        raise OptimizationError("Decision must be 'approved' or 'rejected'.")
    clean_note = manager_note.strip()
    if decision == "rejected" and not clean_note:
        raise OptimizationError("Rejection requires a non-empty reason.")

    comparison = compare_alternatives(
        scenario,
        supplier_disruption=supplier_disruption,
        budget=budget,
        demo_clock=demo_clock,
        delivery_updates=delivery_updates,
    )
    selected = next(
        (s for s in comparison["strategies"] if s["strategy_id"] == strategy_id),
        None,
    )
    if selected is None:
        allowed = ", ".join(s["strategy_id"] for s in comparison["strategies"])
        raise OptimizationError(
            f"Unknown strategy_id '{strategy_id}'. Allowed: {allowed}."
        )

    staff_instructions = (
        [action["explanation"] for action in selected["recovery_actions"]]
        if decision == "approved"
        else []
    )
    if decision == "approved" and not staff_instructions:
        staff_instructions = ["No transfer or backup supplier dispatches required/selected."]

    customer_call_list = [
        {
            "order_id": order["order_id"],
            "destination": order["destination_name"],
            "remaining_shortage": order["remaining_shortage"],
            "pickup_deadline": order["pickup_deadline"],
            "reason": order["reason"],
        }
        for order in selected["unrecovered_orders"]
    ]

    return {
        "approval_status": "approved_advisory" if decision == "approved" else "rejected_advisory",
        "decision": decision,
        "decision_timestamp": comparison["demo_clock"],
        "scenario_name": comparison["scenario_name"],
        "supplier_disruption": supplier_disruption,
        "demo_clock": comparison["demo_clock"],
        "approved_strategy_id": selected["strategy_id"],
        "approved_strategy_label": selected["label"],
        "manager_note": clean_note,
        "orders_fully_covered": selected["orders_fully_covered"],
        "orders_remaining_at_risk": selected["orders_remaining_at_risk"],
        "total_recovery_cost": selected["total_recovery_cost"],
        "remaining_budget": selected["remaining_budget"],
        "staff_instructions": staff_instructions,
        "customer_call_list": customer_call_list,
        "advisory_disclaimer": (
            f"Manager {decision} recorded as an advisory decision only at {comparison['demo_clock']} — "
            "no real purchase, supplier booking, or warehouse transfer has been executed."
        ),
    }
