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
