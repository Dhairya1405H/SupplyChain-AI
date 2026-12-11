"""FastAPI application for the Supply Chain AI Pickup Desk (Phase 1)."""

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from backend.loader import DataLoadError, load_pickups_scenario
from backend.operations import delivery_cancelled, pickup_board, timeline_days
from backend.optimizer import OptimizationError, Strategy, build_recovery_plan, optimize_recovery
from backend.schemas import (
    DeliveryStatus,
    HealthResponse,
    OptimizeRequest,
    OptimizeResponse,
    PickupOrderStatus,
    PickupsResponse,
    PickupSummary,
    RecoveryPlanRequest,
    RecoveryPlanResponse,
    ScenarioMeta,
    ScenarioResponse,
)

app = FastAPI(
    title="Supply Chain AI - Pickup Desk API",
    version="0.1.0",
    description="Phase 1 backend mirroring the Pickup Desk business rules from operations.mjs.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://127.0.0.1:8010",
        "http://localhost:8010",
    ],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
)


def _load_scenario_or_500() -> dict:
    try:
        return load_pickups_scenario()
    except DataLoadError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Return service health status."""
    return HealthResponse(
        status="ok",
        service="supplychain-ai-backend",
        dataset="pickups",
    )


@app.get("/api/scenario", response_model=ScenarioResponse)
def get_scenario() -> ScenarioResponse:
    """Return the active Pickup Desk scenario loaded from data/pickups.json."""
    scenario = _load_scenario_or_500()
    return ScenarioResponse(**scenario)


@app.get("/api/pickups", response_model=PickupsResponse)
def get_pickups(
    cancelled: bool = Query(
        default=False,
        description="Whether scheduled dispatches from the disrupted supplier are cancelled.",
    ),
) -> PickupsResponse:
    """Compute the pickup board, timeline days, and delivery statuses."""
    scenario = _load_scenario_or_500()
    try:
        board = pickup_board(scenario, cancelled=cancelled)
        days = timeline_days(scenario, board)
        deliveries = [
            DeliveryStatus(
                **delivery,
                cancelled=delivery_cancelled(delivery, scenario, cancelled),
            )
            for delivery in scenario["deliveries"]
        ]
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=500, detail=f"Failed to compute pickup board: {exc}") from exc

    orders = [
        PickupOrderStatus(
            **item,
            shortage=max(0, item["units"] - item["available"]) if item["atRisk"] else 0,
        )
        for item in board
    ]
    risks = [order for order in orders if order.atRisk]

    return PickupsResponse(
        scenario=ScenarioMeta(
            name=scenario["name"],
            start=scenario["start"],
            days=scenario["days"],
            product=scenario["product"],
            supplier=scenario["supplier"],
            budget=scenario["budget"],
        ),
        cancelled=cancelled,
        timelineDays=days,
        summary=PickupSummary(
            totalOrders=len(orders),
            coveredCount=len(orders) - len(risks),
            atRiskCount=len(risks),
            firstShortage=risks[0] if risks else None,
        ),
        orders=orders,
        deliveries=deliveries,
    )


def _run_optimize(payload: OptimizeRequest) -> OptimizeResponse:
    scenario = _load_scenario_or_500()
    try:
        result = optimize_recovery(
            scenario,
            cancelled=payload.cancelled,
            strategy=payload.strategy,
            budget=payload.budget,
            min_pickups=payload.min_pickups,
            protected_orders=payload.protected_orders,
            order_deadlines=payload.order_deadlines,
            quote_etas=payload.quote_etas,
            quote_capacities=payload.quote_capacities,
        )
    except OptimizationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return OptimizeResponse(**result)


@app.get("/api/optimize", response_model=OptimizeResponse)
def get_optimize(
    cancelled: bool = Query(default=True, description="Assume supplier dispatches are cancelled."),
    strategy: Strategy = Query(default="max_pickups", description="Optimization objective."),
    budget: float | None = Query(default=None, description="Optional recovery budget override."),
    min_pickups: int | None = Query(default=None, description="Optional minimum covered orders."),
) -> OptimizeResponse:
    """Recommend an optimal recovery dispatch plan using OR-Tools."""
    return _run_optimize(
        OptimizeRequest(
            cancelled=cancelled,
            strategy=strategy,
            budget=budget,
            min_pickups=min_pickups,
        )
    )


@app.post("/api/optimize", response_model=OptimizeResponse)
def post_optimize(payload: OptimizeRequest) -> OptimizeResponse:
    """Recommend an optimal recovery plan with optional what-if overrides."""
    return _run_optimize(payload)


@app.post("/api/recovery/plan", response_model=RecoveryPlanResponse)
def post_recovery_plan(payload: RecoveryPlanRequest) -> RecoveryPlanResponse:
    """Compute a deterministic OR-Tools recovery plan for the Pickup Desk."""
    scenario = _load_scenario_or_500()
    try:
        plan = build_recovery_plan(
            scenario,
            supplier_disruption=payload.supplier_disruption,
            budget=payload.budget,
        )
    except OptimizationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RecoveryPlanResponse(**plan)
