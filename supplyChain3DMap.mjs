/**
 * Interactive 3D Industrial Digital Twin Map for Visual Command Center.
 * Uses local WebGL with automatic 2D projected Canvas fallback (zero external dependencies).
 * Positions are deterministic schematic tier coordinates, NOT geographic GPS coordinates.
 */

const BASE_VERTEX_SRC = `
  attribute vec3 aPos;
  attribute vec3 aNormal;
  attribute vec4 aColor;
  uniform mat4 uMvp;
  varying vec3 vNormal;
  varying vec4 vColor;
  void main() {
    gl_Position = uMvp * vec4(aPos, 1.0);
    vNormal = aNormal;
    vColor = aColor;
  }
`;

const BASE_FRAG_SRC = `
  precision mediump float;
  varying vec3 vNormal;
  varying vec4 vColor;
  void main() {
    vec3 lightDir = normalize(vec3(0.45, 0.85, 0.35));
    float diff = max(dot(normalize(vNormal), lightDir), 0.0);
    float shade = 0.42 + 0.58 * diff;
    gl_FragColor = vec4(vColor.rgb * shade, vColor.a);
  }
`;

function mat4Multiply(a, b) {
  const out = new Float32Array(16);
  for (let col = 0; col < 4; col += 1) {
    for (let row = 0; row < 4; row += 1) {
      out[col * 4 + row] =
        a[0 * 4 + row] * b[col * 4 + 0] +
        a[1 * 4 + row] * b[col * 4 + 1] +
        a[2 * 4 + row] * b[col * 4 + 2] +
        a[3 * 4 + row] * b[col * 4 + 3];
    }
  }
  return out;
}

function mat4Perspective(fovRad, aspect, near, far) {
  const f = 1 / Math.tan(fovRad / 2);
  const nf = 1 / (near - far);
  const out = new Float32Array(16);
  out[0] = f / (aspect || 1);
  out[5] = f;
  out[10] = (far + near) * nf;
  out[11] = -1;
  out[14] = 2 * far * near * nf;
  return out;
}

function buildViewMatrix(cam) {
  // Rotate world around Y (yaw) and X (pitch), then translate back by distance.
  const cy = Math.cos(cam.yaw);
  const sy = Math.sin(cam.yaw);
  const cp = Math.cos(cam.pitch);
  const sp = Math.sin(cam.pitch);
  const dist = 20 / cam.zoom;

  const rotY = new Float32Array([
    cy, 0, -sy, 0,
    0, 1, 0, 0,
    sy, 0, cy, 0,
    0, 0, 0, 1,
  ]);
  const rotX = new Float32Array([
    1, 0, 0, 0,
    0, cp, sp, 0,
    0, -sp, cp, 0,
    0, 0, 0, 1,
  ]);
  const trans = new Float32Array([
    1, 0, 0, 0,
    0, 1, 0, 0,
    0, 0, 1, 0,
    cam.panX, cam.panY - 0.5, -dist, 1,
  ]);
  return mat4Multiply(trans, mat4Multiply(rotX, rotY));
}

function projectPoint(mvp, x, y, z, width, height) {
  const cx = mvp[0] * x + mvp[4] * y + mvp[8] * z + mvp[12];
  const cy = mvp[1] * x + mvp[5] * y + mvp[9] * z + mvp[13];
  const cz = mvp[2] * x + mvp[6] * y + mvp[10] * z + mvp[14];
  const cw = mvp[3] * x + mvp[7] * y + mvp[11] * z + mvp[15];
  if (cw <= 0.05) return null;
  const ndcX = cx / cw;
  const ndcY = cy / cw;
  const ndcZ = cz / cw;
  return {
    sx: (ndcX * 0.5 + 0.5) * width,
    sy: (-ndcY * 0.5 + 0.5) * height,
    depth: ndcZ,
    w: cw,
  };
}

function pushBoxMesh(verts, normals, colors, x, y, z, sx, sy, sz, rgba) {
  const hx = sx / 2;
  const hz = sz / 2;
  const x0 = x - hx;
  const x1 = x + hx;
  const y0 = y;
  const y1 = y + sy;
  const z0 = z - hz;
  const z1 = z + hz;

  const faces = [
    // +Y top
    { n: [0, 1, 0], q: [[x0, y1, z1], [x1, y1, z1], [x1, y1, z0], [x0, y1, z0]] },
    // -Y bottom
    { n: [0, -1, 0], q: [[x0, y0, z0], [x1, y0, z0], [x1, y0, z1], [x0, y0, z1]] },
    // +Z front
    { n: [0, 0, 1], q: [[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]] },
    // -Z back
    { n: [0, 0, -1], q: [[x1, y0, z0], [x0, y0, z0], [x0, y1, z0], [x1, y1, z0]] },
    // +X right
    { n: [1, 0, 0], q: [[x1, y0, z1], [x1, y0, z0], [x1, y1, z0], [x1, y1, z1]] },
    // -X left
    { n: [-1, 0, 0], q: [[x0, y0, z0], [x0, y0, z1], [x0, y1, z1], [x0, y1, z0]] },
  ];

  for (const face of faces) {
    const [a, b, c, d] = face.q;
    const tris = [a, b, c, a, c, d];
    for (const p of tris) {
      verts.push(p[0], p[1], p[2]);
      normals.push(face.n[0], face.n[1], face.n[2]);
      colors.push(rgba[0], rgba[1], rgba[2], rgba[3]);
    }
  }
}

export function build3DSceneData(context) {
  const { scenario, state, board, name, money, when, deliveryCancelled, dispatchedUnits } = context;
  const trackerDeliveries = state.deliveryTracker?.deliveries || [];
  const trackerById = new Map(trackerDeliveries.map(d => [d.id, d]));
  const recActions = state.recovery?.recovery_actions || [];
  const recoveredOrders = new Set(
    (state.recovery?.order_statuses || []).filter(o => o.status === "recovered").map(o => o.order_id),
  );

  const nodes = [];
  const edges = [];

  function distributeZ(index, total, spread = 7.6) {
    if (total <= 1) return 0;
    return -spread / 2 + (index / (total - 1)) * spread;
  }

  // 1. Suppliers (Tier 1 at x = -7.2)
  const supplierSpecs = [];
  const primaryDeliveries = (scenario.deliveries || []).filter(d => d.supplier === scenario.supplier);
  const totalPrimaryUnits = primaryDeliveries.reduce((s, d) => s + Number(d.units || 0), 0);
  supplierSpecs.push({
    id: "sup-primary",
    layer: "suppliers",
    kind: "factory",
    label: scenario.supplier,
    shortLabel: scenario.supplier.length > 18 ? scenario.supplier.slice(0, 17) + "…" : scenario.supplier,
    status: state.cancelled ? "disrupted" : "ok",
    badge: state.cancelled ? "DISRUPTED (CANCELLED)" : "ACTIVE SCHEDULE",
    subtitle: `${totalPrimaryUnits} scheduled units`,
    details: [
      `Tier: Tier 1 · Primary Supplier`,
      `Scheduled deliveries: ${primaryDeliveries.length} (${totalPrimaryUnits} units)`,
      `Status: ${state.cancelled ? "Supplier disruption active — deliveries cancelled" : "Operating on schedule"}`,
    ],
  });

  const backupGroups = new Map();
  for (const q of (scenario.quotes || []).filter(q => q.kind === "backup_supplier")) {
    const existing = backupGroups.get(q.source) || { source: q.source, quotes: [] };
    existing.quotes.push(q);
    backupGroups.set(q.source, existing);
  }
  for (const [, grp] of backupGroups.entries()) {
    const cap = grp.quotes.reduce((s, q) => s + Number(q.capacity || 0), 0);
    const activeAlloc = recActions
      .filter(a => grp.quotes.some(q => q.id === a.quote_id))
      .reduce((s, a) => s + Number(a.recommended_quantity || 0), 0);
    supplierSpecs.push({
      id: `sup-backup-${grp.source}`,
      layer: "suppliers",
      kind: "factory",
      label: grp.source,
      shortLabel: grp.source.length > 18 ? grp.source.slice(0, 17) + "…" : grp.source,
      status: activeAlloc > 0 ? "recovered" : "ok",
      badge: activeAlloc > 0 ? `ACTIVATED (${activeAlloc}u)` : `QUOTE CAP ${cap}u`,
      subtitle: `${grp.quotes.map(q => q.id).join(", ")} · ${cap}u cap`,
      details: [
        `Tier: Tier 1 · Backup Supplier`,
        `Quote IDs: ${grp.quotes.map(q => `${q.id} (${q.capacity}u @ ${money.format(q.costPerUnit)})`).join("; ")}`,
        activeAlloc > 0 ? `Planned recovery allocation: ${activeAlloc} units (Advisory)` : "Standby recovery option (challenge planning data)",
      ],
    });
  }
  supplierSpecs.forEach((s, idx) => {
    nodes.push({
      ...s,
      x: -7.2,
      y: 0,
      z: distributeZ(idx, supplierSpecs.length, 4.4),
      sx: 1.45,
      sy: s.status === "disrupted" ? 1.55 : 1.35,
      sz: 1.25,
    });
  });

  // 2. Central Warehouse(s) (Tier 2 at x = -2.2)
  const whLocs = (scenario.locations || []).filter(l => l.kind === "warehouse");
  whLocs.forEach((wh, idx) => {
    const manualSent = (state.dispatches || [])
      .filter(d => d.source === wh.id)
      .reduce((s, d) => s + Number(d.units || 0), 0);
    const whQuotes = (scenario.quotes || []).filter(q => q.source === wh.id);
    const recSent = recActions
      .filter(a => a.recovery_source_id === wh.id)
      .reduce((s, a) => s + Number(a.recommended_quantity || 0), 0);
    const remaining = Math.max(0, Number(wh.stock || 0) - manualSent);
    nodes.push({
      id: `wh-${wh.id}`,
      rawId: wh.id,
      layer: "warehouse",
      kind: "warehouse",
      label: wh.name,
      shortLabel: wh.name,
      status: recSent > 0 || manualSent > 0 ? "recovered" : (remaining > 0 ? "ok" : "warn"),
      badge: `RESERVE ${remaining}u`,
      subtitle: `${remaining}/${wh.stock} reserve · WH tx ${recSent + manualSent}u`,
      details: [
        `Tier: Tier 2 · Central Warehouse`,
        `Opening reserve: ${wh.stock} units · Remaining after manual dispatch: ${remaining} units`,
        `Transfer quotes: ${whQuotes.length ? whQuotes.map(q => `${q.id} (${q.capacity}u @ ${money.format(q.costPerUnit)})`).join("; ") : "None"}`,
        recSent > 0 ? `OR-Tools planned transfers: ${recSent} units` : "No automated transfer executed (advisory)",
      ],
      x: -2.2,
      y: 0,
      z: distributeZ(idx, whLocs.length, 3.5),
      sx: 1.8,
      sy: 1.15,
      sz: 1.55,
    });
  });

  // 3. Retail Shops (Tier 3 at x = +2.4)
  const shopLocs = (scenario.locations || []).filter(l => l.kind === "shop");
  shopLocs.forEach((shop, idx) => {
    const shopOrders = board.filter(o => o.location === shop.id);
    const shopRisks = shopOrders.filter(o => o.atRisk);
    const totalReq = shopOrders.reduce((s, o) => s + Number(o.units || 0), 0);
    const shortUnits = shopRisks.reduce((s, o) => s + Math.max(0, Number(o.units || 0) - Number(o.available || 0)), 0);
    const recIn = recActions
      .filter(a => a.destination_shop === shop.id)
      .reduce((s, a) => s + Number(a.recommended_quantity || 0), 0);
    const isRecovered = shopRisks.length > 0 && shopOrders.every(o => !o.atRisk || recoveredOrders.has(o.id));
    const st = shopRisks.length === 0 ? "ok" : (isRecovered ? "recovered" : "disrupted");
    nodes.push({
      id: `shop-${shop.id}`,
      rawId: shop.id,
      layer: "shops",
      kind: "shop",
      label: shop.name,
      shortLabel: shop.name,
      status: st,
      badge: shopRisks.length ? (isRecovered ? `RECOVERED (+${recIn}u)` : `${shortUnits}u SHORT`) : `COVERED (${shop.stock}u)`,
      subtitle: `Stock ${shop.stock} · Req ${totalReq}`,
      details: [
        `Tier: Tier 3 · Retail Shop`,
        `Opening stock: ${shop.stock} units · Pickup demand: ${totalReq} units (${shopOrders.length} orders)`,
        shopRisks.length ? `Unrecovered risk: ${shopRisks.length} order(s), ${shortUnits} units short` : "All scheduled pickups covered",
        recIn > 0 ? `Planned recovery inbound: +${recIn} units` : "No recovery allocation assigned",
      ],
      x: 2.4,
      y: 0,
      z: distributeZ(idx, shopLocs.length, 4.8),
      sx: 1.35,
      sy: 1.05,
      sz: 1.25,
    });
  });

  // 4. Pickup Destinations / Orders (Tier 4 at x = +7.1)
  board.forEach((order, idx) => {
    const isRec = recoveredOrders.has(order.id);
    const st = !order.atRisk ? "ok" : (isRec ? "recovered" : "disrupted");
    nodes.push({
      id: `pu-${order.id}`,
      rawId: order.id,
      layer: "pickups",
      kind: "pickup",
      label: `${order.id} · ${name(order.location)}`,
      shortLabel: order.id,
      status: st,
      badge: !order.atRisk ? "COVERED" : (isRec ? "RECOVERED" : "AT RISK"),
      subtitle: `${order.units}u · Due ${when(order.due)}`,
      details: [
        `Tier: Tier 4 · Customer Pickup`,
        `Order ID: ${order.id} · Destination: ${name(order.location)}`,
        `Required: ${order.units} units · Available at deadline: ${order.available} units`,
        `Need-by deadline: ${when(order.due)}`,
        `Coverage: ${!order.atRisk ? "Covered by inventory/schedule" : (isRec ? "Recoverable under OR-Tools plan" : "Shortage — at risk")}`,
      ],
      x: 7.1,
      y: 0,
      z: distributeZ(idx, board.length, 7.2),
      sx: 0.72,
      sy: 0.85,
      sz: 0.72,
    });
  });

  const nodeById = new Map(nodes.map(n => [n.id, n]));

  // Connections:
  // A) Actual / Scheduled Supplier Deliveries
  for (const d of (scenario.deliveries || [])) {
    const fromId = d.supplier === scenario.supplier ? "sup-primary" : `sup-backup-${d.supplier}`;
    const toId = `shop-${d.location}`;
    if (!nodeById.has(fromId) || !nodeById.has(toId)) continue;
    const isCanc = deliveryCancelled(d, scenario, state.cancelled);
    const tr = trackerById.get(d.id);
    const isDelayed = Boolean(tr && (tr.delay_minutes > 0 || tr.status === "Delayed" || tr.alert_tone === "warn"));
    const status = isCanc ? "disrupted" : (isDelayed ? "warn" : "ok");
    edges.push({
      id: `del-${d.id}`,
      kind: "delivery",
      from: fromId,
      to: toId,
      label: `${d.id}: ${d.units}u${isCanc ? " (Cancelled)" : (isDelayed ? ` (+${tr.delay_minutes}m)` : "")}`,
      status,
      dashed: false,
    });
  }

  // B) Planned / Recovery Routes (Quotes + OR-Tools + Manual Dispatches)
  for (const q of (scenario.quotes || [])) {
    const fromId = q.kind === "warehouse_transfer" ? `wh-${q.source}` : `sup-backup-${q.source}`;
    if (!nodeById.has(fromId)) continue;
    for (const destId of (q.destinations || [])) {
      const toId = `shop-${destId}`;
      if (!nodeById.has(toId)) continue;
      const recUnits = recActions
        .filter(a => a.quote_id === q.id && a.destination_shop === destId)
        .reduce((s, a) => s + Number(a.recommended_quantity || 0), 0);
      const manualUnits = (state.dispatches || [])
        .filter(d => d.quote === q.id && d.location === destId)
        .reduce((s, d) => s + Number(d.units || 0), 0);
      edges.push({
        id: `plan-${q.id}-${destId}`,
        kind: "planned",
        from: fromId,
        to: toId,
        label: recUnits > 0
          ? `${q.id} Plan: ${recUnits}u`
          : (manualUnits > 0 ? `${q.id} Manual: ${manualUnits}u` : `${q.id} Standby (${q.capacity}u)`),
        status: recUnits > 0 || manualUnits > 0 ? "recovered" : "ok",
        dashed: true,
      });
    }
  }

  // C) Shop -> Pickup fulfillment connections
  for (const order of board) {
    const fromId = `shop-${order.location}`;
    const toId = `pu-${order.id}`;
    if (!nodeById.has(fromId) || !nodeById.has(toId)) continue;
    const isRec = recoveredOrders.has(order.id);
    edges.push({
      id: `ord-${order.id}`,
      kind: "planned",
      from: fromId,
      to: toId,
      label: `${order.id}: ${order.units}u`,
      status: !order.atRisk ? "ok" : (isRec ? "recovered" : "disrupted"),
      dashed: order.atRisk,
    });
  }

  return { nodes, edges };
}

function createProgram(gl, vsSrc, fsSrc) {
  const compile = (type, src) => {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      gl.deleteShader(sh);
      return null;
    }
    return sh;
  };
  const vs = compile(gl.VERTEX_SHADER, vsSrc);
  const fs = compile(gl.FRAGMENT_SHADER, fsSrc);
  if (!vs || !fs) return null;
  const prog = gl.createProgram();
  gl.attachShader(prog, vs);
  gl.attachShader(prog, fs);
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return null;
  return prog;
}

export function createSupplyChain3DPanel(context, deps) {
  const { el, button, badge, panel } = deps;
  const { state } = context;

  const sceneData = build3DSceneData(context);
  const cam = state.map3dCam || (state.map3dCam = { yaw: -0.52, pitch: 0.56, zoom: 1.0, panX: 0, panY: 0 });
  const layers = state.map3dLayers || (state.map3dLayers = {
    suppliers: true,
    warehouse: true,
    shops: true,
    pickups: true,
    deliveries: true,
    planned: true,
  });

  const glCanvas = el("canvas", "map3d-canvas-gl");
  const hudCanvas = el("canvas", "map3d-canvas-hud");
  const modeTag = badge("Initializing…", "neutral");
  modeTag.id = "map3d-renderer-mode";

  const detailCard = el("div", "sc-detail-box", "");
  detailCard.id = "map3d-detail";

  function renderDetail(nodeId) {
    const node = sceneData.nodes.find(n => n.id === nodeId);
    if (!node) {
      detailCard.replaceChildren(el("p", "muted", "Click any 3D factory, warehouse, shop, or pickup beacon to inspect live scenario stock, capacity, and connections."));
      return;
    }
    const relatedEdges = sceneData.edges.filter(e => e.from === node.id || e.to === node.id);
    const tone = node.status === "disrupted" ? "risk" : (node.status === "recovered" ? "recovered" : (node.status === "warn" ? "neutral" : "covered"));
    detailCard.replaceChildren(
      el("div", "tracker-card-head",
        el("strong", "", `${node.label} — ${node.subtitle}`),
        badge(node.badge, tone),
      ),
      el("ul", "ledger",
        ...node.details.map(d => el("li", "", el("span", "", d))),
        ...relatedEdges.map(e => el("li", "", el("span", "code", `${e.kind.toUpperCase()} · ${e.label}`), badge(e.status, e.status === "disrupted" ? "risk" : (e.status === "recovered" ? "recovered" : "covered")))),
      ),
    );
  }
  renderDetail(state.map3dSelectedNodeId || null);

  const stage = el("div", "map3d-stage", glCanvas, hudCanvas);
  stage.id = "map3d-stage";

  const resetBtn = button("Reset Camera", "secondary");
  resetBtn.id = "map3d-reset";
  const fsBtn = button("Fullscreen", "secondary");
  fsBtn.id = "map3d-fullscreen";
  const zoomInBtn = button("+", "secondary");
  zoomInBtn.id = "map3d-zoom-in";
  const zoomOutBtn = button("−", "secondary");
  zoomOutBtn.id = "map3d-zoom-out";

  const layerDefs = [
    { key: "suppliers", label: "Suppliers" },
    { key: "warehouse", label: "Warehouse" },
    { key: "shops", label: "Shops" },
    { key: "pickups", label: "Pickups" },
    { key: "deliveries", label: "Deliveries" },
    { key: "planned", label: "Planned Routes" },
  ];
  const layerControls = layerDefs.map(def => {
    const chk = el("input", "");
    chk.type = "checkbox";
    chk.id = `layer-${def.key}`;
    chk.checked = Boolean(layers[def.key]);
    chk.addEventListener("change", () => {
      layers[def.key] = chk.checked;
      drawFrame(performance.now());
    });
    const lbl = el("label", "map3d-layer-toggle", chk, el("span", "", def.label));
    return lbl;
  });

  const controlsBar = el("div", "tracker-clock-bar",
    el("div", "heading-actions", ...layerControls),
    el("div", "heading-actions", zoomInBtn, zoomOutBtn, resetBtn, fsBtn, modeTag),
  );

  const legend = el("div", "recovery-meta",
    el("span", "", "● Green: Available / On Schedule"),
    el("span", "", "● Amber: Warning / Delayed"),
    el("span", "", "● Red: Disrupted / Shortage"),
    el("span", "", "● Cyan Dashed: Planned Recovery / Transfer"),
    el("span", "", "Solid Line: Scheduled Delivery"),
  );

  const wrapper = panel(
    "2 · Interactive 3D Supply Chain Digital Twin",
    el("div", "recovery-notice",
      el("strong", "", "Schematic 3D digital twin (illustrative positions, not geographic coordinates or live GPS)."),
    ),
    controlsBar,
    stage,
    legend,
    detailCard,
  );
  wrapper.id = "map3d-panel";

  // Safely skip canvas rendering under headless Node.js MockElement where getContext is absent.
  if (typeof glCanvas.getContext !== "function" || typeof hudCanvas.getContext !== "function") {
    modeTag.textContent = "Headless Mode";
    return wrapper;
  }

  let gl = null;
  let glProg = null;
  try {
    gl = glCanvas.getContext("webgl2", { antialias: true }) || glCanvas.getContext("webgl", { antialias: true });
    if (gl) {
      glProg = createProgram(gl, BASE_VERTEX_SRC, BASE_FRAG_SRC);
      if (!glProg) gl = null;
    }
  } catch {
    gl = null;
  }
  const hudCtx = hudCanvas.getContext("2d");
  modeTag.textContent = gl ? "WebGL 3D Active" : "2D Schematic Fallback";
  modeTag.className = gl ? "status covered" : "status neutral";

  let hitRects = [];
  let rafId = 0;

  function statusRgba(status, pulse = 1) {
    if (status === "disrupted") return [0.92 * pulse, 0.24, 0.24, 1];
    if (status === "warn") return [0.96, 0.65, 0.14, 1];
    if (status === "recovered") return [0.22, 0.74, 0.97, 1];
    return [0.1, 0.72, 0.5, 1];
  }

  function statusHex(status) {
    if (status === "disrupted") return "#ef4444";
    if (status === "warn") return "#f59e0b";
    if (status === "recovered") return "#38bdf8";
    return "#10b981";
  }

  function resizeCanvases() {
    const rect = stage.getBoundingClientRect();
    const w = Math.max(280, Math.round(rect.width || 720));
    const h = Math.max(260, Math.round(rect.height || 380));
    if (glCanvas.width !== w || glCanvas.height !== h) {
      glCanvas.width = w;
      glCanvas.height = h;
      hudCanvas.width = w;
      hudCanvas.height = h;
    }
    return { w, h };
  }

  function drawFrame(now) {
    if (!stage.isConnected) return;
    const { w, h } = resizeCanvases();
    const aspect = w / h;
    const proj = mat4Perspective(Math.PI / 4, aspect, 0.5, 80);
    const view = buildViewMatrix(cam);
    const mvp = mat4Multiply(proj, view);
    const pulse = 0.8 + 0.2 * Math.sin(now * 0.005);

    const visibleNodes = sceneData.nodes.filter(n => layers[n.layer]);
    const visibleNodeIds = new Set(visibleNodes.map(n => n.id));
    const visibleEdges = sceneData.edges.filter(
      e => layers[e.kind === "delivery" ? "deliveries" : "planned"] && visibleNodeIds.has(e.from) && visibleNodeIds.has(e.to),
    );

    // 1. WebGL 3D solid geometry pass
    if (gl && glProg) {
      gl.viewport(0, 0, w, h);
      gl.clearColor(0.035, 0.055, 0.11, 1.0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.enable(gl.DEPTH_TEST);

      const verts = [];
      const normals = [];
      const colors = [];

      // Base industrial platform slab
      pushBoxMesh(verts, normals, colors, 0, -0.35, 0, 18.2, 0.35, 11.4, [0.09, 0.14, 0.23, 1]);

      // Buildings
      for (const n of visibleNodes) {
        const col = statusRgba(n.status, n.status === "disrupted" ? pulse : 1);
        const roofCol = n.status === "disrupted" ? [1, 0.35, 0.35, 1] : [col[0] * 0.85, col[1] * 0.85, col[2] * 0.85, 1];
        pushBoxMesh(verts, normals, colors, n.x, 0, n.z, n.sx, n.sy, n.sz, [0.15, 0.22, 0.34, 1]);
        // Accent cap / beacon roof
        pushBoxMesh(verts, normals, colors, n.x, n.sy, n.z, n.sx * 0.92, 0.18, n.sz * 0.92, roofCol);
        if (n.kind === "factory") {
          // Smokestack chimney on factory
          pushBoxMesh(verts, normals, colors, n.x - n.sx * 0.25, n.sy, n.z - n.sz * 0.25, 0.24, 0.72, 0.24, roofCol);
        }
      }

      gl.useProgram(glProg);
      const uMvp = gl.getUniformLocation(glProg, "uMvp");
      gl.uniformMatrix4fv(uMvp, false, mvp);

      const bindBuf = (attrName, data, size) => {
        const loc = gl.getAttribLocation(glProg, attrName);
        if (loc < 0) return null;
        const buf = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, buf);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(data), gl.STATIC_DRAW);
        gl.enableVertexAttribArray(loc);
        gl.vertexAttribPointer(loc, size, gl.FLOAT, false, 0, 0);
        return buf;
      };
      const b1 = bindBuf("aPos", verts, 3);
      const b2 = bindBuf("aNormal", normals, 3);
      const b3 = bindBuf("aColor", colors, 4);
      gl.drawArrays(gl.TRIANGLES, 0, verts.length / 3);
      if (b1) gl.deleteBuffer(b1);
      if (b2) gl.deleteBuffer(b2);
      if (b3) gl.deleteBuffer(b3);
    }

    // 2. HUD Overlay + 2D Fallback Renderer
    if (hudCtx) {
      hudCtx.clearRect(0, 0, w, h);
      if (!gl) {
        hudCtx.fillStyle = "#080d1a";
        hudCtx.fillRect(0, 0, w, h);
      }

      // Draw schematic floor grid lines
      hudCtx.strokeStyle = "rgba(56, 189, 248, 0.12)";
      hudCtx.lineWidth = 1;
      for (let gx = -9; gx <= 9; gx += 2.25) {
        const a = projectPoint(mvp, gx, 0.01, -5.5, w, h);
        const b = projectPoint(mvp, gx, 0.01, 5.5, w, h);
        if (a && b) {
          hudCtx.beginPath();
          hudCtx.moveTo(a.sx, a.sy);
          hudCtx.lineTo(b.sx, b.sy);
          hudCtx.stroke();
        }
      }
      for (let gz = -5; gz <= 5; gz += 2.5) {
        const a = projectPoint(mvp, -9, 0.01, gz, w, h);
        const b = projectPoint(mvp, 9, 0.01, gz, w, h);
        if (a && b) {
          hudCtx.beginPath();
          hudCtx.moveTo(a.sx, a.sy);
          hudCtx.lineTo(b.sx, b.sy);
          hudCtx.stroke();
        }
      }

      // Draw 3D-projected flow paths & animated flow packets
      const nodeMap = new Map(visibleNodes.map(n => [n.id, n]));
      for (const e of visibleEdges) {
        const sNode = nodeMap.get(e.from);
        const tNode = nodeMap.get(e.to);
        if (!sNode || !tNode) continue;
        const p0 = projectPoint(mvp, sNode.x, sNode.sy * 0.55, sNode.z, w, h);
        const p1 = projectPoint(mvp, tNode.x, tNode.sy * 0.55, tNode.z, w, h);
        const pm = projectPoint(mvp, (sNode.x + tNode.x) / 2, Math.max(sNode.sy, tNode.sy) + (e.dashed ? 0.9 : 0.3), (sNode.z + tNode.z) / 2, w, h);
        if (!p0 || !p1 || !pm) continue;

        hudCtx.save();
        hudCtx.strokeStyle = statusHex(e.status);
        hudCtx.lineWidth = e.kind === "delivery" ? 2.4 : 1.7;
        hudCtx.globalAlpha = e.status === "disrupted" ? 0.85 : 0.9;
        if (e.dashed) hudCtx.setLineDash([6, 4]);
        hudCtx.beginPath();
        hudCtx.moveTo(p0.sx, p0.sy);
        hudCtx.quadraticCurveTo(pm.sx, pm.sy, p1.sx, p1.sy);
        hudCtx.stroke();
        hudCtx.setLineDash([]);

        // Animated flow dot along active/recovered/warn paths
        if (e.status !== "disrupted") {
          const t = ((now * 0.00045) + (e.id.length * 0.13)) % 1;
          const mt = 1 - t;
          const fx = mt * mt * p0.sx + 2 * mt * t * pm.sx + t * t * p1.sx;
          const fy = mt * mt * p0.sy + 2 * mt * t * pm.sy + t * t * p1.sy;
          hudCtx.fillStyle = statusHex(e.status);
          hudCtx.beginPath();
          hudCtx.arc(fx, fy, 3.6, 0, Math.PI * 2);
          hudCtx.fill();
        }
        hudCtx.restore();
      }

      // If WebGL is unavailable, render crisp 2D isometric boxes back-to-front
      const projectedNodes = visibleNodes
        .map(n => {
          const base = projectPoint(mvp, n.x, 0, n.z, w, h);
          const top = projectPoint(mvp, n.x, n.sy, n.z, w, h);
          return { node: n, base, top };
        })
        .filter(item => item.base && item.top)
        .sort((a, b) => b.base.depth - a.base.depth);

      if (!gl) {
        for (const item of projectedNodes) {
          const { node: n, base, top } = item;
          const bw = Math.max(26, n.sx * 24 * cam.zoom);
          const bh = Math.max(18, Math.abs(base.sy - top.sy));
          hudCtx.fillStyle = "#162032";
          hudCtx.strokeStyle = statusHex(n.status);
          hudCtx.lineWidth = 2;
          hudCtx.fillRect(top.sx - bw / 2, top.sy, bw, bh);
          hudCtx.strokeRect(top.sx - bw / 2, top.sy, bw, bh);
        }
      }

      // Draw crisp node tags + record hit rects
      hitRects = [];
      for (const item of projectedNodes) {
        const { node: n, top } = item;
        const isSel = state.map3dSelectedNodeId === n.id;
        const col = statusHex(n.status);
        const tagW = Math.max(78, Math.min(132, n.shortLabel.length * 6.5 + 18));
        const tagH = 26;
        const tx = Math.round(top.sx - tagW / 2);
        const ty = Math.round(top.sy - tagH - 6);

        hudCtx.fillStyle = isSel ? "rgba(14, 165, 233, 0.92)" : "rgba(15, 23, 42, 0.88)";
        hudCtx.strokeStyle = isSel ? "#f8fafc" : col;
        hudCtx.lineWidth = isSel ? 2 : 1.25;
        hudCtx.beginPath();
        hudCtx.rect(tx, ty, tagW, tagH);
        hudCtx.fill();
        hudCtx.stroke();

        hudCtx.fillStyle = isSel ? "#082f49" : "#f8fafc";
        hudCtx.font = "600 10.5px monospace";
        hudCtx.textAlign = "center";
        hudCtx.fillText(n.shortLabel, top.sx, ty + 12);

        hudCtx.fillStyle = isSel ? "#082f49" : col;
        hudCtx.font = "600 9.5px monospace";
        hudCtx.fillText(n.subtitle.slice(0, 22), top.sx, ty + 22);

        hitRects.push({
          nodeId: n.id,
          x: tx - 8,
          y: ty - 6,
          w: tagW + 16,
          h: tagH + 34,
        });
      }
    }

    if (typeof requestAnimationFrame === "function") {
      rafId = requestAnimationFrame(drawFrame);
    }
  }

  // Interactive mouse drag (rotate / pan), scroll zoom, click selection
  let dragging = false;
  let moved = false;
  let dragMode = "rotate";
  let lastX = 0;
  let lastY = 0;

  hudCanvas.addEventListener("contextmenu", e => e.preventDefault());
  hudCanvas.addEventListener("pointerdown", e => {
    dragging = true;
    moved = false;
    dragMode = (e.button === 2 || e.shiftKey) ? "pan" : "rotate";
    lastX = e.clientX;
    lastY = e.clientY;
    hudCanvas.setPointerCapture?.(e.pointerId);
  });
  hudCanvas.addEventListener("pointermove", e => {
    if (!dragging) return;
    const dx = e.clientX - lastX;
    const dy = e.clientY - lastY;
    if (Math.abs(dx) > 2 || Math.abs(dy) > 2) moved = true;
    lastX = e.clientX;
    lastY = e.clientY;
    if (dragMode === "pan") {
      cam.panX = Math.max(-8, Math.min(8, cam.panX + dx * 0.02));
      cam.panY = Math.max(-6, Math.min(6, cam.panY - dy * 0.02));
    } else {
      cam.yaw += dx * 0.008;
      cam.pitch = Math.max(0.22, Math.min(1.28, cam.pitch + dy * 0.007));
    }
  });
  hudCanvas.addEventListener("pointerup", e => {
    if (dragging && !moved) {
      const rect = hudCanvas.getBoundingClientRect();
      const px = e.clientX - rect.left;
      const py = e.clientY - rect.top;
      for (let i = hitRects.length - 1; i >= 0; i -= 1) {
        const hr = hitRects[i];
        if (px >= hr.x && px <= hr.x + hr.w && py >= hr.y && py <= hr.y + hr.h) {
          state.map3dSelectedNodeId = hr.nodeId;
          renderDetail(hr.nodeId);
          break;
        }
      }
    }
    dragging = false;
  });
  hudCanvas.addEventListener("wheel", e => {
    e.preventDefault();
    const factor = e.deltaY > 0 ? 0.92 : 1.08;
    cam.zoom = Math.max(0.55, Math.min(2.4, cam.zoom * factor));
  }, { passive: false });

  resetBtn.addEventListener("click", () => {
    cam.yaw = -0.52;
    cam.pitch = 0.56;
    cam.zoom = 1.0;
    cam.panX = 0;
    cam.panY = 0;
  });
  zoomInBtn.addEventListener("click", () => {
    cam.zoom = Math.min(2.4, cam.zoom * 1.15);
  });
  zoomOutBtn.addEventListener("click", () => {
    cam.zoom = Math.max(0.55, cam.zoom * 0.87);
  });
  fsBtn.addEventListener("click", () => {
    if (document.fullscreenElement === wrapper) {
      void document.exitFullscreen?.();
    } else if (typeof wrapper.requestFullscreen === "function") {
      wrapper.requestFullscreen().catch(() => {
        wrapper.classList.toggle("is-fullscreen");
      });
    } else {
      wrapper.classList.toggle("is-fullscreen");
    }
  });

  if (typeof requestAnimationFrame === "function") {
    rafId = requestAnimationFrame(drawFrame);
  }
  return wrapper;
}
