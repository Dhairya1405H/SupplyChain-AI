"""Simulated Delivery Tracker and Demo Clock for the Pickup Desk (data/pickups.json)."""

from datetime import datetime, timedelta
from typing import Any

from backend.operations import delivery_cancelled
from backend.optimizer import OptimizationError, validate_scenario

DELIVERY_STAGES = (
    "Scheduled",
    "Dispatched",
    "In Transit",
    "Arriving",
    "Delivered",
    "Delayed",
    "Cancelled",
)

STAGE_PROGRESS: dict[str, int] = {
    "Scheduled": 10,
    "Dispatched": 30,
    "In Transit": 55,
    "Arriving": 80,
    "Delivered": 100,
    "Delayed": 40,
    "Cancelled": 0,
}

TRACKER_DISCLAIMER = "Simulated delivery tracking — no live GPS"


class DeliveryTrackerError(Exception):
    """Raised when delivery tracker inputs, stages, or timestamps are invalid."""


def _parse_ts(value: str, label: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise DeliveryTrackerError(f"Missing or empty timestamp for {label}.")
    try:
        return datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise DeliveryTrackerError(f"Invalid ISO timestamp for {label}: {value}") from exc


def _default_stage(raw_status: str) -> str:
    normalized = raw_status.strip().lower()
    mapping = {
        "scheduled": "Scheduled",
        "dispatched": "Dispatched",
        "in transit": "In Transit",
        "arriving": "Arriving",
        "delivered": "Delivered",
        "delayed": "Delayed",
        "cancelled": "Cancelled",
    }
    return mapping.get(normalized, "Scheduled")


def _compute_alert(status: str, clock_dt: datetime, eta_dt: datetime) -> tuple[str, str]:
    if status == "Cancelled":
        return "Supplier delivery cancelled in disruption window.", "risk"
    if status == "Delivered":
        return "Simulated delivery marked Delivered.", "covered"
    if status == "Delayed":
        if clock_dt > eta_dt:
            return "Delayed past revised ETA relative to Demo Clock.", "risk"
        return "Delivery delayed — revised ETA active.", "risk"
    if clock_dt > eta_dt:
        return "Overdue against Demo Clock (not yet marked Delivered).", "risk"
    if eta_dt - clock_dt <= timedelta(hours=2):
        return "Arriving within 2 hours of Demo Clock.", "neutral"
    return "On schedule relative to Demo Clock.", "neutral"


def build_delivery_tracker(
    scenario: dict[str, Any],
    *,
    cancelled: bool = False,
    demo_clock: str | None = None,
    updates: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build deterministic simulated delivery tracking state without touching system clock."""
    try:
        validate_scenario(scenario)
    except OptimizationError as exc:
        raise DeliveryTrackerError(str(exc)) from exc

    clock_str = demo_clock.strip() if isinstance(demo_clock, str) and demo_clock.strip() else f"{scenario['start']}T09:00"
    clock_dt = _parse_ts(clock_str, "demo_clock")
    clock_normalized = clock_dt.strftime("%Y-%m-%dT%H:%M")

    loc_names = {loc["id"]: loc["name"] for loc in scenario["locations"]}
    deliveries_by_id = {d["id"]: d for d in scenario["deliveries"]}

    parsed_updates = updates or {}
    for delivery_id in parsed_updates:
        if delivery_id not in deliveries_by_id:
            raise DeliveryTrackerError(f"Unknown delivery ID in update: {delivery_id}")

    items: list[dict[str, Any]] = []
    for delivery in scenario["deliveries"]:
        d_id = delivery["id"]
        scheduled_eta = delivery["eta"]
        scheduled_dt = _parse_ts(scheduled_eta, f"{d_id} scheduled ETA")
        base_stage = _default_stage(delivery["status"])

        update = parsed_updates.get(d_id, {})
        effective_dt = scheduled_dt
        delay_minutes = 0
        manual_stage: str | None = None

        if "delay_minutes" in update and update["delay_minutes"] is not None:
            raw_delay = update["delay_minutes"]
            if isinstance(raw_delay, bool) or not isinstance(raw_delay, int) or raw_delay < 0:
                raise DeliveryTrackerError(f"delay_minutes for {d_id} must be a non-negative integer.")
            delay_minutes = raw_delay
            effective_dt = scheduled_dt + timedelta(minutes=delay_minutes)

        if "eta" in update and update["eta"] is not None and str(update["eta"]).strip():
            effective_dt = _parse_ts(str(update["eta"]), f"{d_id} revised ETA")
            delay_minutes = max(0, int((effective_dt - scheduled_dt).total_seconds() // 60))

        if "status" in update and update["status"] is not None:
            stage = str(update["status"]).strip()
            if stage not in DELIVERY_STAGES:
                raise DeliveryTrackerError(
                    f"Invalid delivery stage '{stage}' for {d_id}. "
                    f"Allowed stages: {', '.join(DELIVERY_STAGES)}."
                )
            manual_stage = stage

        is_cancelled_by_supplier = delivery_cancelled(delivery, scenario, cancelled)
        if is_cancelled_by_supplier:
            effective_stage = "Cancelled"
        elif manual_stage is not None:
            effective_stage = manual_stage
        elif delay_minutes > 0:
            effective_stage = "Delayed"
        else:
            effective_stage = base_stage

        effective_eta = effective_dt.strftime("%Y-%m-%dT%H:%M")
        alert_message, alert_tone = _compute_alert(effective_stage, clock_dt, effective_dt)

        items.append({
            "id": d_id,
            "source": delivery["supplier"],
            "destination": delivery["location"],
            "destination_name": loc_names.get(delivery["location"], delivery["location"]),
            "quantity": int(delivery["units"]),
            "dispatch": delivery["dispatch"],
            "scheduled_eta": scheduled_eta,
            "effective_eta": effective_eta,
            "delay_minutes": delay_minutes,
            "status": effective_stage,
            "cancelled_by_supplier": is_cancelled_by_supplier,
            "progress_pct": STAGE_PROGRESS[effective_stage],
            "alert_message": alert_message,
            "alert_tone": alert_tone,
        })

    return {
        "scenario_name": scenario["name"],
        "supplier": scenario["supplier"],
        "cancelled": cancelled,
        "demo_clock": clock_normalized,
        "disclaimer": TRACKER_DISCLAIMER,
        "allowed_stages": list(DELIVERY_STAGES),
        "deliveries": items,
    }
