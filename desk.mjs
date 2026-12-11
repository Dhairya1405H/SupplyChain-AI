import {
  deliveryCancelled, pickupBoard, timelineDays, dispatchedUnits, dispatchSpend, dispatchLimit, recordDispatch,
} from "./operations.mjs";

export { deliveryCancelled, pickupBoard };

const recoveryEndpoint = "http://127.0.0.1:8010/api/recovery/plan";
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

function metricCard(label, value) {
  return el("div", "metric-card", el("span", "metric-label", label), el("strong", "metric-value number", String(value)));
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
    children.push(
      el("div", "recovery-notice",
        el("strong", "", "Recommendation only — no purchase or transfer has been executed."),
        el("p", "", "Quote capacities, costs, and ETAs come from challenge planning data, not verified live supplier availability."),
      ),
      el("div", "recovery-meta",
        el("span", "", "Solver: " + plan.solver_status),
        el("span", "", "Scenario: " + plan.scenario_name),
        el("span", "", "Disruption: " + (plan.supplier_disruption ? "Active" : "Inactive")),
      ),
      el("div", "recovery-metrics",
        metricCard("Total orders", summary.total_orders),
        metricCard("Already covered", summary.orders_already_covered_before_recovery),
        metricCard("Newly recovered", summary.orders_newly_recovered),
        metricCard("Covered after recovery", summary.orders_fully_covered_after_recovery),
        metricCard("Remaining at risk", summary.orders_remaining_at_risk),
        metricCard("Units recovered", summary.total_pickup_units_recovered),
        metricCard("Available budget", money.format(plan.available_budget)),
        metricCard("Recovery cost", money.format(plan.total_recovery_cost)),
        metricCard("Remaining budget", money.format(plan.remaining_budget)),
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

async function requestRecoveryPlan(context) {
  const { state, refresh } = context;
  if (state.recoveryLoading) return;
  state.recoveryLoading = true;
  state.recoveryError = "";
  refresh("Generating recovery plan...");

  try {
    const response = await fetch(recoveryEndpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ supplier_disruption: state.cancelled }),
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

function purchasingView(context) {
  const { scenario, state, shops, name, board, refresh } = context;
  const risks = board.filter(order => order.atRisk);
  const first = risks[0];
  const toggle = button(state.cancelled ? "Reset supplier status" : "Record supplier cancellation", "primary");
  toggle.id = "supplier-toggle";
  toggle.addEventListener("click", () => {
    state.cancelled = !state.cancelled;
    state.recovery = null;
    state.recoveryError = "";
    refresh(state.cancelled ? "Supplier cancellation recorded." : "Original supplier schedule restored.", toggle.id);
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

  const controls = el("div", "heading-actions", toggle, generate);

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

  return [
    heading("Purchasing", scenario.supplier + (state.cancelled ? " · " + scenario.days + "-day dispatch pause" : " · Dispatches scheduled"), controls),
    brief,
    shortageTimeline(scenario, shops, board),
    recoveryPanel(context),
    el("div", "columns",
      panel("Supplier deliveries", listing(deliveries, "No supplier deliveries.")),
      panel("Recovery quotes", el("p", "panel-note", money.format(scenario.budget) + " budget · " +
        money.format(dispatchSpend(state.dispatches)) + " dispatched"),
      listing(quotes, "No quotes available."))),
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

function warehouseView({ scenario, state, warehouses, name, refresh, feedback }) {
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

  return [
    heading("Warehouse dispatch", scenario.product + " · " + money.format(scenario.budget - spend) + " budget remaining"),
    el("div", "columns warehouse-columns",
      panel("Warehouse stock", table(["Warehouse", "Opening", "Dispatched", "Available"], stockRows, "Warehouse stock")),
      panel("Manual dispatch", dispatch)),
    panel("Dispatch log", history.length
      ? table(["Transfer", "Warehouse", "Receiving shop", "ETA", "Units", "Cost"], history, "Dispatch log")
      : el("p", "empty", "No manual dispatches this shift.")),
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
    const scenario = await response.json();
    const shops = scenario.locations.filter(location => location.kind === "shop");
    const warehouses = scenario.locations.filter(location => location.kind === "warehouse");
    const names = new Map(scenario.locations.map(location => [location.id, location.name]));
    const name = id => names.get(id) ?? id;
    const state = {
      cancelled: false,
      dispatches: [],
      shop: shops[0]?.id,
      recovery: null,
      recoveryLoading: false,
      recoveryError: "",
    };
    const views = { purchasing: purchasingView, shop: shopView, warehouse: warehouseView };

    document.querySelector("#scenario").textContent = scenario.name;
    document.querySelector("#product").textContent = scenario.product;
    const days = timelineDays(scenario, scenario.orders);
    document.querySelector("#date-range").textContent = days.length
      ? date.format(localDate(days[0])) + " – " + date.format(localDate(days.at(-1))) : "";

    function refresh(message = "", focusId) {
      const board = pickupBoard(scenario, state.cancelled, state.dispatches);
      const view = views[switcher.value];
      workspace.replaceChildren(...view({ scenario, state, shops, warehouses, name, board, refresh, feedback }));
      feedback.textContent = message;
      if (focusId) document.getElementById(focusId)?.focus();
    }

    switcher.value = "purchasing";
    refresh();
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
