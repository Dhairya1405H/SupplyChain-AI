import {
  deliveryCancelled, pickupBoard, timelineDays, dispatchedUnits, dispatchSpend, dispatchLimit, recordDispatch,
} from "./operations.mjs";
import { createSupplyChain3DPanel } from "./supplyChain3DMap.mjs";

export { deliveryCancelled, pickupBoard, resolveApiBaseUrl, buildApiEndpoints };

const DEFAULT_API_BASE_URL = "http://127.0.0.1:8010";

function normalizeApiBaseUrl(raw) {
  if (typeof raw !== "string") return "";
  return raw.trim().replace(/\/+$/, "");
}

function resolveApiBaseUrl(overrideBase) {
  const explicit = normalizeApiBaseUrl(overrideBase);
  if (explicit) return explicit;

  const globalConfigured = normalizeApiBaseUrl(globalThis.__SUPPLYCHAIN_API_BASE__);
  if (globalConfigured) return globalConfigured;

  const metaContent = typeof document !== "undefined"
    ? normalizeApiBaseUrl(
      document.querySelector?.('meta[name="supplychain-api-base"]')?.getAttribute?.("content")
      ?? document.querySelector?.('meta[name="supplychain-api-base"]')?.content
      ?? "",
    )
    : "";
  if (metaContent) return metaContent;

  return DEFAULT_API_BASE_URL;
}

function buildApiEndpoints(baseUrl = resolveApiBaseUrl()) {
  const base = normalizeApiBaseUrl(baseUrl) || DEFAULT_API_BASE_URL;
  return {
    recoveryEndpoint: `${base}/api/recovery/plan`,
    compareAlternativesEndpoint: `${base}/api/recovery/compare`,
    approveAlternativeEndpoint: `${base}/api/recovery/approve`,
    staffDocumentsEndpoint: `${base}/api/staff/documents`,
    stateEndpoint: `${base}/api/state`,
    auditLogEndpoint: `${base}/api/audit-log`,
    stockMonitorEndpoint: `${base}/api/stock-monitor`,
    deliveryTrackerEndpoint: `${base}/api/deliveries/tracker`,
    excelPreviewEndpoint: `${base}/api/warehouse/excel/preview`,
    excelConfirmEndpoint: `${base}/api/warehouse/excel/confirm`,
    workbookPreviewEndpoint: `${base}/api/excel/workbook/preview`,
    workbookConfirmEndpoint: `${base}/api/excel/workbook/confirm`,
    demandForecastEndpoint: `${base}/api/demand-forecast`,
  };
}

const {
  recoveryEndpoint,
  compareAlternativesEndpoint,
  approveAlternativeEndpoint,
  staffDocumentsEndpoint,
  stateEndpoint,
  auditLogEndpoint,
  stockMonitorEndpoint,
  deliveryTrackerEndpoint,
  excelPreviewEndpoint,
  excelConfirmEndpoint,
  workbookPreviewEndpoint,
  workbookConfirmEndpoint,
  demandForecastEndpoint,
} = buildApiEndpoints();
const timeZone = "Asia/Kolkata";
const date = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", timeZone });
const dateTime = new Intl.DateTimeFormat("en-GB", {
  day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone,
});
const day = new Intl.DateTimeFormat("en-GB", { weekday: "short", timeZone });
const money = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });
const localDate = value => new Date((value.includes("T") ? value : value + "T00:00") + "+05:30");
const when = value => dateTime.format(localDate(value));

function el(tag, style, ...children) {
  const element = document.createElement(tag);
  if (style) element.className = style;
  element.append(...children);
  return element;
}

function button(label, style) {
  const control = el("button", style, label);
  control.type = "button";
  return control;
}

function panel(title, ...children) {
  return el("section", "panel", el("h2", "panel-title", title), ...children);
}

function table(headers, rows, label, style = "") {
  const head = el("thead", "", el("tr", "", ...headers.map(header => {
    const cell = el("th", "", header);
    cell.scope = "col";
    return cell;
  })));
  const grid = el("table", style, head, el("tbody", "", ...rows));
  const scroll = el("div", "table-scroll", grid);
  scroll.tabIndex = 0;
  scroll.setAttribute("role", "region");
  scroll.setAttribute("aria-label", label);
  return scroll;
}

function badge(label, tone) {
  return el("span", "status " + tone, label);
}

function pickupStatus(order) {
  return order.atRisk ? badge("Short " + (order.units - order.available), "risk") : badge("Covered", "covered");
}

function listing(items, emptyText) {
  if (!items.length) return el("p", "empty", emptyText);
  return el("ul", "ledger", ...items.map(item => el("li", "", ...item)));
}

function heading(title, info, control) {
  return el("div", "page-heading", el("div", "", el("h1", "", title), el("p", "muted", info)), ...(control ? [control] : []));
}

function selector(id, options, value) {
  const select = el("select", "", ...options.map(({ id, name }) => {
    const option = el("option", "", name);
    option.value = id;
    return option;
  }));
  select.id = id;
  select.value = value;
  return select;
}

function field(caption, control) {
  const label = el("label", "", caption);
  label.htmlFor = control.id;
  return el("div", "field", label, control);
}

function shortageTimeline(scenario, shops, board) {
  const days = timelineDays(scenario, board);
  const headers = ["Shop", ...days.map(value => {
    const stamp = localDate(value);
    return el("div", "day-label", el("span", "", day.format(stamp)), el("strong", "", date.format(stamp)));
  })];
  const rows = shops.map(shop => {
    const orders = board.filter(order => order.location === shop.id);
    const location = el("th", "location", shop.name);
    location.scope = "row";
    return el("tr", "", location, ...days.map(value => {
      const pickups = orders.filter(order => order.due.slice(0, 10) === value);
      return el("td", "day-cell", ...pickups.map(order => el("div", "slot " + (order.atRisk ? "risk" : "covered"),
        el("div", "slot-id", el("strong", "", order.id), el("time", "", order.due.slice(11, 16))),
        el("span", "", order.atRisk ? (order.units - order.available) + " units short" : order.units + " units covered"),
      )));
    }));
  });
  return panel("Shortage timeline", table(headers, rows, "Shortage timeline by shop and date", "timeline"));
}

function recoveryStatusBadge(status) {
  if (status === "already_covered") return badge("Already covered", "covered");
  if (status === "newly_recovered") return badge("Newly recovered", "recovered");
  return badge("Still at risk", "risk");
}

function metricCard(label, value, tone = "") {
  const cls = tone ? `metric-card tone-${tone}` : "metric-card";
  return el("div", cls, el("span", "metric-label", label), el("strong", "metric-value number", String(value)));
}

function progressBar(value, max, tone = "cyan") {
  const safeMax = max > 0 ? max : 1;
  const pct = Math.max(0, Math.min(100, Math.round((Number(value || 0) / safeMax) * 100)));
  const fill = el("div", `viz-bar-fill ${tone}`);
  fill.setAttribute("style", `width: ${pct}%`);
  return el("div", "viz-bar", fill);
}

function detailsBlock(summaryLabel, ...lines) {
  const summary = el("summary", "", summaryLabel);
  return el("details", "tech-details", summary, ...lines.filter(Boolean).map(t => el("p", "", t)));
}

function svgEl(tag, attrs = {}, ...children) {
  const node = typeof document !== "undefined" && document.createElementNS
    ? document.createElementNS("http://www.w3.org/2000/svg", tag)
    : el(tag, "");
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== undefined && v !== null) node.setAttribute(k, String(v));
  }
  for (const child of children) {
    if (child != null) node.append(child);
  }
  return node;
}

function svgDonutChart(segments, centerTop, centerBottom) {
  const total = segments.reduce((s, seg) => s + Math.max(0, Number(seg.value || 0)), 0);
  const r = 34;
  const c = 2 * Math.PI * r;
  let offset = 0;
  const circles = [
    svgEl("circle", { cx: 46, cy: 46, r, fill: "none", stroke: "#1e293b", "stroke-width": 10 }),
  ];
  if (total > 0) {
    for (const seg of segments) {
      const val = Math.max(0, Number(seg.value || 0));
      if (!val) continue;
      const dash = (val / total) * c;
      circles.push(
        svgEl("circle", {
          cx: 46,
          cy: 46,
          r,
          fill: "none",
          stroke: seg.color,
          "stroke-width": 10,
          "stroke-dasharray": `${dash.toFixed(2)} ${(c - dash).toFixed(2)}`,
          "stroke-dashoffset": (-offset).toFixed(2),
          transform: "rotate(-90 46 46)",
        }),
      );
      offset += dash;
    }
  }
  const svg = svgEl(
    "svg",
    { class: "svg-donut", viewBox: "0 0 92 92", "aria-hidden": "true" },
    ...circles,
    svgEl("text", { x: 46, y: 44, "text-anchor": "middle", fill: "#f8fafc", "font-size": 14, "font-weight": 700, "font-family": "monospace" }, centerTop),
    svgEl("text", { x: 46, y: 58, "text-anchor": "middle", fill: "#94a3b8", "font-size": 8.5, "font-family": "monospace" }, centerBottom),
  );
  const legend = el(
    "div",
    "svg-legend",
    ...segments.map(seg =>
      el("div", "svg-legend-item",
        el("span", "legend-dot", ""),
        el("span", "", `${seg.label}: ${seg.display ?? seg.value}`),
      ),
    ),
  );
  legend.querySelectorAll?.(".legend-dot")?.forEach?.((dot, idx) => {
    dot.setAttribute("style", `background: ${segments[idx].color}`);
  });
  return el("div", "svg-donut-wrap", svg, legend);
}

function recoveryPanel(context) {
  const { state, name } = context;
  const plan = state.recovery;
  const children = [];

  if (state.recoveryLoading) {
    children.push(el("p", "panel-note", "Requesting deterministic recovery plan from backend..."));
  }
  if (state.recoveryError) {
    children.push(el("p", "recovery-error", state.recoveryError));
  }
  if (!plan && !state.recoveryLoading && !state.recoveryError) {
    children.push(el("p", "empty", "Click \"Generate Recovery Plan\" to request an OR-Tools recommendation for the current supplier status."));
  }

  if (plan) {
    const summary = plan.pickup_summary;
    const covPct = summary.total_orders ? Math.round((summary.orders_fully_covered_after_recovery / summary.total_orders) * 100) : 100;
    const budgetPct = plan.available_budget ? Math.round((plan.total_recovery_cost / plan.available_budget) * 100) : 0;
    children.push(
      el("div", "recovery-notice",
        el("strong", "", "Recommendation only — no purchase or transfer has been executed."),
      ),
      detailsBlock(
        "Quote data scope",
        "Quote capacities, costs, and ETAs come from challenge planning data, not verified live supplier availability.",
      ),
      el("div", "recovery-meta",
        el("span", "", "Solver: " + plan.solver_status),
        el("span", "", "Scenario: " + plan.scenario_name),
        el("span", "", "Disruption: " + (plan.supplier_disruption ? "Active" : "Inactive")),
      ),
      el("div", "viz-strip",
        el("div", "viz-item",
          el("div", "viz-head", el("span", "", "Before recovery (baseline)"), el("strong", "", `${summary.orders_already_covered_before_recovery} / ${summary.total_orders}`)),
          progressBar(summary.orders_already_covered_before_recovery, summary.total_orders, summary.orders_already_covered_before_recovery < summary.total_orders ? "warn" : "ok"),
        ),
        el("div", "viz-item",
          el("div", "viz-head", el("span", "", "After recovery (post-plan)"), el("strong", "", `${summary.orders_fully_covered_after_recovery} / ${summary.total_orders} (${covPct}%)`)),
          progressBar(summary.orders_fully_covered_after_recovery, summary.total_orders, summary.orders_remaining_at_risk > 0 ? "warn" : "ok"),
        ),
        el("div", "viz-item",
          el("div", "viz-head", el("span", "", "Budget utilization"), el("strong", "", `${money.format(plan.total_recovery_cost)} / ${money.format(plan.available_budget)} (${budgetPct}%)`)),
          progressBar(plan.total_recovery_cost, plan.available_budget, budgetPct > 90 ? "warn" : "cyan"),
        ),
      ),
      el("div", "recovery-metrics",
        metricCard("Total orders", summary.total_orders),
        metricCard("Already covered", summary.orders_already_covered_before_recovery, "ok"),
        metricCard("Newly recovered", summary.orders_newly_recovered, "cyan"),
        metricCard("Covered after recovery", summary.orders_fully_covered_after_recovery, summary.orders_remaining_at_risk > 0 ? "warn" : "ok"),
        metricCard("Remaining at risk", summary.orders_remaining_at_risk, summary.orders_remaining_at_risk > 0 ? "risk" : "ok"),
        metricCard("Units recovered", summary.total_pickup_units_recovered, "cyan"),
        metricCard("Available budget", money.format(plan.available_budget)),
        metricCard("Recovery cost", money.format(plan.total_recovery_cost), "warn"),
        metricCard("Remaining budget", money.format(plan.remaining_budget), "ok"),
      ),
    );

    const actionRows = plan.recovery_actions.map(action => el("tr", "",
      el("td", "code", action.quote_id),
      el("td", "", action.quote_kind),
      el("td", "", action.recovery_source_name),
      el("td", "", action.destination_shop_name),
      el("td", "number", String(action.recommended_quantity)),
      el("td", "", when(action.expected_arrival)),
      el("td", "number", money.format(action.cost_per_unit)),
      el("td", "number", money.format(action.total_action_cost)),
      el("td", "code", action.orders_supported.length ? action.orders_supported.join(", ") : "—"),
    ));
    children.push(
      el("h3", "subpanel-title", "Recommended recovery actions"),
      actionRows.length
        ? table(
          ["Quote ID", "Type", "Source", "Destination", "Qty", "Expected arrival", "Cost / unit", "Action cost", "Supported orders"],
          actionRows,
          "Recommended recovery actions",
        )
        : el("p", "empty", "No recovery actions needed or recommended."),
    );

    const statusRows = plan.order_statuses.map(order => el("tr", "",
      el("td", "code", order.order_id),
      el("td", "", name(order.destination)),
      el("td", "number", String(order.units)),
      el("td", "", when(order.due)),
      el("td", "number", String(order.baseline_available)),
      el("td", "number", String(order.post_recovery_available)),
      el("td", "", recoveryStatusBadge(order.status)),
    ));
    children.push(
      el("h3", "subpanel-title", "Pickup order statuses"),
      table(
        ["Order", "Destination", "Units", "Deadline", "Baseline avail.", "Post-recovery avail.", "Status"],
        statusRows,
        "Recovery order statuses",
      ),
    );

    if (plan.unrecovered_orders.length) {
      const unrecoveredRows = plan.unrecovered_orders.map(order => el("tr", "",
        el("td", "code", order.order_id),
        el("td", "", order.destination_name),
        el("td", "number", String(order.required_units)),
        el("td", "number", String(order.available_units)),
        el("td", "number", String(order.remaining_shortage)),
        el("td", "", when(order.pickup_deadline)),
        el("td", "reason-cell", order.reason),
      ));
      children.push(
        el("h3", "subpanel-title", "Unrecovered orders"),
        table(
          ["Order", "Destination", "Required", "Available", "Shortage", "Deadline", "Reason"],
          unrecoveredRows,
          "Unrecovered orders",
        ),
      );
    }
  }

  return panel("Recovery recommendation", ...children);
}

function authHeaders(state, withJson = true) {
  const headers = { "X-User-Role": state.currentRole || "manager" };
  if (withJson) headers["Content-Type"] = "application/json";
  return headers;
}

async function persistState(state, updates, audit = null) {
  try {
    const body = { ...updates };
    if (audit) {
      body.audit_action = audit.action;
      body.audit_entity = audit.entity;
      body.audit_details = audit.details || "";
      if (audit.before !== undefined) body.audit_before = audit.before;
      if (audit.after !== undefined) body.audit_after = audit.after;
    }
    await fetch(stateEndpoint, {
      method: "PUT",
      headers: authHeaders(state),
      body: JSON.stringify(body),
    });
  } catch {
    // Non-blocking persistence when backend is offline in standalone static mode.
  }
}

async function loadAuditLog({ state, refresh }) {
  state.auditLoading = true;
  state.auditError = "";
  try {
    const params = new URLSearchParams();
    if (state.auditRoleFilter) params.set("role", state.auditRoleFilter);
    if (state.auditSearch?.trim()) params.set("search", state.auditSearch.trim());
    const qs = params.toString();
    const response = await fetch(`${auditLogEndpoint}${qs ? "?" + qs : ""}`, {
      headers: authHeaders(state, false),
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error(payload?.detail || `Audit log returned HTTP ${response.status}.`);
    }
    if (!Array.isArray(payload?.entries)) {
      state.auditLoading = false;
      return;
    }
    state.auditEntries = payload.entries;
    state.auditLoading = false;
    state.auditError = "";
    refresh();
  } catch (error) {
    state.auditLoading = false;
    state.auditError = error instanceof TypeError
      ? "Could not reach audit log backend at " + auditLogEndpoint + "."
      : error.message;
    refresh();
  }
}

function scenarioOverridePayload(state) {
  return state.activeScenarioSource === "uploaded" && state.uploadedScenario
    ? state.uploadedScenario
    : null;
}

function scenarioSourceSwitcher({ state, switchScenario }) {
  if (!state.uploadedScenario) return null;
  const select = selector(
    "scenario-source-switch",
    [
      { id: "original", name: "Original Challenge Data" },
      { id: "uploaded", name: "User-uploaded Excel Scenario" },
    ],
    state.activeScenarioSource,
  );
  select.addEventListener("change", () => {
    switchScenario(select.value);
  });
  return el("div", "inline-field", field("Data source", select));
}

async function requestRecoveryPlan(context) {
  const { state, refresh } = context;
  if (state.recoveryLoading) return;
  state.activeNav = "recovery";
  state.recoveryLoading = true;
  state.recoveryError = "";
  refresh("Generating recovery plan...");

  try {
    const override = scenarioOverridePayload(state);
    const body = { supplier_disruption: state.cancelled };
    if (override) body.scenario_override = override;
    const response = await fetch(recoveryEndpoint, {
      method: "POST",
      headers: authHeaders(state),
      body: JSON.stringify(body),
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      const detail = payload?.detail || `Recovery API returned HTTP ${response.status}.`;
      throw new Error(detail);
    }
    state.recovery = payload;
    state.recoveryError = "";
    state.recoveryLoading = false;
    refresh("Recovery recommendation ready (" + payload.solver_status + ").", "generate-recovery");
  } catch (error) {
    state.recoveryError = error instanceof TypeError
      ? "Could not reach recovery backend at " + recoveryEndpoint + ". Start the FastAPI server and try again."
      : error.message;
    state.recoveryLoading = false;
    refresh(state.recoveryError, "generate-recovery");
  }
}

function alarmIsElevated(level) {
  return level === "RED" || level === "AMBER";
}

function exposureTone(hasExposure, cancelled, alarmLevel = "GREEN") {
  if (!hasExposure) return "ok";
  if (cancelled || alarmLevel === "RED") return "risk";
  if (alarmLevel === "AMBER") return "warn";
  return "neutral";
}

function callListStatusTone(status) {
  const s = String(status || "").toLowerCase();
  if (s.includes("recovered") && !s.includes("unrecovered")) return "recovered";
  if (s.includes("covered")) return "covered";
  if (s.includes("risk") || s.includes("short") || s.includes("unrecovered")) return "risk";
  return "neutral";
}

function stockMonitorRiskBadge(loc, cancelled = false) {
  if (loc.kind === "warehouse") return badge("Reserve", "neutral");
  if (!loc.at_risk) return badge("Sufficient", "covered");
  return badge(
    cancelled ? "At risk" : "At risk if disrupted",
    (cancelled || alarmIsElevated(loc.alarm_level)) ? "risk" : "neutral",
  );
}

function alarmBadge(level) {
  if (level === "RED") return badge("ALARM: RED", "alarm-red");
  if (level === "AMBER") return badge("ALARM: AMBER", "alarm-amber");
  return badge("ALARM: GREEN", "alarm-green");
}

function shortageStatusLabel(shortageUnits, cancelled) {
  const qty = Number(shortageUnits || 0);
  if (qty <= 0) return "0 short";
  return cancelled ? `Active short: ${qty}` : `If disrupted: ${qty} short`;
}

function extractApiErrorMessage(payload, fallback) {
  if (!payload || typeof payload !== "object") return fallback;
  if (typeof payload.detail === "string" && payload.detail.trim()) return payload.detail.trim();
  if (Array.isArray(payload.detail)) {
    const msgs = payload.detail.map(item => (typeof item?.msg === "string" ? item.msg.trim() : "")).filter(Boolean);
    if (msgs.length) return msgs.join("; ");
  }
  return fallback;
}

function isValidDemandForecastPayload(payload) {
  if (!payload || typeof payload !== "object" || !Array.isArray(payload.series_forecasts)) {
    return false;
  }
  return payload.series_forecasts.every(item => (
    item
    && typeof item === "object"
    && typeof item.series_id === "string"
    && item.series_id.length > 0
    && typeof item.selected_model === "string"
    && item.selected_model.length > 0
    && Array.isArray(item.daily_forecasts)
    && item.daily_forecasts.every(day => (
      day
      && typeof day === "object"
      && typeof day.date === "string"
      && Number.isFinite(Number(day.predicted_units))
    ))
  ));
}

async function loadDemandForecast({ state, refresh }, { explicit = false } = {}) {
  if (state.demandForecastLoading) return;
  state.demandForecastLoading = true;
  state.demandForecastAutoAttempted = true;
  if (explicit) state.demandForecastError = "";
  refresh();

  const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
  const rawTimeout = Number(globalThis.__SUPPLYCHAIN_FORECAST_TIMEOUT_MS__);
  const timeoutMs = Number.isFinite(rawTimeout) && rawTimeout >= 10 ? rawTimeout : 15000;
  const timerId = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;

  try {
    const horizon = Number(state.demandForecastHorizon || 7);
    const url = `${demandForecastEndpoint}?horizon_days=${encodeURIComponent(String(horizon))}`;
    const response = await fetch(url, {
      method: "GET",
      headers: authHeaders(state, false),
      ...(controller ? { signal: controller.signal } : {}),
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error(extractApiErrorMessage(payload, `Demand forecast returned HTTP ${response.status}.`));
    }
    if (!explicit && typeof payload?.solver_status === "string" && !("series_forecasts" in (payload || {}))) {
      state.demandForecastLoading = false;
      return;
    }
    if (!isValidDemandForecastPayload(payload)) {
      throw new Error("Received malformed or incomplete demand forecast data from backend.");
    }
    state.demandForecast = payload;
    state.demandForecastError = "";
    if (
      !state.selectedForecastSeriesId
      || !payload.series_forecasts.some(s => s.series_id === state.selectedForecastSeriesId)
    ) {
      const firstMl = payload.series_forecasts.find(s => s.selected_model === "HistGradientBoostingRegressor");
      state.selectedForecastSeriesId = firstMl?.series_id || payload.series_forecasts[0]?.series_id || "";
    }
    state.demandForecastLoading = false;
    refresh(explicit ? `Loaded ${payload.series_count ?? payload.series_forecasts.length} advisory demand forecast series.` : "");
  } catch (error) {
    state.demandForecastLoading = false;
    state.demandForecast = null;
    if (error?.name === "AbortError") {
      state.demandForecastError = "Demand forecast request timed out. Click Retry Forecast to try again.";
    } else if (error instanceof TypeError) {
      state.demandForecastError = "Could not reach Demand Forecast backend at " + demandForecastEndpoint + ".";
    } else {
      state.demandForecastError = error?.message || "Could not load demand forecast.";
    }
    refresh();
  } finally {
    if (timerId !== null) clearTimeout(timerId);
  }
}

function demandForecastPanel(context) {
  const { state, refresh } = context;
  const forecast = state.demandForecast;
  const defaultAdvisoryText =
    "Advisory estimates trained solely on challenge dataset data/demand.csv — no live supplier feeds, inventory telemetry, or external demand feeds; not confirmed demand.";
  const children = [
    el("div", "recovery-notice",
      el("strong", "", forecast?.advisory_disclaimer || defaultAdvisoryText),
    ),
  ];

  const warehouseValues = forecast && Array.isArray(forecast.series_forecasts)
    ? [...new Set(forecast.series_forecasts.map(s => s?.warehouse).filter(Boolean))].sort()
    : [];
  const warehouseOptions = [
    { id: "ALL", name: "All warehouses" },
    ...warehouseValues.map(w => ({ id: w, name: w })),
  ];
  const selectedWh = warehouseOptions.some(opt => opt.id === state.demandForecastWarehouseFilter)
    ? state.demandForecastWarehouseFilter
    : "ALL";
  state.demandForecastWarehouseFilter = selectedWh;
  const whFilter = selector("demand-warehouse-filter", warehouseOptions, selectedWh);
  whFilter.addEventListener("change", () => {
    state.demandForecastWarehouseFilter = whFilter.value;
    refresh("", whFilter.id);
  });

  const modelFilter = selector(
    "demand-model-filter",
    [
      { id: "ALL", name: "All models" },
      { id: "HistGradientBoostingRegressor", name: "ML-gated (HGBR)" },
      { id: "historical_mean", name: "Fallback (Historical mean)" },
    ],
    state.demandForecastModelFilter || "ALL",
  );
  modelFilter.addEventListener("change", () => {
    state.demandForecastModelFilter = modelFilter.value;
    refresh("", modelFilter.id);
  });

  const horizonSelect = selector(
    "demand-horizon-select",
    [
      { id: "7", name: "Next 7 days" },
      { id: "14", name: "Next 14 days" },
    ],
    String(state.demandForecastHorizon || 7),
  );
  horizonSelect.addEventListener("change", () => {
    state.demandForecastHorizon = Number(horizonSelect.value) || 7;
    void loadDemandForecast(context, { explicit: true });
  });

  const idleBtnLabel = forecast
    ? "Refresh Forecast"
    : (state.demandForecastError ? "Retry Forecast" : "Load Demand Forecast");
  const loadBtn = button(
    state.demandForecastLoading ? "Loading forecast..." : idleBtnLabel,
    "secondary",
  );
  loadBtn.id = "load-demand-forecast";
  loadBtn.disabled = Boolean(state.demandForecastLoading);
  loadBtn.addEventListener("click", () => {
    void loadDemandForecast(context, { explicit: true });
  });

  children.push(
    el("div", "excel-upload-controls",
      field("Horizon", horizonSelect),
      field("Warehouse", whFilter),
      field("Model", modelFilter),
      loadBtn,
    ),
  );

  if (state.demandForecastLoading && !forecast) {
    children.push(el("p", "panel-note", "Loading advisory warehouse demand forecasts from backend..."));
  }
  if (state.demandForecastError) {
    children.push(el("p", "recovery-error", state.demandForecastError));
  }
  if (!forecast && !state.demandForecastLoading && !state.demandForecastError) {
    children.push(el("p", "empty", "Click \"Load Demand Forecast\" to view next-7-day advisory forecasts from data/demand.csv."));
  }

  if (forecast) {
    const inner = forecast.validation_summary?.inner_validation_gate;
    const holdout = forecast.validation_summary?.out_of_sample_holdout;
    const rowCountText = typeof forecast.total_training_rows === "number"
      ? ` · ${forecast.total_training_rows} records`
      : "";
    const seriesCount = forecast.series_count ?? forecast.series_forecasts.length;
    const mlCount = forecast.ml_selected_count ?? forecast.series_forecasts.filter(s => s.selected_model === "HistGradientBoostingRegressor").length;
    const fallbackCount = forecast.historical_mean_fallback_count ?? Math.max(0, seriesCount - mlCount);

    children.push(
      el("div", "recovery-meta",
        el("span", "", `Dataset source: ${forecast.dataset_source || "data/demand.csv"}`),
        el("span", "", `Historical training data: ${forecast.history_start || "—"} – ${forecast.history_end || "—"} (${forecast.history_days ?? "—"} days${rowCountText})`),
        el("span", "", `Future forecast horizon: ${forecast.forecast_start || "—"} – ${forecast.forecast_end || "—"} (${forecast.horizon_days ?? state.demandForecastHorizon ?? 7} advisory days · post-history)`),
        el("span", "", "Feeds: Challenge CSV only (no live telemetry / no auto-orders)"),
      ),
      el("div", "recovery-metrics stock-kpi-grid",
        metricCard("Series evaluated", seriesCount, "cyan"),
        metricCard("ML-selected (HGBR)", mlCount, mlCount > 0 ? "ok" : "neutral"),
        metricCard("Mean fallback", fallbackCount, "neutral"),
        metricCard(
          "Hist. holdout MAE (Hybrid vs Base)",
          holdout && holdout.hybrid_mae != null && holdout.baseline_mae != null ? `${holdout.hybrid_mae} vs ${holdout.baseline_mae}` : "N/A",
          holdout && holdout.hybrid_mae < holdout.baseline_mae ? "ok" : "neutral",
        ),
        metricCard(
          "Hist. holdout RMSE (Hybrid vs Base)",
          holdout && holdout.hybrid_rmse != null && holdout.baseline_rmse != null ? `${holdout.hybrid_rmse} vs ${holdout.baseline_rmse}` : "N/A",
          holdout && holdout.hybrid_rmse < holdout.baseline_rmse ? "ok" : "neutral",
        ),
        metricCard(
          `Inner gate (${inner?.val_days ?? 14}d val MAE)`,
          inner && inner.hgbr_mae != null && inner.baseline_mae != null ? `HGBR ${inner.hgbr_mae} vs Base ${inner.baseline_mae}` : "N/A",
          "cyan",
        ),
      ),
    );

    const filtered = forecast.series_forecasts.filter(item => {
      if (selectedWh !== "ALL" && (item.warehouse || "") !== selectedWh) {
        return false;
      }
      if ((state.demandForecastModelFilter || "ALL") !== "ALL" && item.selected_model !== state.demandForecastModelFilter) {
        return false;
      }
      return true;
    });

    const seriesRows = filtered.map(item => {
      const isMl = item.selected_model === "HistGradientBoostingRegressor";
      const inspectBtn = button(
        state.selectedForecastSeriesId === item.series_id ? "Viewing" : "Daily view",
        "secondary",
      );
      inspectBtn.addEventListener("click", () => {
        state.selectedForecastSeriesId = item.series_id;
        refresh("", "demand-series-inspector");
      });
      return el("tr", "",
        el("td", "code", item.series_id),
        el("td", "", badge(isMl ? "HGBR (ML)" : "Historical mean", isMl ? "ok" : "neutral")),
        el("td", "number", item.historical_mean != null ? String(item.historical_mean) : "—"),
        el("td", "number", item.weekday_avg_predicted != null ? String(item.weekday_avg_predicted) : "—"),
        el("td", "number", item.weekend_avg_predicted != null ? String(item.weekend_avg_predicted) : "—"),
        el("td", "number", item.total_horizon_predicted_units != null ? String(item.total_horizon_predicted_units) : "—"),
        el("td", "number", `${item.inner_val_baseline_mae ?? "—"} / ${item.inner_val_hgbr_mae ?? "—"}`),
        el("td", "", inspectBtn),
      );
    });

    const emptySeriesMsg = forecast.series_forecasts.length === 0
      ? "No demand forecast series were returned by the backend."
      : "No demand series match the selected filter.";

    children.push(
      seriesRows.length
        ? table(
          ["Series", "Selected model", "Hist. mean", "Wkdy avg", "Wknd avg", `${forecast.horizon_days ?? state.demandForecastHorizon ?? 7}d total`, "Val MAE (Base/ML)", "Inspect"],
          seriesRows,
          "Warehouse-product demand forecast table",
        )
        : el("p", "empty", emptySeriesMsg),
    );

    const focused = forecast.series_forecasts.find(s => s.series_id === state.selectedForecastSeriesId)
      || forecast.series_forecasts[0];

    const exp = forecast.model_explainability;
    const mlRuleText = exp?.gate_rule
      || `Use HistGradientBoostingRegressor only when chronological inner validation beats per-series historical mean by > ${forecast.improvement_threshold ?? 0.25} in BOTH MAE and RMSE.`;
    const mlSelText = exp?.ml_selection_summary
      || `${mlCount} of ${seriesCount} series (${(inner?.ml_selected_series || []).join(", ") || "none"}) used HistGradientBoostingRegressor.`;
    const fallbackSelText = exp?.fallback_selection_summary
      || `${fallbackCount} of ${seriesCount} series used per-series historical mean fallback.`;

    const explainBox = el("div", "heatmap-grid",
      el("div", "heatmap-cell tone-ok",
        el("div", "heatmap-head", el("span", "", "Why ML (HistGradientBoostingRegressor)"), badge(`${mlCount} series`, "ok")),
        el("div", "heatmap-meta", mlSelText),
      ),
      el("div", "heatmap-cell tone-neutral",
        el("div", "heatmap-head", el("span", "", "Why Historical Mean Fallback"), badge(`${fallbackCount} series`, "neutral")),
        el("div", "heatmap-meta", fallbackSelText),
      ),
    );
    explainBox.id = "demand-explainability-summary";
    children.push(
      el("h3", "subpanel-title", "Model selection explainability"),
      el("p", "panel-note", mlRuleText),
      explainBox,
    );

    if (Array.isArray(exp?.feature_importances) && exp.feature_importances.length) {
      const maxShare = Math.max(...exp.feature_importances.map(f => Number(f.importance_share_pct || 0)), 1);
      children.push(
        el("h3", "subpanel-title", "Feature importance (chronological validation MAE impact)"),
        el("div", "viz-strip",
          ...exp.feature_importances.map(f => el("div", "viz-item",
            el("div", "viz-head",
              el("span", "", f.label || f.feature || "Feature"),
              el("strong", "", `+${f.mae_importance ?? 0} MAE (${f.importance_share_pct ?? 0}%)`),
            ),
            progressBar(f.importance_share_pct ?? 0, maxShare, Number(f.importance_share_pct) >= 10 ? "cyan" : "ok"),
          )),
        ),
      );
    }

    if (focused) {
      const fExp = focused.explainability;
      const baseMae = Number(focused.inner_val_baseline_mae);
      const hgMae = Number(focused.inner_val_hgbr_mae);
      const baseRmse = Number(focused.inner_val_baseline_rmse);
      const hgRmse = Number(focused.inner_val_hgbr_rmse);
      const maeGain = fExp?.mae_gain ?? (Number.isFinite(baseMae) && Number.isFinite(hgMae) ? Number((baseMae - hgMae).toFixed(4)) : 0);
      const rmseGain = fExp?.rmse_gain ?? (Number.isFinite(baseRmse) && Number.isFinite(hgRmse) ? Number((baseRmse - hgRmse).toFixed(4)) : 0);
      const threshold = fExp?.gate_threshold ?? forecast.improvement_threshold ?? 0.25;
      const passedMae = fExp?.passed_mae_gate ?? (maeGain > threshold);
      const passedRmse = fExp?.passed_rmse_gate ?? (rmseGain > threshold);

      const dailyRows = (Array.isArray(focused.daily_forecasts) ? focused.daily_forecasts : []).map(d => {
        const histMeanNum = Number(focused.historical_mean);
        const predNum = Number(d.predicted_units);
        let deltaText = "—";
        if (Number.isFinite(histMeanNum) && Number.isFinite(predNum)) {
          const delta = Number((predNum - histMeanNum).toFixed(2));
          deltaText = delta === 0 ? "0.00" : `${delta > 0 ? "+" : ""}${delta.toFixed(2)}`;
        }
        return el("tr", "",
          el("td", "code", d.date),
          el("td", "", d.day_name || "—"),
          el("td", "", badge(d.is_weekend ? "Weekend" : "Weekday", d.is_weekend ? "cyan" : "neutral")),
          el("td", "number", String(d.predicted_units)),
          el("td", "number", d.recommended_units_ceil != null ? String(d.recommended_units_ceil) : String(Math.ceil(predNum))),
          el("td", "number", deltaText),
        );
      });

      const inspectorDetails = [
        el("summary", "", `Model explainability & daily forecast: ${focused.series_id} (${focused.selected_model})`),
        el("p", "panel-note", fExp?.plain_explanation || focused.selection_reason || "Selection metadata unavailable."),
        el("div", "recovery-meta",
          badge(`MAE gain: ${maeGain >= 0 ? "+" : ""}${maeGain} (${passedMae ? "Pass" : "Fallback"})`, passedMae ? "ok" : "neutral"),
          badge(`RMSE gain: ${rmseGain >= 0 ? "+" : ""}${rmseGain} (${passedRmse ? "Pass" : "Fallback"})`, passedRmse ? "ok" : "neutral"),
          el("span", "", `Val MAE: Base ${focused.inner_val_baseline_mae ?? "—"} vs ML ${focused.inner_val_hgbr_mae ?? "—"}`),
          el("span", "", `Val RMSE: Base ${focused.inner_val_baseline_rmse ?? "—"} vs ML ${focused.inner_val_hgbr_rmse ?? "—"}`),
          ...(fExp ? [
            el("span", "", `Driver: ${fExp.primary_driver ?? "—"}`),
            el("span", "", `Hist. Wkdy ${fExp.historical_weekday_mean ?? "—"} vs Wknd ${fExp.historical_weekend_mean ?? "—"} (sd ${fExp.historical_stdev ?? "—"})`),
          ] : []),
        ),
        dailyRows.length
          ? table(
            ["Date", "Day", "Period", "Predicted units", "Ceil units", "vs Hist. mean"],
            dailyRows,
            `Daily forecast for ${focused.series_id}`,
          )
          : el("p", "empty", "No daily forecast entries returned for this series."),
      ];
      const dailyPanel = el("details", "tech-details", ...inspectorDetails);
      dailyPanel.id = "demand-series-inspector";
      dailyPanel.open = true;
      children.push(dailyPanel);
    }

    const limitationsList = Array.isArray(exp?.model_limitations) && exp.model_limitations.length
      ? exp.model_limitations
      : [
        "Forecasts use the supplied challenge dataset (data/demand.csv) only; no live supplier, inventory, or external demand feeds exist.",
        "Predictions are advisory estimates rather than confirmed demand; one challenge dataset does not establish real-world generalization or production readiness.",
        "Validation MAE/RMSE are historical evaluation results, not guaranteed future accuracy, as demand patterns may change.",
      ];
    const limitationsPanel = el("details", "tech-details",
      el("summary", "", `Data scope & model limitations (${limitationsList.length}) · Historical eval ≠ guaranteed future accuracy`),
      ...limitationsList.map(item => el("p", "", "• " + item)),
    );
    limitationsPanel.id = "demand-forecast-limitations";
    children.push(limitationsPanel);
  }

  return panel("Demand forecast (Warehouse CSV · Advisory)", ...children);
}

function stockMonitorPanel(context) {
  const { scenario, state, refresh } = context;
  const monitor = state.stockMonitor;
  const children = [];

  if (state.stockMonitorLoading && !monitor) {
    children.push(el("p", "panel-note", "Loading Stock Monitor and Need-by analysis..."));
  }
  if (state.stockMonitorError) {
    children.push(el("p", "recovery-error", state.stockMonitorError));
  }

  if (monitor?.product_summary) {
    const p = monitor.product_summary;
    const pAlarm = p.alarm_level || "GREEN";
    const riskBadge = p.at_risk
      ? badge("At risk if disrupted", (state.cancelled || alarmIsElevated(pAlarm)) ? "risk" : "neutral")
      : badge("Sufficient", "covered");
    const shopLocs = (monitor.locations || []).filter(loc => loc.kind === "shop");
    const totalRequiredUnits = shopLocs.reduce((acc, loc) => acc + Number(loc.required_units || 0), 0);
    const chartMax = Math.max(Number(p.shop_opening_stock || 0), totalRequiredUnits, Number(p.warehouse_stock || 0), 1);
    const shopShortVal = p.total_shop_shortage ?? p.first_shortage_units;
    const remShortVal = p.total_remaining_shortage ?? 0;
    const reqBarTone = totalRequiredUnits > p.shop_opening_stock
      ? (state.cancelled || pAlarm === "RED" ? "risk" : (pAlarm === "AMBER" ? "warn" : "cyan"))
      : "ok";
    const linkageText = p.recovery_linkage?.solver_status && p.recovery_linkage.solver_status !== "not_run"
      ? `OR-Tools plan (${p.recovery_linkage.solver_status}): ${p.recovery_linkage.covered_after_recovery} covered after recovery, ${money.format(p.recovery_linkage.total_recovery_cost)} total cost.`
      : "";
    children.push(
      el("div", "recovery-notice",
        el("strong", "", "Simulated monitoring — not real-time. Challenge planning data only."),
      ),
      el("div", "recovery-meta",
        el("span", "", "Product: " + p.product),
        alarmBadge(pAlarm),
        riskBadge,
        el("span", "", "Demo Clock: " + (monitor.demo_clock || state.demoClock)),
        el("span", "", "Need-by: " + (p.need_by ? when(p.need_by) + " (" + p.need_by_order_id + ")" : "No shortage")),
      ),
      el("div", "recovery-metrics stock-kpi-grid",
        metricCard("Shop stock", p.shop_opening_stock, "ok"),
        metricCard("Total required", totalRequiredUnits, "cyan"),
        metricCard("Warehouse reserve", p.warehouse_stock, "cyan"),
        metricCard(state.cancelled ? "Shop shortage" : "Shop short (if disrupted)", shopShortVal, exposureTone(shopShortVal > 0, state.cancelled, pAlarm)),
        metricCard("Proposed WH transfer", p.total_warehouse_transferred ?? 0, "cyan"),
        metricCard(state.cancelled ? "Remaining shortage" : "Rem. short (if disrupted)", remShortVal, exposureTone(remShortVal > 0, state.cancelled, pAlarm)),
        metricCard("Remaining WH stock", p.remaining_warehouse_stock ?? p.warehouse_stock),
        metricCard("Earliest need-by", p.need_by ? when(p.need_by) : "None", pAlarm === "RED" ? "risk" : (pAlarm === "AMBER" ? "warn" : "ok")),
      ),
      el("div", "stock-viz-chart",
        el("div", "viz-item",
          el("div", "viz-head", el("span", "", "Shop opening stock"), el("strong", "", `${p.shop_opening_stock} units`)),
          progressBar(p.shop_opening_stock, chartMax, "ok"),
        ),
        el("div", "viz-item",
          el("div", "viz-head", el("span", "", "Total required pickups"), el("strong", "", `${totalRequiredUnits} units`)),
          progressBar(totalRequiredUnits, chartMax, reqBarTone),
        ),
        el("div", "viz-item",
          el("div", "viz-head", el("span", "", "Warehouse reserve"), el("strong", "", `${p.warehouse_stock} units`)),
          progressBar(p.warehouse_stock, chartMax, "cyan"),
        ),
      ),
      el("div", "heatmap-grid",
        ...monitor.locations.map(loc => {
          const hmTone = loc.alarm_level === "RED"
            ? "risk"
            : (loc.alarm_level === "AMBER"
              ? "warn"
              : (loc.kind === "shop" && loc.first_shortage_units > 0 && !state.cancelled ? "neutral" : "ok"));
          return el("div", `heatmap-cell tone-${hmTone}`,
            el("div", "heatmap-head",
              el("span", "", loc.location_name),
              alarmBadge(loc.alarm_level || "GREEN"),
            ),
            el("div", "heatmap-meta",
              loc.kind === "shop"
                ? `${p.product} · Stock ${loc.opening_stock} / Req ${loc.required_units} · ${shortageStatusLabel(loc.first_shortage_units, state.cancelled)}`
                : `${p.product} · Reserve ${loc.opening_stock} · Rem ${loc.remaining_warehouse_stock ?? loc.opening_stock}`,
            ),
          );
        }),
      ),
    );

    const rows = monitor.locations.map(loc => {
      const remVal = loc.kind === "shop" ? `${loc.remaining_shortage ?? 0} short` : `${loc.remaining_warehouse_stock ?? loc.opening_stock} reserve`;
      const rowDetails = el("details", "row-details",
        el("summary", "", loc.kind === "shop" ? `${loc.dependent_pickups.length} pickups · Details` : "Warehouse · Details"),
        el("p", "", `Type: ${loc.kind} · Remaining: ${remVal}`),
        el("p", "", `ETA: ${loc.projected_delivery_eta ? when(loc.projected_delivery_eta) : "—"}`),
        el("p", "", `Pickups: ${loc.dependent_pickups.length ? loc.dependent_pickups.join(", ") : "—"}`),
        el("p", "", loc.alarm_reason || loc.reason),
        el("p", "", stockMonitorRiskBadge(loc, state.cancelled)),
      );
      return el("tr", "",
        el("td", "", loc.location_name),
        el("td", "number", String(loc.opening_stock)),
        el("td", "number", String(loc.required_units)),
        el("td", "code", loc.kind === "shop" ? shortageStatusLabel(loc.first_shortage_units, state.cancelled) : "—"),
        el("td", "number", loc.kind === "shop" ? String(loc.proposed_warehouse_transfer ?? 0) : "—"),
        el("td", "", loc.need_by ? when(loc.need_by) + " (" + loc.need_by_order_id + ")" : "—"),
        el("td", "", alarmBadge(loc.alarm_level || "GREEN")),
        el("td", "", rowDetails),
      );
    });
    children.push(
      table(
        ["Location", "Stock", "Required", "Shortage", "WH Transfer", "Need-by", "Alarm", "Details"],
        rows,
        "Stock monitor by location",
      ),
      detailsBlock(
        "Need-by & disclaimer details",
        p.alarm_reason || p.reason,
        p.reason !== (p.alarm_reason || p.reason) ? p.reason : "",
        linkageText,
        monitor.data_disclaimer,
      ),
    );

    if (Array.isArray(monitor.deliveries) && monitor.deliveries.length) {
      const delayRows = monitor.deliveries.map(d => {
        const delayInput = el("input", "delay-input");
        delayInput.id = `stock-delay-${d.id}`;
        delayInput.type = "number";
        delayInput.min = "0";
        delayInput.step = "30";
        delayInput.value = String(d.delay_minutes ?? 0);
        delayInput.disabled = state.stockMonitorLoading || d.cancelled;

        const applyDelayBtn = button("Apply delay", "secondary");
        applyDelayBtn.id = `stock-delay-apply-${d.id}`;
        applyDelayBtn.disabled = state.stockMonitorLoading || d.cancelled;
        applyDelayBtn.addEventListener("click", () => {
          const val = Number.parseInt(delayInput.value || "0", 10);
          state.stockDelayUpdates[d.id] = { delay_minutes: Number.isNaN(val) ? -1 : val };
          void loadStockMonitor({ state, refresh });
          if (state.alternatives) void requestAlternativesComparison({ state, refresh });
          if (state.staffDocuments) void requestStaffDocuments({ state, refresh });
        });

        return el("tr", "",
          el("td", "code", d.id),
          el("td", "", d.cancelled ? badge("Cancelled", "risk") : badge("Scheduled", "neutral")),
          el("td", "", when(d.original_eta)),
          el("td", "", when(d.projected_eta)),
          el("td", "number", String(d.delay_minutes) + " min"),
          el("td", "", el("div", "inline-delay", delayInput, applyDelayBtn)),
        );
      });
      children.push(
        el("details", "tech-details",
          el("summary", "", `Manual supplier delivery delay simulation (${monitor.deliveries.length} deliveries)`),
          table(
            ["Delivery", "Status", "Original ETA", "Revised ETA", "Delay", "Simulate delay (min)"],
            delayRows,
            "Manual supplier delivery delay simulation",
          ),
        ),
      );
    }
  } else if (!state.stockMonitorLoading && !state.stockMonitorError) {
    children.push(el("p", "empty", "Stock monitor data unavailable."));
  }

  return panel("Stock monitor & need-by", ...children);
}

async function loadStockMonitor({ state, refresh }) {
  state.stockMonitorLoading = true;
  state.stockMonitorError = "";
  try {
    const override = scenarioOverridePayload(state);
    const body = {
      cancelled: state.cancelled,
      demo_clock: state.demoClock,
      delivery_updates: state.stockDelayUpdates,
    };
    if (override) body.scenario_override = override;
    const response = await fetch(stockMonitorEndpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error(payload?.detail || `Stock monitor returned HTTP ${response.status}.`);
    }
    if (!payload?.product_summary) {
      state.stockMonitorLoading = false;
      return;
    }
    state.stockMonitor = payload;
    state.stockMonitorError = "";
    state.stockMonitorLoading = false;
    refresh();
  } catch (error) {
    state.stockMonitorLoading = false;
    state.stockMonitorError = error instanceof TypeError
      ? "Could not reach Stock Monitor backend at " + stockMonitorEndpoint + "."
      : error.message;
    refresh();
  }
}

const deliveryStages = ["Scheduled", "Dispatched", "In Transit", "Arriving", "Delivered", "Delayed", "Cancelled"];

function advanceIsoTimestamp(isoStr, addHours) {
  const dt = localDate(isoStr);
  const shifted = new Date(dt.getTime() + addHours * 3_600_000);
  const parts = new Intl.DateTimeFormat("sv-SE", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).formatToParts(shifted);
  const get = type => parts.find(p => p.type === type)?.value ?? "";
  return `${get("year")}-${get("month")}-${get("day")}T${get("hour")}:${get("minute")}`;
}

async function syncDeliveryTracker({ state, refresh }) {
  if (state.trackerLoading) return;
  state.trackerLoading = true;
  state.trackerError = "";
  try {
    const override = scenarioOverridePayload(state);
    const body = {
      cancelled: state.cancelled,
      demo_clock: state.demoClock,
      updates: state.deliveryUpdates,
    };
    if (override) body.scenario_override = override;
    const response = await fetch(deliveryTrackerEndpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error(payload?.detail || `Delivery tracker returned HTTP ${response.status}.`);
    }
    if (!Array.isArray(payload?.deliveries)) {
      state.trackerLoading = false;
      return;
    }
    state.deliveryTracker = payload;
    state.demoClock = payload.demo_clock;
    state.trackerError = "";
    state.trackerLoading = false;
    refresh();
  } catch (error) {
    state.trackerLoading = false;
    state.trackerError = error instanceof TypeError
      ? "Could not reach Delivery Tracker backend at " + deliveryTrackerEndpoint + "."
      : error.message;
    refresh();
  }
}

function deliveryTrackerPanel(context) {
  const { scenario, state, refresh } = context;
  const tracker = state.deliveryTracker;
  const defaultClock = scenario.start + "T09:00";
  const children = [
    el("div", "recovery-notice",
      el("strong", "", "Simulated delivery tracking — no live GPS"),
    ),
    detailsBlock(
      "Simulation scope",
      "Route progress and Demo Clock alerts reflect manual simulation state only, not physical vehicle movement or live GPS.",
    ),
  ];

  const clockInput = el("input", "");
  clockInput.id = "demo-clock-input";
  clockInput.type = "text";
  clockInput.value = state.demoClock || defaultClock;
  clockInput.disabled = state.trackerLoading;

  const setClockBtn = button("Set clock", "secondary");
  setClockBtn.id = "demo-clock-set";
  setClockBtn.disabled = state.trackerLoading;
  setClockBtn.addEventListener("click", () => {
    state.demoClock = clockInput.value.trim();
    void syncDeliveryTracker({ state, refresh });
    void loadStockMonitor({ state, refresh });
    if (state.alternatives) void requestAlternativesComparison({ state, refresh });
    if (state.staffDocuments) void requestStaffDocuments({ state, refresh });
  });

  const plus2h = button("+2h", "secondary");
  plus2h.id = "demo-clock-plus2";
  plus2h.disabled = state.trackerLoading;
  plus2h.addEventListener("click", () => {
    state.demoClock = advanceIsoTimestamp(state.demoClock || defaultClock, 2);
    void syncDeliveryTracker({ state, refresh });
    void loadStockMonitor({ state, refresh });
    if (state.alternatives) void requestAlternativesComparison({ state, refresh });
    if (state.staffDocuments) void requestStaffDocuments({ state, refresh });
  });

  const plus6h = button("+6h", "secondary");
  plus6h.id = "demo-clock-plus6";
  plus6h.disabled = state.trackerLoading;
  plus6h.addEventListener("click", () => {
    state.demoClock = advanceIsoTimestamp(state.demoClock || defaultClock, 6);
    void syncDeliveryTracker({ state, refresh });
    void loadStockMonitor({ state, refresh });
    if (state.alternatives) void requestAlternativesComparison({ state, refresh });
    if (state.staffDocuments) void requestStaffDocuments({ state, refresh });
  });

  const resetClock = button("Reset clock", "secondary");
  resetClock.id = "demo-clock-reset";
  resetClock.disabled = state.trackerLoading;
  resetClock.addEventListener("click", () => {
    state.demoClock = defaultClock;
    state.deliveryUpdates = {};
    state.stockDelayUpdates = {};
    void syncDeliveryTracker({ state, refresh });
    void loadStockMonitor({ state, refresh });
    if (state.alternatives) void requestAlternativesComparison({ state, refresh });
    if (state.staffDocuments) void requestStaffDocuments({ state, refresh });
  });

  children.push(
    el("div", "tracker-clock-bar",
      el("div", "",
        el("strong", "", "Demo Clock: "),
        el("span", "code", state.demoClock || defaultClock),
        el("span", "muted", " (" + when(state.demoClock || defaultClock) + ")"),
      ),
      el("div", "heading-actions",
        plus2h,
        plus6h,
        resetClock,
        field("Custom ISO time", clockInput),
        setClockBtn,
      ),
    ),
  );

  if (state.trackerError) {
    children.push(el("p", "recovery-error", state.trackerError));
  }

  if (tracker?.deliveries?.length) {
    const shopNames = [...new Set(tracker.deliveries.map(d => d.destination_name))];
    const depot = scenario.locations.find(l => l.kind === "warehouse");
    children.push(
      el("div", "flow-strip",
        el("div", "flow-node",
          el("strong", "", scenario.supplier),
          el("span", "", `${tracker.deliveries.length} deliveries · ${state.cancelled ? "Cancelled" : "Active"}`),
        ),
        el("span", "flow-arrow", "→"),
        el("div", "flow-node",
          el("strong", "", depot ? depot.name : "Warehouse / Depot"),
          el("span", "", depot ? `${depot.stock} reserve units` : "No depot"),
        ),
        el("span", "flow-arrow", "→"),
        el("div", "flow-node",
          el("strong", "", shopNames.join(" / ")),
          el("span", "", `${tracker.deliveries.reduce((s, d) => s + Number(d.quantity || 0), 0)} total units inbound`),
        ),
      ),
    );
    const cards = tracker.deliveries.map(item => {
      const trackFill = el("div", "route-fill");
      trackFill.setAttribute("style", `width: ${item.progress_pct}%`);
      const truckMarker = el("span", "truck-marker", "Truck (" + item.progress_pct + "%)");
      truckMarker.setAttribute("style", `left: ${item.progress_pct}%`);
      const track = el("div", "route-track", trackFill, truckMarker);

      const stageSelect = selector(
        `tracker-stage-${item.id}`,
        deliveryStages.map(stage => ({ id: stage, name: stage })),
        item.status,
      );
      stageSelect.disabled = state.trackerLoading || item.cancelled_by_supplier;

      const delayInput = el("input", "");
      delayInput.id = `tracker-delay-${item.id}`;
      delayInput.type = "number";
      delayInput.min = "0";
      delayInput.step = "15";
      delayInput.value = String(item.delay_minutes);
      delayInput.disabled = state.trackerLoading || item.cancelled_by_supplier;

      const applyBtn = button("Update delivery", "secondary");
      applyBtn.id = `tracker-apply-${item.id}`;
      applyBtn.disabled = state.trackerLoading || item.cancelled_by_supplier;
      applyBtn.addEventListener("click", () => {
        const delayVal = Number.parseInt(delayInput.value || "0", 10);
        state.deliveryUpdates[item.id] = {
          status: stageSelect.value,
          delay_minutes: Number.isNaN(delayVal) ? -1 : delayVal,
        };
        void syncDeliveryTracker({ state, refresh });
      });

      const coreStages = ["Scheduled", "Dispatched", "In Transit", "Arriving", "Delivered"];
      const stageChips = el("div", "stage-chips",
        ...coreStages.map(st => el("span", `stage-chip${item.status === st ? " is-active" : ""}`, st)),
        ...(item.status === "Delayed" || item.status === "Cancelled"
          ? [el("span", "stage-chip is-risk", item.status)]
          : []),
      );

      return el("article", "tracker-card",
        el("div", "tracker-card-head",
          el("div", "",
            el("strong", "code", item.id),
            el("span", "muted", " · " + item.source + " → " + item.destination_name + " · " + item.quantity + " units"),
          ),
          badge(item.status, item.alert_tone),
        ),
        el("div", "recovery-meta",
          el("span", "", "Scheduled ETA: " + when(item.scheduled_eta)),
          el("span", "", "Effective ETA: " + when(item.effective_eta)),
          el("span", "", "Delay: " + item.delay_minutes + " min"),
        ),
        track,
        stageChips,
        el("p", "panel-note", item.alert_message),
        el("div", "tracker-controls",
          field("Stage", stageSelect),
          field("Delay (min)", delayInput),
          applyBtn,
        ),
      );
    });
    children.push(el("div", "tracker-grid", ...cards));
  } else if (state.trackerLoading) {
    children.push(el("p", "panel-note", "Loading simulated delivery tracker..."));
  } else {
    children.push(el("p", "empty", "Delivery tracker unavailable."));
  }

  return panel("Delivery tracker (Simulated)", ...children);
}

async function requestAlternativesComparison({ state, refresh }) {
  if (state.alternativesLoading) return;
  state.activeNav = "recovery";
  state.alternativesLoading = true;
  state.alternativesError = "";
  refresh("Comparing recovery alternatives...");

  try {
    const override = scenarioOverridePayload(state);
    const body = {
      supplier_disruption: state.cancelled,
      demo_clock: state.demoClock,
      delivery_updates: state.stockDelayUpdates,
    };
    if (override) body.scenario_override = override;
    const response = await fetch(compareAlternativesEndpoint, {
      method: "POST",
      headers: authHeaders(state),
      body: JSON.stringify(body),
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error(payload?.detail || `Alternatives comparison returned HTTP ${response.status}.`);
    }
    state.alternatives = payload;
    state.selectedStrategyId = payload.recommended_strategy_id;
    state.alternativesLoading = false;
    state.alternativesError = "";
    refresh("Alternatives comparison ready.", "compare-alternatives-btn");
  } catch (error) {
    state.alternativesLoading = false;
    state.alternativesError = error instanceof TypeError
      ? "Could not reach alternatives comparison backend at " + compareAlternativesEndpoint + "."
      : error.message;
    refresh(state.alternativesError, "compare-alternatives-btn");
  }
}

async function requestManagerDecision({ state, refresh }, decision) {
  if (state.approvalLoading || !state.alternatives) return;
  const note = (state.managerNote || "").trim();
  if (decision === "rejected" && !note) {
    state.alternativesError = "Rejection requires a non-empty reason.";
    refresh(state.alternativesError, "approve-note-input");
    return;
  }
  state.approvalLoading = true;
  state.alternativesError = "";
  refresh(`Recording advisory manager ${decision}...`);

  try {
    const override = scenarioOverridePayload(state);
    const body = {
      strategy_id: state.selectedStrategyId || state.alternatives.recommended_strategy_id,
      decision,
      supplier_disruption: state.cancelled,
      demo_clock: state.demoClock,
      delivery_updates: state.stockDelayUpdates,
      manager_note: note,
    };
    if (override) body.scenario_override = override;
    const response = await fetch(approveAlternativeEndpoint, {
      method: "POST",
      headers: authHeaders(state),
      body: JSON.stringify(body),
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error(payload?.detail || `Manager decision returned HTTP ${response.status}.`);
    }
    state.approvedDecision = payload;
    state.decisionHistory.push(payload);
    state.approvalLoading = false;
    refresh(
      `Advisory ${decision} recorded for ${payload.approved_strategy_label}.`,
      decision === "approved" ? "approve-strategy-btn" : "reject-strategy-btn",
    );
    if (state.staffDocuments) void requestStaffDocuments({ state, refresh });
  } catch (error) {
    state.approvalLoading = false;
    state.alternativesError = error instanceof TypeError
      ? "Could not reach manager approval backend at " + approveAlternativeEndpoint + "."
      : error.message;
    refresh(state.alternativesError, "approve-strategy-btn");
  }
}

function alternativesPanel(context) {
  const { state, refresh } = context;
  const cmp = state.alternatives;
  const children = [];

  if (state.alternativesLoading) {
    children.push(el("p", "panel-note", "Comparing Do Nothing, Warehouse Transfer, Backup Supplier, and OR-Tools Mixed Recovery..."));
  }
  if (state.alternativesError) {
    children.push(el("p", "recovery-error", state.alternativesError));
  }
  if (!cmp && !state.alternativesLoading && !state.alternativesError) {
    children.push(el("p", "empty", "Click \"Compare Alternatives\" to evaluate all four strategies on the currently selected scenario."));
  }

  if (cmp) {
    children.push(
      el("div", "recovery-notice",
        el("strong", "", cmp.advisory_disclaimer),
      ),
      detailsBlock("Recommendation rationale", cmp.recommendation_reason),
    );

    const maxBudget = Math.max(cmp.available_budget || 0, ...cmp.strategies.map(s => s.total_recovery_cost || 0), 1);
    const altCards = cmp.strategies.map(item => {
      const isRec = item.strategy_id === cmp.recommended_strategy_id;
      const covTone = item.orders_remaining_at_risk === 0 ? "ok" : (item.orders_fully_covered > 0 ? "warn" : "risk");
      return el("div", `alt-card${isRec ? " is-rec" : ""}`,
        el("div", "alt-card-head",
          el("strong", "", item.label),
          ...(isRec ? [badge("Recommended", "covered")] : []),
        ),
        el("div", "alt-card-stats",
          el("span", "", `Covered: ${item.orders_fully_covered}/${item.total_orders}`),
          el("span", "", `Cost: ${money.format(item.total_recovery_cost)}`),
        ),
        progressBar(item.orders_fully_covered, item.total_orders, covTone),
        el("div", "viz-head",
          el("span", "", `Units: ${item.recovered_pickup_units}`),
          el("span", "", `At risk: ${item.orders_remaining_at_risk}`),
        ),
        progressBar(item.total_recovery_cost, maxBudget, "cyan"),
      );
    });
    children.push(el("div", "alt-cards-grid", ...altCards));

    const rows = cmp.strategies.map(item => {
      const isRec = item.strategy_id === cmp.recommended_strategy_id;
      const actionSummary = item.recovery_actions.length
        ? item.recovery_actions.map(a => `${a.quote_id}: ${a.recommended_quantity}→${a.destination_shop}`).join("; ")
        : "None";
      const unmet = item.unrecovered_orders.length
        ? item.unrecovered_orders.map(u => `${u.order_id} (${u.remaining_shortage} short)`).join(", ")
        : "None";
      return el("tr", "",
        el("td", "", el("strong", "", item.label), ...(isRec ? [" ", badge("Recommended", "covered")] : [])),
        el("td", "number", String(item.orders_fully_covered) + " / " + item.total_orders),
        el("td", "number", String(item.orders_remaining_at_risk)),
        el("td", "number", String(item.recovered_pickup_units)),
        el("td", "number", money.format(item.total_recovery_cost)),
        el("td", "number", money.format(item.remaining_budget)),
        el("td", "reason-cell", actionSummary),
        el("td", "reason-cell", unmet),
      );
    });

    children.push(
      table(
        ["Strategy", "Covered", "At risk", "Recovered units", "Cost", "Remaining budget", "Required actions", "Unmet demand"],
        rows,
        "Alternatives comparison",
      ),
    );

    const selectedId = state.selectedStrategyId || cmp.recommended_strategy_id;
    const selectedStrategy = cmp.strategies.find(s => s.strategy_id === selectedId) ?? cmp.strategies[0];

    const strategySelect = selector(
      "approve-strategy-select",
      cmp.strategies.map(s => ({ id: s.strategy_id, name: s.label })),
      selectedId,
    );
    strategySelect.addEventListener("change", () => {
      state.selectedStrategyId = strategySelect.value;
      refresh("", strategySelect.id);
      if (state.staffDocuments) void requestStaffDocuments({ state, refresh });
    });

    if (selectedStrategy) {
      const preActionRows = selectedStrategy.recovery_actions.map(action => el("tr", "",
        el("td", "code", action.quote_id),
        el("td", "", action.quote_kind),
        el("td", "", action.recovery_source_name),
        el("td", "", action.destination_shop_name),
        el("td", "number", String(action.recommended_quantity)),
        el("td", "", when(action.expected_arrival)),
        el("td", "number", money.format(action.cost_per_unit)),
        el("td", "number", money.format(action.total_action_cost)),
      ));
      children.push(
        el("h3", "subpanel-title", `Selected strategy actions & cost (${selectedStrategy.label} · ${money.format(selectedStrategy.total_recovery_cost)})`),
        preActionRows.length
          ? table(
            ["Quote ID", "Type", "Source", "Destination", "Qty", "ETA", "Cost / unit", "Action cost"],
            preActionRows,
            "Selected strategy action list",
          )
          : el("p", "empty", "No recovery actions in this strategy (₹0 cost)."),
      );
    }

    const noteInput = el("input", "");
    noteInput.id = "approve-note-input";
    noteInput.type = "text";
    noteInput.value = state.managerNote || "";
    noteInput.addEventListener("input", () => {
      state.managerNote = noteInput.value;
    });

    const approveBtn = button(
      state.approvalLoading ? "Recording..." : "Approve strategy (Advisory)",
      "primary",
    );
    approveBtn.id = "approve-strategy-btn";
    const canApprove = (state.currentRole || "manager") === "manager";
    approveBtn.disabled = state.approvalLoading || !canApprove;
    approveBtn.addEventListener("click", () => {
      void requestManagerDecision({ state, refresh }, "approved");
    });

    const rejectBtn = button(
      state.approvalLoading ? "Recording..." : "Reject strategy (Advisory)",
      "secondary",
    );
    rejectBtn.id = "reject-strategy-btn";
    rejectBtn.disabled = state.approvalLoading || !canApprove;
    rejectBtn.addEventListener("click", () => {
      void requestManagerDecision({ state, refresh }, "rejected");
    });

    children.push(
      el("h3", "subpanel-title", "Manager decision (Advisory only — Demo Clock: " + cmp.demo_clock + ")"),
      ...(!canApprove ? [el("p", "panel-note", "Manager role required to approve or reject (enforced by backend HTTP 403).")] : []),
      el("div", "excel-confirm-bar",
        field("Strategy", strategySelect),
        field("Reason / Manager note (required to reject)", noteInput),
        approveBtn,
        rejectBtn,
      ),
    );
  }

  if (state.decisionHistory.length) {
    const historyRows = state.decisionHistory.map(entry => el("tr", "",
      el("td", "code", entry.decision_timestamp || entry.demo_clock),
      el("td", "", entry.approved_strategy_label),
      el("td", "", badge(entry.decision === "rejected" ? "Rejected" : "Approved", entry.decision === "rejected" ? "risk" : "covered")),
      el("td", "number", String(entry.orders_fully_covered)),
      el("td", "number", money.format(entry.total_recovery_cost)),
      el("td", "reason-cell", entry.manager_note || "—"),
    ));
    children.push(
      el("h3", "subpanel-title", "Session decision history (Advisory)"),
      table(
        ["Demo Clock", "Strategy", "Decision", "Covered", "Cost", "Reason / Note"],
        historyRows,
        "Session decision history",
      ),
    );
  }

  return panel("Alternatives comparison & manager approval", ...children);
}

function copyTemplateText(text, label, feedback) {
  if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(text).then(
      () => { feedback.textContent = `${label} copied to clipboard.`; },
      () => { feedback.textContent = `Copy unavailable; select and copy ${label} manually.`; },
    );
  } else {
    feedback.textContent = `Copy unavailable in this environment; select ${label} manually.`;
  }
}

async function requestStaffDocuments({ state, refresh }) {
  if (state.staffDocsLoading) return;
  state.staffDocsLoading = true;
  state.staffDocsError = "";

  const strategyId = (
    state.approvedDecision?.approval_status === "approved_advisory"
      ? state.approvedDecision.approved_strategy_id
      : state.selectedStrategyId || state.alternatives?.recommended_strategy_id || "mixed_ortools"
  );

  try {
    const override = scenarioOverridePayload(state);
    const body = {
      strategy_id: strategyId,
      supplier_disruption: state.cancelled,
      demo_clock: state.demoClock,
      delivery_updates: state.stockDelayUpdates,
      approved_strategy_id: state.approvedDecision?.approved_strategy_id ?? null,
      approval_status: state.approvedDecision?.approval_status ?? null,
    };
    if (override) body.scenario_override = override;

    const response = await fetch(staffDocumentsEndpoint, {
      method: "POST",
      headers: authHeaders(state),
      body: JSON.stringify(body),
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error(payload?.detail || `Staff documents returned HTTP ${response.status}.`);
    }
    state.staffDocuments = payload;
    state.staffDocsError = "";
    state.staffDocsLoading = false;
    refresh(`Staff action documents ready (${payload.approval_status}).`, "generate-documents-btn");
  } catch (error) {
    state.staffDocsLoading = false;
    state.staffDocsError = error instanceof TypeError
      ? "Could not reach staff documents backend at " + staffDocumentsEndpoint + "."
      : error.message;
    refresh(state.staffDocsError, "generate-documents-btn");
  }
}

function staffDocumentsPanel(context) {
  const { state, refresh, feedback } = context;
  const docs = state.staffDocuments;
  const generateBtn = button(
    state.staffDocsLoading ? "Generating documents..." : "Generate Staff Documents",
    "secondary",
  );
  generateBtn.id = "generate-documents-btn";
  generateBtn.disabled = state.staffDocsLoading;
  generateBtn.addEventListener("click", () => {
    void requestStaffDocuments({ state, refresh });
  });

  const printBtn = button("Print documents", "secondary");
  printBtn.id = "print-documents-btn";
  printBtn.classList.add("no-print");
  printBtn.disabled = !docs;
  printBtn.addEventListener("click", () => {
    if (typeof window !== "undefined" && typeof window.print === "function") {
      window.print();
    }
  });

  const children = [
    el("div", "excel-confirm-bar no-print", generateBtn, printBtn),
  ];

  if (state.staffDocsError) {
    children.push(el("p", "recovery-error", state.staffDocsError));
  }
  if (!docs && !state.staffDocsLoading && !state.staffDocsError) {
    children.push(el("p", "empty", "Click \"Generate Staff Documents\" to create Warehouse Pick Slips, Shop Receiving Notes, Customer Call List, and Staff Instructions."));
  }

  if (docs) {
    children.push(
      el("div", "recovery-notice",
        el("strong", "", docs.disclaimer),
        el("p", "", `Strategy: ${docs.strategy_label} · Demo Clock: ${docs.demo_clock}`),
      ),
      el("div", "recovery-meta",
        badge(docs.approval_status, docs.is_manager_approved ? "covered" : "risk"),
        el("span", "", `Scenario: ${docs.scenario_name}`),
      ),
      el("div", "ops-workflow-strip",
        el("div", "ops-step",
          el("span", "ops-step-num", "Step 1 · Warehouse Pick"),
          el("strong", "", `${docs.pick_slips.length} Pick Slip(s)`),
          el("span", "", docs.is_manager_approved ? "Approved (Advisory)" : "Draft · Pending approval"),
        ),
        el("div", "ops-step",
          el("span", "ops-step-num", "Step 2 · Shop Receiving"),
          el("strong", "", `${docs.receiving_notes.length} Receiving Note(s)`),
          el("span", "", `${Object.keys(state.receivingCounts || {}).length} manual count(s) entered`),
        ),
        el("div", "ops-step",
          el("span", "ops-step-num", "Step 3 · Customer Calls"),
          el("strong", "", `${docs.customer_call_list.length} Order(s)`),
          el("span", "", "Manual outreach only"),
        ),
      ),
    );

    // 1. Warehouse Pick Slips
    const pickRows = docs.pick_slips.map(slip => el("tr", "",
      el("td", "code", slip.pick_slip_id),
      el("td", "code", slip.created_at),
      el("td", "", slip.source_warehouse_name),
      el("td", "", slip.destination_shop_name),
      el("td", "", slip.product),
      el("td", "number", String(slip.quantity_to_pick)),
      el("td", "code", slip.related_order_ids.length ? slip.related_order_ids.join(", ") : "—"),
      el("td", "code", slip.quote_id),
      el("td", "number", money.format(slip.unit_cost)),
      el("td", "number", money.format(slip.total_estimated_transfer_cost)),
      el("td", "", slip.approval_status),
    ));
    children.push(
      el("h3", "subpanel-title", "Warehouse Pick Slips (warehouse stock only)"),
      pickRows.length
        ? table(
          ["Pick Slip", "Demo Clock", "Source", "Destination", "Product", "Qty", "Orders", "Quote", "Unit cost", "Est. cost", "Status"],
          pickRows,
          "Warehouse Pick Slips",
        )
        : el("p", "empty", "No warehouse stock picks in this plan."),
    );

    // 2. Shop Receiving Notes
    children.push(el("h3", "subpanel-title", "Shop Receiving Notes (planning only)"));
    if (docs.receiving_notes.length) {
      const rnCards = docs.receiving_notes.map(rn => {
        const receivedInput = el("input", "delay-input");
        receivedInput.id = `rn-received-${rn.receiving_note_id}`;
        receivedInput.type = "number";
        receivedInput.min = "0";
        receivedInput.value = state.receivingCounts[rn.receiving_note_id] ?? "";

        const diffBadge = el("span", "code", "Difference: —");
        diffBadge.id = `rn-diff-${rn.receiving_note_id}`;
        const updateDiff = () => {
          const raw = receivedInput.value.trim();
          state.receivingCounts[rn.receiving_note_id] = raw;
          if (raw === "") {
            diffBadge.textContent = "Difference: —";
            return;
          }
          const rec = Number.parseInt(raw, 10);
          if (Number.isNaN(rec) || rec < 0) {
            diffBadge.textContent = "Difference: invalid";
            return;
          }
          const diff = rn.expected_quantity - rec;
          diffBadge.textContent = diff > 0
            ? `Shortage: ${diff} units`
            : (diff < 0 ? `Over: ${Math.abs(diff)} units` : "Difference: 0 (exact)");
        };
        receivedInput.addEventListener("input", updateDiff);
        updateDiff();

        const checklist = el("ul", "rn-checklist", ...rn.inspection_checklist.map(item => el("li", "", item)));
        return el("article", "tracker-card",
          el("div", "tracker-card-head",
            el("div", "", el("strong", "code", rn.receiving_note_id), el("span", "muted", ` · ${rn.shop_name} ← ${rn.expected_source}`)),
            badge(rn.approval_status, docs.is_manager_approved ? "covered" : "neutral"),
          ),
          el("div", "recovery-meta",
            el("span", "", `Product: ${rn.product}`),
            el("span", "", `Expected: ${rn.expected_quantity} units`),
            el("span", "", `ETA: ${when(rn.expected_arrival_eta)}`),
            el("span", "", `Orders: ${rn.related_order_ids.join(", ") || "—"}`),
            el("span", "", `Demo Clock: ${rn.demo_clock}`),
          ),
          checklist,
          el("div", "tracker-controls",
            field("Manual received qty", receivedInput),
            diffBadge,
          ),
        );
      });
      children.push(el("div", "tracker-grid", ...rnCards));
    } else {
      children.push(el("p", "empty", "No incoming shop receiving notes for this plan."));
    }

    // 3. Customer Call List
    children.push(el("h3", "subpanel-title", "Customer Call List"));
    if (docs.customer_call_list.length) {
      const callRows = docs.customer_call_list.map(item => {
        const copyCallBtn = button("Copy script", "secondary");
        copyCallBtn.addEventListener("click", () => {
          copyTemplateText(item.suggested_script, `Call script for ${item.order_id}`, feedback);
        });
        return el("tr", "",
          el("td", "code", item.order_id),
          el("td", "", item.customer_contact),
          el("td", "", item.shop_name),
          el("td", "", when(item.pickup_deadline)),
          el("td", "", badge(item.recovery_status, callListStatusTone(item.recovery_status))),
          el("td", "reason-cell", item.reason_for_call),
          el("td", "reason-cell", item.suggested_script),
          el("td", "no-print", copyCallBtn),
        );
      });
      children.push(
        table(
          ["Order", "Customer contact", "Shop", "Deadline", "Status", "Reason", "Suggested script", "Action"],
          callRows,
          "Customer Call List",
        ),
      );
    } else {
      children.push(el("p", "empty", "No customers require rescheduling calls under this plan."));
    }

    // 4. Staff Instructions & Copyable Templates
    const copyWhBtn = button("Copy warehouse template", "secondary");
    copyWhBtn.id = "copy-warehouse-template";
    copyWhBtn.addEventListener("click", () => {
      copyTemplateText(docs.message_templates.warehouse_dispatch_template, "Warehouse template", feedback);
    });

    const copyShopBtn = button("Copy shop template", "secondary");
    copyShopBtn.id = "copy-shop-template";
    copyShopBtn.addEventListener("click", () => {
      copyTemplateText(docs.message_templates.shop_receiving_template, "Shop receiving template", feedback);
    });

    const copyCsBtn = button("Copy customer template", "secondary");
    copyCsBtn.id = "copy-customer-template";
    copyCsBtn.addEventListener("click", () => {
      copyTemplateText(docs.message_templates.customer_reschedule_template, "Customer template", feedback);
    });

    children.push(
      el("h3", "subpanel-title", "Staff Instructions (manual communication only)"),
      listing([
        [el("strong", "", "Warehouse staff"), el("small", "", docs.staff_instructions.warehouse_staff.join(" | "))],
        [el("strong", "", "Shop receiving staff"), el("small", "", docs.staff_instructions.shop_receiving_staff.join(" | "))],
        [el("strong", "", "Customer service staff"), el("small", "", docs.staff_instructions.customer_service_staff.join(" | "))],
      ], ""),
      el("div", "excel-confirm-bar no-print", copyWhBtn, copyShopBtn, copyCsBtn),
    );
  }

  return panel("Staff action documents", ...children);
}

function supplyChainDiagramPanel(context) {
  const { scenario, state, shops, warehouses, name, board, refresh } = context;
  const warehouseIds = new Set(warehouses.map(w => w.id));
  const backupQuotes = scenario.quotes.filter(q => !warehouseIds.has(q.source));
  const warehouseQuotes = scenario.quotes.filter(q => warehouseIds.has(q.source));

  const backupSuppliers = [];
  const seenBackup = new Set();
  for (const q of backupQuotes) {
    if (!seenBackup.has(q.source)) {
      seenBackup.add(q.source);
      backupSuppliers.push(q.source);
    }
  }

  const recoveryActions = state.recovery?.recovery_actions ?? [];

  function selectNode(node) {
    state.selectedDiagramNode = node;
    refresh("", `sc-node-${node.key}`);
  }

  function makeNode(key, tierLabel, title, metaText, statusLabel, tone, details) {
    const isSelected = state.selectedDiagramNode?.key === key;
    const btn = button("", `sc-node ${tone}${isSelected ? " is-selected" : ""}`);
    btn.id = `sc-node-${key}`;
    btn.append(
      el("span", "sc-tier-tag", tierLabel),
      el("strong", "sc-node-title", title),
      el("span", "sc-node-meta", metaText),
      badge(statusLabel, tone),
    );
    btn.addEventListener("click", () => selectNode({ key, tierLabel, title, metaText, statusLabel, details }));
    btn._meta = { key, title, tone };
    return btn;
  }

  // Tier 1: Primary & Backup Suppliers
  const primaryDeliveries = scenario.deliveries.filter(d => d.supplier === scenario.supplier);
  const primaryUnits = primaryDeliveries.reduce((sum, d) => sum + d.units, 0);
  const tier1Nodes = [
    makeNode(
      "primary-supplier",
      "Tier 1 · Primary Supplier",
      scenario.supplier,
      primaryDeliveries.length ? `${primaryUnits} scheduled units (${primaryDeliveries.length} deliveries)` : "No scheduled deliveries",
      state.cancelled ? "Disrupted (Cancelled)" : (primaryDeliveries.length ? "Scheduled" : "Unavailable"),
      state.cancelled ? "risk" : (primaryDeliveries.length ? "covered" : "neutral"),
      primaryDeliveries.length
        ? primaryDeliveries.map(d => `${d.id} → ${name(d.location)}: ${d.units} units (ETA ${when(d.eta)}, ${deliveryCancelled(d, scenario, state.cancelled) ? "Cancelled" : d.status})`)
        : ["No scheduled deliveries from primary supplier in this scenario."],
    ),
  ];

  if (backupSuppliers.length) {
    for (const supName of backupSuppliers) {
      const quotesForSup = backupQuotes.filter(q => q.source === supName);
      const totalCap = quotesForSup.reduce((sum, q) => sum + q.capacity, 0);
      const recUnits = recoveryActions
        .filter(a => a.recovery_source === supName)
        .reduce((sum, a) => sum + a.recommended_quantity, 0);
      tier1Nodes.push(
        makeNode(
          `backup-${supName.replaceAll(/[^a-zA-Z0-9_-]/g, "_")}`,
          "Tier 1 · Backup Supplier",
          supName,
          `Capacity: ${totalCap} units${recUnits ? ` · Planned: ${recUnits}` : ""}`,
          recUnits ? "In recovery plan" : "Available quote",
          recUnits ? "recovered" : "neutral",
          quotesForSup.map(q => `${q.id} → ${q.destinations.map(name).join(", ")}: cap ${q.capacity}, ${money.format(q.costPerUnit)}/unit, ETA ${when(q.eta)}`),
        ),
      );
    }
  } else {
    tier1Nodes.push(
      makeNode(
        "backup-unavailable",
        "Tier 1 · Backup Supplier",
        "No backup supplier",
        "0 backup quotes in scenario",
        "Unavailable",
        "neutral",
        ["Backup supplier relationship is unavailable in the currently selected scenario."],
      ),
    );
  }

  // Tier 2: Warehouses / Depots
  const tier2Nodes = warehouses.length
    ? warehouses.map(wh => {
      const used = dispatchedUnits(state.dispatches, "source", wh.id);
      const avail = wh.stock - used;
      const whQuotes = warehouseQuotes.filter(q => q.source === wh.id);
      const recUnits = recoveryActions
        .filter(a => a.recovery_source === wh.id)
        .reduce((sum, a) => sum + a.recommended_quantity, 0);
      return makeNode(
        `wh-${wh.id}`,
        "Tier 2 · Warehouse",
        wh.name,
        `Reserve: ${avail} / ${wh.stock} units${recUnits ? ` · Planned: ${recUnits}` : ""}`,
        avail > 0 ? "Reserve available" : "Depleted",
        avail > 0 ? "covered" : "risk",
        [
          `Opening stock: ${wh.stock} units · Manual dispatched: ${used} units · Remaining: ${avail} units`,
          ...(whQuotes.length
            ? whQuotes.map(q => `Transfer route ${q.id} → ${q.destinations.map(name).join(", ")}: cap ${q.capacity}, ${money.format(q.costPerUnit)}/unit`)
            : ["Transfer routes: Unavailable in this scenario."]),
        ],
      );
    })
    : [
      makeNode(
        "wh-unavailable",
        "Tier 2 · Warehouse",
        "No warehouse / depot",
        "0 warehouse locations",
        "Unavailable",
        "neutral",
        ["No warehouse or depot is configured in the currently selected scenario."],
      ),
    ];

  // Tier 3: Retail Shops / Destinations
  const tier3Nodes = shops.length
    ? shops.map(shop => {
      const shopOrders = board.filter(o => o.location === shop.id);
      const shopRisks = shopOrders.filter(o => o.atRisk);
      const totalShort = shopRisks.reduce((sum, o) => sum + (o.units - o.available), 0);
      const incomingDeliveries = scenario.deliveries.filter(d => d.location === shop.id && !deliveryCancelled(d, scenario, state.cancelled));
      const incomingManual = state.dispatches.filter(d => d.location === shop.id);
      return makeNode(
        `shop-${shop.id}`,
        "Tier 3 · Retail Shop",
        shop.name,
        `Opening: ${shop.stock} units · Pickups: ${shopOrders.length}`,
        shopRisks.length ? `${shopRisks.length} shortage (${totalShort} short)` : "Covered",
        shopRisks.length ? "risk" : "covered",
        [
          `Opening stock: ${shop.stock} units`,
          `Active supplier arrivals: ${incomingDeliveries.length ? incomingDeliveries.map(d => `${d.id} (+${d.units} at ${when(d.eta)})`).join(", ") : "None"}`,
          `Manual warehouse transfers: ${incomingManual.length ? incomingManual.map(d => `${d.id} (+${d.units})`).join(", ") : "None"}`,
        ],
      );
    })
    : [
      makeNode(
        "shop-unavailable",
        "Tier 3 · Retail Shop",
        "No retail shops",
        "0 shops configured",
        "Unavailable",
        "neutral",
        ["No retail shops are configured in the currently selected scenario."],
      ),
    ];

  // Tier 4: Customer Pickup Orders
  const tier4Nodes = board.length
    ? board.map(order => makeNode(
      `order-${order.id}`,
      "Tier 4 · Customer Pickup",
      `${order.id} · ${name(order.location)}`,
      `Need ${order.units} · Avail ${order.available} · ${when(order.due)}`,
      order.atRisk ? `Short ${order.units - order.available}` : "Covered",
      order.atRisk ? "risk" : "covered",
      [
        `Destination shop: ${name(order.location)}`,
        `Required units: ${order.units} · Projected available at deadline: ${order.available}`,
        `Deadline: ${when(order.due)}`,
        order.atRisk ? `Status: At risk (${order.units - order.available} units short)` : "Status: Covered on time",
      ],
    ))
    : [
      makeNode(
        "order-unavailable",
        "Tier 4 · Customer Pickup",
        "No pickup orders",
        "0 orders scheduled",
        "Unavailable",
        "neutral",
        ["No customer pickup orders exist in the currently selected scenario."],
      ),
    ];

  const flowLinks = [
    ...scenario.deliveries.map(d => {
      const isCancelled = deliveryCancelled(d, scenario, state.cancelled);
      return `${d.supplier} → ${name(d.location)} (${d.id}: ${d.units} units · ${isCancelled ? "Cancelled" : d.status})`;
    }),
    ...(warehouseQuotes.length
      ? warehouseQuotes.map(q => `${name(q.source)} → ${q.destinations.map(name).join(" / ")} (${q.id}: cap ${q.capacity}, ${money.format(q.costPerUnit)}/unit)`)
      : ["Warehouse → Shop transfer route: Unavailable"]),
    ...(backupQuotes.length
      ? backupQuotes.map(q => `${q.source} → ${q.destinations.map(name).join(" / ")} (${q.id}: cap ${q.capacity}, ${money.format(q.costPerUnit)}/unit)`)
      : ["Backup Supplier → Shop route: Unavailable"]),
    ...board.map(o => `${name(o.location)} → ${o.id} (${o.units} units · ${o.atRisk ? `Short ${o.units - o.available}` : "Covered"})`),
  ];

  const selectedNode = state.selectedDiagramNode;
  const detailBox = el("div", "sc-detail-box",
    selectedNode
      ? el("div", "",
        el("strong", "", `${selectedNode.tierLabel}: ${selectedNode.title}`),
        el("p", "muted", `${selectedNode.metaText} · Status: ${selectedNode.statusLabel}`),
        listing(selectedNode.details.map(line => [el("span", "", line)]), ""),
      )
      : el("p", "muted", "Click any node in Tiers 1–4 above to inspect its stock, quantities, and relationships."),
  );
  detailBox.id = "sc-node-detail";

  const svgCols = [tier1Nodes, tier2Nodes, tier3Nodes, tier4Nodes];
  const colXs = [20, 210, 400, 590];
  const nodePos = [];
  svgCols.forEach((col, cIdx) => {
    col.forEach((n, rIdx) => {
      const m = n._meta || { title: n.id || "Node", tone: "neutral" };
      nodePos.push({ col: cIdx, x: colXs[cIdx], y: 20 + rIdx * 52, w: 145, h: 38, title: m.title, tone: m.tone, id: n.id });
    });
  });
  const posByCol = [0, 1, 2, 3].map(c => nodePos.filter(p => p.col === c));
  const svgLines = [];
  for (let c = 0; c < 3; c += 1) {
    for (const src of posByCol[c]) {
      for (const dst of posByCol[c + 1]) {
        const stroke = (src.tone === "risk" || dst.tone === "risk") ? "#ef4444" : (src.tone === "recovered" ? "#38bdf8" : "#10b981");
        const dash = (src.tone === "risk" || dst.tone === "risk") ? "5 4" : undefined;
        svgLines.push(svgEl("line", {
          x1: src.x + src.w, y1: src.y + src.h / 2,
          x2: dst.x, y2: dst.y + dst.h / 2,
          stroke, "stroke-width": 1.6, "stroke-opacity": 0.75,
          ...(dash ? { "stroke-dasharray": dash } : {}),
        }));
      }
    }
  }
  const svgHeight = Math.max(150, ...posByCol.map(col => col.length * 52 + 24));
  const svgNodeEls = nodePos.map(np => {
    const stroke = np.tone === "risk" ? "#ef4444" : (np.tone === "covered" ? "#10b981" : (np.tone === "recovered" ? "#38bdf8" : "#475569"));
    const label = np.title.length > 18 ? np.title.slice(0, 17) + "…" : np.title;
    return svgEl("g", {},
      svgEl("rect", { x: np.x, y: np.y, width: np.w, height: np.h, rx: 4, fill: "#111827", stroke, "stroke-width": 1.5 }),
      svgEl("text", { x: np.x + 8, y: np.y + 23, fill: "#e2e8f0", "font-size": 11, "font-family": "monospace" }, label),
    );
  });
  const networkSvg = svgEl("svg", { class: "sc-svg-graph", viewBox: `0 0 755 ${svgHeight}`, "aria-label": "Supply chain network topology graph" }, ...svgLines, ...svgNodeEls);

  return panel(
    "Multi-tier supply chain diagram",
    el("div", "recovery-notice",
      el("strong", "", "Simulated / challenge planning data — not live supply-chain tracking."),
      el("p", "", `Active scenario: ${scenario.name}${state.activeScenarioSource === "uploaded" ? " (User-uploaded Excel Scenario)" : " (Original Challenge Data)"}`),
    ),
    el("div", "sc-svg-wrap", networkSvg),
    el("div", "sc-tiers",
      el("div", "sc-tier-col", el("h3", "sc-tier-head", "Tier 1 · Suppliers"), ...tier1Nodes),
      el("div", "sc-tier-arrow", "→"),
      el("div", "sc-tier-col", el("h3", "sc-tier-head", "Tier 2 · Warehouse"), ...tier2Nodes),
      el("div", "sc-tier-arrow", "→"),
      el("div", "sc-tier-col", el("h3", "sc-tier-head", "Tier 3 · Shops"), ...tier3Nodes),
      el("div", "sc-tier-arrow", "→"),
      el("div", "sc-tier-col", el("h3", "sc-tier-head", "Tier 4 · Pickups"), ...tier4Nodes),
    ),
    detailBox,
    el("h3", "subpanel-title", "Tier relationships & quantities"),
    listing(flowLinks.map(f => [el("span", "", f)]), "No relationships in scenario."),
  );
}

function auditLogPanel({ state, refresh }) {
  const roleFilter = selector(
    "audit-role-filter",
    [
      { id: "", name: "All roles" },
      { id: "manager", name: "Manager" },
      { id: "purchasing", name: "Purchasing" },
      { id: "shop", name: "Shop staff" },
      { id: "warehouse", name: "Warehouse" },
    ],
    state.auditRoleFilter || "",
  );
  roleFilter.addEventListener("change", () => {
    state.auditRoleFilter = roleFilter.value;
    void loadAuditLog({ state, refresh });
  });

  const searchInput = el("input", "");
  searchInput.id = "audit-search-input";
  searchInput.type = "text";
  searchInput.value = state.auditSearch || "";
  searchInput.addEventListener("input", () => {
    state.auditSearch = searchInput.value;
  });

  const refreshBtn = button(state.auditLoading ? "Loading..." : "Refresh Audit Log", "secondary");
  refreshBtn.id = "audit-refresh-btn";
  refreshBtn.disabled = state.auditLoading;
  refreshBtn.addEventListener("click", () => {
    void loadAuditLog({ state, refresh });
  });

  const children = [
    el("div", "excel-upload-controls",
      field("Role filter", roleFilter),
      field("Search", searchInput),
      refreshBtn,
    ),
  ];

  if (state.auditError) {
    children.push(el("p", "recovery-error", state.auditError));
  }

  if (state.auditEntries?.length) {
    const timelineItems = state.auditEntries.slice(0, 5).map(entry =>
      el("div", "audit-tl-item",
        el("span", "code muted", entry.timestamp),
        badge(entry.actor_role, "neutral"),
        el("strong", "code", entry.action),
        el("span", "muted", entry.entity),
      ),
    );
    children.push(el("div", "audit-timeline", ...timelineItems));

    const rows = state.auditEntries.map(entry => el("tr", "",
      el("td", "code", entry.timestamp),
      el("td", "code", entry.demo_clock || "—"),
      el("td", "", badge(entry.actor_role, "neutral")),
      el("td", "code", entry.action),
      el("td", "code", entry.entity),
      el("td", "reason-cell", entry.details || entry.after_state || "—"),
    ));
    children.push(
      table(
        ["Timestamp", "Demo Clock", "Role", "Action", "Entity", "Details"],
        rows,
        "Audit log",
      ),
    );
  } else if (!state.auditLoading) {
    children.push(el("p", "empty", "No audit entries recorded yet (click Refresh Audit Log to query)."));
  }

  return panel("Audit log (Persisted)", ...children);
}

function visualCommandCenterPanel(context) {
  const { scenario, state, board, name } = context;
  const risks = board.filter(o => o.atRisk);
  const coveredCount = Math.max(0, board.length - risks.length);
  const ps = state.stockMonitor?.product_summary;
  const monitorLocs = state.stockMonitor?.locations || [];
  const rec = state.recovery;
  const recSummary = rec?.pickup_summary;
  const cmp = state.alternatives;
  const trackerDeliveries = state.deliveryTracker?.deliveries || [];

  const totalBudget = Number(scenario.budget || 0);
  const recoveryCost = rec ? Number(rec.total_recovery_cost || 0) : 0;
  const remainingBudget = rec ? Number(rec.remaining_budget || 0) : Math.max(0, totalBudget - dispatchSpend(state.dispatches));
  const totalShortage = ps ? Number(ps.total_shop_shortage ?? ps.first_shortage_units ?? 0) : risks.reduce((s, r) => s + Math.max(0, r.units - r.available), 0);
  const recoveredOrders = recSummary ? Number(recSummary.orders_newly_recovered || 0) : 0;

  // 1. Operational Overview
  const opOverview = panel("1 · Operational Overview",
    el("div", "viz-cards-2",
      svgDonutChart(
        [
          { label: "Covered", value: coveredCount, color: "#10b981" },
          { label: "At risk", value: risks.length, color: "#ef4444" },
        ],
        `${coveredCount}/${board.length}`,
        "PICKUPS",
      ),
      svgDonutChart(
        [
          { label: "Recovery cost", value: recoveryCost, display: money.format(recoveryCost), color: "#f59e0b" },
          { label: "Remaining budget", value: remainingBudget, display: money.format(remainingBudget), color: "#38bdf8" },
        ],
        totalBudget > 0 ? `${Math.round((recoveryCost / totalBudget) * 100)}%` : "0%",
        "BUDGET",
      ),
    ),
    el("div", "recovery-metrics",
      metricCard("Total orders", board.length, "cyan"),
      metricCard("Recovered orders", recoveredOrders, recoveredOrders > 0 ? "ok" : "neutral"),
      metricCard(state.cancelled ? "Inventory shortage" : "Shortage (if disrupted)", totalShortage, exposureTone(totalShortage > 0, state.cancelled, ps?.alarm_level)),
      metricCard("Budget remaining", money.format(remainingBudget), "ok"),
    ),
  );

  // 3. Inventory Analytics
  const shopOpening = ps ? Number(ps.shop_opening_stock || 0) : scenario.locations.filter(l => l.kind === "shop").reduce((s, l) => s + Number(l.stock || 0), 0);
  const whReserve = ps ? Number(ps.warehouse_stock || 0) : scenario.locations.filter(l => l.kind === "warehouse").reduce((s, l) => s + Number(l.stock || 0), 0);
  const totalReq = monitorLocs.filter(l => l.kind === "shop").reduce((s, l) => s + Number(l.required_units || 0), 0)
    || board.reduce((s, o) => s + Number(o.units || 0), 0);
  const invMax = Math.max(shopOpening, totalReq, whReserve, 1);

  const heatmapSource = monitorLocs.length
    ? monitorLocs.map(loc => ({
      name: loc.location_name,
      alarm: loc.alarm_level || "GREEN",
      tone: loc.alarm_level === "RED"
        ? "risk"
        : (loc.alarm_level === "AMBER"
          ? "warn"
          : (loc.kind === "shop" && loc.first_shortage_units > 0 && !state.cancelled ? "neutral" : "ok")),
      meta: loc.kind === "shop"
        ? `Stock ${loc.opening_stock} / Req ${loc.required_units} · ${shortageStatusLabel(loc.first_shortage_units, state.cancelled)}`
        : `Reserve ${loc.opening_stock} units`,
    }))
    : scenario.locations.map(loc => ({
      name: loc.name,
      alarm: "GREEN",
      tone: "ok",
      meta: `${loc.kind} · Opening ${loc.stock} units`,
    }));

  const invAnalytics = panel("3 · Inventory Analytics",
    el("div", "recovery-meta",
      el("span", "", `Product: ${ps?.product || scenario.product || "Item"}`),
      el("span", "", `Available shop + WH: ${shopOpening + whReserve} units`),
    ),
    el("div", "vcc-chart-list",
      el("div", "vcc-bar-row",
        el("div", "viz-head", el("span", "", "Shop opening stock"), el("strong", "", `${shopOpening} units`)),
        progressBar(shopOpening, invMax, "ok"),
      ),
      el("div", "vcc-bar-row",
        el("div", "viz-head", el("span", "", "Required pickup units"), el("strong", "", `${totalReq} units`)),
        progressBar(totalReq, invMax, totalReq > shopOpening ? (state.cancelled || ps?.alarm_level === "RED" ? "risk" : (ps?.alarm_level === "AMBER" ? "warn" : "cyan")) : "ok"),
      ),
      el("div", "vcc-bar-row",
        el("div", "viz-head", el("span", "", "Warehouse reserve"), el("strong", "", `${whReserve} units`)),
        progressBar(whReserve, invMax, "cyan"),
      ),
    ),
    el("div", "heatmap-grid",
      ...heatmapSource.map(h => el("div", `heatmap-cell tone-${h.tone}`,
        el("div", "heatmap-head", el("span", "", h.name), alarmBadge(h.alarm)),
        el("div", "heatmap-meta", h.meta),
      )),
    ),
  );

  // 4. Recovery Analytics
  const recChildren = [];
  if (recSummary) {
    recChildren.push(
      el("div", "vcc-chart-list",
        el("div", "vcc-bar-row",
          el("div", "viz-head", el("span", "", "Before recovery (baseline covered)"), el("strong", "", `${recSummary.orders_already_covered_before_recovery} / ${recSummary.total_orders}`)),
          progressBar(recSummary.orders_already_covered_before_recovery, recSummary.total_orders, recSummary.orders_already_covered_before_recovery < recSummary.total_orders ? "warn" : "ok"),
        ),
        el("div", "vcc-bar-row",
          el("div", "viz-head", el("span", "", "After recovery (post-plan covered)"), el("strong", "", `${recSummary.orders_fully_covered_after_recovery} / ${recSummary.total_orders}`)),
          progressBar(recSummary.orders_fully_covered_after_recovery, recSummary.total_orders, recSummary.orders_remaining_at_risk > 0 ? "warn" : "ok"),
        ),
      ),
    );
  } else {
    const genBtn = button("Generate Recovery Plan", "secondary");
    genBtn.id = "vcc-generate-recovery";
    genBtn.addEventListener("click", () => {
      void requestRecoveryPlan(context);
    });
    recChildren.push(el("div", "excel-confirm-bar", el("span", "muted", "No recovery plan generated yet."), genBtn));
  }
  if (cmp?.strategies?.length) {
    const maxStratCost = Math.max(cmp.available_budget || 0, ...cmp.strategies.map(s => s.total_recovery_cost || 0), 1);
    recChildren.push(
      el("div", "vcc-chart-list",
        ...cmp.strategies.map(st => el("div", "vcc-bar-row",
          el("div", "viz-head",
            el("span", "", st.label),
            el("strong", "", `${st.orders_fully_covered}/${st.total_orders} covered · ${st.orders_remaining_at_risk} risk · ${money.format(st.total_recovery_cost)}`),
          ),
          progressBar(st.total_recovery_cost, maxStratCost, st.strategy_id === cmp.recommended_strategy_id ? "ok" : "cyan"),
        )),
      ),
    );
  } else {
    const cmpBtn = button("Compare Alternatives", "secondary");
    cmpBtn.id = "vcc-compare-alternatives";
    cmpBtn.addEventListener("click", () => {
      void requestAlternativesComparison(context);
    });
    recChildren.push(el("div", "excel-confirm-bar", el("span", "muted", "Run alternatives comparison to chart all 4 strategies."), cmpBtn));
  }
  const recAnalytics = panel("4 · Recovery Analytics", ...recChildren);

  // 5. Logistics Analytics
  const deliveriesSrc = trackerDeliveries.length
    ? trackerDeliveries
    : scenario.deliveries.map(d => ({
      id: d.id,
      destination_name: name(d.location),
      status: deliveryCancelled(d, scenario, state.cancelled) ? "Cancelled" : (d.status || "Scheduled"),
      effective_eta: d.eta,
      delay_minutes: 0,
      progress_pct: deliveryCancelled(d, scenario, state.cancelled) ? 0 : 10,
      alert_tone: deliveryCancelled(d, scenario, state.cancelled) ? "risk" : "neutral",
    }));
  const stageCounts = new Map();
  for (const d of deliveriesSrc) {
    stageCounts.set(d.status, (stageCounts.get(d.status) || 0) + 1);
  }
  const logAnalytics = panel("5 · Logistics Analytics",
    el("div", "vcc-chart-list",
      ...[...stageCounts.entries()].map(([stage, count]) => el("div", "vcc-bar-row",
        el("div", "viz-head", el("span", "", `Stage: ${stage}`), el("strong", "", `${count} / ${deliveriesSrc.length}`)),
        progressBar(count, Math.max(deliveriesSrc.length, 1), stage === "Cancelled" || stage === "Delayed" ? "risk" : "cyan"),
      )),
    ),
    deliveriesSrc.length
      ? el("div", "audit-timeline",
        ...deliveriesSrc.map(d => el("div", "audit-tl-item",
          el("strong", "code", d.id),
          el("span", "", d.destination_name),
          badge(d.status, d.alert_tone || "neutral"),
          el("span", "code muted", `ETA ${when(d.effective_eta)} · +${d.delay_minutes || 0}m`),
        )),
      )
      : el("p", "empty", "No supplier deliveries in active scenario."),
  );

  // 6. Risk & Deadline Timeline
  const sortedOrders = [...board].sort((a, b) => String(a.due).localeCompare(String(b.due)));
  const alarmCounts = { RED: 0, AMBER: 0, GREEN: 0 };
  if (monitorLocs.length) {
    for (const loc of monitorLocs) {
      const lvl = loc.alarm_level || "GREEN";
      if (lvl in alarmCounts) alarmCounts[lvl] += 1;
    }
  } else {
    alarmCounts.RED = risks.length;
    alarmCounts.GREEN = Math.max(0, board.length - risks.length);
  }
  const alarmTotal = Math.max(alarmCounts.RED + alarmCounts.AMBER + alarmCounts.GREEN, 1);

  const riskTimeline = panel("6 · Risk & Deadline Timeline",
    el("div", "recovery-notice",
      el("strong", "", "Simulated / challenge planning data — not live monitoring."),
    ),
    el("div", "vcc-chart-list",
      el("div", "vcc-bar-row",
        el("div", "viz-head", el("span", "", "ALARM: RED"), el("strong", "", `${alarmCounts.RED}`)),
        progressBar(alarmCounts.RED, alarmTotal, "risk"),
      ),
      el("div", "vcc-bar-row",
        el("div", "viz-head", el("span", "", "ALARM: AMBER"), el("strong", "", `${alarmCounts.AMBER}`)),
        progressBar(alarmCounts.AMBER, alarmTotal, "warn"),
      ),
      el("div", "vcc-bar-row",
        el("div", "viz-head", el("span", "", "ALARM: GREEN"), el("strong", "", `${alarmCounts.GREEN}`)),
        progressBar(alarmCounts.GREEN, alarmTotal, "ok"),
      ),
    ),
    sortedOrders.length
      ? el("div", "audit-timeline",
        ...sortedOrders.map(o => el("div", "audit-tl-item",
          el("strong", "code", o.id),
          el("span", "", name(o.location)),
          el("span", "code", when(o.due)),
          el("span", "number", `${o.available}/${o.units} units`),
          pickupStatus(o),
        )),
      )
      : el("p", "empty", "No pickup deadlines in active scenario."),
  );

  // 2. Supply Chain Network (Interactive 3D Digital Twin + existing 2D diagram preserved)
  const map3dSection = createSupplyChain3DPanel(
    { ...context, dispatchedUnits, money, when, deliveryCancelled },
    { el, button, badge, panel },
  );
  const netSection = supplyChainDiagramPanel(context);

  return [
    el("div", "recovery-notice",
      el("strong", "", "Visual Command Center — Simulated / challenge planning data only (no live telemetry)."),
    ),
    map3dSection,
    el("div", "vcc-grid",
      opOverview,
      invAnalytics,
      recAnalytics,
      logAnalytics,
    ),
    netSection,
    riskTimeline,
  ];
}

function purchasingView(context) {
  const { scenario, state, shops, name, board, refresh } = context;
  const risks = board.filter(order => order.atRisk);
  const first = risks[0];
  const toggle = button(state.cancelled ? "Reset supplier status" : "Record supplier cancellation", "primary");
  toggle.id = "supplier-toggle";
  toggle.addEventListener("click", () => {
    const prevCancelled = state.cancelled;
    state.cancelled = !state.cancelled;
    state.recovery = null;
    state.recoveryError = "";
    state.alternatives = null;
    state.alternativesError = "";
    state.approvedDecision = null;
    state.staffDocuments = null;
    state.staffDocsError = "";
    refresh(state.cancelled ? "Supplier cancellation recorded." : "Original supplier schedule restored.", toggle.id);
    void persistState(
      state,
      { cancelled: state.cancelled },
      {
        action: "supplier_status_changed",
        entity: scenario.supplier,
        before: { cancelled: prevCancelled },
        after: { cancelled: state.cancelled },
        details: state.cancelled ? "Supplier cancellation recorded." : "Original supplier schedule restored.",
      },
    );
    void loadStockMonitor({ state, refresh });
    void syncDeliveryTracker({ state, refresh });
  });

  const generate = button(
    state.recoveryLoading ? "Generating recovery plan..." : "Generate Recovery Plan",
    "secondary",
  );
  generate.id = "generate-recovery";
  generate.disabled = state.recoveryLoading;
  generate.addEventListener("click", () => {
    void requestRecoveryPlan(context);
  });

  const compareBtn = button(
    state.alternativesLoading ? "Comparing..." : "Compare Alternatives",
    "secondary",
  );
  compareBtn.id = "compare-alternatives-btn";
  compareBtn.disabled = state.alternativesLoading;
  compareBtn.addEventListener("click", () => {
    void requestAlternativesComparison(context);
  });

  const sourceSwitch = scenarioSourceSwitcher(context);
  const controls = el("div", "heading-actions", ...(sourceSwitch ? [sourceSwitch] : []), toggle, generate, compareBtn);

  const brief = el("div", "brief", el("strong", "brief-count", String(risks.length) + " / " + board.length),
    el("div", "", el("strong", "", "pickups at risk"),
      el("p", "", first ? "First shortage · " + name(first.location) + " · " + first.id + " · " + when(first.due) +
        " · " + (first.units - first.available) + " units short" : (board.length ? "All scheduled pickups are covered." : "No pickups scheduled."))));
  brief.classList.toggle("has-risk", Boolean(first));
  brief.setAttribute("role", "status");

  const deliveries = scenario.deliveries.map(delivery => [
    el("div", "", el("strong", "code", delivery.id), el("small", "", name(delivery.location))),
    el("div", "ledger-end", badge(deliveryCancelled(delivery, scenario, state.cancelled) ? "Cancelled" : delivery.status,
      deliveryCancelled(delivery, scenario, state.cancelled) ? "risk" : "neutral"),
      el("small", "", delivery.units + " units · " + when(delivery.eta))),
  ]);
  const quotes = scenario.quotes.map(quote => [
    el("div", "", el("strong", "", name(quote.source)), el("small", "", quote.kind + " · " + quote.id),
      el("small", "", quote.destinations.map(name).join(" / "))),
    el("div", "ledger-end", el("strong", "", money.format(quote.costPerUnit) + " / unit"),
      el("small", "", quote.capacity + " total · " + when(quote.eta))),
  ]);

  const navItems = [
    {
      id: "overview",
      label: "Overview",
      icon: "◈",
      badgeText: `${risks.length}/${board.length}`,
      badgeTone: risks.length > 0 ? "risk" : "ok",
    },
    {
      id: "inventory",
      label: "Inventory",
      icon: "◫",
      badgeText: state.stockMonitor?.product_summary?.alarm_level || "",
      badgeTone: state.stockMonitor?.product_summary?.alarm_level === "RED"
        ? "risk"
        : (state.stockMonitor?.product_summary?.alarm_level === "AMBER" ? "warn" : "ok"),
    },
    {
      id: "logistics",
      label: "Logistics",
      icon: "⇶",
      badgeText: scenario.deliveries?.length ? String(scenario.deliveries.length) : "",
      badgeTone: state.cancelled ? "risk" : "neutral",
    },
    {
      id: "recovery",
      label: "Recovery",
      icon: "⚡",
      badgeText: state.recovery?.pickup_summary
        ? `${state.recovery.pickup_summary.orders_fully_covered_after_recovery}/${state.recovery.pickup_summary.total_orders}`
        : "",
      badgeTone: state.recovery?.pickup_summary?.orders_remaining_at_risk > 0 ? "warn" : "ok",
    },
    { id: "network", label: "Supply Network", icon: "☍", badgeText: "", badgeTone: "neutral" },
    { id: "operations", label: "Operations", icon: "☰", badgeText: "", badgeTone: "neutral" },
    {
      id: "data",
      label: "Data & Audit",
      icon: "⚙",
      badgeText: state.auditEntries?.length ? String(state.auditEntries.length) : "",
      badgeTone: "neutral",
    },
    {
      id: "visual",
      label: "Visual Command Center",
      icon: "◉",
      badgeText: "6",
      badgeTone: "neutral",
    },
  ];

  const activeNav = navItems.some(n => n.id === state.activeNav) ? state.activeNav : "overview";
  const sidebar = el("nav", "ct-sidebar",
    el("div", "ct-sidebar-title", "Control Tower"),
    ...navItems.map(item => {
      const btn = el("button", `ct-nav-btn${item.id === activeNav ? " is-active" : ""}`,
        el("span", "ct-nav-left",
          el("span", "ct-nav-icon", item.icon),
          el("span", "", item.label),
        ),
        ...(item.badgeText ? [el("span", `ct-nav-badge ${item.badgeTone}`, item.badgeText)] : []),
      );
      btn.type = "button";
      btn.id = `nav-${item.id}`;
      btn.addEventListener("click", () => {
        state.activeNav = item.id;
        refresh("", btn.id);
      });
      return btn;
    }),
  );

  const activeNavMeta = navItems.find(n => n.id === activeNav) ?? navItems[0];
  const ps = state.stockMonitor?.product_summary;
  const recSummary = state.recovery?.pickup_summary;
  const recoveredCount = recSummary ? recSummary.orders_newly_recovered : 0;
  const recoveryCost = state.recovery ? state.recovery.total_recovery_cost : 0;
  const remainingBudget = state.recovery ? state.recovery.remaining_budget : (scenario.budget - dispatchSpend(state.dispatches));
  const totalShortage = ps ? (ps.total_shop_shortage ?? ps.first_shortage_units ?? 0) : risks.reduce((s, r) => s + Math.max(0, r.units - r.available), 0);

  let mainSections = [];
  if (activeNav === "overview") {
    const quickNav = el("div", "heading-actions",
      ...navItems.filter(n => n.id !== "overview").map(n => {
        const qBtn = button(n.label, "secondary");
        qBtn.id = `quick-nav-${n.id}`;
        qBtn.addEventListener("click", () => {
          state.activeNav = n.id;
          refresh("", `nav-${n.id}`);
        });
        return qBtn;
      }),
    );
    const coveredCount = Math.max(0, board.length - risks.length);
    const totalBudget = Number(scenario.budget || 0);
    mainSections = [
      brief,
      el("div", "viz-cards-2",
        panel("Operational health & pickup coverage",
          svgDonutChart(
            [
              { label: "Covered", value: coveredCount, color: "#10b981" },
              { label: "At risk", value: risks.length, color: "#ef4444" },
            ],
            `${coveredCount}/${board.length}`,
            "COVERED",
          ),
          el("div", "recovery-meta",
            alarmBadge(ps?.alarm_level || "GREEN"),
            el("span", "", `Active role: ${state.currentRole || "manager"}`),
          ),
        ),
        panel("Recovery cost & budget utilization",
          svgDonutChart(
            [
              { label: "Recovery cost", value: recoveryCost, display: money.format(recoveryCost), color: "#f59e0b" },
              { label: "Remaining budget", value: Math.max(0, remainingBudget), display: money.format(remainingBudget), color: "#38bdf8" },
            ],
            totalBudget > 0 ? `${Math.round((recoveryCost / totalBudget) * 100)}%` : "0%",
            "BUDGET USED",
          ),
          el("div", "recovery-meta",
            el("span", "", `Total budget: ${money.format(totalBudget)}`),
            el("span", "", `Simulated data (${state.activeScenarioSource === "uploaded" ? "Excel" : "Challenge"})`),
          ),
        ),
      ),
      panel("Operational KPIs",
        el("div", "recovery-metrics stock-kpi-grid",
          metricCard("Total pickups", board.length),
          metricCard("At-risk pickups", risks.length, risks.length > 0 ? "risk" : "ok"),
          metricCard("Recovered pickups", recoveredCount, recoveredCount > 0 ? "cyan" : "neutral"),
          metricCard(state.cancelled ? "Inventory shortage" : "Shortage (if disrupted)", totalShortage, exposureTone(totalShortage > 0, state.cancelled, ps?.alarm_level)),
          metricCard("Recovery cost", money.format(recoveryCost), recoveryCost > 0 ? "warn" : "neutral"),
          metricCard("Remaining budget", money.format(remainingBudget), "ok"),
          metricCard("Earliest need-by", ps?.need_by ? when(ps.need_by) : (first ? when(first.due) : "None"), alarmIsElevated(ps?.alarm_level) ? (ps?.alarm_level === "RED" ? "risk" : "warn") : "ok"),
          metricCard("Demo Clock", state.demoClock || (scenario.start + "T09:00"), "cyan"),
        ),
        el("div", "recovery-meta",
          el("span", "", "Alarm: " + (ps?.alarm_level || "GREEN")),
          el("span", "", "Active role: " + (state.currentRole || "manager")),
          el("span", "", "Source: " + (state.activeScenarioSource === "uploaded" ? "User-uploaded Excel Scenario" : "Original Challenge Data")),
        ),
        el("div", "excel-confirm-bar", quickNav),
      ),
    ];
  } else if (activeNav === "inventory") {
    if (!state.demandForecast && !state.demandForecastLoading && !state.demandForecastAutoAttempted) {
      queueMicrotask(() => {
        if (!state.demandForecast && !state.demandForecastLoading && !state.demandForecastAutoAttempted) {
          void loadDemandForecast(context, { explicit: false });
        }
      });
    }
    mainSections = [
      stockMonitorPanel(context),
      shortageTimeline(scenario, shops, board),
      demandForecastPanel(context),
    ];
  } else if (activeNav === "logistics") {
    mainSections = [
      deliveryTrackerPanel(context),
      el("div", "columns",
        panel("Supplier deliveries", listing(deliveries, "No supplier deliveries.")),
        panel("Recovery quotes", el("p", "panel-note", money.format(scenario.budget) + " budget · " +
          money.format(dispatchSpend(state.dispatches)) + " dispatched"),
        listing(quotes, "No quotes available."))),
    ];
  } else if (activeNav === "recovery") {
    mainSections = [
      recoveryPanel(context),
      alternativesPanel(context),
    ];
  } else if (activeNav === "network") {
    mainSections = [
      supplyChainDiagramPanel(context),
    ];
  } else if (activeNav === "operations") {
    mainSections = [
      staffDocumentsPanel(context),
    ];
  } else if (activeNav === "data") {
    const dataSourceCtrl = scenarioSourceSwitcher(context);
    mainSections = [
      panel("Scenario & data controls",
        el("div", "recovery-metrics stock-kpi-grid",
          metricCard("Locations", (scenario.locations ?? []).length, "cyan"),
          metricCard("Pickups", board.length, "ok"),
          metricCard("Deliveries", (scenario.deliveries ?? []).length, state.cancelled ? "risk" : "cyan"),
          metricCard("Quotes", (scenario.quotes ?? []).length, "cyan"),
        ),
        el("div", "recovery-meta",
          el("span", "", "Active scenario: " + scenario.name),
          el("span", "", "Mode: " + (state.activeScenarioSource === "uploaded" ? "User-uploaded Excel Scenario" : "Original Challenge Data")),
          el("span", "", "Role: " + (state.currentRole || "manager")),
        ),
        ...(dataSourceCtrl ? [el("div", "excel-confirm-bar", dataSourceCtrl)] : []),
      ),
      workbookUploadPanel(context),
      auditLogPanel(context),
    ];
  } else if (activeNav === "visual") {
    mainSections = visualCommandCenterPanel(context);
  }

  return [
    el("div", "ct-shell",
      sidebar,
      el("div", "ct-main",
        heading(
          `Purchasing · ${activeNavMeta.label}`,
          `${scenario.supplier} · ${state.cancelled ? scenario.days + "-day dispatch pause" : "Dispatches scheduled"} · Role: ${state.currentRole || "manager"}`,
          controls,
        ),
        ...mainSections,
      ),
    ),
  ];
}

function shopView({ scenario, state, shops, board, name, refresh }) {
  const shop = shops.find(location => location.id === state.shop);
  if (!shop) return [heading("Shop pickup queue", "No shops in this scenario.")];

  const select = selector("shop-location", shops, shop.id);
  select.addEventListener("change", () => {
    state.shop = select.value;
    refresh("", select.id);
  });
  const orders = board.filter(order => order.location === shop.id);
  const risks = orders.filter(order => order.atRisk).length;
  const rows = orders.map(order => el("tr", "",
    el("td", "code", order.id), el("td", "", when(order.due)),
    el("td", "number", String(order.units)), el("td", "number", String(order.available)),
    el("td", "", pickupStatus(order)),
  ));
  const incoming = state.dispatches.filter(dispatch => dispatch.location === shop.id).map(dispatch => [
    el("div", "", el("strong", "code", dispatch.id), el("small", "", name(dispatch.source))),
    el("div", "ledger-end", el("strong", "", dispatch.units + " units"), el("small", "", "ETA " + when(dispatch.eta))),
  ]);
  return [
    heading("Shop pickup queue", shop.name + " · " + shop.stock + " units at opening", el("div", "inline-field", field("Shop", select))),
    panel("Pickup commitments", el("p", "panel-note", (orders.length - risks) + " covered · " + risks + " at risk"),
      rows.length ? table(["Order", "Pickup deadline", "Units needed", "Available at deadline", "Stock check"],
        rows, shop.name + " pickup commitments") : el("p", "empty", "No pickups for this shop.")),
    panel("Warehouse transfers", listing(incoming, "No manual transfers to this shop.")),
  ];
}

async function previewExcelUpload(context) {
  const { state, refresh } = context;
  if (state.excelLoading) return;
  if (!state.excelFile) {
    state.excelError = "Select an .xlsx file before previewing.";
    refresh(state.excelError, "excel-file");
    return;
  }
  state.excelLoading = true;
  state.excelError = "";
  refresh("Validating Excel file...");

  try {
    const formData = new FormData();
    formData.append("file", state.excelFile);
    const response = await fetch(excelPreviewEndpoint, {
      method: "POST",
      headers: authHeaders(state, false),
      body: formData,
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error(payload?.detail || `Excel preview failed with HTTP ${response.status}.`);
    }
    state.excelPreview = payload;
    state.excelError = "";
    state.excelLoading = false;
    refresh(
      payload.valid
        ? `Preview ready: ${payload.valid_row_count} valid rows from ${payload.filename}.`
        : `Validation found ${payload.error_count} issue(s) in ${payload.filename}.`,
      payload.valid ? "excel-confirm-btn" : "excel-file",
    );
  } catch (error) {
    state.excelLoading = false;
    state.excelError = error instanceof TypeError
      ? "Could not reach Excel upload backend at " + excelPreviewEndpoint + "."
      : error.message;
    refresh(state.excelError, "excel-file");
  }
}

async function confirmExcelUpload(context) {
  const { state, refresh } = context;
  if (state.excelLoading || !state.excelPreview?.valid) return;
  state.excelLoading = true;
  state.excelError = "";
  refresh("Importing validated Excel rows...");

  try {
    const response = await fetch(excelConfirmEndpoint, {
      method: "POST",
      headers: authHeaders(state),
      body: JSON.stringify({ rows: state.excelPreview.rows }),
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error(payload?.detail || `Excel import failed with HTTP ${response.status}.`);
    }
    state.importedDispatches = payload.dispatches;
    state.excelPreview = null;
    state.excelFile = null;
    state.excelError = "";
    state.excelLoading = false;
    refresh(
      `Imported ${payload.imported_count} dispatch record(s) (${payload.source_label}).`,
      "excel-file",
    );
  } catch (error) {
    state.excelLoading = false;
    state.excelError = error instanceof TypeError
      ? "Could not reach Excel import backend at " + excelConfirmEndpoint + "."
      : error.message;
    refresh(state.excelError, "excel-confirm-btn");
  }
}

function excelUploadPanel(context) {
  const { state, refresh } = context;
  const fileInput = el("input", "");
  fileInput.id = "excel-file";
  fileInput.type = "file";
  fileInput.accept = ".xlsx";
  fileInput.disabled = state.excelLoading;
  fileInput.addEventListener("change", () => {
    state.excelFile = fileInput.files?.[0] ?? null;
    state.excelError = "";
  });

  const previewBtn = button(state.excelLoading ? "Validating..." : "Preview Excel", "secondary");
  previewBtn.id = "excel-preview-btn";
  previewBtn.disabled = state.excelLoading;
  previewBtn.addEventListener("click", () => {
    void previewExcelUpload(context);
  });

  const controls = el("div", "excel-upload-controls", field("Excel file (.xlsx)", fileInput), previewBtn);
  const children = [
    el("p", "panel-note", "User-uploaded Excel data · Preview and validate before importing into Warehouse Dispatch."),
    controls,
  ];

  if (state.excelError) {
    children.push(el("p", "recovery-error", state.excelError));
  }

  const preview = state.excelPreview;
  if (preview) {
    children.push(
      el("div", "recovery-meta",
        el("span", "", "Source: " + preview.source_label),
        el("span", "", "File: " + preview.filename),
        el("span", "", "Valid rows: " + preview.valid_row_count + " / " + preview.total_rows),
        el("span", "", "Errors: " + preview.error_count),
      ),
    );

    if (preview.errors.length) {
      const errorItems = preview.errors.map(err => [
        el("span", "code", "Row " + err.row + " · " + err.field),
        el("span", "", err.message),
      ]);
      children.push(
        el("div", "excel-errors",
          el("strong", "", "Validation errors — fix the sheet before importing:"),
          listing(errorItems, ""),
        ),
      );
    }

    if (preview.rows.length) {
      const previewRows = preview.rows.map(row => el("tr", "",
        el("td", "code", row.dispatch_id),
        el("td", "", row.product || "—"),
        el("td", "", row.source),
        el("td", "", row.destination),
        el("td", "number", String(row.quantity)),
        el("td", "", row.dispatch_date || "—"),
        el("td", "", row.eta),
        el("td", "", row.status),
      ));
      children.push(
        table(
          ["Dispatch ID", "Item / Product", "Source", "Destination", "Qty", "Dispatch Date", "ETA", "Status"],
          previewRows,
          "Excel dispatch preview",
        ),
      );
    }

    const confirmBtn = button("Confirm import", "primary");
    confirmBtn.id = "excel-confirm-btn";
    confirmBtn.disabled = state.excelLoading || !preview.valid;
    confirmBtn.addEventListener("click", () => {
      void confirmExcelUpload(context);
    });

    const cancelBtn = button("Clear preview", "secondary");
    cancelBtn.id = "excel-clear-btn";
    cancelBtn.disabled = state.excelLoading;
    cancelBtn.addEventListener("click", () => {
      state.excelPreview = null;
      state.excelError = "";
      refresh("Excel preview cleared.", "excel-file");
    });

    children.push(el("div", "excel-confirm-bar", confirmBtn, cancelBtn));
  }

  return panel("Upload Excel dispatches (.xlsx)", ...children);
}

async function previewWorkbookUpload(context) {
  const { state, refresh } = context;
  if (state.workbookLoading) return;
  if (!state.workbookFile) {
    state.workbookError = "Select a 4-sheet .xlsx workbook before previewing.";
    refresh(state.workbookError, "workbook-file");
    return;
  }
  state.workbookLoading = true;
  state.workbookError = "";
  refresh("Validating 4-sheet Excel workbook...");

  try {
    const formData = new FormData();
    formData.append("file", state.workbookFile);
    const response = await fetch(workbookPreviewEndpoint, {
      method: "POST",
      headers: authHeaders(state, false),
      body: formData,
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error(payload?.detail || `Workbook preview failed with HTTP ${response.status}.`);
    }
    state.workbookPreview = payload;
    state.workbookError = "";
    state.workbookLoading = false;
    refresh(
      payload.valid
        ? `Workbook preview ready (${payload.filename}).`
        : `Workbook validation found ${payload.error_count} issue(s).`,
      payload.valid ? "workbook-confirm-btn" : "workbook-file",
    );
  } catch (error) {
    state.workbookLoading = false;
    state.workbookError = error instanceof TypeError
      ? "Could not reach workbook upload backend at " + workbookPreviewEndpoint + "."
      : error.message;
    refresh(state.workbookError, "workbook-file");
  }
}

async function confirmWorkbookUpload(context) {
  const { state, refresh } = context;
  if (state.workbookLoading || !state.workbookPreview?.valid) return;
  state.workbookLoading = true;
  state.workbookError = "";
  refresh("Importing validated 4-sheet workbook...");

  try {
    const response = await fetch(workbookConfirmEndpoint, {
      method: "POST",
      headers: authHeaders(state),
      body: JSON.stringify({
        stock: state.workbookPreview.stock,
        pickups: state.workbookPreview.pickups,
        deliveries: state.workbookPreview.deliveries,
        quotes: state.workbookPreview.quotes,
      }),
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error(payload?.detail || `Workbook import failed with HTTP ${response.status}.`);
    }
    state.importedWorkbook = payload;
    state.uploadedScenario = payload.scenario ?? null;
    state.workbookPreview = null;
    state.workbookFile = null;
    state.workbookError = "";
    state.workbookLoading = false;
    refresh(
      `Imported 4-sheet workbook (${payload.source_label}): ${payload.stock_count} locations, ${payload.pickup_count} pickups. Use the Data source selector to switch scenarios.`,
      "workbook-source-switch",
    );
  } catch (error) {
    state.workbookLoading = false;
    state.workbookError = error instanceof TypeError
      ? "Could not reach workbook import backend at " + workbookConfirmEndpoint + "."
      : error.message;
    refresh(state.workbookError, "workbook-confirm-btn");
  }
}

function workbookUploadPanel(context) {
  const { state, refresh } = context;
  const fileInput = el("input", "");
  fileInput.id = "workbook-file";
  fileInput.type = "file";
  fileInput.accept = ".xlsx";
  fileInput.disabled = state.workbookLoading;
  fileInput.addEventListener("change", () => {
    state.workbookFile = fileInput.files?.[0] ?? null;
    state.workbookError = "";
  });

  const previewBtn = button(state.workbookLoading ? "Validating..." : "Preview workbook", "secondary");
  previewBtn.id = "workbook-preview-btn";
  previewBtn.disabled = state.workbookLoading;
  previewBtn.addEventListener("click", () => {
    void previewWorkbookUpload(context);
  });

  const children = [
    el("p", "panel-note", "User-uploaded Excel workbook · Required sheets: Stock, Pickups, Deliveries, Quotes. Kept separate from challenge sample data."),
    el("div", "excel-upload-controls", field("Multi-sheet workbook (.xlsx)", fileInput), previewBtn),
  ];

  if (state.workbookError) {
    children.push(el("p", "recovery-error", state.workbookError));
  }

  const preview = state.workbookPreview;
  if (preview) {
    children.push(
      el("div", "recovery-meta",
        el("span", "", "Source: " + preview.source_label),
        el("span", "", "File: " + preview.filename),
        el("span", "", `Stock: ${preview.stock.length} · Pickups: ${preview.pickups.length} · Deliveries: ${preview.deliveries.length} · Quotes: ${preview.quotes.length}`),
        el("span", "", "Errors: " + preview.error_count),
      ),
    );

    if (preview.errors.length) {
      const errorItems = preview.errors.map(err => [
        el("span", "code", `${err.sheet} · Row ${err.row} · ${err.field}`),
        el("span", "", err.message),
      ]);
      children.push(
        el("div", "excel-errors",
          el("strong", "", "Workbook validation errors — fix the sheets before importing:"),
          listing(errorItems, ""),
        ),
      );
    }

    const confirmBtn = button("Confirm workbook import", "primary");
    confirmBtn.id = "workbook-confirm-btn";
    confirmBtn.disabled = state.workbookLoading || !preview.valid;
    confirmBtn.addEventListener("click", () => {
      void confirmWorkbookUpload(context);
    });

    const clearBtn = button("Clear workbook preview", "secondary");
    clearBtn.id = "workbook-clear-btn";
    clearBtn.disabled = state.workbookLoading;
    clearBtn.addEventListener("click", () => {
      state.workbookPreview = null;
      state.workbookError = "";
      refresh("Workbook preview cleared.", "workbook-file");
    });

    children.push(el("div", "excel-confirm-bar", confirmBtn, clearBtn));
  }

  if (state.importedWorkbook) {
    const wb = state.importedWorkbook;
    const wbSwitch = selector(
      "workbook-source-switch",
      [
        { id: "original", name: "Original Challenge Data" },
        { id: "uploaded", name: "User-uploaded Excel Scenario" },
      ],
      state.activeScenarioSource,
    );
    wbSwitch.addEventListener("change", () => {
      context.switchScenario(wbSwitch.value);
    });
    children.push(
      el("div", "recovery-notice",
        el("strong", "", `Imported ${wb.source_label} — separate from challenge sample data (data/pickups.json unchanged).`),
        el("p", "", `Locations: ${wb.stock_count} · Pickups: ${wb.pickup_count} (${wb.covered_count} covered, ${wb.at_risk_count} at risk) · Deliveries: ${wb.delivery_count} · Quotes: ${wb.quote_count}`),
      ),
      el("div", "excel-confirm-bar", field("Active scenario", wbSwitch)),
    );
  }

  return panel("Multi-sheet Excel workbook upload (Stock, Pickups, Deliveries, Quotes)", ...children);
}

function warehouseView(context) {
  const { scenario, state, warehouses, name, refresh, feedback } = context;
  const spend = dispatchSpend(state.dispatches);
  const stockRows = warehouses.map(warehouse => {
    const used = dispatchedUnits(state.dispatches, "source", warehouse.id);
    return el("tr", "", el("td", "", warehouse.name), el("td", "number", String(warehouse.stock)),
      el("td", "number", String(used)), el("td", "number available", String(warehouse.stock - used)));
  });

  const quotes = scenario.quotes.filter(quote => warehouses.some(warehouse => warehouse.id === quote.source) &&
    quote.destinations.length);
  const dispatch = quotes.length
    ? dispatchForm({ scenario, state, name, refresh, feedback }, quotes)
    : el("p", "empty", "No warehouse routes available.");
  const history = state.dispatches.map(item => el("tr", "", el("td", "code", item.id),
    el("td", "", name(item.source)), el("td", "", name(item.location)), el("td", "", when(item.eta)),
    el("td", "number", String(item.units)), el("td", "number", money.format(item.cost))));

  const importedRows = state.importedDispatches.map(item => el("tr", "",
    el("td", "code", item.dispatch_id),
    el("td", "", item.product || "—"),
    el("td", "", item.source),
    el("td", "", item.destination),
    el("td", "number", String(item.quantity)),
    el("td", "", item.dispatch_date || "—"),
    el("td", "", item.eta),
    el("td", "", badge(item.status, "neutral")),
    el("td", "", badge(item.source_label, "covered")),
  ));

  return [
    heading("Warehouse dispatch", scenario.product + " · " + money.format(scenario.budget - spend) + " budget remaining"),
    el("div", "columns warehouse-columns",
      panel("Warehouse stock", table(["Warehouse", "Opening", "Dispatched", "Available"], stockRows, "Warehouse stock")),
      panel("Manual dispatch", dispatch)),
    panel("Dispatch log", history.length
      ? table(["Transfer", "Warehouse", "Receiving shop", "ETA", "Units", "Cost"], history, "Dispatch log")
      : el("p", "empty", "No manual dispatches this shift.")),
    excelUploadPanel(context),
    panel("Imported Excel dispatches",
      el("p", "panel-note", "Source: User-uploaded Excel data · Kept separate from simulated/project sample data."),
      importedRows.length
        ? table(
          ["Dispatch ID", "Item / Product", "Source", "Destination", "Qty", "Dispatch Date", "ETA", "Status", "Data source"],
          importedRows,
          "Imported Excel dispatches",
        )
        : el("p", "empty", "No user-uploaded Excel dispatches imported yet.")),
    workbookUploadPanel(context),
  ];
}

function dispatchForm({ scenario, state, name, refresh, feedback }, quotes) {
  const quote = quotes.find(item => item.id === state.quote) ?? quotes[0];
  state.quote = quote.id;
  if (!quote.destinations.includes(state.destination)) state.destination = quote.destinations[0];
  const route = selector("route", quotes.map(item => ({ id: item.id, name: name(item.source) + " · " + item.id })), quote.id);
  const destination = selector("destination", quote.destinations.map(id => ({ id, name: name(id) })), state.destination);
  route.addEventListener("change", () => {
    state.quote = route.value;
    refresh("", route.id);
  });
  destination.addEventListener("change", () => { state.destination = destination.value; });

  const limit = dispatchLimit(scenario, state.dispatches, quote);
  const units = el("input", "");
  units.id = "dispatch-units";
  units.type = "number";
  units.min = "1";
  units.max = String(limit);
  units.step = "1";
  units.required = true;
  units.disabled = limit === 0;
  const submit = button("Record dispatch", "primary");
  submit.id = "dispatch-submit";
  submit.type = "submit";
  submit.disabled = limit === 0;

  const form = el("form", "dispatch-form", el("div", "form-fields", field("Route", route),
    field("Receiving shop", destination), field("Units", units)),
  el("p", "muted", "ETA " + when(quote.eta) + " · " + money.format(quote.costPerUnit) + " / unit · " +
    (limit ? "Up to " + limit + " units" : "No units available")), submit);
  form.addEventListener("submit", event => {
    event.preventDefault();
    try {
      const item = recordDispatch(scenario, state.dispatches, quote, destination.value, units.valueAsNumber);
      state.dispatches.push(item);
      void persistState(
        state,
        { manual_dispatches: state.dispatches },
        {
          action: "manual_dispatch_recorded",
          entity: item.id,
          after: { source: item.source, location: item.location, units: item.units },
          details: `${item.id}: ${item.units} units from ${item.source} to ${item.location}.`,
        },
      );
      refresh(item.id + " recorded · " + item.units + " units to " + name(item.location) + ".",
        dispatchLimit(scenario, state.dispatches, quote) ? units.id : route.id);
    } catch (error) {
      feedback.textContent = error.message;
    }
  });
  return form;
}

async function start() {
  const feedback = document.querySelector("#feedback");
  const workspace = document.querySelector("#workspace");
  const switcher = document.querySelector("#switch");
  try {
    const response = await fetch("./data/pickups.json", { cache: "no-store" });
    if (!response.ok) throw new Error("Could not read data/pickups.json.");
    const originalScenario = await response.json();
    const views = { purchasing: purchasingView, shop: shopView, warehouse: warehouseView };
    const state = {
      activeNav: "overview",
      cancelled: false,
      dispatches: [],
      shop: originalScenario.locations.find(l => l.kind === "shop")?.id,
      activeScenarioSource: "original",
      uploadedScenario: null,
      recovery: null,
      recoveryLoading: false,
      recoveryError: "",
      alternatives: null,
      alternativesLoading: false,
      alternativesError: "",
      selectedStrategyId: "",
      managerNote: "",
      approvalLoading: false,
      approvedDecision: null,
      decisionHistory: [],
      staffDocuments: null,
      staffDocsLoading: false,
      staffDocsError: "",
      receivingCounts: {},
      selectedDiagramNode: null,
      currentRole: "manager",
      auditEntries: [],
      auditLoading: false,
      auditError: "",
      auditRoleFilter: "",
      auditSearch: "",
      stockMonitor: null,
      stockMonitorLoading: false,
      stockMonitorError: "",
      stockDelayUpdates: {},
      demandForecast: null,
      demandForecastLoading: false,
      demandForecastError: "",
      demandForecastAutoAttempted: false,
      demandForecastHorizon: 7,
      demandForecastWarehouseFilter: "ALL",
      demandForecastModelFilter: "ALL",
      selectedForecastSeriesId: "",
      deliveryTracker: null,
      trackerLoading: false,
      trackerError: "",
      demoClock: originalScenario.start + "T09:00",
      deliveryUpdates: {},
      excelFile: null,
      excelPreview: null,
      excelLoading: false,
      excelError: "",
      importedDispatches: [],
      workbookFile: null,
      workbookPreview: null,
      workbookLoading: false,
      workbookError: "",
      importedWorkbook: null,
    };

    function getActiveContext() {
      const scenario = state.activeScenarioSource === "uploaded" && state.uploadedScenario
        ? state.uploadedScenario
        : originalScenario;
      const shops = scenario.locations.filter(location => location.kind === "shop");
      const warehouses = scenario.locations.filter(location => location.kind === "warehouse");
      const names = new Map(scenario.locations.map(location => [location.id, location.name]));
      const name = id => names.get(id) ?? id;
      if (!shops.some(s => s.id === state.shop)) state.shop = shops[0]?.id;
      return { scenario, shops, warehouses, name };
    }

    function updateHeaderMeta(scenario) {
      document.querySelector("#scenario").textContent = scenario.name + (
        state.activeScenarioSource === "uploaded" ? " (User-uploaded Excel Scenario)" : ""
      );
      document.querySelector("#product").textContent = scenario.product;
      const days = timelineDays(scenario, scenario.orders);
      document.querySelector("#date-range").textContent = days.length
        ? date.format(localDate(days[0])) + " – " + date.format(localDate(days.at(-1))) : "";
    }

    function refresh(message = "", focusId) {
      const { scenario, shops, warehouses, name } = getActiveContext();
      updateHeaderMeta(scenario);
      const board = pickupBoard(scenario, state.cancelled, state.dispatches);
      const view = views[switcher.value];
      workspace.replaceChildren(...view({
        scenario, state, shops, warehouses, name, board, refresh, feedback, switchScenario,
      }));
      feedback.textContent = message;
      if (focusId) document.getElementById(focusId)?.focus();
    }

    function switchScenario(source) {
      const prevSource = state.activeScenarioSource;
      state.activeScenarioSource = source === "uploaded" && state.uploadedScenario ? "uploaded" : "original";
      const { scenario } = getActiveContext();
      state.dispatches = [];
      state.recovery = null;
      state.recoveryError = "";
      state.alternatives = null;
      state.alternativesError = "";
      state.approvedDecision = null;
      state.staffDocuments = null;
      state.staffDocsError = "";
      state.receivingCounts = {};
      state.selectedDiagramNode = null;
      state.deliveryUpdates = {};
      state.stockDelayUpdates = {};
      state.demoClock = scenario.start + "T09:00";
      refresh(
        state.activeScenarioSource === "uploaded"
          ? "Switched active scenario to User-uploaded Excel Scenario."
          : "Switched active scenario back to Original Challenge Data.",
      );
      void persistState(
        state,
        {
          active_scenario_source: state.activeScenarioSource,
          manual_dispatches: [],
          demo_clock: state.demoClock,
        },
        {
          action: "scenario_switched",
          entity: scenario.name,
          before: { source: prevSource },
          after: { source: state.activeScenarioSource },
          details: `Switched active scenario from ${prevSource} to ${state.activeScenarioSource}.`,
        },
      );
      void loadStockMonitor({ state, refresh });
      void syncDeliveryTracker({ state, refresh });
    }

    // Add Role selector in toolbar dynamically without modifying index.html.
    const toolbar = document.querySelector(".toolbar");
    if (toolbar) {
      const roleSelect = selector(
        "role-switch",
        [
          { id: "manager", name: "Manager" },
          { id: "purchasing", name: "Purchasing" },
          { id: "shop", name: "Shop staff" },
          { id: "warehouse", name: "Warehouse" },
        ],
        state.currentRole,
      );
      roleSelect.addEventListener("change", () => {
        state.currentRole = roleSelect.value;
        refresh(`Active role switched to ${roleSelect.value}.`, roleSelect.id);
      });
      toolbar.append(el("div", "switcher", field("Role", roleSelect)));
    }

    // Hydrate persisted state from SQLite backend if available.
    try {
      const stResp = await fetch(stateEndpoint, { headers: authHeaders(state, false) });
      if (stResp.ok) {
        const persisted = await stResp.json();
        if (typeof persisted?.cancelled === "boolean") {
          state.cancelled = persisted.cancelled;
          if (persisted.uploaded_scenario) state.uploadedScenario = persisted.uploaded_scenario;
          if (persisted.imported_workbook) state.importedWorkbook = persisted.imported_workbook;
          if (persisted.active_scenario_source === "uploaded" && state.uploadedScenario) {
            state.activeScenarioSource = "uploaded";
          }
          if (Array.isArray(persisted.manual_dispatches)) state.dispatches = persisted.manual_dispatches;
          if (Array.isArray(persisted.imported_excel_dispatches)) state.importedDispatches = persisted.imported_excel_dispatches;
          if (Array.isArray(persisted.decision_history)) state.decisionHistory = persisted.decision_history;
          if (persisted.receiving_counts) state.receivingCounts = persisted.receiving_counts;
          if (persisted.demo_clock) state.demoClock = persisted.demo_clock;
        }
      }
    } catch {
      // Static-only mode without backend.
    }

    switcher.value = "purchasing";
    refresh();
    void loadStockMonitor({ state, refresh });
    void syncDeliveryTracker({ state, refresh });
    void loadAuditLog({ state, refresh });
    document.querySelector("#context").hidden = false;
    switcher.disabled = false;
    switcher.addEventListener("change", () => refresh());
  } catch (error) {
    feedback.textContent = "Pickup data did not load. Check data/pickups.json and serve this folder over HTTP.";
    feedback.classList.add("error");
    console.error(error);
  }
}

if (typeof document !== "undefined") start();
