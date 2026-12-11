"""Staff Action Documents (Pick Slips, Receiving Notes, Call List, Instructions) for the Pickup Desk."""

from typing import Any

from backend.alternatives import compare_alternatives
from backend.optimizer import OptimizationError

DOC_DISCLAIMER = (
    "Planning document only — generated from simulated/challenge planning data. "
    "No real supplier orders, transfers, deliveries, or customer messages are executed."
)


def generate_staff_documents(
    scenario: dict[str, Any],
    *,
    strategy_id: str = "mixed_ortools",
    supplier_disruption: bool = True,
    budget: int | float | None = None,
    demo_clock: str | None = None,
    delivery_updates: dict[str, dict[str, Any]] | None = None,
    approved_strategy_id: str | None = None,
    approval_status: str | None = None,
) -> dict[str, Any]:
    """Generate advisory Warehouse Pick Slips, Shop Receiving Notes, Call List, and Staff Instructions."""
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
        raise OptimizationError(f"Unknown strategy_id '{strategy_id}'. Allowed: {allowed}.")

    is_approved = (
        approval_status == "approved_advisory" and approved_strategy_id == strategy_id
    )
    doc_approval_label = (
        "Manager Approved (Advisory)" if is_approved else "Draft — not manager approved"
    )
    clock_ts = comparison["demo_clock"]
    product_name = scenario.get("product", "Item")
    warehouse_ids = {
        loc["id"] for loc in scenario.get("locations", []) if loc.get("kind") == "warehouse"
    }
    orders_by_id = {o["id"]: o for o in scenario.get("orders", [])}

    # 1. Warehouse Pick Slips (ONLY warehouse-sourced actions; never backup supplier units).
    pick_slips: list[dict[str, Any]] = []
    for action in selected["recovery_actions"]:
        if action["recovery_source"] not in warehouse_ids:
            continue
        slip_id = f"PS-{len(pick_slips) + 1:03d}"
        orders_text = ", ".join(action["orders_supported"]) if action["orders_supported"] else "General shop buffer"
        pick_slips.append({
            "pick_slip_id": slip_id,
            "created_at": clock_ts,
            "source_warehouse_id": action["recovery_source"],
            "source_warehouse_name": action["recovery_source_name"],
            "destination_shop_id": action["destination_shop"],
            "destination_shop_name": action["destination_shop_name"],
            "product": product_name,
            "quantity_to_pick": action["recommended_quantity"],
            "related_order_ids": action["orders_supported"],
            "quote_id": action["quote_id"],
            "unit_cost": action["cost_per_unit"],
            "total_estimated_transfer_cost": action["total_action_cost"],
            "approval_status": doc_approval_label,
            "staff_instructions": (
                f"[{doc_approval_label}] Pick {action['recommended_quantity']} units of {product_name} "
                f"from {action['recovery_source_name']} for {action['destination_shop_name']} "
                f"via {action['quote_id']} (supports: {orders_text}; ETA {action['expected_arrival']})."
            ),
        })

    # 2. Shop Receiving Notes (for every recovery action arriving at a destination shop).
    receiving_notes: list[dict[str, Any]] = []
    for action in selected["recovery_actions"]:
        note_id = f"RN-{len(receiving_notes) + 1:03d}"
        receiving_notes.append({
            "receiving_note_id": note_id,
            "shop_id": action["destination_shop"],
            "shop_name": action["destination_shop_name"],
            "expected_source": action["recovery_source_name"],
            "product": product_name,
            "expected_quantity": action["recommended_quantity"],
            "related_order_ids": action["orders_supported"],
            "expected_arrival_eta": action["expected_arrival"],
            "inspection_checklist": [
                f"Verify item matches '{product_name}'",
                f"Count physical units against expected {action['recommended_quantity']} units",
                "Record any damaged or missing units before shelving",
            ],
            "received_quantity": None,
            "difference_shortage": None,
            "demo_clock": clock_ts,
            "approval_status": doc_approval_label,
        })

    # 3. Customer Call List (from unrecovered orders; never invent contact details).
    customer_call_list: list[dict[str, Any]] = []
    for unrec in selected["unrecovered_orders"]:
        orig_order = orders_by_id.get(unrec["order_id"], {})
        raw_name = str(orig_order.get("customer_name") or "").strip()
        raw_contact = str(orig_order.get("contact") or orig_order.get("phone") or "").strip()
        if raw_name and raw_contact:
            contact_display = f"{raw_name} ({raw_contact})"
        elif raw_name or raw_contact:
            contact_display = raw_name or raw_contact
        else:
            contact_display = "Contact details not provided"

        script = (
            f"Hello, this is {unrec['destination_name']} regarding pickup order {unrec['order_id']} "
            f"(scheduled {unrec['pickup_deadline']}). Due to a supply shortage ({unrec['remaining_shortage']} "
            f"units short of {unrec['required_units']} requested), we need to arrange a revised pickup time."
        )
        customer_call_list.append({
            "order_id": unrec["order_id"],
            "customer_contact": contact_display,
            "shop_id": unrec["destination"],
            "shop_name": unrec["destination_name"],
            "pickup_deadline": unrec["pickup_deadline"],
            "recovery_status": "At risk — unrecovered",
            "reason_for_call": unrec["reason"],
            "suggested_script": script,
        })

    # 4. Staff Instructions & Copyable Templates
    warehouse_staff = [slip["staff_instructions"] for slip in pick_slips] or [
        f"[{doc_approval_label}] No warehouse stock picks are required under '{selected['label']}'."
    ]
    shop_receiving_staff = [
        (
            f"[{doc_approval_label}] {rn['receiving_note_id']} at {rn['shop_name']}: "
            f"expect {rn['expected_quantity']} units of {product_name} from {rn['expected_source']} "
            f"at {rn['expected_arrival_eta']}. Count and enter received quantity manually on arrival."
        )
        for rn in receiving_notes
    ] or [
        f"[{doc_approval_label}] No incoming recovery deliveries expected at shops under '{selected['label']}'."
    ]
    customer_service_staff = [
        (
            f"[{doc_approval_label}] Contact customer for {c['order_id']} ({c['shop_name']}, "
            f"due {c['pickup_deadline']}) — {c['customer_contact']}."
        )
        for c in customer_call_list
    ] or [
        f"[{doc_approval_label}] All scheduled pickup orders are covered under '{selected['label']}'; no rescheduling calls needed."
    ]

    wh_template = "\n".join(warehouse_staff)
    shop_template = "\n".join(shop_receiving_staff)
    cs_template = (
        "\n\n".join(f"[{c['order_id']} · {c['shop_name']}]\n{c['suggested_script']}" for c in customer_call_list)
        if customer_call_list
        else "No customer rescheduling messages required for this plan."
    )

    return {
        "scenario_name": comparison["scenario_name"],
        "strategy_id": selected["strategy_id"],
        "strategy_label": selected["label"],
        "demo_clock": clock_ts,
        "is_manager_approved": is_approved,
        "approval_status": doc_approval_label,
        "disclaimer": DOC_DISCLAIMER,
        "pick_slips": pick_slips,
        "receiving_notes": receiving_notes,
        "customer_call_list": customer_call_list,
        "staff_instructions": {
            "warehouse_staff": warehouse_staff,
            "shop_receiving_staff": shop_receiving_staff,
            "customer_service_staff": customer_service_staff,
        },
        "message_templates": {
            "warehouse_dispatch_template": wh_template,
            "shop_receiving_template": shop_template,
            "customer_reschedule_template": cs_template,
        },
    }
