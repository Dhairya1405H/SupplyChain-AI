"""FastAPI application for the Supply Chain AI Pickup Desk (Phase 1)."""

import os

from fastapi import FastAPI, File, Header, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from backend.alternatives import approve_alternative, compare_alternatives
from backend.delivery_tracker import DeliveryTrackerError, build_delivery_tracker
from backend.demand_forecast import DemandForecastError, generate_demand_forecast
from backend.persistence import (
    RolePermissionError,
    enforce_role,
    load_session_state,
    query_audit_log,
    record_audit_event,
    reset_session_state,
    save_session_state,
)
from backend.staff_documents import generate_staff_documents
from backend.excel_import import (
    ExcelParseError,
    confirm_excel_rows,
    confirm_workbook_import,
    parse_and_validate_excel,
    parse_and_validate_workbook,
)
from backend.loader import DataLoadError, load_pickups_scenario
from backend.raw_sourcing import (
    SourcingError,
    calculate_osrm_route,
    geocode_location,
    search_nearby_suppliers,
)
from backend.operations import delivery_cancelled, pickup_board, timeline_days
from backend.optimizer import OptimizationError, Strategy, build_recovery_plan, optimize_recovery
from backend.schemas import (
    AlternativesCompareRequest,
    AlternativesCompareResponse,
    AuditLogResponse,
    DeliveryStatus,
    DeliveryTrackerRequest,
    DeliveryTrackerResponse,
    DemandForecastResponse,
    ExcelConfirmRequest,
    ExcelConfirmResponse,
    ExcelPreviewResponse,
    GeocodeRequest,
    GeocodeResponse,
    HealthResponse,
    ManagerApproveRequest,
    ManagerApproveResponse,
    OptimizeRequest,
    OptimizeResponse,
    PickupOrderStatus,
    PickupsResponse,
    PickupSummary,
    RecoveryPlanRequest,
    RecoveryPlanResponse,
    ScenarioMeta,
    ScenarioResponse,
    SessionStateResponse,
    SessionStateUpdateRequest,
    SourcingRouteRequest,
    SourcingRouteResponse,
    SourcingSearchRequest,
    SourcingSearchResponse,
    StaffDocumentsRequest,
    StaffDocumentsResponse,
    StockMonitorRequest,
    StockMonitorResponse,
    WorkbookConfirmRequest,
    WorkbookConfirmResponse,
    WorkbookPreviewResponse,
)
from backend.stock_monitor import StockMonitorError, compute_stock_monitor

app = FastAPI(
    title="Supply Chain AI - Pickup Desk API",
    version="0.1.0",
    description="Phase 1 backend mirroring the Pickup Desk business rules from operations.mjs.",
)

DEFAULT_CORS_ORIGINS = [
    "http://127.0.0.1:8000",
    "http://localhost:8000",
    "http://127.0.0.1:8010",
    "http://localhost:8010",
]


def _allowed_cors_origins() -> list[str]:
    origins = list(DEFAULT_CORS_ORIGINS)
    raw_extra = os.environ.get("CORS_ALLOW_ORIGINS", "")
    for item in raw_extra.split(","):
        origin = item.strip()
        if origin and origin != "*" and origin not in origins:
            origins.append(origin)
    return origins


app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_cors_origins(),
    allow_methods=["GET", "POST", "PUT", "OPTIONS"],
    allow_headers=["Content-Type", "X-User-Role"],
)


def _require_role(role_header: str | None, permission: str) -> str:
    try:
        return enforce_role(role_header, permission)
    except RolePermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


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
def post_recovery_plan(
    payload: RecoveryPlanRequest,
    x_user_role: str | None = Header(default=None),
) -> RecoveryPlanResponse:
    """Compute a deterministic OR-Tools recovery plan for the Pickup Desk."""
    role = _require_role(x_user_role, "recovery_plan")
    scenario = payload.scenario_override.model_dump() if payload.scenario_override else _load_scenario_or_500()
    try:
        plan = build_recovery_plan(
            scenario,
            supplier_disruption=payload.supplier_disruption,
            budget=payload.budget,
        )
    except OptimizationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    record_audit_event(
        actor_role=role,
        action="recovery_plan_generated",
        entity=plan["scenario_name"],
        after_state={
            "solver_status": plan["solver_status"],
            "covered": plan["pickup_summary"]["orders_fully_covered_after_recovery"],
            "cost": plan["total_recovery_cost"],
        },
        details=f"Generated recovery plan (disruption={payload.supplier_disruption}).",
    )
    return RecoveryPlanResponse(**plan)


@app.post("/api/recovery/compare", response_model=AlternativesCompareResponse)
def post_recovery_compare(
    payload: AlternativesCompareRequest,
    x_user_role: str | None = Header(default=None),
) -> AlternativesCompareResponse:
    """Compare Do Nothing, Warehouse Transfer, Backup Supplier, and OR-Tools Mixed Recovery."""
    role = _require_role(x_user_role, "recovery_compare")
    scenario = payload.scenario_override.model_dump() if payload.scenario_override else _load_scenario_or_500()
    try:
        updates = {k: v.model_dump() for k, v in payload.delivery_updates.items()}
        result = compare_alternatives(
            scenario,
            supplier_disruption=payload.supplier_disruption,
            budget=payload.budget,
            demo_clock=payload.demo_clock,
            delivery_updates=updates,
        )
    except OptimizationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    record_audit_event(
        actor_role=role,
        action="alternatives_compared",
        entity=result["scenario_name"],
        demo_clock=result["demo_clock"],
        after_state={"recommended": result["recommended_strategy_id"]},
        details="Compared 4 recovery alternatives.",
    )
    return AlternativesCompareResponse(**result)


@app.post("/api/recovery/approve", response_model=ManagerApproveResponse)
def post_recovery_approve(
    payload: ManagerApproveRequest,
    x_user_role: str | None = Header(default=None),
) -> ManagerApproveResponse:
    """Record an advisory manager approval or rejection for a compared recovery strategy."""
    role = _require_role(x_user_role, "recovery_approve")
    scenario = payload.scenario_override.model_dump() if payload.scenario_override else _load_scenario_or_500()
    try:
        updates = {k: v.model_dump() for k, v in payload.delivery_updates.items()}
        result = approve_alternative(
            scenario,
            strategy_id=payload.strategy_id,
            decision=payload.decision,
            supplier_disruption=payload.supplier_disruption,
            budget=payload.budget,
            demo_clock=payload.demo_clock,
            delivery_updates=updates,
            manager_note=payload.manager_note,
        )
    except OptimizationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    persisted = load_session_state()
    history = list(persisted.get("decision_history", []))
    history.append(result)
    save_session_state({"decision_history": history})

    record_audit_event(
        actor_role=role,
        action=f"manager_{payload.decision}",
        entity=result["approved_strategy_id"],
        demo_clock=result["decision_timestamp"],
        after_state={
            "decision": result["decision"],
            "covered": result["orders_fully_covered"],
            "cost": result["total_recovery_cost"],
        },
        details=result["manager_note"] or f"Advisory {result['decision']} recorded.",
    )
    return ManagerApproveResponse(**result)


@app.post("/api/staff/documents", response_model=StaffDocumentsResponse)
def post_staff_documents(
    payload: StaffDocumentsRequest,
    x_user_role: str | None = Header(default=None),
) -> StaffDocumentsResponse:
    """Generate advisory Warehouse Pick Slips, Shop Receiving Notes, Call List, and Instructions."""
    role = _require_role(x_user_role, "staff_documents")
    scenario = payload.scenario_override.model_dump() if payload.scenario_override else _load_scenario_or_500()
    try:
        updates = {k: v.model_dump() for k, v in payload.delivery_updates.items()}
        docs = generate_staff_documents(
            scenario,
            strategy_id=payload.strategy_id,
            supplier_disruption=payload.supplier_disruption,
            budget=payload.budget,
            demo_clock=payload.demo_clock,
            delivery_updates=updates,
            approved_strategy_id=payload.approved_strategy_id,
            approval_status=payload.approval_status,
        )
    except OptimizationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    record_audit_event(
        actor_role=role,
        action="staff_documents_generated",
        entity=docs["strategy_id"],
        demo_clock=docs["demo_clock"],
        after_state={"approval_status": docs["approval_status"], "pick_slips": len(docs["pick_slips"])},
        details=f"Generated staff documents ({docs['approval_status']}).",
    )
    return StaffDocumentsResponse(**docs)


@app.post("/api/warehouse/excel/preview", response_model=ExcelPreviewResponse)
async def post_warehouse_excel_preview(
    file: UploadFile = File(...),
    x_user_role: str | None = Header(default=None),
) -> ExcelPreviewResponse:
    """Parse and validate an uploaded .xlsx dispatch sheet and return a preview."""
    _require_role(x_user_role, "warehouse_excel_upload")
    filename = file.filename or "upload.xlsx"
    content = await file.read()
    try:
        preview = parse_and_validate_excel(content, filename)
    except ExcelParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ExcelPreviewResponse(**preview)


@app.post("/api/warehouse/excel/confirm", response_model=ExcelConfirmResponse)
def post_warehouse_excel_confirm(
    payload: ExcelConfirmRequest,
    x_user_role: str | None = Header(default=None),
) -> ExcelConfirmResponse:
    """Validate and confirm user-uploaded Excel dispatch rows for display."""
    role = _require_role(x_user_role, "warehouse_excel_upload")
    try:
        confirmed = confirm_excel_rows([row.model_dump() for row in payload.rows])
    except ExcelParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    save_session_state({"imported_excel_dispatches": confirmed["dispatches"]})
    record_audit_event(
        actor_role=role,
        action="warehouse_excel_imported",
        entity="imported_excel_dispatches",
        after_state={"imported_count": confirmed["imported_count"]},
        details="Confirmed user-uploaded Warehouse Dispatch Excel rows.",
    )
    return ExcelConfirmResponse(**confirmed)


@app.post("/api/excel/workbook/preview", response_model=WorkbookPreviewResponse)
async def post_excel_workbook_preview(
    file: UploadFile = File(...),
    x_user_role: str | None = Header(default=None),
) -> WorkbookPreviewResponse:
    """Parse and validate a 4-sheet Excel workbook (Stock, Pickups, Deliveries, Quotes)."""
    _require_role(x_user_role, "workbook_upload")
    filename = file.filename or "workbook.xlsx"
    content = await file.read()
    try:
        preview = parse_and_validate_workbook(content, filename)
    except ExcelParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return WorkbookPreviewResponse(**preview)


@app.post("/api/excel/workbook/confirm", response_model=WorkbookConfirmResponse)
def post_excel_workbook_confirm(
    payload: WorkbookConfirmRequest,
    x_user_role: str | None = Header(default=None),
) -> WorkbookConfirmResponse:
    """Confirm a validated 4-sheet Excel workbook import without modifying data/pickups.json."""
    role = _require_role(x_user_role, "workbook_upload")
    try:
        confirmed = confirm_workbook_import(
            [row.model_dump() for row in payload.stock],
            [row.model_dump() for row in payload.pickups],
            [row.model_dump() for row in payload.deliveries],
            [row.model_dump() for row in payload.quotes],
        )
    except ExcelParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    save_session_state({
        "uploaded_scenario": confirmed["scenario"],
        "imported_workbook": confirmed,
    })
    record_audit_event(
        actor_role=role,
        action="workbook_scenario_imported",
        entity=confirmed["scenario"]["name"],
        after_state={
            "locations": confirmed["stock_count"],
            "pickups": confirmed["pickup_count"],
            "deliveries": confirmed["delivery_count"],
            "quotes": confirmed["quote_count"],
        },
        details="Confirmed 4-sheet User-uploaded Excel Scenario.",
    )
    return WorkbookConfirmResponse(**confirmed)


@app.get("/api/stock-monitor", response_model=StockMonitorResponse)
def get_stock_monitor(
    cancelled: bool = Query(
        default=False,
        description="Whether supplier deliveries are currently cancelled.",
    ),
    demo_clock: str | None = Query(
        default=None,
        description="Optional simulated Demo Clock ISO timestamp.",
    ),
    warning_buffer_minutes: int = Query(
        default=120,
        ge=0,
        description="AMBER warning buffer in minutes before Need-by.",
    ),
) -> StockMonitorResponse:
    """Return product and location stock levels, shortage risk, Need-by timing, and alarms."""
    scenario = _load_scenario_or_500()
    try:
        monitor = compute_stock_monitor(
            scenario,
            cancelled=cancelled,
            demo_clock=demo_clock,
            warning_buffer_minutes=warning_buffer_minutes,
        )
    except StockMonitorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return StockMonitorResponse(**monitor)


@app.post("/api/stock-monitor", response_model=StockMonitorResponse)
def post_stock_monitor(payload: StockMonitorRequest) -> StockMonitorResponse:
    """Evaluate Stock Monitor with Demo Clock and manual supplier delay updates."""
    scenario = payload.scenario_override.model_dump() if payload.scenario_override else _load_scenario_or_500()
    try:
        updates = {k: v.model_dump() for k, v in payload.delivery_updates.items()}
        monitor = compute_stock_monitor(
            scenario,
            cancelled=payload.cancelled,
            demo_clock=payload.demo_clock,
            delivery_updates=updates,
            warning_buffer_minutes=payload.warning_buffer_minutes,
        )
    except StockMonitorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return StockMonitorResponse(**monitor)


@app.get("/api/deliveries/tracker", response_model=DeliveryTrackerResponse)
def get_delivery_tracker(
    cancelled: bool = Query(default=False),
    demo_clock: str | None = Query(default=None),
) -> DeliveryTrackerResponse:
    """Return simulated delivery tracking state and Demo Clock alerts."""
    scenario = _load_scenario_or_500()
    try:
        tracker = build_delivery_tracker(scenario, cancelled=cancelled, demo_clock=demo_clock)
    except DeliveryTrackerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return DeliveryTrackerResponse(**tracker)


@app.post("/api/deliveries/tracker", response_model=DeliveryTrackerResponse)
def post_delivery_tracker(payload: DeliveryTrackerRequest) -> DeliveryTrackerResponse:
    """Update simulated delivery statuses/delays or advance the Demo Clock."""
    scenario = payload.scenario_override.model_dump() if payload.scenario_override else _load_scenario_or_500()
    try:
        updates = {k: v.model_dump() for k, v in payload.updates.items()}
        tracker = build_delivery_tracker(
            scenario,
            cancelled=payload.cancelled,
            demo_clock=payload.demo_clock,
            updates=updates,
        )
    except DeliveryTrackerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return DeliveryTrackerResponse(**tracker)


@app.get("/api/state", response_model=SessionStateResponse)
def get_state(x_user_role: str | None = Header(default=None)) -> SessionStateResponse:
    """Return persisted session state from SQLite."""
    _require_role(x_user_role, "state_read")
    return SessionStateResponse(**load_session_state())


@app.put("/api/state", response_model=SessionStateResponse)
def put_state(
    payload: SessionStateUpdateRequest,
    x_user_role: str | None = Header(default=None),
) -> SessionStateResponse:
    """Persist session state updates and optionally record an audit entry."""
    role = _require_role(x_user_role, "state_write")
    if payload.manual_dispatches is not None:
        _require_role(x_user_role, "manual_dispatch")
    if payload.receiving_counts is not None:
        _require_role(x_user_role, "receiving_update")

    updates = {
        k: v
        for k, v in payload.model_dump(exclude={"audit_action", "audit_entity", "audit_details", "audit_before", "audit_after"}).items()
        if v is not None
    }
    if payload.uploaded_scenario is not None:
        updates["uploaded_scenario"] = payload.uploaded_scenario.model_dump()

    saved = save_session_state(updates)
    if payload.audit_action:
        record_audit_event(
            actor_role=role,
            action=payload.audit_action,
            entity=payload.audit_entity or "session_state",
            demo_clock=saved.get("demo_clock"),
            before_state=payload.audit_before,
            after_state=payload.audit_after,
            details=payload.audit_details,
        )
    return SessionStateResponse(**saved)


@app.post("/api/state/reset", response_model=SessionStateResponse)
def post_state_reset(x_user_role: str | None = Header(default=None)) -> SessionStateResponse:
    """Reset persisted session state to clean defaults."""
    role = _require_role(x_user_role, "state_write")
    return SessionStateResponse(**reset_session_state(actor_role=role))


@app.get("/api/audit-log", response_model=AuditLogResponse)
def get_audit_log(
    role: str | None = Query(default=None),
    action: str | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    x_user_role: str | None = Header(default=None),
) -> AuditLogResponse:
    """Return filtered audit-log entries newest-first."""
    _require_role(x_user_role, "audit_read")
    entries = query_audit_log(role=role, action=action, search=search, limit=limit)
    return AuditLogResponse(count=len(entries), entries=entries)


@app.post("/api/sourcing/geocode", response_model=GeocodeResponse)
def post_sourcing_geocode(
    payload: GeocodeRequest,
    x_user_role: str | None = Header(default=None),
) -> GeocodeResponse:
    """Geocode a manual location query via OpenStreetMap Nominatim (cached & rate-limited)."""
    _require_role(x_user_role, "stock_monitor")
    try:
        result = geocode_location(payload.query, limit=payload.limit)
    except SourcingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return GeocodeResponse(**result)


@app.post("/api/sourcing/search", response_model=SourcingSearchResponse)
def post_sourcing_search(
    payload: SourcingSearchRequest,
    x_user_role: str | None = Header(default=None),
) -> SourcingSearchResponse:
    """Discover real mapped warehouses and suppliers around coordinates via Overpass API."""
    _require_role(x_user_role, "stock_monitor")
    try:
        result = search_nearby_suppliers(
            lat=payload.lat,
            lon=payload.lon,
            radius_km=payload.radius_km,
            material=payload.material,
            limit=payload.limit,
        )
    except SourcingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return SourcingSearchResponse(**result)


@app.post("/api/sourcing/route", response_model=SourcingRouteResponse)
def post_sourcing_route(
    payload: SourcingRouteRequest,
    x_user_role: str | None = Header(default=None),
) -> SourcingRouteResponse:
    """Compute an estimated road route and driving distance via OSRM."""
    _require_role(x_user_role, "stock_monitor")
    try:
        result = calculate_osrm_route(
            origin_lat=payload.origin_lat,
            origin_lon=payload.origin_lon,
            dest_lat=payload.dest_lat,
            dest_lon=payload.dest_lon,
        )
    except SourcingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return SourcingRouteResponse(**result)


@app.get("/api/demand-forecast", response_model=DemandForecastResponse)
def get_demand_forecast(
    horizon_days: int = Query(
        default=7,
        ge=1,
        le=14,
        description="Number of future days to forecast after the end of data/demand.csv (default 7).",
    ),
    x_user_role: str | None = Header(default=None),
) -> DemandForecastResponse:
    """Return advisory next-7-day warehouse-product demand forecasts trained on data/demand.csv."""
    _require_role(x_user_role, "stock_monitor")
    try:
        result = generate_demand_forecast(horizon_days=horizon_days)
    except DemandForecastError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail="Demand forecast service failed due to an internal error.",
        ) from exc
    return DemandForecastResponse(**result)
