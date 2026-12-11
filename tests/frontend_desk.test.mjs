import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { pathToFileURL } from "node:url";

const rootDir = path.resolve(import.meta.dirname, "..");
const pickupsScenario = JSON.parse(
  fs.readFileSync(path.join(rootDir, "data", "pickups.json"), "utf8"),
);
const deskUrl = pathToFileURL(path.join(rootDir, "desk.mjs")).href;

function createMockDom() {
  const byId = new Map();

  class MockElement {
    constructor(tag) {
      this.tagName = tag.toUpperCase();
      this.children = [];
      this.listeners = new Map();
      this.attributes = new Map();
      this.className = "";
      this._id = "";
      this._text = "";
      this.value = "";
      this.valueAsNumber = NaN;
      this.disabled = false;
      this.hidden = false;
      this.focused = false;
      this.classList = {
        add: (...names) => {
          const set = new Set(this.className.split(/\s+/).filter(Boolean));
          for (const n of names) set.add(n);
          this.className = [...set].join(" ");
        },
        toggle: (name, force) => {
          const set = new Set(this.className.split(/\s+/).filter(Boolean));
          const shouldAdd = force === undefined ? !set.has(name) : Boolean(force);
          if (shouldAdd) set.add(name);
          else set.delete(name);
          this.className = [...set].join(" ");
        },
        contains: (name) => this.className.split(/\s+/).filter(Boolean).includes(name),
      };
    }

    set id(val) {
      if (this._id && byId.get(this._id) === this) byId.delete(this._id);
      this._id = val;
      if (val) byId.set(val, this);
    }

    get id() {
      return this._id;
    }

    set textContent(val) {
      this._text = String(val ?? "");
      this.children = [];
    }

    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children
        .map((c) => (typeof c === "string" ? c : c.textContent))
        .join("");
    }

    append(...items) {
      for (const item of items) {
        this.children.push(typeof item === "string" ? item : item);
      }
    }

    replaceChildren(...items) {
      this.children = [];
      this.append(...items);
    }

    setAttribute(k, v) {
      this.attributes.set(k, String(v));
    }

    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(fn);
    }

    focus() {
      this.focused = true;
    }

    dispatch(type, extra = {}) {
      const event = { type, preventDefault() {}, ...extra };
      for (const fn of this.listeners.get(type) ?? []) {
        fn(event);
      }
    }
  }

  function findAll(root, predicate, acc = []) {
    if (predicate(root)) acc.push(root);
    for (const child of root.children) {
      if (child instanceof MockElement) findAll(child, predicate, acc);
    }
    return acc;
  }

  const root = new MockElement("body");
  const toolbar = new MockElement("div");
  toolbar.className = "toolbar";
  root.append(toolbar);
  for (const id of ["feedback", "workspace", "switch", "scenario", "product", "date-range", "context"]) {
    const el = new MockElement(id === "switch" ? "select" : "div");
    el.id = id;
    root.append(el);
  }

  const document = {
    createElement: (tag) => new MockElement(tag),
    getElementById: (id) => byId.get(id) ?? null,
    querySelector: (sel) => {
      if (sel.startsWith("#")) return byId.get(sel.slice(1)) ?? null;
      if (sel === ".toolbar") return toolbar;
      return null;
    },
    findAll: (predicate) => findAll(root, predicate),
  };

  return { document, byId };
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 15));

let caseCounter = 0;
async function mountDesk(fetchImpl) {
  const { document, byId } = createMockDom();
  globalThis.document = document;
  globalThis.fetch = fetchImpl;
  caseCounter += 1;
  await import(`${deskUrl}?case=${caseCounter}`);
  await flush();
  return { document, byId };
}

function sampleRecoveryResponse(overrides = {}) {
  return {
    solver_status: "optimal",
    supplier_disruption: true,
    scenario_name: "Seven Days Without a Supplier",
    optimization_objective: "Lexicographic",
    available_budget: 1200,
    total_recovery_cost: 720,
    remaining_budget: 480,
    data_disclaimer: "Recommendation only",
    pickup_summary: {
      total_orders: 6,
      orders_already_covered_before_recovery: 3,
      orders_newly_recovered: 3,
      orders_fully_covered_after_recovery: 6,
      orders_remaining_at_risk: 0,
      total_pickup_units_recovered: 26,
    },
    recovery_actions: [
      {
        quote_id: "Q-17",
        quote_kind: "warehouse transfer",
        recovery_source: "depot",
        recovery_source_name: "Indore warehouse",
        destination_shop: "rau",
        destination_shop_name: "Rau shop",
        recommended_quantity: 4,
        expected_arrival: "2027-03-26T10:00",
        cost_per_unit: 20,
        total_action_cost: 80,
        orders_supported: ["PU-216", "PU-218"],
        explanation: "Allocate 4 units via Q-17.",
      },
    ],
    order_statuses: [
      {
        order_id: "PU-214",
        destination: "rau",
        units: 8,
        due: "2027-03-25T17:00",
        baseline_available: 10,
        baseline_at_risk: false,
        post_recovery_available: 10,
        post_recovery_at_risk: false,
        remaining_shortage: 0,
        status: "already_covered",
      },
      {
        order_id: "PU-216",
        destination: "rau",
        units: 8,
        due: "2027-03-26T12:00",
        baseline_available: 2,
        baseline_at_risk: true,
        post_recovery_available: 18,
        post_recovery_at_risk: false,
        remaining_shortage: 0,
        status: "newly_recovered",
      },
    ],
    unrecovered_orders: [],
    ...overrides,
  };
}

test("1 & 3: Generate Recovery Plan sends POST request and renders response", async () => {
  const calls = [];
  const { byId } = await mountDesk(async (url, init) => {
    calls.push({ url, init });
    if (url === "./data/pickups.json") {
      return { ok: true, json: async () => pickupsScenario };
    }
    return { ok: true, status: 200, json: async () => sampleRecoveryResponse() };
  });

  byId.get("supplier-toggle").dispatch("click");
  byId.get("generate-recovery").dispatch("click");
  await flush();

  const postCall = calls.find((c) => c.url === "http://127.0.0.1:8010/api/recovery/plan");
  assert.ok(postCall);
  assert.equal(postCall.init.method, "POST");
  assert.deepEqual(JSON.parse(postCall.init.body), { supplier_disruption: true });

  const text = byId.get("workspace").textContent;
  assert.match(text, /Recommendation only — no purchase or transfer has been executed\./);
  assert.match(text, /Solver: optimal/);
  assert.match(text, /Q-17/);
  assert.match(text, /Newly recovered/);
  assert.equal(byId.get("generate-recovery").disabled, false);
});

test("2: Duplicate clicks while request is pending do not send duplicate fetch", async () => {
  let resolveRecovery;
  let postCount = 0;
  const { byId } = await mountDesk(async (url) => {
    if (url === "./data/pickups.json") {
      return { ok: true, json: async () => pickupsScenario };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/stock-monitor")) {
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/deliveries/tracker")) {
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/state") || url.startsWith("http://127.0.0.1:8010/api/audit-log")) {
      return { ok: true, status: 200, json: async () => ({}) };
    }
    postCount += 1;
    return new Promise((resolve) => {
      resolveRecovery = resolve;
    });
  });

  byId.get("generate-recovery").dispatch("click");
  // Button is now disabled and state.recoveryLoading is true.
  assert.equal(byId.get("generate-recovery").disabled, true);
  byId.get("generate-recovery").dispatch("click");
  assert.equal(postCount, 1);

  resolveRecovery({ ok: true, status: 200, json: async () => sampleRecoveryResponse({ supplier_disruption: false }) });
  await flush();
  assert.equal(byId.get("generate-recovery").disabled, false);
});

test("4: Network failure and non-200 HTTP responses display error safely", async () => {
  const { byId } = await mountDesk(async (url) => {
    if (url === "./data/pickups.json") {
      return { ok: true, json: async () => pickupsScenario };
    }
    throw new TypeError("Failed to fetch");
  });

  byId.get("generate-recovery").dispatch("click");
  await flush();
  assert.match(byId.get("workspace").textContent, /Could not reach recovery backend/);
  assert.equal(byId.get("generate-recovery").disabled, false);

  const { byId: byIdHttp } = await mountDesk(async (url) => {
    if (url === "./data/pickups.json") {
      return { ok: true, json: async () => pickupsScenario };
    }
    return {
      ok: false,
      status: 400,
      json: async () => ({ detail: "Invalid scenario data." }),
    };
  });

  byIdHttp.get("generate-recovery").dispatch("click");
  await flush();
  assert.match(byIdHttp.get("workspace").textContent, /Invalid scenario data\./);
});

test("5: Resetting supplier status clears stale recovery plan and errors", async () => {
  const { byId } = await mountDesk(async (url) => {
    if (url === "./data/pickups.json") {
      return { ok: true, json: async () => pickupsScenario };
    }
    return { ok: true, status: 200, json: async () => sampleRecoveryResponse() };
  });

  byId.get("supplier-toggle").dispatch("click");
  byId.get("generate-recovery").dispatch("click");
  await flush();
  assert.match(byId.get("workspace").textContent, /Q-17/);

  byId.get("supplier-toggle").dispatch("click");
  const text = byId.get("workspace").textContent;
  assert.doesNotMatch(text, /Solver: optimal/);
  assert.match(text, /Click "Generate Recovery Plan"/);
});

test("6: Empty recovery plans and unrecovered orders render cleanly", async () => {
  const emptyPlan = sampleRecoveryResponse({
    total_recovery_cost: 0,
    remaining_budget: 0,
    available_budget: 0,
    recovery_actions: [],
    pickup_summary: {
      total_orders: 6,
      orders_already_covered_before_recovery: 3,
      orders_newly_recovered: 0,
      orders_fully_covered_after_recovery: 3,
      orders_remaining_at_risk: 3,
      total_pickup_units_recovered: 0,
    },
    unrecovered_orders: [
      {
        order_id: "PU-216",
        destination: "rau",
        destination_name: "Rau shop",
        required_units: 8,
        available_units: 2,
        remaining_shortage: 6,
        pickup_deadline: "2027-03-26T12:00",
        reason: "Cannot cover order: budget is insufficient.",
      },
    ],
  });

  const { byId } = await mountDesk(async (url) => {
    if (url === "./data/pickups.json") {
      return { ok: true, json: async () => pickupsScenario };
    }
    return { ok: true, status: 200, json: async () => emptyPlan };
  });

  byId.get("supplier-toggle").dispatch("click");
  byId.get("generate-recovery").dispatch("click");
  await flush();

  const text = byId.get("workspace").textContent;
  assert.match(text, /No recovery actions needed or recommended\./);
  assert.match(text, /Unrecovered orders/);
  assert.match(text, /budget is insufficient/);
});

test("7: Existing workflows remain unaffected (timeline, shop queue, manual dispatch)", async () => {
  const { document, byId } = await mountDesk(async (url) => {
    if (url === "./data/pickups.json") {
      return { ok: true, json: async () => pickupsScenario };
    }
    return { ok: true, status: 200, json: async () => sampleRecoveryResponse() };
  });

  // Purchasing timeline shows 0 / 6 initially, then 3 / 6 after cancellation.
  assert.match(byId.get("workspace").textContent, /0 \/ 6/);
  byId.get("supplier-toggle").dispatch("click");
  assert.match(byId.get("workspace").textContent, /3 \/ 6/);

  // Switch to Warehouse and record a manual dispatch of 6 units to Rau.
  byId.get("switch").value = "warehouse";
  byId.get("switch").dispatch("change");
  byId.get("destination").value = "rau";
  byId.get("dispatch-units").valueAsNumber = 6;
  const forms = document.findAll((el) => el.tagName === "FORM");
  assert.equal(forms.length, 1);
  forms[0].dispatch("submit");
  assert.match(byId.get("feedback").textContent, /TX-001 recorded · 6 units to Rau shop/);

  // Switch to Shop staff and verify Rau queue reflects the manual transfer.
  byId.get("switch").value = "shop";
  byId.get("switch").dispatch("change");
  const shopText = byId.get("workspace").textContent;
  assert.match(shopText, /Rau shop/);
  assert.match(shopText, /TX-001/);
  assert.match(shopText, /2 covered · 1 at risk/);
});

test("8: Warehouse Excel upload validates, previews, and confirms separately from manual dispatches", async () => {
  const { byId } = await mountDesk(async (url) => {
    if (url === "./data/pickups.json") {
      return { ok: true, json: async () => pickupsScenario };
    }
    if (url === "http://127.0.0.1:8010/api/warehouse/excel/preview") {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          filename: "shift.xlsx",
          sheet_name: "Dispatches",
          source_label: "User-uploaded Excel data",
          valid: true,
          total_rows: 1,
          valid_row_count: 1,
          error_count: 0,
          errors: [],
          rows: [
            {
              row_number: 2,
              dispatch_id: "XL-501",
              product: "USB-C cable · 1 m",
              source: "Indore warehouse",
              destination: "Rau shop",
              quantity: 5,
              dispatch_date: "2027-03-26",
              eta: "2027-03-26T10:00",
              status: "scheduled",
              source_label: "User-uploaded Excel data",
            },
          ],
        }),
      };
    }
    if (url === "http://127.0.0.1:8010/api/warehouse/excel/confirm") {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          source_label: "User-uploaded Excel data",
          imported_count: 1,
          dispatches: [
            {
              row_number: 2,
              dispatch_id: "XL-501",
              product: "USB-C cable · 1 m",
              source: "Indore warehouse",
              destination: "Rau shop",
              quantity: 5,
              dispatch_date: "2027-03-26",
              eta: "2027-03-26T10:00",
              status: "scheduled",
              source_label: "User-uploaded Excel data",
            },
          ],
        }),
      };
    }
    return { ok: true, status: 200, json: async () => sampleRecoveryResponse() };
  });

  byId.get("switch").value = "warehouse";
  byId.get("switch").dispatch("change");

  const fileInput = byId.get("excel-file");
  fileInput.files = [new Blob(["dummy"], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" })];
  fileInput.dispatch("change");

  byId.get("excel-preview-btn").dispatch("click");
  await flush();

  const previewText = byId.get("workspace").textContent;
  assert.match(previewText, /User-uploaded Excel data/);
  assert.match(previewText, /XL-501/);
  assert.equal(byId.get("excel-confirm-btn").disabled, false);

  byId.get("excel-confirm-btn").dispatch("click");
  await flush();

  const afterImportText = byId.get("workspace").textContent;
  assert.match(afterImportText, /Imported Excel dispatches/);
  assert.match(afterImportText, /XL-501/);
  assert.match(afterImportText, /No manual dispatches this shift\./);
});

test("9: Stock Monitor & Need-by renders product stock, risk status, and disclaimer", async () => {
  const { byId } = await mountDesk(async (url) => {
    if (url === "./data/pickups.json") {
      return { ok: true, json: async () => pickupsScenario };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/stock-monitor")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          scenario_name: "Seven Days Without a Supplier",
          supplier: "Central Cable Supply",
          cancelled: false,
          data_disclaimer: "Simulated / challenge planning data from data/pickups.json — not live supplier or inventory confirmation.",
          product_summary: {
            product: "USB-C cable · 1 m",
            shop_opening_stock: 20,
            warehouse_stock: 12,
            total_network_stock: 32,
            total_required_units: 44,
            scheduled_delivery_units: 36,
            at_risk: true,
            need_by: "2027-03-26T12:00",
            need_by_order_id: "PU-216",
            need_by_location: "Rau shop",
            first_shortage_units: 6,
            dependent_pickups: ["PU-214", "PU-215", "PU-216", "PU-217", "PU-218", "PU-219"],
            reason: "Earliest shortage occurs at Rau shop on 2027-03-26T12:00 (PU-216, 6 units short) if supplier deliveries (36 units) are removed.",
          },
          locations: [
            {
              location_id: "rau",
              location_name: "Rau shop",
              kind: "shop",
              opening_stock: 10,
              required_units: 26,
              scheduled_delivery_units: 24,
              current_at_risk_count: 0,
              disrupted_at_risk_count: 2,
              at_risk: true,
              need_by: "2027-03-26T12:00",
              need_by_order_id: "PU-216",
              first_shortage_units: 6,
              dependent_pickups: ["PU-214", "PU-216", "PU-218"],
              reason: "At risk if scheduled supplier deliveries (24 units) are removed.",
            },
          ],
        }),
      };
    }
    return { ok: true, status: 200, json: async () => sampleRecoveryResponse() };
  });

  assert.doesNotMatch(byId.get("workspace").textContent, /Stock monitor & need-by/);
  byId.get("nav-inventory").dispatch("click");
  const text = byId.get("workspace").textContent;
  assert.match(text, /Stock monitor & need-by/);
  assert.match(text, /Simulated monitoring — not real-time\. Challenge planning data only\./);
  assert.match(text, /ALARM: GREEN/);
  assert.match(text, /At risk if disrupted/);
  assert.match(text, /PU-216/);
  assert.match(text, /Rau shop/);
  assert.match(text, /If disrupted: 6 short/);
  assert.match(text, /Shop short \(if disrupted\)/);
  assert.doesNotMatch(byId.get("workspace").findAll?.((el) => el.className?.includes("heatmap-cell"))[0]?.className ?? "", /tone-warn/);
});

test("10: Delivery Tracker with Demo Clock and manual delay updates", async () => {
  const trackerBodies = [];
  const { byId } = await mountDesk(async (url, init) => {
    if (url === "./data/pickups.json") {
      return { ok: true, json: async () => pickupsScenario };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/stock-monitor")) {
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url === "http://127.0.0.1:8010/api/deliveries/tracker") {
      const body = JSON.parse(init.body);
      trackerBodies.push(body);
      const po461Update = body.updates?.["PO-461"] ?? {};
      const status = body.cancelled ? "Cancelled" : (po461Update.status || "Scheduled");
      const progress = status === "Cancelled" ? 0 : status === "Delayed" ? 40 : 10;
      return {
        ok: true,
        status: 200,
        json: async () => ({
          scenario_name: "Seven Days Without a Supplier",
          supplier: "Central Cable Supply",
          cancelled: body.cancelled,
          demo_clock: body.demo_clock || "2027-03-25T09:00",
          disclaimer: "Simulated delivery tracking — no live GPS",
          allowed_stages: ["Scheduled", "Dispatched", "In Transit", "Arriving", "Delivered", "Delayed", "Cancelled"],
          deliveries: [
            {
              id: "PO-461",
              source: "Central Cable Supply",
              destination: "rau",
              destination_name: "Rau shop",
              quantity: 24,
              dispatch: "2027-03-25T08:00",
              scheduled_eta: "2027-03-25T11:00",
              effective_eta: "2027-03-25T12:00",
              delay_minutes: po461Update.delay_minutes ?? 0,
              status,
              cancelled_by_supplier: body.cancelled,
              progress_pct: progress,
              alert_message: body.cancelled ? "Supplier delivery cancelled." : "On schedule relative to Demo Clock.",
              alert_tone: body.cancelled ? "risk" : "neutral",
            },
            {
              id: "PO-462",
              source: "Central Cable Supply",
              destination: "vijay",
              destination_name: "Vijay Nagar shop",
              quantity: 12,
              dispatch: "2027-03-26T08:00",
              scheduled_eta: "2027-03-26T11:00",
              effective_eta: "2027-03-26T11:00",
              delay_minutes: 0,
              status: body.cancelled ? "Cancelled" : "Scheduled",
              cancelled_by_supplier: body.cancelled,
              progress_pct: body.cancelled ? 0 : 10,
              alert_message: "On schedule relative to Demo Clock.",
              alert_tone: body.cancelled ? "risk" : "neutral",
            },
          ],
        }),
      };
    }
    return { ok: true, status: 200, json: async () => sampleRecoveryResponse() };
  });

  byId.get("nav-logistics").dispatch("click");
  const initialText = byId.get("workspace").textContent;
  assert.match(initialText, /Simulated delivery tracking — no live GPS/);
  assert.match(initialText, /PO-461/);
  assert.match(initialText, /PO-462/);

  // Advance Demo Clock by +2h.
  byId.get("demo-clock-plus2").dispatch("click");
  await flush();
  assert.equal(trackerBodies.at(-1).demo_clock, "2027-03-25T11:00");

  // Apply manual Delayed update with 60 min delay on PO-461.
  byId.get("tracker-stage-PO-461").value = "Delayed";
  byId.get("tracker-delay-PO-461").value = "60";
  byId.get("tracker-apply-PO-461").dispatch("click");
  await flush();
  assert.equal(trackerBodies.at(-1).updates["PO-461"].status, "Delayed");
  assert.equal(trackerBodies.at(-1).updates["PO-461"].delay_minutes, 60);
  assert.match(byId.get("workspace").textContent, /Truck \(40%\)/);

  // Toggle supplier cancellation and verify controls disable & status becomes Cancelled.
  byId.get("supplier-toggle").dispatch("click");
  await flush();
  assert.equal(trackerBodies.at(-1).cancelled, true);
  assert.equal(byId.get("tracker-apply-PO-461").disabled, true);
});

test("11: Multi-sheet Excel workbook upload: cancel preview, confirm, and switch scenarios consistently", async () => {
  const apiBodies = { stock: [], tracker: [], recovery: [] };
  const uploadedScenario = {
    name: "User-uploaded Excel Workbook",
    start: "2027-04-01",
    days: 7,
    product: "Uploaded Item",
    supplier: "Supplier A",
    budget: 100000,
    locations: [{ id: "rau", name: "Rau Uploaded", stock: 10, kind: "shop" }],
    orders: [{ id: "PU-1", location: "rau", units: 8, due: "2027-04-01T17:00" }],
    deliveries: [],
    quotes: [],
  };

  const { byId } = await mountDesk(async (url, init) => {
    if (url === "./data/pickups.json") {
      return { ok: true, json: async () => pickupsScenario };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/stock-monitor")) {
      if (init?.body) apiBodies.stock.push(JSON.parse(init.body));
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/deliveries/tracker")) {
      if (init?.body) apiBodies.tracker.push(JSON.parse(init.body));
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url === "http://127.0.0.1:8010/api/excel/workbook/preview") {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          filename: "workbook.xlsx",
          source_label: "User-uploaded Excel workbook",
          valid: true,
          missing_sheets: [],
          error_count: 0,
          errors: [],
          stock: uploadedScenario.locations,
          pickups: uploadedScenario.orders,
          deliveries: [],
          quotes: [],
        }),
      };
    }
    if (url === "http://127.0.0.1:8010/api/excel/workbook/confirm") {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          source_label: "User-uploaded Excel workbook",
          stock_count: 1,
          pickup_count: 1,
          delivery_count: 0,
          quote_count: 0,
          covered_count: 1,
          at_risk_count: 0,
          scenario: uploadedScenario,
          stock: uploadedScenario.locations,
          pickups: uploadedScenario.orders,
          deliveries: [],
          quotes: [],
        }),
      };
    }
    if (init?.body) apiBodies.recovery.push(JSON.parse(init.body));
    return { ok: true, status: 200, json: async () => sampleRecoveryResponse() };
  });

  byId.get("switch").value = "warehouse";
  byId.get("switch").dispatch("change");

  const wbInput = byId.get("workbook-file");
  wbInput.files = [new Blob(["dummy"], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" })];
  wbInput.dispatch("change");

  // Preview and then cancel without changing active scenario.
  byId.get("workbook-preview-btn").dispatch("click");
  await flush();
  assert.equal(byId.get("workbook-confirm-btn").disabled, false);
  byId.get("workbook-clear-btn").dispatch("click");
  assert.equal(byId.get("scenario").textContent, "Seven Days Without a Supplier");

  // Preview again and confirm.
  wbInput.files = [new Blob(["dummy"], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" })];
  wbInput.dispatch("change");
  byId.get("workbook-preview-btn").dispatch("click");
  await flush();
  byId.get("workbook-confirm-btn").dispatch("click");
  await flush();

  // Explicitly switch to User-uploaded Excel Scenario.
  byId.get("workbook-source-switch").value = "uploaded";
  byId.get("workbook-source-switch").dispatch("change");
  await flush();
  assert.match(byId.get("scenario").textContent, /User-uploaded Excel Scenario/);
  assert.equal(apiBodies.stock.at(-1).scenario_override.name, "User-uploaded Excel Workbook");
  assert.equal(apiBodies.tracker.at(-1).scenario_override.name, "User-uploaded Excel Workbook");

  // Switch to Purchasing and run Generate Recovery Plan with uploaded scenario.
  byId.get("switch").value = "purchasing";
  byId.get("switch").dispatch("change");
  byId.get("generate-recovery").dispatch("click");
  await flush();
  assert.equal(apiBodies.recovery.at(-1).scenario_override.name, "User-uploaded Excel Workbook");

  // Switch back to Original Challenge Data.
  byId.get("scenario-source-switch").value = "original";
  byId.get("scenario-source-switch").dispatch("change");
  await flush();
  assert.equal(byId.get("scenario").textContent, "Seven Days Without a Supplier");
  assert.equal(apiBodies.stock.at(-1).scenario_override, undefined);
});

test("12: Alternatives Comparison and Manager Approval render and keep manual dispatches untouched", async () => {
  const { byId } = await mountDesk(async (url, init) => {
    if (url === "./data/pickups.json") {
      return { ok: true, json: async () => pickupsScenario };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/stock-monitor")) {
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/deliveries/tracker")) {
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/state") || url.startsWith("http://127.0.0.1:8010/api/audit-log")) {
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url === "http://127.0.0.1:8010/api/recovery/compare") {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          scenario_name: "Seven Days Without a Supplier",
          supplier_disruption: true,
          demo_clock: "2027-03-25T09:00",
          available_budget: 1200,
          recommended_strategy_id: "mixed_ortools",
          recommended_strategy_label: "OR-Tools Mixed Recovery Plan",
          recommendation_reason: "Recommended 'OR-Tools Mixed Recovery Plan' because it covers 6 of 6 pickup orders.",
          tie_disclosure: "",
          advisory_disclaimer: "Advisory recommendation only — simulated/challenge planning data.",
          strategies: [
            {
              strategy_id: "do_nothing",
              label: "Do Nothing",
              description: "No recovery.",
              solver_status: "optimal",
              available_budget: 1200,
              total_recovery_cost: 0,
              remaining_budget: 1200,
              total_orders: 6,
              orders_already_covered: 3,
              orders_newly_recovered: 0,
              orders_fully_covered: 3,
              orders_remaining_at_risk: 3,
              recovered_pickup_units: 0,
              recovery_actions: [],
              order_statuses: [],
              unrecovered_orders: [],
            },
            {
              strategy_id: "mixed_ortools",
              label: "OR-Tools Mixed Recovery Plan",
              description: "Mixed.",
              solver_status: "optimal",
              available_budget: 1200,
              total_recovery_cost: 720,
              remaining_budget: 480,
              total_orders: 6,
              orders_already_covered: 3,
              orders_newly_recovered: 3,
              orders_fully_covered: 6,
              orders_remaining_at_risk: 0,
              recovered_pickup_units: 26,
              recovery_actions: [
                {
                  quote_id: "Q-17",
                  quote_kind: "warehouse transfer",
                  recovery_source: "depot",
                  recovery_source_name: "Indore warehouse",
                  destination_shop: "vijay",
                  destination_shop_name: "Vijay Nagar shop",
                  recommended_quantity: 8,
                  expected_arrival: "2027-03-26T10:00",
                  cost_per_unit: 20,
                  total_action_cost: 160,
                  orders_supported: ["PU-219"],
                  explanation: "Allocate 8 units via Q-17.",
                },
              ],
              order_statuses: [],
              unrecovered_orders: [],
            },
          ],
        }),
      };
    }
    if (url === "http://127.0.0.1:8010/api/recovery/approve") {
      return {
        ok: true,
        status: 200,
        json: async () => {
          const req = JSON.parse(init.body);
          const isReject = req.decision === "rejected";
          return {
            approval_status: isReject ? "rejected_advisory" : "approved_advisory",
            decision: req.decision || "approved",
            decision_timestamp: req.demo_clock || "2027-03-25T09:00",
            scenario_name: "Seven Days Without a Supplier",
            supplier_disruption: true,
            demo_clock: req.demo_clock || "2027-03-25T09:00",
            approved_strategy_id: req.strategy_id,
            approved_strategy_label: req.strategy_id === "do_nothing" ? "Do Nothing" : "OR-Tools Mixed Recovery Plan",
            manager_note: req.manager_note || "",
            orders_fully_covered: req.strategy_id === "do_nothing" ? 3 : 6,
            orders_remaining_at_risk: req.strategy_id === "do_nothing" ? 3 : 0,
            total_recovery_cost: req.strategy_id === "do_nothing" ? 0 : 720,
            remaining_budget: req.strategy_id === "do_nothing" ? 1200 : 480,
            staff_instructions: isReject ? [] : ["Allocate 8 units via Q-17."],
            customer_call_list: [],
            advisory_disclaimer: "Manager decision recorded as an advisory decision only.",
          };
        },
      };
    }
    return { ok: true, status: 200, json: async () => sampleRecoveryResponse() };
  });

  byId.get("supplier-toggle").dispatch("click");
  byId.get("compare-alternatives-btn").dispatch("click");
  await flush();

  const cmpText = byId.get("workspace").textContent;
  assert.match(cmpText, /Advisory recommendation only/);
  assert.match(cmpText, /Do Nothing/);
  assert.match(cmpText, /OR-Tools Mixed Recovery Plan/);
  assert.match(cmpText, /Recommended/);
  assert.match(cmpText, /Selected strategy actions & cost/);

  // Reject without a reason is blocked client-side.
  byId.get("reject-strategy-btn").dispatch("click");
  assert.match(byId.get("workspace").textContent, /Rejection requires a non-empty reason\./);

  // Reject with a reason, then approve, and confirm both appear in session decision history.
  byId.get("approve-note-input").value = "Too expensive for this shift";
  byId.get("approve-note-input").dispatch("input");
  byId.get("reject-strategy-btn").dispatch("click");
  await flush();

  byId.get("approve-note-input").value = "Proceed with mixed plan";
  byId.get("approve-note-input").dispatch("input");
  byId.get("approve-strategy-btn").dispatch("click");
  await flush();

  const historyText = byId.get("workspace").textContent;
  assert.match(historyText, /Session decision history \(Advisory\)/);
  assert.match(historyText, /Too expensive for this shift/);
  assert.match(historyText, /Proceed with mixed plan/);
  assert.match(historyText, /Rejected/);
  assert.match(historyText, /Approved/);
});

test("13: Staff Action Documents render pick slips, receiving notes with live diff, call list & copy templates", async () => {
  const { byId } = await mountDesk(async (url) => {
    if (url === "./data/pickups.json") {
      return { ok: true, json: async () => pickupsScenario };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/stock-monitor")) {
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/deliveries/tracker")) {
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/state") || url.startsWith("http://127.0.0.1:8010/api/audit-log")) {
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url === "http://127.0.0.1:8010/api/staff/documents") {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          scenario_name: "Seven Days Without a Supplier",
          strategy_id: "warehouse_transfer",
          strategy_label: "Warehouse Transfer",
          demo_clock: "2027-03-25T09:00",
          is_manager_approved: false,
          approval_status: "Draft — not manager approved",
          disclaimer: "Planning document only — generated from simulated/challenge planning data.",
          pick_slips: [
            {
              pick_slip_id: "PS-001",
              created_at: "2027-03-25T09:00",
              source_warehouse_id: "depot",
              source_warehouse_name: "Indore warehouse",
              destination_shop_id: "rau",
              destination_shop_name: "Rau shop",
              product: "USB-C cable · 1 m",
              quantity_to_pick: 6,
              related_order_ids: ["PU-216"],
              quote_id: "Q-17",
              unit_cost: 20,
              total_estimated_transfer_cost: 120,
              approval_status: "Draft — not manager approved",
              staff_instructions: "[Draft] Pick 6 units.",
            },
          ],
          receiving_notes: [
            {
              receiving_note_id: "RN-001",
              shop_id: "rau",
              shop_name: "Rau shop",
              expected_source: "Indore warehouse",
              product: "USB-C cable · 1 m",
              expected_quantity: 6,
              related_order_ids: ["PU-216"],
              expected_arrival_eta: "2027-03-26T10:00",
              inspection_checklist: ["Verify item", "Count units"],
              received_quantity: null,
              difference_shortage: null,
              demo_clock: "2027-03-25T09:00",
              approval_status: "Draft — not manager approved",
            },
          ],
          customer_call_list: [
            {
              order_id: "PU-218",
              customer_contact: "Contact details not provided",
              shop_id: "rau",
              shop_name: "Rau shop",
              pickup_deadline: "2027-03-27T12:00",
              recovery_status: "At risk — unrecovered",
              reason_for_call: "Budget/warehouse stock exhausted.",
              suggested_script: "Hello, regarding PU-218.",
            },
          ],
          staff_instructions: {
            warehouse_staff: ["Pick 6 units from depot."],
            shop_receiving_staff: ["Receive 6 units at Rau."],
            customer_service_staff: ["Call PU-218."],
          },
          message_templates: {
            warehouse_dispatch_template: "Pick 6 units from depot.",
            shop_receiving_template: "Receive 6 units at Rau.",
            customer_reschedule_template: "Hello, regarding PU-218.",
          },
        }),
      };
    }
    return { ok: true, status: 200, json: async () => sampleRecoveryResponse() };
  });

  byId.get("nav-operations").dispatch("click");
  byId.get("generate-documents-btn").dispatch("click");
  await flush();

  const text = byId.get("workspace").textContent;
  assert.match(text, /Draft — not manager approved/);
  assert.match(text, /PS-001/);
  assert.match(text, /RN-001/);
  assert.match(text, /Contact details not provided/);

  // Enter manual received quantity of 4 -> Shortage: 2 units.
  const rnInput = byId.get("rn-received-RN-001");
  rnInput.value = "4";
  rnInput.dispatch("input");
  assert.equal(byId.get("rn-diff-RN-001").textContent, "Shortage: 2 units");

  byId.get("copy-warehouse-template").dispatch("click");
  assert.match(byId.get("feedback").textContent, /Warehouse template/);
});

test("14: Multi-tier Supply Chain Diagram renders all 4 tiers, handles node clicks, and updates on scenario switch", async () => {
  const uploadedScenario = {
    name: "Uploaded Diagram Scenario",
    start: "2027-04-01",
    days: 5,
    product: "Uploaded Item",
    supplier: "Uploaded Sup",
    budget: 500,
    locations: [{ id: "rau", name: "Rau Uploaded", stock: 10, kind: "shop" }],
    orders: [{ id: "UP-1", location: "rau", units: 8, due: "2027-04-01T17:00" }],
    deliveries: [],
    quotes: [],
  };

  const { byId } = await mountDesk(async (url) => {
    if (url === "./data/pickups.json") {
      return { ok: true, json: async () => pickupsScenario };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/stock-monitor")) {
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/deliveries/tracker")) {
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/state") || url.startsWith("http://127.0.0.1:8010/api/audit-log")) {
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url === "http://127.0.0.1:8010/api/excel/workbook/preview") {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          filename: "diag.xlsx",
          source_label: "User-uploaded Excel workbook",
          valid: true,
          missing_sheets: [],
          error_count: 0,
          errors: [],
          stock: uploadedScenario.locations,
          pickups: uploadedScenario.orders,
          deliveries: [],
          quotes: [],
        }),
      };
    }
    if (url === "http://127.0.0.1:8010/api/excel/workbook/confirm") {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          source_label: "User-uploaded Excel workbook",
          stock_count: 1,
          pickup_count: 1,
          delivery_count: 0,
          quote_count: 0,
          covered_count: 1,
          at_risk_count: 0,
          scenario: uploadedScenario,
          stock: uploadedScenario.locations,
          pickups: uploadedScenario.orders,
          deliveries: [],
          quotes: [],
        }),
      };
    }
    return { ok: true, status: 200, json: async () => sampleRecoveryResponse() };
  });

  byId.get("nav-network").dispatch("click");
  const diagText = byId.get("workspace").textContent;
  assert.match(diagText, /Simulated \/ challenge planning data — not live supply-chain tracking\./);
  assert.match(diagText, /Tier 1 · Suppliers/);
  assert.match(diagText, /Tier 2 · Warehouse/);
  assert.match(diagText, /Tier 3 · Shops/);
  assert.match(diagText, /Tier 4 · Pickups/);
  assert.match(diagText, /Central Cable Supply/);
  assert.match(diagText, /Palasia Electrical Wholesale/);
  assert.match(diagText, /Indore warehouse/);

  // Click warehouse node and verify node detail panel updates.
  byId.get("sc-node-wh-depot").dispatch("click");
  assert.match(byId.get("sc-node-detail").textContent, /Opening stock: 12 units/);

  // Toggle supplier disruption and verify primary supplier shows Disrupted.
  byId.get("supplier-toggle").dispatch("click");
  assert.match(byId.get("sc-node-primary-supplier").textContent, /Disrupted \(Cancelled\)/);

  // Upload & switch to User-uploaded Excel Scenario (no warehouse/backup quotes) -> shows Unavailable.
  byId.get("switch").value = "warehouse";
  byId.get("switch").dispatch("change");
  const wbInput = byId.get("workbook-file");
  wbInput.files = [new Blob(["dummy"], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" })];
  wbInput.dispatch("change");
  byId.get("workbook-preview-btn").dispatch("click");
  await flush();
  byId.get("workbook-confirm-btn").dispatch("click");
  await flush();
  byId.get("workbook-source-switch").value = "uploaded";
  byId.get("workbook-source-switch").dispatch("change");
  byId.get("switch").value = "purchasing";
  byId.get("switch").dispatch("change");

  const upText = byId.get("workspace").textContent;
  assert.match(upText, /Uploaded Sup/);
  assert.match(upText, /Rau Uploaded/);
  assert.match(upText, /No warehouse \/ depot/);
  assert.match(upText, /No backup supplier/);
  assert.match(upText, /Unavailable/);
});

test("15: Role switcher enforces UI permissions, sends X-User-Role, and renders Audit Log", async () => {
  const sentRoles = [];
  const { byId } = await mountDesk(async (url, init) => {
    if (init?.headers?.["X-User-Role"]) {
      sentRoles.push({ url, role: init.headers["X-User-Role"] });
    }
    if (url === "./data/pickups.json") {
      return { ok: true, json: async () => pickupsScenario };
    }
    if (url === "http://127.0.0.1:8010/api/state") {
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/audit-log")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          count: 1,
          entries: [
            {
              id: 1,
              timestamp: "2027-03-25T09:00:00Z",
              demo_clock: "2027-03-25T09:00",
              actor_role: "manager",
              action: "manager_approved",
              entity: "mixed_ortools",
              details: "Approved in audit test",
            },
          ],
        }),
      };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/stock-monitor")) {
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/deliveries/tracker")) {
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/state") || url.startsWith("http://127.0.0.1:8010/api/audit-log")) {
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url === "http://127.0.0.1:8010/api/recovery/compare") {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          scenario_name: "Seven Days Without a Supplier",
          supplier_disruption: true,
          demo_clock: "2027-03-25T09:00",
          available_budget: 1200,
          recommended_strategy_id: "mixed_ortools",
          recommended_strategy_label: "OR-Tools Mixed Recovery Plan",
          recommendation_reason: "Best plan.",
          tie_disclosure: "",
          advisory_disclaimer: "Advisory only.",
          strategies: [
            {
              strategy_id: "mixed_ortools",
              label: "OR-Tools Mixed Recovery Plan",
              description: "Mixed.",
              solver_status: "optimal",
              available_budget: 1200,
              total_recovery_cost: 720,
              remaining_budget: 480,
              total_orders: 6,
              orders_already_covered: 3,
              orders_newly_recovered: 3,
              orders_fully_covered: 6,
              orders_remaining_at_risk: 0,
              recovered_pickup_units: 26,
              recovery_actions: [],
              order_statuses: [],
              unrecovered_orders: [],
            },
          ],
        }),
      };
    }
    return { ok: true, status: 200, json: async () => sampleRecoveryResponse() };
  });

  // Navigate to Data & Audit to inspect Audit Log rendered from /api/audit-log.
  byId.get("nav-data").dispatch("click");
  const text = byId.get("workspace").textContent;
  assert.match(text, /Audit log \(Persisted\)/);
  assert.match(text, /manager_approved/);
  assert.match(text, /Approved in audit test/);

  // Compare alternatives, then switch role to purchasing -> Approve/Reject disabled.
  byId.get("compare-alternatives-btn").dispatch("click");
  await flush();
  assert.equal(byId.get("approve-strategy-btn").disabled, false);

  byId.get("role-switch").value = "purchasing";
  byId.get("role-switch").dispatch("change");
  assert.equal(byId.get("approve-strategy-btn").disabled, true);
  assert.match(byId.get("workspace").textContent, /Manager role required/);

  // Refresh Audit Log sends X-User-Role: purchasing.
  byId.get("audit-refresh-btn").dispatch("click");
  await flush();
  assert.ok(sentRoles.some((r) => r.url.includes("/api/audit-log") && r.role === "purchasing"));
});

test("16: Visual Command Center (#nav-visual) renders all 6 analytics sections and updates on disruption", async () => {
  let stockCalls = 0;
  const { byId } = await mountDesk(async (url) => {
    if (url === "./data/pickups.json") return { ok: true, json: async () => pickupsScenario };
    if (url.startsWith("http://127.0.0.1:8010/api/stock-monitor")) {
      stockCalls += 1;
      return {
        ok: true,
        status: 200,
        json: async () => ({
          data_disclaimer: "Simulated monitoring",
          demo_clock: "2027-03-25T09:00",
          deliveries: [],
          product_summary: {
            product: "USB-C cable · 1 m",
            shop_opening_stock: 20,
            warehouse_stock: 12,
            total_shop_shortage: 14,
            alarm_level: "GREEN",
          },
          locations: [
            { location_name: "Rau shop", kind: "shop", opening_stock: 10, required_units: 26, first_shortage_units: 6, alarm_level: "GREEN", dependent_pickups: ["PU-216"] },
            { location_name: "Vijay Nagar shop", kind: "shop", opening_stock: 10, required_units: 18, first_shortage_units: 8, alarm_level: "GREEN", dependent_pickups: ["PU-219"] },
            { location_name: "Indore warehouse", kind: "warehouse", opening_stock: 12, required_units: 0, first_shortage_units: 0, alarm_level: "GREEN", dependent_pickups: [] },
          ],
        }),
      };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/deliveries/tracker")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          demo_clock: "2027-03-25T09:00",
          deliveries: [
            { id: "PO-461", destination_name: "Rau shop", status: "Scheduled", effective_eta: "2027-03-25T11:00", delay_minutes: 0, progress_pct: 10, alert_tone: "neutral" },
          ],
        }),
      };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/state") || url.startsWith("http://127.0.0.1:8010/api/audit-log")) {
      return { ok: true, status: 200, json: async () => ({ count: 0, entries: [] }) };
    }
    return { ok: true, status: 200, json: async () => sampleRecoveryResponse() };
  });

  const callsBeforeClick = stockCalls;
  byId.get("nav-visual").dispatch("click");
  // Switching to #nav-visual must reuse existing state without duplicate stock-monitor requests.
  assert.equal(stockCalls, callsBeforeClick);

  const vccText = byId.get("workspace").textContent;
  assert.match(vccText, /Visual Command Center — Simulated \/ challenge planning data only/);
  assert.match(vccText, /2 · Interactive 3D Supply Chain Digital Twin/);
  assert.match(vccText, /Schematic 3D digital twin \(illustrative positions, not geographic coordinates or live GPS\)/);
  assert.ok(byId.get("map3d-panel"));
  assert.ok(byId.get("map3d-reset"));
  assert.ok(byId.get("map3d-fullscreen"));
  assert.ok(byId.get("layer-suppliers"));
  assert.ok(byId.get("layer-deliveries"));
  assert.ok(byId.get("layer-planned"));
  assert.match(vccText, /1 · Operational Overview/);
  assert.match(vccText, /Multi-tier supply chain diagram/);
  assert.match(vccText, /3 · Inventory Analytics/);
  assert.match(vccText, /4 · Recovery Analytics/);
  assert.match(vccText, /5 · Logistics Analytics/);
  assert.match(vccText, /6 · Risk & Deadline Timeline/);
  assert.match(vccText, /If disrupted: 6 short/);
  assert.match(vccText, /Shortage \(if disrupted\)/);
  assert.match(vccText, /6\/6/);

  // Verify build3DSceneData reflects disruption & planned routes deterministically.
  const { build3DSceneData } = await import(`../supplyChain3DMap.mjs`);
  const { pickupBoard, deliveryCancelled, dispatchedUnits } = await import(`../operations.mjs`);
  const boardDisrupted = pickupBoard(pickupsScenario, true, []);
  const sceneDisrupted = build3DSceneData({
    scenario: pickupsScenario,
    state: { cancelled: true, dispatches: [], deliveryTracker: null, recovery: null },
    board: boardDisrupted,
    name: (id) => id,
    money: new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }),
    when: (iso) => iso,
    deliveryCancelled,
    dispatchedUnits,
  });
  const primaryFactory = sceneDisrupted.nodes.find((n) => n.id === "sup-primary");
  assert.equal(primaryFactory.status, "disrupted");
  assert.ok(sceneDisrupted.edges.some((e) => e.kind === "delivery" && e.status === "disrupted"));
  assert.ok(sceneDisrupted.edges.some((e) => e.kind === "planned" && e.dashed === true));

  // Trigger supplier cancellation -> Operational Overview & Logistics update without page reload.
  byId.get("supplier-toggle").dispatch("click");
  await flush();
  const afterDisrupt = byId.get("workspace").textContent;
  assert.match(afterDisrupt, /3\/6/);
  assert.match(afterDisrupt, /Disrupted \(Cancelled\)/);
  assert.match(afterDisrupt, /Active short: 6/);
});

function sampleDemandForecastResponse(horizonDays = 7) {
  return {
    dataset_source: "data/demand.csv (challenge warehouse historical dataset)",
    advisory_disclaimer: "Advisory forecast trained solely on the challenge historical dataset (data/demand.csv). Not connected to Pickup Desk recovery decisions, stock transfers, or automatic orders.",
    connected_to_pickup_recovery: false,
    connected_to_automatic_orders: false,
    uses_external_ai_apis: false,
    uses_synthetic_data: false,
    history_start: "2026-12-23",
    history_end: "2027-03-22",
    history_days: 90,
    total_training_rows: 3240,
    forecast_start: "2027-03-23",
    forecast_end: horizonDays === 14 ? "2027-04-05" : "2027-03-29",
    horizon_days: horizonDays,
    series_count: 2,
    ml_selected_count: 1,
    historical_mean_fallback_count: 1,
    improvement_threshold: 0.25,
    leakage_checks: {
      chronological_split_enforced: true,
      disjoint_train_eval_dates: true,
      calendar_only_horizon_features: true,
      forecast_strictly_after_history: true,
    },
    validation_summary: {
      inner_validation_gate: {
        train_start: "2026-12-23",
        train_end: "2027-03-08",
        train_days: 76,
        val_start: "2027-03-09",
        val_end: "2027-03-22",
        val_days: 14,
        baseline_mae: 1.1273,
        baseline_rmse: 2.0742,
        hgbr_mae: 0.9058,
        hgbr_rmse: 1.1993,
        ml_selected_series: ["W1-P08"],
      },
      out_of_sample_holdout: {
        train_days: 70,
        test_start: "2027-03-03",
        test_end: "2027-03-22",
        test_days: 20,
        test_rows: 720,
        baseline_mae: 1.1346,
        baseline_rmse: 2.0954,
        hgbr_mae: 0.9179,
        hgbr_rmse: 1.2024,
        hybrid_mae: 0.8782,
        hybrid_rmse: 1.1761,
        ml_selected_series: ["W1-P08"],
      },
    },
    model_explainability: {
      gate_rule: "Use HistGradientBoostingRegressor only when chronological 14-day inner validation beats per-series historical mean by > 0.25 in BOTH MAE and RMSE.",
      ml_selection_summary: "1 of 2 series (W1-P08) used HistGradientBoostingRegressor after demonstrating >0.25 gains in both MAE and RMSE on chronological inner validation.",
      fallback_selection_summary: "1 of 2 series fell back to per-series historical mean because HGBR did not improve BOTH MAE and RMSE by more than 0.25 on the trailing 14-day inner validation window.",
      feature_importance_method: "Permutation importance on chronological inner validation rows (mean validation MAE increase across 10 shuffles per input feature).",
      feature_importances: [
        { feature: "product", label: "Product SKU", mae_importance: 1.42, importance_share_pct: 52.6 },
        { feature: "day_of_week", label: "Day of Week", mae_importance: 0.68, importance_share_pct: 25.2 },
        { feature: "warehouse", label: "Warehouse", mae_importance: 0.45, importance_share_pct: 16.7 },
        { feature: "is_weekend", label: "Weekend Indicator", mae_importance: 0.15, importance_share_pct: 5.5 },
      ],
      model_limitations: [
        "Trained solely on the supplied challenge dataset (data/demand.csv): no live supplier feeds, live inventory telemetry, or external demand feeds.",
        "Forecasts are advisory estimates rather than confirmed demand; one challenge dataset does not establish real-world generalization or production readiness.",
        "Validation MAE and RMSE reflect historical backtest splits only, not guaranteed future accuracy — real-world demand patterns may change.",
      ],
    },
    series_forecasts: [
      {
        series_id: "W1-P01",
        warehouse: "W1",
        product: "P01",
        selected_model: "historical_mean",
        selection_reason: "Fallback to per-series historical mean.",
        historical_mean: 8.11,
        inner_val_baseline_mae: 1.0,
        inner_val_baseline_rmse: 1.2,
        inner_val_hgbr_mae: 1.05,
        inner_val_hgbr_rmse: 1.25,
        total_horizon_predicted_units: 56.77,
        weekday_avg_predicted: 8.11,
        weekend_avg_predicted: 8.11,
        explainability: {
          gate_threshold: 0.25,
          mae_gain: -0.05,
          rmse_gain: -0.05,
          passed_mae_gate: false,
          passed_rmse_gate: false,
          historical_weekday_mean: 8.1,
          historical_weekend_mean: 8.12,
          historical_weekend_delta: 0.02,
          historical_stdev: 1.34,
          primary_driver: "Stationary baseline without reliable calendar seasonality",
          plain_explanation: "Historical Mean fallback was selected to prevent overfitting stationary noise.",
        },
        daily_forecasts: [
          { date: "2027-03-23", day_of_week: 1, day_name: "Tue", is_weekend: false, predicted_units: 8.11, recommended_units_ceil: 9 },
        ],
      },
      {
        series_id: "W1-P08",
        warehouse: "W1",
        product: "P08",
        selected_model: "HistGradientBoostingRegressor",
        selection_reason: "Inner validation improved MAE by 9.131 and RMSE by 10.136 (both > 0.25).",
        historical_mean: 11.5,
        inner_val_baseline_mae: 9.2199,
        inner_val_baseline_rmse: 10.2523,
        inner_val_hgbr_mae: 0.0892,
        inner_val_hgbr_rmse: 0.1159,
        total_horizon_predicted_units: 79.75,
        weekday_avg_predicted: 5.0,
        weekend_avg_predicted: 27.38,
        explainability: {
          gate_threshold: 0.25,
          mae_gain: 9.1307,
          rmse_gain: 10.1364,
          passed_mae_gate: true,
          passed_rmse_gate: true,
          historical_weekday_mean: 5.0,
          historical_weekend_mean: 27.58,
          historical_weekend_delta: 22.58,
          historical_stdev: 10.34,
          primary_driver: "Day-of-week & weekend calendar seasonality",
          plain_explanation: "HistGradientBoostingRegressor was selected because inner validation error dropped from MAE 9.220 to 0.089.",
        },
        daily_forecasts: [
          { date: "2027-03-23", day_of_week: 1, day_name: "Tue", is_weekend: false, predicted_units: 4.97, recommended_units_ceil: 5 },
          { date: "2027-03-27", day_of_week: 5, day_name: "Sat", is_weekend: true, predicted_units: 29.62, recommended_units_ceil: 30 },
          { date: "2027-03-28", day_of_week: 6, day_name: "Sun", is_weekend: true, predicted_units: 25.13, recommended_units_ceil: 26 },
        ],
      },
    ],
  };
}

test("17: Inventory Demand Forecast panel loads advisory predictions, filters series, and stays isolated", async () => {
  const forecastCalls = [];
  let failForecast = false;
  let resolvePending = null;

  const { byId } = await mountDesk(async (url) => {
    if (url === "./data/pickups.json") {
      return { ok: true, json: async () => pickupsScenario };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/demand-forecast")) {
      forecastCalls.push(url);
      if (failForecast) {
        return { ok: false, status: 500, json: async () => ({ detail: "Forecast service unavailable" }) };
      }
      if (resolvePending) {
        const data = await new Promise((resolve) => {
          resolvePending.done = () => resolve(sampleDemandForecastResponse(14));
        });
        return { ok: true, status: 200, json: async () => data };
      }
      return { ok: true, status: 200, json: async () => sampleDemandForecastResponse(7) };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/state") || url.startsWith("http://127.0.0.1:8010/api/audit-log")) {
      return { ok: true, status: 200, json: async () => ({ count: 0, entries: [] }) };
    }
    if (url.startsWith("http://127.0.0.1:8010/api/stock-monitor")) {
      return { ok: true, status: 200, json: async () => ({}) };
    }
    return { ok: true, status: 200, json: async () => sampleRecoveryResponse() };
  });

  // No demand forecast request on initial Purchasing/Overview load.
  assert.equal(forecastCalls.length, 0);

  byId.get("nav-inventory").dispatch("click");
  await flush();

  assert.equal(forecastCalls.length, 1);
  assert.match(forecastCalls[0], /horizon_days=7/);

  const invText = byId.get("workspace").textContent;
  assert.match(invText, /Demand forecast \(Warehouse CSV · Advisory\)/);
  assert.match(invText, /Not connected to Pickup Desk recovery decisions, stock transfers, or automatic orders/);
  assert.match(invText, /0\.8782 vs 1\.1346/);
  assert.match(invText, /W1-P08/);
  assert.match(invText, /HGBR \(ML\)/);
  assert.match(invText, /29\.62/);
  assert.match(invText, /25\.13/);
  assert.match(invText, /W1-P01/);
  assert.match(invText, /Historical mean/);
  assert.match(invText, /Model selection explainability/);
  assert.match(invText, /Why ML \(HistGradientBoostingRegressor\)/);
  assert.match(invText, /Why Historical Mean Fallback/);
  assert.match(invText, /Feature importance \(chronological validation MAE impact\)/);
  assert.match(invText, /Product SKU/);
  assert.match(invText, /Day-of-week & weekend calendar seasonality/);
  assert.match(invText, /MAE gain: \+9\.1307 \(Pass\)/);
  assert.match(invText, /Historical training data: 2026-12-23 – 2027-03-22 \(90 days · 3240 records\)/);
  assert.match(invText, /Future forecast horizon: 2027-03-23 – 2027-03-29 \(7 advisory days/);
  assert.match(invText, /Data scope & model limitations/);
  assert.match(invText, /not guaranteed future accuracy/);
  assert.match(invText, /real-world generalization/);

  // Model filter narrows rows to fallback only without touching recovery state.
  byId.get("demand-model-filter").value = "historical_mean";
  byId.get("demand-model-filter").dispatch("change");
  assert.doesNotMatch(byId.get("workspace").textContent, /HGBR \(ML\)/);

  // Duplicate clicks while horizon=14 request is pending do not trigger duplicate fetches.
  resolvePending = {};
  byId.get("demand-horizon-select").value = "14";
  byId.get("demand-horizon-select").dispatch("change");
  byId.get("load-demand-forecast").dispatch("click");
  assert.equal(forecastCalls.length, 2);
  assert.equal(byId.get("load-demand-forecast").disabled, true);
  resolvePending.done();
  resolvePending = null;
  await flush();
  assert.equal(byId.get("load-demand-forecast").disabled, false);

  // HTTP error displays safely inside the forecast panel without blocking Pickup Desk recovery.
  failForecast = true;
  byId.get("load-demand-forecast").dispatch("click");
  await flush();
  assert.match(byId.get("workspace").textContent, /Forecast service unavailable/);
  // Stale forecast table must not continue displaying as fresh after error.
  assert.doesNotMatch(byId.get("workspace").textContent, /29\.62/);
});

test("18: Demand Forecast handles network failure, timeout, HTTP 422, malformed payload, missing optional fields, and retry", async () => {
  let mode = "network";
  const calls = [];
  globalThis.__SUPPLYCHAIN_FORECAST_TIMEOUT_MS__ = 20;

  try {
    const { byId } = await mountDesk(async (url, init = {}) => {
      if (url === "./data/pickups.json") {
        return { ok: true, json: async () => pickupsScenario };
      }
      if (url.startsWith("http://127.0.0.1:8010/api/demand-forecast")) {
        calls.push({ url, init });
        if (mode === "network") {
          throw new TypeError("Failed to fetch");
        }
        if (mode === "timeout") {
          return await new Promise((_, reject) => {
            if (init.signal) {
              init.signal.addEventListener("abort", () => {
                const err = new Error("Aborted");
                err.name = "AbortError";
                reject(err);
              });
            }
          });
        }
        if (mode === "http422") {
          return {
            ok: false,
            status: 422,
            json: async () => ({ detail: [{ msg: "Input should be less than or equal to 14" }] }),
          };
        }
        if (mode === "malformed") {
          return {
            ok: true,
            status: 200,
            json: async () => ({ series_forecasts: [{ series_id: "BROKEN", daily_forecasts: "not-an-array" }] }),
          };
        }
        if (mode === "partial_ok") {
          const minimal = sampleDemandForecastResponse(7);
          delete minimal.total_training_rows;
          delete minimal.model_explainability;
          minimal.validation_summary = { inner_validation_gate: null, out_of_sample_holdout: null };
          minimal.series_forecasts = minimal.series_forecasts.map(({ explainability, ...rest }) => rest);
          return { ok: true, status: 200, json: async () => minimal };
        }
        return { ok: true, status: 200, json: async () => sampleDemandForecastResponse(7) };
      }
      if (url.startsWith("http://127.0.0.1:8010/api/state") || url.startsWith("http://127.0.0.1:8010/api/audit-log")) {
        return { ok: true, status: 200, json: async () => ({ count: 0, entries: [] }) };
      }
      if (url.startsWith("http://127.0.0.1:8010/api/stock-monitor")) {
        return { ok: true, status: 200, json: async () => ({}) };
      }
      return { ok: true, status: 200, json: async () => sampleRecoveryResponse() };
    });

    // 1. Network failure on initial Inventory open
    byId.get("nav-inventory").dispatch("click");
    await flush();
    assert.equal(calls.length, 1);
    let text = byId.get("workspace").textContent;
    assert.match(text, /Could not reach Demand Forecast backend/);
    assert.match(byId.get("load-demand-forecast").textContent, /Retry Forecast/);
    // Inventory still renders Stock monitor & Shortage timeline cleanly
    assert.match(text, /Stock monitor & need-by/);
    assert.match(text, /Shortage timeline/);

    // 2. Request timeout triggers AbortController cleanly and recovers
    mode = "timeout";
    byId.get("load-demand-forecast").dispatch("click");
    await new Promise((r) => setTimeout(r, 45));
    await flush();
    text = byId.get("workspace").textContent;
    assert.match(text, /Demand forecast request timed out/);
    assert.equal(byId.get("load-demand-forecast").disabled, false);

    // 3. HTTP 422 Pydantic validation array formats safely without [object Object]
    mode = "http422";
    byId.get("load-demand-forecast").dispatch("click");
    await flush();
    text = byId.get("workspace").textContent;
    assert.match(text, /Input should be less than or equal to 14/);
    assert.doesNotMatch(text, /\[object Object\]/);

    // 4. Malformed payload is rejected without showing partial/stale rows
    mode = "malformed";
    byId.get("load-demand-forecast").dispatch("click");
    await flush();
    text = byId.get("workspace").textContent;
    assert.match(text, /Received malformed or incomplete demand forecast data/);
    assert.doesNotMatch(text, /BROKEN/);

    // 5. Retry succeeds with optional fields missing (partial_ok) without crashing
    mode = "partial_ok";
    byId.get("load-demand-forecast").dispatch("click");
    await flush();
    text = byId.get("workspace").textContent;
    assert.match(text, /W1-P08/);
    assert.match(text, /29\.62/);
    assert.match(text, /Data scope & model limitations/);
    assert.match(byId.get("load-demand-forecast").textContent, /Refresh Forecast/);
    assert.doesNotMatch(text, /Received malformed/);

    // Other workspaces (Recovery) remain completely functional
    byId.get("nav-recovery").dispatch("click");
    assert.match(byId.get("workspace").textContent, /Recovery recommendation/);
  } finally {
    delete globalThis.__SUPPLYCHAIN_FORECAST_TIMEOUT_MS__;
  }
});

test("19: API base URL resolver supports custom base, strips trailing slashes, defaults to localhost, and wires all 13 endpoints", async () => {
  const seenUrls = [];
  const prevGlobal = globalThis.__SUPPLYCHAIN_API_BASE__;
  try {
    // 1. Default localhost fallback when unset
    delete globalThis.__SUPPLYCHAIN_API_BASE__;
    const modDefault = await import(`${deskUrl}?case=apibase-default`);
    assert.equal(modDefault.resolveApiBaseUrl(), "http://127.0.0.1:8010");
    const defaultEndpoints = modDefault.buildApiEndpoints();
    assert.equal(Object.keys(defaultEndpoints).length, 13);
    assert.equal(defaultEndpoints.demandForecastEndpoint, "http://127.0.0.1:8010/api/demand-forecast");

    // 2. Trailing slash normalization + custom global base across all 13 endpoints
    globalThis.__SUPPLYCHAIN_API_BASE__ = "  https://backend-demo.example.com///  ";
    assert.equal(modDefault.resolveApiBaseUrl(), "https://backend-demo.example.com");

    const customEndpoints = modDefault.buildApiEndpoints();
    const expectedPaths = {
      recoveryEndpoint: "/api/recovery/plan",
      compareAlternativesEndpoint: "/api/recovery/compare",
      approveAlternativeEndpoint: "/api/recovery/approve",
      staffDocumentsEndpoint: "/api/staff/documents",
      stateEndpoint: "/api/state",
      auditLogEndpoint: "/api/audit-log",
      stockMonitorEndpoint: "/api/stock-monitor",
      deliveryTrackerEndpoint: "/api/deliveries/tracker",
      excelPreviewEndpoint: "/api/warehouse/excel/preview",
      excelConfirmEndpoint: "/api/warehouse/excel/confirm",
      workbookPreviewEndpoint: "/api/excel/workbook/preview",
      workbookConfirmEndpoint: "/api/excel/workbook/confirm",
      demandForecastEndpoint: "/api/demand-forecast",
    };
    assert.equal(Object.keys(customEndpoints).length, 13);
    for (const [key, relPath] of Object.entries(expectedPaths)) {
      assert.equal(customEndpoints[key], `https://backend-demo.example.com${relPath}`);
    }

    // 3. End-to-end mount sends API requests to custom base while keeping ./data/pickups.json relative
    const { byId } = await mountDesk(async (url) => {
      seenUrls.push(url);
      if (url === "./data/pickups.json") {
        return { ok: true, json: async () => pickupsScenario };
      }
      if (url === "https://backend-demo.example.com/api/demand-forecast?horizon_days=7") {
        return { ok: true, status: 200, json: async () => sampleDemandForecastResponse(7) };
      }
      if (url.startsWith("https://backend-demo.example.com/api/state") || url.startsWith("https://backend-demo.example.com/api/audit-log")) {
        return { ok: true, status: 200, json: async () => ({ count: 0, entries: [] }) };
      }
      if (url === "https://backend-demo.example.com/api/stock-monitor") {
        return { ok: true, status: 200, json: async () => ({}) };
      }
      return { ok: true, status: 200, json: async () => sampleRecoveryResponse() };
    });

    byId.get("generate-recovery").dispatch("click");
    await flush();
    byId.get("nav-inventory").dispatch("click");
    await flush();

    assert.ok(seenUrls.includes("./data/pickups.json"));
    assert.ok(seenUrls.includes("https://backend-demo.example.com/api/recovery/plan"));
    assert.ok(seenUrls.includes("https://backend-demo.example.com/api/stock-monitor"));
    assert.ok(seenUrls.includes("https://backend-demo.example.com/api/deliveries/tracker"));
    assert.ok(seenUrls.includes("https://backend-demo.example.com/api/demand-forecast?horizon_days=7"));
    assert.ok(!seenUrls.some((u) => u.includes("127.0.0.1:8010")));
  } finally {
    if (prevGlobal === undefined) delete globalThis.__SUPPLYCHAIN_API_BASE__;
    else globalThis.__SUPPLYCHAIN_API_BASE__ = prevGlobal;
  }
});
