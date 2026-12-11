"""Stock Monitor, Need-by calculation, Demo Clock, and Alarm evaluation (data/pickups.json)."""

from copy import deepcopy
from datetime import datetime, timedelta
from typing import Any

from backend.operations import delivery_cancelled, pickup_board
from backend.optimizer import OptimizationError, optimize_recovery, validate_scenario

DEFAULT_WARNING_BUFFER_MINUTES = 120


class StockMonitorError(Exception):
    """Raised when stock monitor input data, delays, or timestamps are invalid."""


def _parse_ts(value: Any, label: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise StockMonitorError(f"Missing or empty timestamp for {label}.")
    try:
        return datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise StockMonitorError(f"Invalid ISO timestamp for {label}: {value}") from exc


def _evaluate_alarm(
    *,
    kind: str,
    cancelled: bool,
    need_by: str | None,
    need_by_order_id: str | None,
    current_at_risk_count: int,
    clock_dt: datetime,
    projected_delivery_eta: str | None,
    warning_buffer_minutes: int,
) -> tuple[str, str]:
    if kind == "warehouse":
        return "GREEN", "Warehouse reserve stock is available for simulated transfer."

    if need_by is None:
        return "GREEN", "Existing stock covers all upcoming pickups without supplier deliveries."

    need_dt = _parse_ts(need_by, "need_by")
    buffer_delta = timedelta(minutes=warning_buffer_minutes)

    if cancelled and current_at_risk_count > 0:
        return (
            "RED",
            f"Supplier deliveries are cancelled; {need_by_order_id} ({need_by}) is at risk of shortage.",
        )

    if projected_delivery_eta is None:
        return (
            "RED",
            f"No scheduled supplier delivery covers {need_by_order_id} before Need-by ({need_by}).",
        )

    eta_dt = _parse_ts(projected_delivery_eta, "projected_delivery_eta")
    if eta_dt > need_dt:
        return (
            "RED",
            f"Projected delivery ETA ({projected_delivery_eta}) is after Need-by ({need_by}) for {need_by_order_id}.",
        )

    if clock_dt >= need_dt and clock_dt < eta_dt:
        return (
            "RED",
            f"Demo Clock ({clock_dt.strftime('%Y-%m-%dT%H:%M')}) has reached Need-by ({need_by}) before delivery arrival.",
        )

    if (need_dt - eta_dt) <= buffer_delta:
        return (
            "AMBER",
            f"Projected delivery ({projected_delivery_eta}) is within {warning_buffer_minutes} min of Need-by ({need_by}).",
        )

    if clock_dt < eta_dt and (need_dt - clock_dt) <= buffer_delta:
        return (
            "AMBER",
            f"Demo Clock is within {warning_buffer_minutes} min of Need-by ({need_by}) while delivery is still pending.",
        )

    return (
        "GREEN",
        f"Projected delivery ({projected_delivery_eta}) arrives safely before Need-by ({need_by}).",
    )


def _build_location_reason(
    *,
    kind: str,
    loc_name: str,
    opening_stock: int,
    required_units: int,
    scheduled_units: int,
    first_disrupted_risk: dict[str, Any] | None,
    first_current_risk: dict[str, Any] | None,
    cancelled: bool,
) -> str:
    if kind == "warehouse":
        return f"Warehouse reserve stock ({opening_stock} units) available for transfer."

    if required_units == 0:
        return f"No upcoming pickups scheduled at {loc_name}."

    if first_disrupted_risk is None:
        return (
            f"Existing stock ({opening_stock} units) covers all {required_units} required units "
            "even if scheduled supplier deliveries are removed."
        )

    shortage = max(0, first_disrupted_risk["units"] - first_disrupted_risk["available"])
    if cancelled and first_current_risk is not None:
        return (
            f"Supplier disruption active: {loc_name} opening stock ({opening_stock} units) "
            f"is insufficient before {first_disrupted_risk['id']} "
            f"({first_disrupted_risk['units']} units due {first_disrupted_risk['due']}, "
            f"{shortage} units short)."
        )

    return (
        f"At risk if scheduled supplier deliveries ({scheduled_units} units) are removed: "
        f"{loc_name} stock ({opening_stock} units) runs short at {first_disrupted_risk['id']} "
        f"({first_disrupted_risk['units']} units due {first_disrupted_risk['due']}, "
        f"{shortage} units short)."
    )


def compute_stock_monitor(
    scenario: dict[str, Any],
    *,
    cancelled: bool = False,
    demo_clock: str | None = None,
    delivery_updates: dict[str, dict[str, Any]] | None = None,
    warning_buffer_minutes: int = DEFAULT_WARNING_BUFFER_MINUTES,
) -> dict[str, Any]:
    """Compute stock availability, Need-by times, supplier delays, and RED/AMBER/GREEN alarms."""
    try:
        validate_scenario(scenario)
    except OptimizationError as exc:
        raise StockMonitorError(str(exc)) from exc

    if isinstance(warning_buffer_minutes, bool) or not isinstance(warning_buffer_minutes, int) or warning_buffer_minutes < 0:
        raise StockMonitorError("warning_buffer_minutes must be a non-negative integer.")

    clock_str = (
        demo_clock.strip()
        if isinstance(demo_clock, str) and demo_clock.strip()
        else f"{scenario['start']}T09:00"
    )
    clock_dt = _parse_ts(clock_str, "demo_clock")
    clock_normalized = clock_dt.strftime("%Y-%m-%dT%H:%M")

    product = scenario.get("product")
    if not isinstance(product, str) or not product.strip():
        raise StockMonitorError("Scenario is missing a valid product name.")

    working = deepcopy(scenario)
    updates = delivery_updates or {}
    deliveries_by_id = {d["id"]: d for d in working["deliveries"]}
    for d_id in updates:
        if d_id not in deliveries_by_id:
            raise StockMonitorError(f"Unknown delivery ID in delay update: {d_id}")

    delivery_projections: list[dict[str, Any]] = []
    projected_eta_by_loc: dict[str, str] = {}
    for delivery in working["deliveries"]:
        d_id = delivery["id"]
        original_eta = delivery["eta"]
        original_dt = _parse_ts(original_eta, f"{d_id} original ETA")
        upd = updates.get(d_id, {})
        delay_minutes = 0
        projected_dt = original_dt

        if "delay_minutes" in upd and upd["delay_minutes"] is not None:
            raw_delay = upd["delay_minutes"]
            if isinstance(raw_delay, bool) or not isinstance(raw_delay, int) or raw_delay < 0:
                raise StockMonitorError(f"delay_minutes for {d_id} must be a non-negative integer.")
            delay_minutes = raw_delay
            projected_dt = original_dt + timedelta(minutes=delay_minutes)

        if "eta" in upd and upd["eta"] is not None and str(upd["eta"]).strip():
            projected_dt = _parse_ts(str(upd["eta"]), f"{d_id} revised ETA")
            delay_minutes = max(0, int((projected_dt - original_dt).total_seconds() // 60))

        projected_eta = projected_dt.strftime("%Y-%m-%dT%H:%M")
        delivery["eta"] = projected_eta
        is_cancelled = delivery_cancelled(delivery, working, cancelled)
        if not is_cancelled:
            loc_id = delivery["location"]
            if loc_id not in projected_eta_by_loc or projected_eta < projected_eta_by_loc[loc_id]:
                projected_eta_by_loc[loc_id] = projected_eta

        delivery_projections.append({
            "id": d_id,
            "location": delivery["location"],
            "units": int(delivery["units"]),
            "original_eta": original_eta,
            "projected_eta": projected_eta,
            "delay_minutes": delay_minutes,
            "cancelled": is_cancelled,
        })

    current_board = pickup_board(working, cancelled=cancelled)
    disrupted_board = pickup_board(working, cancelled=True)

    # Reuse the existing OR-Tools optimizer (no second optimizer) to compute
    # feasible warehouse reserve transfer allocations and full recovery linkage.
    warehouse_ids = {
        loc["id"] for loc in scenario["locations"] if loc["kind"] == "warehouse"
    }
    wh_transfer_by_shop: dict[str, int] = {}
    wh_transferred_by_source: dict[str, int] = {}
    backup_by_shop: dict[str, int] = {}
    recovery_summary: dict[str, Any] = {
        "solver_status": "not_run",
        "total_recovery_cost": 0,
        "covered_after_recovery": 0,
        "remaining_at_risk_after_recovery": 0,
    }
    try:
        opt_result = optimize_recovery(scenario, cancelled=True, strategy="max_pickups")
        for dispatch in opt_result["dispatches"]:
            units = int(dispatch["units"])
            if dispatch["source"] in warehouse_ids:
                wh_transfer_by_shop[dispatch["location"]] = (
                    wh_transfer_by_shop.get(dispatch["location"], 0) + units
                )
                wh_transferred_by_source[dispatch["source"]] = (
                    wh_transferred_by_source.get(dispatch["source"], 0) + units
                )
            else:
                backup_by_shop[dispatch["location"]] = (
                    backup_by_shop.get(dispatch["location"], 0) + units
                )
        recovery_summary = {
            "solver_status": opt_result["status"],
            "total_recovery_cost": opt_result["totalCost"],
            "covered_after_recovery": opt_result["summary"]["coveredCount"],
            "remaining_at_risk_after_recovery": opt_result["summary"]["atRiskCount"],
        }
    except OptimizationError:
        pass

    current_by_loc: dict[str, list[dict[str, Any]]] = {}
    disrupted_by_loc: dict[str, list[dict[str, Any]]] = {}
    for row in current_board:
        current_by_loc.setdefault(row["location"], []).append(row)
    for row in disrupted_board:
        disrupted_by_loc.setdefault(row["location"], []).append(row)

    deliveries_by_loc: dict[str, int] = {}
    for delivery in scenario["deliveries"]:
        loc_id = delivery["location"]
        deliveries_by_loc[loc_id] = deliveries_by_loc.get(loc_id, 0) + int(delivery["units"])

    locations_out: list[dict[str, Any]] = []
    shop_opening_total = 0
    warehouse_stock_total = 0

    for loc in scenario["locations"]:
        loc_id = loc["id"]
        loc_name = loc["name"]
        kind = loc["kind"]
        opening = int(loc["stock"])
        if kind == "shop":
            shop_opening_total += opening
        else:
            warehouse_stock_total += opening

        loc_current = current_by_loc.get(loc_id, [])
        loc_disrupted = disrupted_by_loc.get(loc_id, [])
        required_units = sum(int(order["units"]) for order in loc_disrupted)
        scheduled_units = deliveries_by_loc.get(loc_id, 0)

        current_risks = [o for o in loc_current if o["atRisk"]]
        disrupted_risks = [o for o in loc_disrupted if o["atRisk"]]
        first_disrupted_risk = disrupted_risks[0] if disrupted_risks else None
        first_current_risk = current_risks[0] if current_risks else None

        dependent_pickups = [o["id"] for o in loc_disrupted]
        reason = _build_location_reason(
            kind=kind,
            loc_name=loc_name,
            opening_stock=opening,
            required_units=required_units,
            scheduled_units=scheduled_units,
            first_disrupted_risk=first_disrupted_risk,
            first_current_risk=first_current_risk,
            cancelled=cancelled,
        )

        first_shortage_units = (
            max(0, first_disrupted_risk["units"] - first_disrupted_risk["available"])
            if first_disrupted_risk
            else 0
        )
        proposed_wh_transfer = wh_transfer_by_shop.get(loc_id, 0) if kind == "shop" else 0
        remaining_shortage = max(0, first_shortage_units - proposed_wh_transfer) if kind == "shop" else 0
        wh_dispatched = wh_transferred_by_source.get(loc_id, 0) if kind == "warehouse" else 0
        remaining_wh_stock = max(0, opening - wh_dispatched) if kind == "warehouse" else 0

        need_by_val = first_disrupted_risk["due"] if first_disrupted_risk else None
        need_by_id = first_disrupted_risk["id"] if first_disrupted_risk else None
        proj_eta_for_loc = projected_eta_by_loc.get(loc_id)
        alarm_level, alarm_reason = _evaluate_alarm(
            kind=kind,
            cancelled=cancelled,
            need_by=need_by_val,
            need_by_order_id=need_by_id,
            current_at_risk_count=len(current_risks),
            clock_dt=clock_dt,
            projected_delivery_eta=proj_eta_for_loc,
            warning_buffer_minutes=warning_buffer_minutes,
        )

        locations_out.append({
            "location_id": loc_id,
            "location_name": loc_name,
            "kind": kind,
            "opening_stock": opening,
            "required_units": required_units,
            "scheduled_delivery_units": scheduled_units,
            "current_at_risk_count": len(current_risks),
            "disrupted_at_risk_count": len(disrupted_risks),
            "at_risk": bool(disrupted_risks),
            "need_by": need_by_val,
            "need_by_order_id": need_by_id,
            "projected_delivery_eta": proj_eta_for_loc,
            "alarm_level": alarm_level,
            "alarm_reason": alarm_reason,
            "first_shortage_units": first_shortage_units,
            "proposed_warehouse_transfer": proposed_wh_transfer,
            "remaining_shortage": remaining_shortage,
            "remaining_warehouse_stock": remaining_wh_stock,
            "backup_supplier_units": backup_by_shop.get(loc_id, 0) if kind == "shop" else 0,
            "dependent_pickups": dependent_pickups,
            "reason": reason,
        })

    all_disrupted_risks = [o for o in disrupted_board if o["atRisk"]]
    earliest_risk = all_disrupted_risks[0] if all_disrupted_risks else None
    loc_names = {loc["id"]: loc["name"] for loc in scenario["locations"]}
    total_required = sum(int(o["units"]) for o in disrupted_board)
    total_scheduled_deliveries = sum(int(d["units"]) for d in scenario["deliveries"])

    if earliest_risk is None:
        product_reason = (
            f"Shop opening stock ({shop_opening_total} units) covers all {total_required} "
            "upcoming pickup units even without scheduled supplier deliveries."
        )
    else:
        earliest_loc = loc_names.get(earliest_risk["location"], earliest_risk["location"])
        short_units = max(0, earliest_risk["units"] - earliest_risk["available"])
        product_reason = (
            f"Earliest shortage occurs at {earliest_loc} on {earliest_risk['due']} "
            f"({earliest_risk['id']}, {short_units} units short) if supplier deliveries "
            f"({total_scheduled_deliveries} units) are removed."
        )

    total_shop_shortage = sum(
        loc["first_shortage_units"] for loc in locations_out if loc["kind"] == "shop"
    )
    total_wh_transferred = sum(
        loc["proposed_warehouse_transfer"] for loc in locations_out if loc["kind"] == "shop"
    )
    total_remaining_shortage = sum(
        loc["remaining_shortage"] for loc in locations_out if loc["kind"] == "shop"
    )
    remaining_wh_reserve = max(0, warehouse_stock_total - total_wh_transferred)

    shop_alarms = [loc for loc in locations_out if loc["kind"] == "shop"]
    if any(loc["alarm_level"] == "RED" for loc in shop_alarms):
        overall_loc = next(loc for loc in shop_alarms if loc["alarm_level"] == "RED")
    elif any(loc["alarm_level"] == "AMBER" for loc in shop_alarms):
        overall_loc = next(loc for loc in shop_alarms if loc["alarm_level"] == "AMBER")
    elif shop_alarms:
        overall_loc = shop_alarms[0]
    else:
        overall_loc = {"alarm_level": "GREEN", "alarm_reason": "No shop locations configured."}

    return {
        "scenario_name": scenario["name"],
        "supplier": scenario["supplier"],
        "cancelled": cancelled,
        "demo_clock": clock_normalized,
        "warning_buffer_minutes": warning_buffer_minutes,
        "data_disclaimer": (
            "Simulated monitoring — not real-time. Challenge planning data from data/pickups.json; "
            "recommendations only, no transfers executed."
        ),
        "deliveries": delivery_projections,
        "product_summary": {
            "product": product.strip(),
            "shop_opening_stock": shop_opening_total,
            "warehouse_stock": warehouse_stock_total,
            "total_network_stock": shop_opening_total + warehouse_stock_total,
            "total_required_units": total_required,
            "scheduled_delivery_units": total_scheduled_deliveries,
            "total_shop_shortage": total_shop_shortage,
            "total_warehouse_transferred": total_wh_transferred,
            "total_remaining_shortage": total_remaining_shortage,
            "remaining_warehouse_stock": remaining_wh_reserve,
            "at_risk": bool(all_disrupted_risks),
            "alarm_level": overall_loc["alarm_level"],
            "alarm_reason": overall_loc["alarm_reason"],
            "need_by": earliest_risk["due"] if earliest_risk else None,
            "need_by_order_id": earliest_risk["id"] if earliest_risk else None,
            "need_by_location": (
                loc_names.get(earliest_risk["location"], earliest_risk["location"])
                if earliest_risk
                else None
            ),
            "first_shortage_units": (
                max(0, earliest_risk["units"] - earliest_risk["available"])
                if earliest_risk
                else 0
            ),
            "dependent_pickups": [o["id"] for o in disrupted_board],
            "reason": product_reason,
            "recovery_linkage": recovery_summary,
        },
        "locations": locations_out,
    }
