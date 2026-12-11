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
