"""Deterministic OR-Tools CP-SAT recovery optimizer for the Pickup Desk."""

from copy import deepcopy
from datetime import date, datetime
from typing import Any, Literal

from ortools.sat.python import cp_model

from backend.operations import (
    delivery_cancelled,
    dispatch_spend,
    dispatched_units,
    pickup_board,
    timeline_days,
)

Strategy = Literal["max_pickups", "min_cost"]

SOLVER_STATUS_MAP = {
    cp_model.OPTIMAL: "optimal",
    cp_model.FEASIBLE: "feasible",
    cp_model.INFEASIBLE: "infeasible",
    cp_model.UNKNOWN: "unknown",
    cp_model.MODEL_INVALID: "model_invalid",
}


class OptimizationError(Exception):
    """Raised when optimization inputs are invalid, inconsistent, or infeasible."""


def _parse_iso_date(value: Any, label: str) -> date:
    if not isinstance(value, str) or not value.strip():
        raise OptimizationError(f"Invalid or missing date for {label}.")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise OptimizationError(f"Invalid ISO date for {label}: {value}") from exc


def _parse_iso_timestamp(value: Any, label: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise OptimizationError(f"Invalid or missing timestamp for {label}.")
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise OptimizationError(f"Invalid ISO timestamp for {label}: {value}") from exc


def _require_non_negative_int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise OptimizationError(f"{label} must be a non-negative integer.")
    return value


def _require_non_negative_number(value: Any, label: str) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise OptimizationError(f"{label} must be a non-negative number.")
    return value


def validate_scenario(scenario: dict[str, Any]) -> None:
    """Validate all scenario fields dynamically without substituting fabricated defaults."""
    if not isinstance(scenario, dict):
        raise OptimizationError("Scenario must be a JSON object.")

    _parse_iso_date(scenario.get("start"), "scenario.start")
    days = scenario.get("days")
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        raise OptimizationError("scenario.days must be a positive integer.")
    _require_non_negative_number(scenario.get("budget"), "scenario.budget")

    locations = scenario.get("locations")
    if not isinstance(locations, list) or not locations:
        raise OptimizationError("scenario.locations must be a non-empty list.")

    location_kinds: dict[str, str] = {}
    for loc in locations:
        if not isinstance(loc, dict) or not loc.get("id") or not loc.get("name"):
            raise OptimizationError("Each location must include id and name.")
        kind = loc.get("kind")
        if kind not in ("shop", "warehouse"):
            raise OptimizationError(f"Location {loc['id']} has invalid kind: {kind!r}.")
        _require_non_negative_int(loc.get("stock"), f"location {loc['id']} stock")
        location_kinds[loc["id"]] = kind

    orders = scenario.get("orders")
    if not isinstance(orders, list):
        raise OptimizationError("scenario.orders must be a list.")
    for order in orders:
        if not isinstance(order, dict) or not order.get("id"):
            raise OptimizationError("Each order must include an id.")
        loc_id = order.get("location")
        if location_kinds.get(loc_id) != "shop":
            raise OptimizationError(f"Order {order['id']} references unknown shop {loc_id!r}.")
        units = order.get("units")
        if isinstance(units, bool) or not isinstance(units, int) or units < 1:
            raise OptimizationError(f"Order {order['id']} units must be a positive integer.")
        _parse_iso_timestamp(order.get("due"), f"order {order['id']} due")

    deliveries = scenario.get("deliveries")
    if not isinstance(deliveries, list):
        raise OptimizationError("scenario.deliveries must be a list.")
    for delivery in deliveries:
        if not isinstance(delivery, dict) or not delivery.get("id"):
            raise OptimizationError("Each delivery must include an id.")
        if delivery.get("location") not in location_kinds:
            raise OptimizationError(
                f"Delivery {delivery['id']} references unknown location {delivery.get('location')!r}."
            )
        _require_non_negative_int(delivery.get("units"), f"delivery {delivery['id']} units")
        _parse_iso_timestamp(delivery.get("dispatch"), f"delivery {delivery['id']} dispatch")
        _parse_iso_timestamp(delivery.get("eta"), f"delivery {delivery['id']} eta")

    quotes = scenario.get("quotes")
    if not isinstance(quotes, list):
        raise OptimizationError("scenario.quotes must be a list.")
    for quote in quotes:
        if not isinstance(quote, dict) or not quote.get("id") or not quote.get("source"):
            raise OptimizationError("Each quote must include id and source.")
        dests = quote.get("destinations")
        if not isinstance(dests, list) or not dests:
            raise OptimizationError(f"Quote {quote['id']} must define at least one destination.")
        for dest in dests:
            if location_kinds.get(dest) != "shop":
                raise OptimizationError(
                    f"Quote {quote['id']} references invalid destination shop {dest!r}."
                )
        _require_non_negative_int(quote.get("capacity"), f"quote {quote['id']} capacity")
        _require_non_negative_number(quote.get("costPerUnit"), f"quote {quote['id']} costPerUnit")
        _parse_iso_timestamp(quote.get("eta"), f"quote {quote['id']} eta")


def _apply_overrides(
    scenario: dict[str, Any],
    *,
    budget: int | float | None = None,
    order_deadlines: dict[str, str] | None = None,
    quote_etas: dict[str, str] | None = None,
    quote_capacities: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Return a validated in-memory copy of scenario with optional what-if overrides."""
    updated = deepcopy(scenario)
    if budget is not None:
        _require_non_negative_number(budget, "budget")
        updated["budget"] = budget

    if order_deadlines:
        orders_by_id = {order["id"]: order for order in updated["orders"]}
        for order_id, due in order_deadlines.items():
            if order_id not in orders_by_id:
                raise OptimizationError(f"Unknown order ID in deadline override: {order_id}")
            orders_by_id[order_id]["due"] = due

    quotes_by_id = {quote["id"]: quote for quote in updated["quotes"]}
    if quote_etas:
        for quote_id, eta in quote_etas.items():
            if quote_id not in quotes_by_id:
                raise OptimizationError(f"Unknown quote ID in ETA override: {quote_id}")
            quotes_by_id[quote_id]["eta"] = eta

    if quote_capacities:
        for quote_id, capacity in quote_capacities.items():
            if quote_id not in quotes_by_id:
                raise OptimizationError(f"Unknown quote ID in capacity override: {quote_id}")
            _require_non_negative_int(capacity, f"quote {quote_id} capacity")
            quotes_by_id[quote_id]["capacity"] = capacity

    validate_scenario(updated)
    return updated


def _validate_dispatches_and_board(
    scenario: dict[str, Any],
    *,
    cancelled: bool,
    dispatches: list[dict[str, Any]],
    expected_covered: dict[str, int],
) -> list[dict[str, Any]]:
    """Verify capacities, warehouse stock, budget, and exact pickup_board parity."""
    shops = {loc["id"]: loc for loc in scenario["locations"] if loc["kind"] == "shop"}
    warehouses = {loc["id"]: loc for loc in scenario["locations"] if loc["kind"] == "warehouse"}
    quotes_by_id = {quote["id"]: quote for quote in scenario["quotes"]}

    for item in dispatches:
        quote = quotes_by_id.get(item["quote"])
        if quote is None:
            raise OptimizationError(f"Invalid dispatch quote {item['quote']!r}.")
        if item["location"] not in quote["destinations"] or item["location"] not in shops:
            raise OptimizationError(f"Invalid dispatch destination {item['location']!r}.")
        if item["units"] < 1:
            raise OptimizationError("Dispatch units must be positive.")

    for quote in scenario["quotes"]:
        used = dispatched_units(dispatches, "quote", quote["id"])
        if used > quote["capacity"]:
            raise OptimizationError(f"Quote {quote['id']} capacity exceeded ({used} > {quote['capacity']}).")

    for wh_id, wh in warehouses.items():
        used = dispatched_units(dispatches, "source", wh_id)
        if used > wh["stock"]:
            raise OptimizationError(f"Warehouse {wh_id} stock exceeded ({used} > {wh['stock']}).")

    total_spend = dispatch_spend(dispatches)
    if total_spend > scenario["budget"]:
        raise OptimizationError(f"Budget exceeded ({total_spend} > {scenario['budget']}).")

    board = pickup_board(scenario, cancelled=cancelled, dispatches=dispatches)
    for order in board:
        model_covered = bool(expected_covered[order["id"]])
        board_covered = not order["atRisk"]
        if model_covered != board_covered:
            raise OptimizationError(
                f"Consistency check failed for {order['id']}: "
                f"optimizer covered={model_covered}, pickup_board covered={board_covered}."
            )
    return board


def _solve_lexicographic(
    model: cp_model.CpModel,
    strategy: Strategy,
    total_covered_expr: cp_model.LinearExpr,
    total_units_expr: cp_model.LinearExpr,
    total_cost_expr: cp_model.LinearExpr,
    total_dispatched_expr: cp_model.LinearExpr,
) -> tuple[cp_model.CpSolver, int]:
    """
    Solve the CP-SAT model using sequential lexicographic solves so lower-priority
    objectives can never override higher-priority objectives.

    For max_pickups (Phase 2 default):
      Priority 1: Maximize fully recovered orders.
      Priority 2: Maximize total recovered pickup units.
      Priority 3: Minimize total recovery cost.
      Tie-break 4: Minimize total dispatched units (avoids redundant 0-cost shipments).
    """
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    worst_status = cp_model.OPTIMAL

    def _step() -> int:
        nonlocal worst_status
        status = solver.Solve(model)
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            return status
        if status == cp_model.FEASIBLE:
            worst_status = cp_model.FEASIBLE
        return status

    if strategy == "max_pickups":
        model.Maximize(total_covered_expr)
        status = _step()
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            return solver, status
        best_orders = int(round(solver.Value(total_covered_expr)))
        model.Add(total_covered_expr == best_orders)

        model.Maximize(total_units_expr)
        status = _step()
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            return solver, status
        best_units = int(round(solver.Value(total_units_expr)))
        model.Add(total_units_expr == best_units)

        model.Minimize(total_cost_expr)
        status = _step()
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            return solver, status
        best_cost = int(round(solver.Value(total_cost_expr)))
        model.Add(total_cost_expr == best_cost)

        model.Minimize(total_dispatched_expr)
        status = _step()
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            return solver, status
        return solver, worst_status

    # min_cost strategy: minimize cost first, then maximize orders, then units.
    model.Minimize(total_cost_expr)
    status = _step()
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return solver, status
    best_cost = int(round(solver.Value(total_cost_expr)))
    model.Add(total_cost_expr == best_cost)

    model.Maximize(total_covered_expr)
    status = _step()
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return solver, status
    best_orders = int(round(solver.Value(total_covered_expr)))
    model.Add(total_covered_expr == best_orders)

    model.Maximize(total_units_expr)
    status = _step()
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return solver, status
    best_units = int(round(solver.Value(total_units_expr)))
    model.Add(total_units_expr == best_units)

    model.Minimize(total_dispatched_expr)
    status = _step()
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return solver, status
    return solver, worst_status


def optimize_recovery(
    scenario: dict[str, Any],
    *,
    cancelled: bool = True,
    strategy: Strategy = "max_pickups",
    budget: int | float | None = None,
    min_pickups: int | None = None,
    protected_orders: list[str] | None = None,
    order_deadlines: dict[str, str] | None = None,
    quote_etas: dict[str, str] | None = None,
    quote_capacities: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Compute an optimal deterministic recovery dispatch plan using OR-Tools CP-SAT."""
    working = _apply_overrides(
        scenario,
        budget=budget,
        order_deadlines=order_deadlines,
        quote_etas=quote_etas,
        quote_capacities=quote_capacities,
    )

    shops = {loc["id"]: loc for loc in working["locations"] if loc["kind"] == "shop"}
    warehouses = {loc["id"]: loc for loc in working["locations"] if loc["kind"] == "warehouse"}
    active_deliveries = [
        delivery
        for delivery in working["deliveries"]
        if not delivery_cancelled(delivery, working, cancelled)
    ]
    orders = sorted(working["orders"], key=lambda order: (order["due"], order["id"]))
    orders_by_id = {order["id"]: order for order in orders}

    protected = list(protected_orders or [])
    for order_id in protected:
        if order_id not in orders_by_id:
            raise OptimizationError(f"Unknown protected order ID: {order_id}")

    if min_pickups is not None and (min_pickups < 0 or min_pickups > len(orders)):
        raise OptimizationError(f"min_pickups must be between 0 and {len(orders)}.")

    # Baseline pickup board (before any recovery dispatches).
    baseline_disrupted = pickup_board(working, cancelled=cancelled, dispatches=[])

    model = cp_model.CpModel()

    # Decision variables:
    # 1. x[quote_id, shop_id] = integer recovery units allocated from quote to shop.
    # 2. cover[order_id] = boolean (1 iff order is fully covered by its deadline).
    dispatch_vars: dict[tuple[str, str], cp_model.IntVar] = {}
    warehouse_vars: dict[str, list[cp_model.IntVar]] = {wh_id: [] for wh_id in warehouses}
    shop_quote_vars: dict[str, list[tuple[dict[str, Any], cp_model.IntVar]]] = {
        shop_id: [] for shop_id in shops
    }

    for quote in working["quotes"]:
        q_id = quote["id"]
        cap = int(quote["capacity"])
        q_vars: list[cp_model.IntVar] = []
        for dest in quote["destinations"]:
            if dest not in shops:
                continue
            var = model.NewIntVar(0, cap, f"x_{q_id}_{dest}")
            dispatch_vars[(q_id, dest)] = var
            q_vars.append(var)
            shop_quote_vars[dest].append((quote, var))
            if quote["source"] in warehouses:
                warehouse_vars[quote["source"]].append(var)
        if q_vars:
            model.Add(sum(q_vars) <= cap)

    # Shared warehouse inventory constraints across all quotes from that warehouse.
    for wh_id, wh in warehouses.items():
        if warehouse_vars[wh_id]:
            model.Add(sum(warehouse_vars[wh_id]) <= int(wh["stock"]))

    # Budget constraint (total recovery cost <= available budget).
    # Scale costPerUnit by 100 so CP-SAT stays exact integer arithmetic.
    cost_scale = 100
    budget_scaled = int(round(working["budget"] * cost_scale))
    total_cost_scaled_expr = sum(
        int(round(quote["costPerUnit"] * cost_scale)) * dispatch_vars[(quote["id"], dest)]
        for quote in working["quotes"]
        for dest in quote["destinations"]
        if (quote["id"], dest) in dispatch_vars
    )
    model.Add(total_cost_scaled_expr <= budget_scaled)

    # Sequential shop stock & deadline constraints matching operations.mjs.
    covered_vars: dict[str, cp_model.IntVar] = {}
    orders_by_shop: dict[str, list[dict[str, Any]]] = {shop_id: [] for shop_id in shops}
    for order in orders:
        orders_by_shop[order["location"]].append(order)

    for shop_id, shop_orders in orders_by_shop.items():
        opening_stock = int(shops[shop_id]["stock"])
        prior_covered: list[tuple[int, cp_model.IntVar]] = []

        for order in shop_orders:
            o_id = order["id"]
            o_units = int(order["units"])
            o_due = order["due"]

            fixed_arrivals = sum(
                int(delivery["units"])
                for delivery in active_deliveries
                if delivery["location"] == shop_id and delivery["eta"] <= o_due
            )
            eligible_quote_vars = [
                var for quote, var in shop_quote_vars[shop_id] if quote["eta"] <= o_due
            ]

            prior_used = sum(units * var for units, var in prior_covered)
            available_expr = opening_stock + fixed_arrivals + sum(eligible_quote_vars) - prior_used

            y = model.NewBoolVar(f"cover_{o_id}")
            covered_vars[o_id] = y

            # Exact equivalence to operations.mjs:
            # Order is covered (y=1) iff available >= order.units;
            # If uncovered (y=0), stock is NOT deducted for subsequent orders.
            model.Add(available_expr >= o_units).OnlyEnforceIf(y)
            model.Add(available_expr <= o_units - 1).OnlyEnforceIf(y.Not())

            prior_covered.append((o_units, y))

    for order_id in protected:
        model.Add(covered_vars[order_id] == 1)

    if min_pickups is not None:
        model.Add(sum(covered_vars.values()) >= min_pickups)

    total_covered_expr = sum(covered_vars.values())
    total_units_expr = sum(order["units"] * covered_vars[order["id"]] for order in orders)
    total_dispatched_expr = sum(dispatch_vars.values()) if dispatch_vars else 0

    solver, status = _solve_lexicographic(
        model,
        strategy=strategy,
        total_covered_expr=total_covered_expr,
        total_units_expr=total_units_expr,
        total_cost_expr=total_cost_scaled_expr,
        total_dispatched_expr=total_dispatched_expr,
    )

    status_label = SOLVER_STATUS_MAP.get(status, "unknown")
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise OptimizationError(
            f"Solver returned status '{status_label}': no feasible recovery plan satisfies "
            "the budget, capacity, and protected-order constraints."
        )

    dispatches: list[dict[str, Any]] = []
    for quote in working["quotes"]:
        for dest in quote["destinations"]:
            key = (quote["id"], dest)
            if key not in dispatch_vars:
                continue
            units = int(solver.Value(dispatch_vars[key]))
            if units > 0:
                dispatches.append({
                    "id": f"OPT-{len(dispatches) + 1:03d}",
                    "quote": quote["id"],
                    "source": quote["source"],
                    "location": dest,
                    "units": units,
                    "eta": quote["eta"],
                    "cost": units * quote["costPerUnit"],
                })

    expected_covered = {
        order["id"]: int(solver.Value(covered_vars[order["id"]]))
        for order in orders
    }
    board = _validate_dispatches_and_board(
        working,
        cancelled=cancelled,
        dispatches=dispatches,
        expected_covered=expected_covered,
    )
    days = timeline_days(working, board)
    total_spend = dispatch_spend(dispatches)

    orders_out = [
        {
            **item,
            "shortage": max(0, item["units"] - item["available"]) if item["atRisk"] else 0,
        }
        for item in board
    ]
    risks = [order for order in orders_out if order["atRisk"]]

    warehouse_usage = [
        {
            "id": wh_id,
            "name": wh["name"],
            "opening": wh["stock"],
            "dispatched": dispatched_units(dispatches, "source", wh_id),
            "remaining": wh["stock"] - dispatched_units(dispatches, "source", wh_id),
        }
        for wh_id, wh in warehouses.items()
    ]
    quote_usage = [
        {
            "id": quote["id"],
            "kind": quote["kind"],
            "source": quote["source"],
            "capacity": quote["capacity"],
            "dispatched": dispatched_units(dispatches, "quote", quote["id"]),
            "remaining": quote["capacity"] - dispatched_units(dispatches, "quote", quote["id"]),
        }
        for quote in working["quotes"]
    ]

    return {
        "status": status_label,
        "strategy": strategy,
        "cancelled": cancelled,
        "budget": working["budget"],
        "totalCost": total_spend,
        "remainingBudget": working["budget"] - total_spend,
        "timelineDays": days,
        "dispatches": dispatches,
        "warehouseUsage": warehouse_usage,
        "quoteUsage": quote_usage,
        "baselineOrders": baseline_disrupted,
        "summary": {
            "totalOrders": len(orders_out),
            "coveredCount": len(orders_out) - len(risks),
            "atRiskCount": len(risks),
            "firstShortage": risks[0] if risks else None,
        },
        "orders": orders_out,
    }


def _explain_unrecovered_order(
    order: dict[str, Any],
    scenario: dict[str, Any],
    dispatches: list[dict[str, Any]],
    remaining_budget: int | float,
) -> str:
    """Derive a factual reason why an order remains at risk from actual constraints."""
    dest = order["location"]
    due = order["due"]
    shortage = order["units"] - order["available"]

    quotes_for_shop = [q for q in scenario["quotes"] if dest in q["destinations"]]
    if not quotes_for_shop:
        return f"No recovery quote serves destination '{dest}'."

    timely_quotes = [q for q in quotes_for_shop if q["eta"] <= due]
    if not timely_quotes:
        earliest_eta = min(q["eta"] for q in quotes_for_shop)
        return (
            f"Recovery arrival is too late: earliest quote ETA ({earliest_eta}) "
            f"is after pickup deadline ({due})."
        )

    warehouses = {
        loc["id"]: loc["stock"]
        for loc in scenario["locations"]
        if loc["kind"] == "warehouse"
    }
    reasons: list[str] = []
    total_cap_left = 0
    total_wh_left = 0
    has_non_warehouse = False
    total_affordable = 0

    for quote in timely_quotes:
        cap_left = max(0, quote["capacity"] - dispatched_units(dispatches, "quote", quote["id"]))
        total_cap_left += cap_left
        if quote["source"] in warehouses:
            wh_left = max(
                0,
                warehouses[quote["source"]] - dispatched_units(dispatches, "source", quote["source"]),
            )
            total_wh_left += wh_left
        else:
            has_non_warehouse = True
        if quote["costPerUnit"] <= 0:
            total_affordable += cap_left
        else:
            total_affordable += int(remaining_budget // quote["costPerUnit"])

    if total_cap_left < shortage:
        reasons.append(f"quote capacity is insufficient ({total_cap_left} units left, need {shortage})")
    if not has_non_warehouse and total_wh_left < shortage:
        reasons.append(f"warehouse stock is insufficient ({total_wh_left} units left, need {shortage})")
    if total_affordable < shortage:
        reasons.append("budget is insufficient")

    if not reasons:
        reasons.append(
            f"remaining shortage of {shortage} units cannot be fully covered within "
            "combined quote capacity, warehouse stock, and budget limits"
        )
    return "Cannot cover order: " + "; ".join(reasons) + "."


def build_recovery_plan(
    scenario: dict[str, Any],
    *,
    supplier_disruption: bool = True,
    budget: int | float | None = None,
) -> dict[str, Any]:
    """Run Phase 2 recovery optimization and format the full manager-ready plan."""
    result = optimize_recovery(
        scenario,
        cancelled=supplier_disruption,
        strategy="max_pickups",
        budget=budget,
    )

    working = _apply_overrides(scenario, budget=budget)
    quotes_by_id = {q["id"]: q for q in working["quotes"]}
    locations_by_id = {loc["id"]: loc["name"] for loc in working["locations"]}
    baseline_by_id = {order["id"]: order for order in result["baselineOrders"]}

    order_statuses: list[dict[str, Any]] = []
    already_covered_count = 0
    newly_recovered_count = 0
    newly_recovered_units = 0
    unrecovered_orders: list[dict[str, Any]] = []

    for order in result["orders"]:
        base_order = baseline_by_id[order["id"]]
        was_covered = not base_order["atRisk"]
        is_covered = not order["atRisk"]

        if was_covered and is_covered:
            recovery_status = "already_covered"
            already_covered_count += 1
        elif not was_covered and is_covered:
            recovery_status = "newly_recovered"
            newly_recovered_count += 1
            newly_recovered_units += order["units"]
        else:
            recovery_status = "still_at_risk"
            unrecovered_orders.append({
                "order_id": order["id"],
                "destination": order["location"],
                "destination_name": locations_by_id.get(order["location"], order["location"]),
                "required_units": order["units"],
                "available_units": order["available"],
                "remaining_shortage": order["shortage"],
                "pickup_deadline": order["due"],
                "reason": _explain_unrecovered_order(
                    order,
                    working,
                    result["dispatches"],
                    result["remainingBudget"],
                ),
            })

        order_statuses.append({
            "order_id": order["id"],
            "destination": order["location"],
            "units": order["units"],
            "due": order["due"],
            "baseline_available": base_order["available"],
            "baseline_at_risk": base_order["atRisk"],
            "post_recovery_available": order["available"],
            "post_recovery_at_risk": order["atRisk"],
            "remaining_shortage": order["shortage"],
            "status": recovery_status,
        })

    newly_recovered_ids = {
        item["order_id"] for item in order_statuses if item["status"] == "newly_recovered"
    }

    recovery_actions: list[dict[str, Any]] = []
    for dispatch in result["dispatches"]:
        quote = quotes_by_id[dispatch["quote"]]
        supported = [
            order["id"]
            for order in result["orders"]
            if order["id"] in newly_recovered_ids
            and order["location"] == dispatch["location"]
            and dispatch["eta"] <= order["due"]
        ]
        dest_name = locations_by_id.get(dispatch["location"], dispatch["location"])
        source_name = locations_by_id.get(dispatch["source"], dispatch["source"])
        recovery_actions.append({
            "quote_id": dispatch["quote"],
            "quote_kind": quote["kind"],
            "recovery_source": dispatch["source"],
            "recovery_source_name": source_name,
            "destination_shop": dispatch["location"],
            "destination_shop_name": dest_name,
            "recommended_quantity": dispatch["units"],
            "expected_arrival": dispatch["eta"],
            "cost_per_unit": quote["costPerUnit"],
            "total_action_cost": dispatch["cost"],
            "orders_supported": supported,
            "explanation": (
                f"Allocate {dispatch['units']} units via {quote['kind']} {dispatch['quote']} "
                f"from {source_name} to {dest_name} (arrives {dispatch['eta']}, "
                f"cost {dispatch['cost']})."
            ),
        })

    return {
        "solver_status": result["status"],
        "supplier_disruption": supplier_disruption,
        "scenario_name": working["name"],
        "optimization_objective": (
            "Lexicographic: 1) Maximize fully recovered orders, "
            "2) Maximize recovered pickup units, 3) Minimize recovery cost"
        ),
        "available_budget": result["budget"],
        "total_recovery_cost": result["totalCost"],
        "remaining_budget": result["remainingBudget"],
        "data_disclaimer": (
            "Recommendation only: no purchase or transfer has been executed. "
            "Quote capacities, costs, and ETAs come from challenge planning data, "
            "not live supplier availability."
        ),
        "pickup_summary": {
            "total_orders": result["summary"]["totalOrders"],
            "orders_already_covered_before_recovery": already_covered_count,
            "orders_newly_recovered": newly_recovered_count,
            "orders_fully_covered_after_recovery": already_covered_count + newly_recovered_count,
            "orders_remaining_at_risk": len(unrecovered_orders),
            "total_pickup_units_recovered": newly_recovered_units,
        },
        "recovery_actions": recovery_actions,
        "order_statuses": order_statuses,
        "unrecovered_orders": unrecovered_orders,
    }
