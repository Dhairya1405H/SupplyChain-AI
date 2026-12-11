"""Pydantic request and response schemas for the Pickup Desk FastAPI endpoints."""

from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: str
    service: str
    dataset: str


class LocationSchema(BaseModel):
    id: str
    name: str
    stock: int
    kind: str


class OrderSchema(BaseModel):
    id: str
    location: str
    units: int
    due: str


class DeliverySchema(BaseModel):
    id: str
    location: str
    units: int
    dispatch: str
    eta: str
    status: str
    supplier: str


class QuoteSchema(BaseModel):
    id: str
    kind: str
    source: str
    destinations: list[str]
    capacity: int
    eta: str
    costPerUnit: int | float


class ScenarioResponse(BaseModel):
    name: str
    start: str
    days: int
    product: str
    supplier: str
    budget: int | float
    locations: list[LocationSchema]
    orders: list[OrderSchema]
    deliveries: list[DeliverySchema]
    quotes: list[QuoteSchema]


class PickupOrderStatus(BaseModel):
    id: str
    location: str
    units: int
    due: str
    available: int
    atRisk: bool
    shortage: int


class DeliveryStatus(DeliverySchema):
    cancelled: bool


class PickupSummary(BaseModel):
    totalOrders: int
    coveredCount: int
    atRiskCount: int
    firstShortage: PickupOrderStatus | None = None


class ScenarioMeta(BaseModel):
    name: str
    start: str
    days: int
    product: str
    supplier: str
    budget: int | float


class PickupsResponse(BaseModel):
    scenario: ScenarioMeta
    cancelled: bool
    timelineDays: list[str]
    summary: PickupSummary
    orders: list[PickupOrderStatus]
    deliveries: list[DeliveryStatus]


class OptimizeRequest(BaseModel):
    cancelled: bool = True
    strategy: Literal["max_pickups", "min_cost"] = "max_pickups"
    budget: int | float | None = None
    min_pickups: int | None = None
    protected_orders: list[str] = Field(default_factory=list)
    order_deadlines: dict[str, str] = Field(default_factory=dict)
    quote_etas: dict[str, str] = Field(default_factory=dict)
    quote_capacities: dict[str, int] = Field(default_factory=dict)


class DispatchPlanItem(BaseModel):
    id: str
    quote: str
    source: str
    location: str
    units: int
    eta: str
    cost: int | float


class WarehouseUsageItem(BaseModel):
    id: str
    name: str
    opening: int
    dispatched: int
    remaining: int


class QuoteUsageItem(BaseModel):
    id: str
    kind: str
    source: str
    capacity: int
    dispatched: int
    remaining: int


class OptimizeResponse(BaseModel):
    status: str
    strategy: Literal["max_pickups", "min_cost"]
    cancelled: bool
    budget: int | float
    totalCost: int | float
    remainingBudget: int | float
    timelineDays: list[str]
    dispatches: list[DispatchPlanItem]
    warehouseUsage: list[WarehouseUsageItem]
    quoteUsage: list[QuoteUsageItem]
    summary: PickupSummary
    orders: list[PickupOrderStatus]


class RecoveryPlanRequest(BaseModel):
    supplier_disruption: bool = Field(
        default=True,
        description="Whether the original supplier's scheduled deliveries are disrupted.",
    )
    budget: int | float | None = Field(
        default=None,
        ge=0,
        description="Optional override for available recovery budget.",
    )
    scenario_override: ScenarioResponse | None = Field(
        default=None,
        description="Optional in-memory scenario (e.g. from a user-uploaded Excel workbook).",
    )


class RecoveryPickupSummary(BaseModel):
    total_orders: int
    orders_already_covered_before_recovery: int
    orders_newly_recovered: int
    orders_fully_covered_after_recovery: int
    orders_remaining_at_risk: int
    total_pickup_units_recovered: int


class RecoveryAction(BaseModel):
    quote_id: str
    quote_kind: str
    recovery_source: str
    recovery_source_name: str
    destination_shop: str
    destination_shop_name: str
    recommended_quantity: int
    expected_arrival: str
    cost_per_unit: int | float
    total_action_cost: int | float
    orders_supported: list[str]
    explanation: str


class RecoveryOrderStatus(BaseModel):
    order_id: str
    destination: str
    units: int
    due: str
    baseline_available: int
    baseline_at_risk: bool
    post_recovery_available: int
    post_recovery_at_risk: bool
    remaining_shortage: int
    status: Literal["already_covered", "newly_recovered", "still_at_risk"]


class UnrecoveredOrder(BaseModel):
    order_id: str
    destination: str
    destination_name: str
    required_units: int
    available_units: int
    remaining_shortage: int
    pickup_deadline: str
    reason: str


class RecoveryPlanResponse(BaseModel):
    solver_status: Literal["optimal", "feasible", "infeasible", "unknown", "model_invalid"]
    supplier_disruption: bool
    scenario_name: str
    optimization_objective: str
    available_budget: int | float
    total_recovery_cost: int | float
    remaining_budget: int | float
    data_disclaimer: str
    pickup_summary: RecoveryPickupSummary
    recovery_actions: list[RecoveryAction]
    order_statuses: list[RecoveryOrderStatus]
    unrecovered_orders: list[UnrecoveredOrder]


class ExcelValidationErrorItem(BaseModel):
    row: int
    field: str
    message: str


class ExcelDispatchRow(BaseModel):
    row_number: int = 2
    dispatch_id: str
    product: str = ""
    source: str
    destination: str
    quantity: int
    dispatch_date: str = ""
    eta: str
    status: str = "uploaded"
    source_label: str = "User-uploaded Excel data"


class ExcelPreviewResponse(BaseModel):
    filename: str
    sheet_name: str
    source_label: str
    valid: bool
    total_rows: int
    valid_row_count: int
    error_count: int
    errors: list[ExcelValidationErrorItem]
    rows: list[ExcelDispatchRow]


class ExcelConfirmRequest(BaseModel):
    rows: list[ExcelDispatchRow]


class ExcelConfirmResponse(BaseModel):
    source_label: str
    imported_count: int
    dispatches: list[ExcelDispatchRow]


class StockMonitorDeliveryDelayItem(BaseModel):
    delay_minutes: int | None = None
    eta: str | None = None


class StockMonitorRequest(BaseModel):
    cancelled: bool = False
    demo_clock: str | None = None
    warning_buffer_minutes: int = 120
    delivery_updates: dict[str, StockMonitorDeliveryDelayItem] = Field(default_factory=dict)
    scenario_override: ScenarioResponse | None = None


class StockMonitorDeliveryProjection(BaseModel):
    id: str
    location: str
    units: int
    original_eta: str
    projected_eta: str
    delay_minutes: int
    cancelled: bool


class StockMonitorLocationItem(BaseModel):
    location_id: str
    location_name: str
    kind: Literal["shop", "warehouse"]
    opening_stock: int
    required_units: int
    scheduled_delivery_units: int
    current_at_risk_count: int
    disrupted_at_risk_count: int
    at_risk: bool
    need_by: str | None = None
    need_by_order_id: str | None = None
    projected_delivery_eta: str | None = None
    alarm_level: Literal["RED", "AMBER", "GREEN"] = "GREEN"
    alarm_reason: str = ""
    first_shortage_units: int
    proposed_warehouse_transfer: int = 0
    remaining_shortage: int = 0
    remaining_warehouse_stock: int = 0
    backup_supplier_units: int = 0
    dependent_pickups: list[str]
    reason: str


class StockMonitorRecoveryLinkage(BaseModel):
    solver_status: str
    total_recovery_cost: int | float
    covered_after_recovery: int
    remaining_at_risk_after_recovery: int


class StockMonitorProductSummary(BaseModel):
    product: str
    shop_opening_stock: int
    warehouse_stock: int
    total_network_stock: int
    total_required_units: int
    scheduled_delivery_units: int
    total_shop_shortage: int = 0
    total_warehouse_transferred: int = 0
    total_remaining_shortage: int = 0
    remaining_warehouse_stock: int = 0
    at_risk: bool
    alarm_level: Literal["RED", "AMBER", "GREEN"] = "GREEN"
    alarm_reason: str = ""
    need_by: str | None = None
    need_by_order_id: str | None = None
    need_by_location: str | None = None
    first_shortage_units: int
    dependent_pickups: list[str]
    reason: str
    recovery_linkage: StockMonitorRecoveryLinkage


class StockMonitorResponse(BaseModel):
    scenario_name: str
    supplier: str
    cancelled: bool
    demo_clock: str
    warning_buffer_minutes: int
    data_disclaimer: str
    deliveries: list[StockMonitorDeliveryProjection]
    product_summary: StockMonitorProductSummary
    locations: list[StockMonitorLocationItem]


class DeliveryUpdateItem(BaseModel):
    status: str | None = None
    eta: str | None = None
    delay_minutes: int | None = None


class DeliveryTrackerRequest(BaseModel):
    cancelled: bool = False
    demo_clock: str | None = None
    updates: dict[str, DeliveryUpdateItem] = Field(default_factory=dict)
    scenario_override: ScenarioResponse | None = None


class DeliveryTrackerItem(BaseModel):
    id: str
    source: str
    destination: str
    destination_name: str
    quantity: int
    dispatch: str
    scheduled_eta: str
    effective_eta: str
    delay_minutes: int
    status: str
    cancelled_by_supplier: bool
    progress_pct: int
    alert_message: str
    alert_tone: Literal["covered", "risk", "neutral"]


class DeliveryTrackerResponse(BaseModel):
    scenario_name: str
    supplier: str
    cancelled: bool
    demo_clock: str
    disclaimer: str
    allowed_stages: list[str]
    deliveries: list[DeliveryTrackerItem]


class WorkbookValidationErrorItem(BaseModel):
    sheet: str
    row: int
    field: str
    message: str


class WorkbookPreviewResponse(BaseModel):
    filename: str
    source_label: str
    valid: bool
    missing_sheets: list[str]
    error_count: int
    errors: list[WorkbookValidationErrorItem]
    stock: list[LocationSchema]
    pickups: list[OrderSchema]
    deliveries: list[DeliverySchema]
    quotes: list[QuoteSchema]


class WorkbookConfirmRequest(BaseModel):
    stock: list[LocationSchema]
    pickups: list[OrderSchema]
    deliveries: list[DeliverySchema]
    quotes: list[QuoteSchema]


class WorkbookConfirmResponse(BaseModel):
    source_label: str
    stock_count: int
    pickup_count: int
    delivery_count: int
    quote_count: int
    covered_count: int
    at_risk_count: int
    scenario: ScenarioResponse
    stock: list[LocationSchema]
    pickups: list[OrderSchema]
    deliveries: list[DeliverySchema]
    quotes: list[QuoteSchema]


class AlternativesCompareRequest(BaseModel):
    supplier_disruption: bool = True
    budget: int | float | None = Field(default=None, ge=0)
    demo_clock: str | None = None
    delivery_updates: dict[str, StockMonitorDeliveryDelayItem] = Field(default_factory=dict)
    scenario_override: ScenarioResponse | None = None


class AlternativeStrategyResult(BaseModel):
    strategy_id: str
    label: str
    description: str
    solver_status: str
    available_budget: int | float
    total_recovery_cost: int | float
    remaining_budget: int | float
    total_orders: int
    orders_already_covered: int
    orders_newly_recovered: int
    orders_fully_covered: int
    orders_remaining_at_risk: int
    recovered_pickup_units: int
    recovery_actions: list[RecoveryAction]
    order_statuses: list[RecoveryOrderStatus]
    unrecovered_orders: list[UnrecoveredOrder]


class AlternativesCompareResponse(BaseModel):
    scenario_name: str
    supplier_disruption: bool
    demo_clock: str
    available_budget: int | float
    recommended_strategy_id: str
    recommended_strategy_label: str
    recommendation_reason: str
    tie_disclosure: str
    advisory_disclaimer: str
    strategies: list[AlternativeStrategyResult]


class ManagerApproveRequest(BaseModel):
    strategy_id: str
    decision: Literal["approved", "rejected"] = "approved"
    supplier_disruption: bool = True
    budget: int | float | None = Field(default=None, ge=0)
    demo_clock: str | None = None
    delivery_updates: dict[str, StockMonitorDeliveryDelayItem] = Field(default_factory=dict)
    manager_note: str = ""
    scenario_override: ScenarioResponse | None = None


class CustomerCallItem(BaseModel):
    order_id: str
    destination: str
    remaining_shortage: int
    pickup_deadline: str
    reason: str


class ManagerApproveResponse(BaseModel):
    approval_status: str
    decision: Literal["approved", "rejected"] = "approved"
    decision_timestamp: str
    scenario_name: str
    supplier_disruption: bool
    demo_clock: str
    approved_strategy_id: str
    approved_strategy_label: str
    manager_note: str
    orders_fully_covered: int
    orders_remaining_at_risk: int
    total_recovery_cost: int | float
    remaining_budget: int | float
    staff_instructions: list[str]
    customer_call_list: list[CustomerCallItem]
    advisory_disclaimer: str


class StaffDocumentsRequest(BaseModel):
    strategy_id: str = "mixed_ortools"
    supplier_disruption: bool = True
    budget: int | float | None = Field(default=None, ge=0)
    demo_clock: str | None = None
    delivery_updates: dict[str, StockMonitorDeliveryDelayItem] = Field(default_factory=dict)
    approved_strategy_id: str | None = None
    approval_status: str | None = None
    scenario_override: ScenarioResponse | None = None


class WarehousePickSlip(BaseModel):
    pick_slip_id: str
    created_at: str
    source_warehouse_id: str
    source_warehouse_name: str
    destination_shop_id: str
    destination_shop_name: str
    product: str
    quantity_to_pick: int
    related_order_ids: list[str]
    quote_id: str
    unit_cost: int | float
    total_estimated_transfer_cost: int | float
    approval_status: str
    staff_instructions: str


class ShopReceivingNote(BaseModel):
    receiving_note_id: str
    shop_id: str
    shop_name: str
    expected_source: str
    product: str
    expected_quantity: int
    related_order_ids: list[str]
    expected_arrival_eta: str
    inspection_checklist: list[str]
    received_quantity: int | None = None
    difference_shortage: int | None = None
    demo_clock: str
    approval_status: str


class StaffCustomerCallItem(BaseModel):
    order_id: str
    customer_contact: str
    shop_id: str
    shop_name: str
    pickup_deadline: str
    recovery_status: str
    reason_for_call: str
    suggested_script: str


class StaffInstructionGroups(BaseModel):
    warehouse_staff: list[str]
    shop_receiving_staff: list[str]
    customer_service_staff: list[str]


class StaffMessageTemplates(BaseModel):
    warehouse_dispatch_template: str
    shop_receiving_template: str
    customer_reschedule_template: str


class StaffDocumentsResponse(BaseModel):
    scenario_name: str
    strategy_id: str
    strategy_label: str
    demo_clock: str
    is_manager_approved: bool
    approval_status: str
    disclaimer: str
    pick_slips: list[WarehousePickSlip]
    receiving_notes: list[ShopReceivingNote]
    customer_call_list: list[StaffCustomerCallItem]
    staff_instructions: StaffInstructionGroups
    message_templates: StaffMessageTemplates


class SessionStateUpdateRequest(BaseModel):
    cancelled: bool | None = None
    active_scenario_source: Literal["original", "uploaded"] | None = None
    uploaded_scenario: ScenarioResponse | None = None
    imported_workbook: dict | None = None
    demo_clock: str | None = None
    manual_dispatches: list[dict] | None = None
    imported_excel_dispatches: list[dict] | None = None
    delivery_updates: dict | None = None
    stock_delay_updates: dict | None = None
    receiving_counts: dict | None = None
    decision_history: list[dict] | None = None
    audit_action: str | None = None
    audit_entity: str | None = None
    audit_details: str = ""
    audit_before: dict | list | str | int | float | bool | None = None
    audit_after: dict | list | str | int | float | bool | None = None


class SessionStateResponse(BaseModel):
    cancelled: bool
    active_scenario_source: Literal["original", "uploaded"]
    uploaded_scenario: dict | None = None
    imported_workbook: dict | None = None
    demo_clock: str | None = None
    manual_dispatches: list[dict]
    imported_excel_dispatches: list[dict]
    delivery_updates: dict
    stock_delay_updates: dict
    receiving_counts: dict
    decision_history: list[dict]


class AuditLogEntry(BaseModel):
    id: int
    timestamp: str
    demo_clock: str | None = None
    actor_role: str
    action: str
    entity: str
    before_state: str | None = None
    after_state: str | None = None
    details: str | None = None


class AuditLogResponse(BaseModel):
    count: int
    entries: list[AuditLogEntry]


class GeocodeRequest(BaseModel):
    query: str = Field(..., min_length=2, max_length=160)
    limit: int = Field(default=5, ge=1, le=10)


class GeocodeResultItem(BaseModel):
    display_name: str
    lat: float
    lon: float
    osm_type: str
    osm_id: str
    place_type: str


class GeocodeResponse(BaseModel):
    query: str
    count: int
    results: list[GeocodeResultItem]
    cached: bool
    queried_at: str
    source_attribution: str
    disclaimer: str


class SourcingSearchRequest(BaseModel):
    lat: float = Field(..., ge=-90.0, le=90.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    radius_km: float = Field(default=10.0, ge=1.0, le=50.0)
    material: Literal[
        "all_warehouses",
        "cement",
        "wheat",
        "rice",
        "steel",
        "aggregates",
    ] = "all_warehouses"
    limit: int = Field(default=50, ge=1, le=100)


class SupplierContactInfo(BaseModel):
    phone: str | None = None
    website: str | None = None
    email: str | None = None


class MappedSupplierRecord(BaseModel):
    osm_id: str
    osm_type: str
    name: str
    lat: float
    lon: float
    distance_km: float
    distance_kind: Literal["straight_line_estimate"]
    mapped_category: str
    tags: dict[str, str]
    address: str | None = None
    contact: SupplierContactInfo
    verification_status: Literal["unverified_osm"]
    match_reason: str
    stock_status: Literal["unknown_not_verified"]
    bulk_capacity: None = None
    price_per_unit: None = None
    moq: None = None
    delivery_availability: Literal["unknown_not_verified"]


class GeoCenter(BaseModel):
    lat: float
    lon: float


class SourcingSearchResponse(BaseModel):
    center: GeoCenter
    radius_km: float
    material: str
    count: int
    suppliers: list[MappedSupplierRecord]
    cached: bool
    queried_at: str
    source_attribution: str
    disclaimer: str


class SourcingRouteRequest(BaseModel):
    origin_lat: float = Field(..., ge=-90.0, le=90.0)
    origin_lon: float = Field(..., ge=-180.0, le=180.0)
    dest_lat: float = Field(..., ge=-90.0, le=90.0)
    dest_lon: float = Field(..., ge=-180.0, le=180.0)


class SourcingRouteResponse(BaseModel):
    origin: GeoCenter
    destination: GeoCenter
    distance_km: float
    duration_minutes: float
    geometry: dict
    is_estimate: bool
    live_traffic_included: bool
    cached: bool
    queried_at: str
    source_attribution: str
    disclaimer: str


class DemandForecastDayItem(BaseModel):
    date: str
    day_of_week: int
    day_name: str
    is_weekend: bool
    predicted_units: float
    recommended_units_ceil: int


class DemandFeatureImportanceItem(BaseModel):
    feature: str
    label: str
    mae_importance: float
    importance_share_pct: float


class DemandModelExplainability(BaseModel):
    gate_rule: str
    ml_selection_summary: str
    fallback_selection_summary: str
    feature_importance_method: str
    feature_importances: list[DemandFeatureImportanceItem]
    model_limitations: list[str]


class DemandSeriesExplainability(BaseModel):
    gate_threshold: float
    mae_gain: float
    rmse_gain: float
    passed_mae_gate: bool
    passed_rmse_gate: bool
    historical_weekday_mean: float
    historical_weekend_mean: float
    historical_weekend_delta: float
    historical_stdev: float
    primary_driver: str
    plain_explanation: str


class DemandSeriesForecastItem(BaseModel):
    series_id: str
    warehouse: str
    product: str
    selected_model: Literal["HistGradientBoostingRegressor", "historical_mean"]
    selection_reason: str
    historical_mean: float
    inner_val_baseline_mae: float
    inner_val_baseline_rmse: float
    inner_val_hgbr_mae: float
    inner_val_hgbr_rmse: float
    total_horizon_predicted_units: float
    weekday_avg_predicted: float | None = None
    weekend_avg_predicted: float | None = None
    explainability: DemandSeriesExplainability | None = None
    daily_forecasts: list[DemandForecastDayItem]


class InnerValidationSummary(BaseModel):
    train_start: str
    train_end: str
    train_days: int
    val_start: str
    val_end: str
    val_days: int
    baseline_mae: float
    baseline_rmse: float
    hgbr_mae: float
    hgbr_rmse: float
    ml_selected_series: list[str]


class OutOfSampleHoldoutSummary(BaseModel):
    train_days: int
    test_start: str
    test_end: str
    test_days: int
    test_rows: int
    baseline_mae: float
    baseline_rmse: float
    hgbr_mae: float
    hgbr_rmse: float
    hybrid_mae: float
    hybrid_rmse: float
    ml_selected_series: list[str]


class DemandValidationSummary(BaseModel):
    inner_validation_gate: InnerValidationSummary
    out_of_sample_holdout: OutOfSampleHoldoutSummary | None = None


class DemandLeakageChecks(BaseModel):
    chronological_split_enforced: bool
    disjoint_train_eval_dates: bool
    calendar_only_horizon_features: bool
    forecast_strictly_after_history: bool


class DemandForecastResponse(BaseModel):
    dataset_source: str
    advisory_disclaimer: str
    connected_to_pickup_recovery: bool
    connected_to_automatic_orders: bool
    uses_external_ai_apis: bool
    uses_synthetic_data: bool
    history_start: str
    history_end: str
    history_days: int
    total_training_rows: int
    forecast_start: str
    forecast_end: str
    horizon_days: int
    series_count: int
    ml_selected_count: int
    historical_mean_fallback_count: int
    improvement_threshold: float
    leakage_checks: DemandLeakageChecks
    validation_summary: DemandValidationSummary
    model_explainability: DemandModelExplainability | None = None
    series_forecasts: list[DemandSeriesForecastItem]
