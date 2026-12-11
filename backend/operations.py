"""Python equivalents of the Pickup Desk business rules in operations.mjs."""

from datetime import date, timedelta
import math
from typing import Any


def delivery_cancelled(delivery: dict[str, Any], scenario: dict[str, Any], cancelled: bool) -> bool:
    """Return True if a scheduled delivery falls inside the supplier disruption window."""
    if not cancelled or delivery["supplier"] != scenario["supplier"] or delivery["status"] != "scheduled":
        return False
    start = date.fromisoformat(scenario["start"])
    dispatch = date.fromisoformat(delivery["dispatch"][:10])
    days_since_start = (dispatch - start).days
    return 0 <= days_since_start < scenario["days"]


def pickup_board(
    scenario: dict[str, Any],
    cancelled: bool = False,
    dispatches: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Compute stock availability and risk for each pickup order in deadline order."""
    active_dispatches = dispatches or []
    stock: dict[str, int] = {
        location["id"]: location["stock"]
        for location in scenario["locations"]
    }
    deliveries = [
        delivery
        for delivery in scenario["deliveries"]
        if not delivery_cancelled(delivery, scenario, cancelled)
    ]
    arrivals = sorted([*deliveries, *active_dispatches], key=lambda item: item["eta"])
    orders = sorted(scenario["orders"], key=lambda order: (order["due"], order["id"]))

    receipt = 0
    board: list[dict[str, Any]] = []
    for order in orders:
        while receipt < len(arrivals) and arrivals[receipt]["eta"] <= order["due"]:
            delivery = arrivals[receipt]
            receipt += 1
            location_id = delivery["location"]
            stock[location_id] = stock.get(location_id, 0) + delivery["units"]

        available = stock[order["location"]]
        at_risk = available < order["units"]
        if not at_risk:
            stock[order["location"]] = available - order["units"]

        board.append({
            **order,
            "atRisk": at_risk,
            "available": available,
        })

    return board


def timeline_days(scenario: dict[str, Any], board: list[dict[str, Any]]) -> list[str]:
    """Return sorted ISO dates covering the scenario window and all order due dates."""
    days = {order["due"][:10] for order in board}
    start = date.fromisoformat(scenario["start"])
    for offset in range(scenario["days"]):
        days.add((start + timedelta(days=offset)).isoformat())
    return sorted(days)


def dispatched_units(dispatches: list[dict[str, Any]], field: str, item_id: str) -> int:
    """Sum units dispatched matching a given field and identifier."""
    return sum(dispatch["units"] for dispatch in dispatches if dispatch[field] == item_id)


def dispatch_spend(dispatches: list[dict[str, Any]]) -> int | float:
    """Sum total cost across all recorded dispatches."""
    return sum(dispatch["cost"] for dispatch in dispatches)


def dispatch_limit(
    scenario: dict[str, Any],
    dispatches: list[dict[str, Any]],
    quote: dict[str, Any],
) -> int:
    """Compute maximum whole units that can be dispatched on a warehouse route."""
    warehouse = next(
        location for location in scenario["locations"] if location["id"] == quote["source"]
    )
    stock = warehouse["stock"] - dispatched_units(dispatches, "source", quote["source"])
    capacity = quote["capacity"] - dispatched_units(dispatches, "quote", quote["id"])
    budget = scenario["budget"] - dispatch_spend(dispatches)
    cost_per_unit = quote["costPerUnit"]
    affordable = math.floor(budget / cost_per_unit) if cost_per_unit > 0 else math.inf
    return max(0, int(min(stock, capacity, affordable)))


def record_dispatch(
    scenario: dict[str, Any],
    dispatches: list[dict[str, Any]],
    quote: dict[str, Any],
    location: str,
    units: int,
) -> dict[str, Any]:
    """Validate and construct a manual dispatch record matching operations.mjs."""
    if location not in quote["destinations"]:
        raise ValueError("Select a destination on this route.")
    limit = dispatch_limit(scenario, dispatches, quote)
    if isinstance(units, bool) or not isinstance(units, int) or units < 1 or units > limit:
        raise ValueError(
            f"Enter a whole quantity from 1 to {limit}."
            if limit
            else "No units can be dispatched on this route."
        )
    return {
        "id": f"TX-{len(dispatches) + 1:03d}",
        "quote": quote["id"],
        "source": quote["source"],
        "location": location,
        "units": units,
        "eta": quote["eta"],
        "cost": units * quote["costPerUnit"],
    }
