# Save the Orders — SupplyChain-AI

## 1. Project Overview

This repository extends the supplied **Synapse_kit3** starter project (`Save the Orders`) with a deterministic recovery optimization backend.

A small retailer has customer pickup orders promised across two shops (**Rau shop** and **Vijay Nagar shop**). When the primary supplier (**Central Cable Supply**) cancels scheduled deliveries during a disruption window, managers must decide how to use available warehouse stock, backup supplier quotes, time, and budget to save as many pickup promises as possible—and know which orders remain at risk.

The system preserves the original **Pickup Desk** and **Warehouse Report CLI** while adding an **OR-Tools CP-SAT** recovery planner that recommends cost-effective transfer and backup-supplier actions without executing any real purchases or transfers.

---

## 2. Architecture

- **Frontend (`index.html`, `desk.mjs`, `operations.mjs`, `desk.css`):** Static browser UI with three workspaces (**Purchasing**, **Shop staff**, and **Warehouse**) operating on `data/pickups.json`, plus a **Generate Recovery Plan** integration that calls the FastAPI backend. `operations.mjs` implements the projection and dispatch rules, and `desk.mjs` wires the three workspaces to one browser session.
- **FastAPI Backend (`backend/main.py`, `backend/schemas.py`, `backend/loader.py`, `backend/operations.py`, `backend/config.py`):** Mirrors the `operations.mjs` pickup-board and dispatch rules in Python, validates inputs with Pydantic, enables local CORS for the frontend, and exposes recovery planning endpoints.
- **OR-Tools Recovery Optimizer (`backend/optimizer.py`):** Deterministic single-worker CP-SAT model (`num_search_workers=1`) that evaluates recovery allocations across warehouse transfers and backup supplier quotes, then cross-checks results against `pickup_board()`.
- **Strict Dataset Separation:**
  - `data/pickups.json` powers the interactive **Pickup Desk** frontend and the **FastAPI** backend/optimizer. It holds opening balances, scheduled deliveries, pickup promises, and quotes in local Indore/IST time (`YYYY-MM-DDTHH:MM`).
  - `data/*.csv` (`demand.csv`, `lane_quotes.csv`, `orders.csv`, `products.csv`, `stock.csv`, `suppliers.csv`, `warehouses.csv`) and `data/scenario.json` power the original **Warehouse Report CLI** (`plan.py`). The lane quote sheet lists delivery time in days from booking, maximum units, and rate per unit; `stock.csv` holds the opening balance just before Day 1. Field notes are in [DEVLOG.md](DEVLOG.md).
  - The two datasets and their business rules are never merged.
- **Original Warehouse Report CLI (`plan.py`, `sheets.py`, `projection.py`, `report.py`, `stock_report.py`, `explain.py`):** Remains independently functional using the Python standard library and writes `out/report.html`.

---

## 3. Features

- **Pickup Desk Projection & Dispatch Rules (`operations.mjs` / `backend/operations.py`):**
  - A supplier pause cancels scheduled dispatches from that supplier whose `dispatch` date falls inside `[start, start + days)`.
  - Arrivals already `in transit` still count; incoming stock becomes available at its `eta`.
  - Shops check whole pickups in `(due, id)` deadline order. An order that cannot be filled by its deadline is marked at risk and leaves existing stock available for later pickups at that shop.
  - Manual dispatches draw from warehouse opening stock, remaining quote capacity across shops, and remaining budget.
- **Purchasing Workspace:** Displays the supplier disruption toggle (**Record supplier cancellation** / **Reset supplier status**), shortage timeline by shop and date, scheduled supplier deliveries, recovery quotes, and the **Recovery recommendation** panel.
- **Shop Staff Workspace:** Shows per-shop pickup queues, stock checks (`Covered` vs `Short`), and incoming manual warehouse transfers.
- **Warehouse Workspace & Manual Dispatch:** Records manual transfers from warehouse stock (`Q-17`), enforcing warehouse stock, route capacity, and remaining budget limits via `operations.mjs`.
- **Generate Recovery Plan:** Calls `POST http://127.0.0.1:8010/api/recovery/plan`, guards against duplicate clicks while loading, handles network/HTTP errors safely, clears stale plans when supplier status is toggled, and displays:
  - Solver status, summary counts (already covered, newly recovered, remaining at risk, units recovered), and budget breakdown.
  - Recommended recovery actions with quote ID, source, destination, quantity, ETA, cost, and supported order IDs.
  - Per-order statuses (`Already covered`, `Newly recovered`, `Still at risk`) and constraint-based reasons for any unrecovered orders.
- **Lexicographic Optimization Priorities (`backend/optimizer.py`):**
  1. **Maximize fully recovered pickup orders.**
  2. **Maximize total recovered pickup units** (tie-breaker for equal order counts).
  3. **Minimize total recovery cost** (tie-breaker for equal orders and units).
  4. **Minimize total dispatched units** (avoids redundant zero-cost shipments).
- **Recommendation-Only Behavior:** Plans are computed on an in-memory copy of `data/pickups.json`. Clicking **Generate Recovery Plan** never modifies inventory, records dispatches, or executes purchases or transfers.

---

## 4. Prerequisites and Windows Setup

- **Python:** 3.11+ (project virtual environment located at `.venv\Scripts\python.exe`)
  - Third-party packages imported by `backend/` and `tests/`: `fastapi`, `uvicorn`, `pydantic`, `ortools` (plus `httpx` required by `fastapi.testclient.TestClient` in `tests/`).
- **Node.js:** v26+ (required only for running the JS parity and frontend integration tests)

Verify tools in PowerShell from `D:\SupplyChain-AI`:

```powershell
.\.venv\Scripts\python.exe --version
node --version
```

For a **fresh clone** on Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install fastapi uvicorn ortools pydantic httpx
```

---

## 5. Running the Application (Two Terminals)

Start the **FastAPI backend** in Terminal 1 (`D:\SupplyChain-AI`):

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8010
```

Start the **Pickup Desk frontend** in Terminal 2 (`D:\SupplyChain-AI`):

```powershell
.\.venv\Scripts\python.exe -m http.server 8000 --bind 127.0.0.1
```

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/) in a browser.

---

## 6. API Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/health` | Service health check (`{"status": "ok", ...}`). |
| `GET` | `/api/scenario` | Returns the loaded `data/pickups.json` scenario. |
| `GET` | `/api/pickups?cancelled=false` | Computes the pickup board, timeline days, and delivery statuses. |
| `GET` | `/api/optimize` | Runs `optimize_recovery` with query parameters (`cancelled`, `strategy`, `budget`, `min_pickups`). |
| `POST` | `/api/optimize` | Runs `optimize_recovery` with optional what-if overrides (`order_deadlines`, `quote_etas`, `quote_capacities`, `protected_orders`). |
| `POST` | `/api/recovery/plan` | Runs the lexicographic recovery planner and returns actions, order statuses, budget summary, and unrecovered order reasons. |

Example `POST /api/recovery/plan` request (PowerShell):

```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8010/api/recovery/plan" `
  -Method Post `
  -ContentType "application/json" `
  -Body '{"supplier_disruption": true}'
```

---

## 7. Demo Workflow

1. Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/) in **Purchasing** and confirm all `6 / 6` pickups are initially covered.
2. Click **Record supplier cancellation** to simulate the 7-day disruption; the first shortage appears at **Rau shop** (`PU-216` on `26 Mar, 12:00`, 6 units short).
3. Click **Generate Recovery Plan** to request the OR-Tools recommendation from the FastAPI backend and review the recommended transfers/backup orders, budget impact, and order statuses.
4. Click **Reset supplier status** to restore the original schedule and clear the prior recommendation.
5. Optionally use **Switch workspace** to inspect **Shop staff** queues or record manual transfers in **Warehouse** (all manual state lives in the browser session; refreshing resets the page).

See [START-HERE.md](START-HERE.md) for the original manual-only walkthrough, [PS.md](PS.md) for the challenge brief, [DEVLOG.md](DEVLOG.md) for field notes, and [IDEAS.md](IDEAS.md) for potential follow-on ideas.

---

## 8. Testing & Original Warehouse Report CLI

Run the full Python test suite (backend API, OR-Tools optimizer, JS parity, and frontend integration wrapper):

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Run the Node.js frontend integration tests directly:

```powershell
node --test tests\frontend_desk.test.mjs
```

Run the original Warehouse Report CLI (reads `data/*.csv` and `data/scenario.json`, prints one summary row per product and warehouse, and writes `out/report.html` with purchase orders and daily figures; Day 1 is the scenario's start date and the sample puts `S3` offline for a week):

```powershell
.\.venv\Scripts\python.exe plan.py
```

Pass an alternate scenario JSON as the first positional argument, choose an input folder with `--data`, or set a custom report path with `--output`:

```powershell
.\.venv\Scripts\python.exe plan.py data\scenario.json --data data --output out\report.html
```

---

## 9. Data Disclaimer & Limitations

- **Recommendation only:** No purchase order, supplier booking, or warehouse transfer is executed automatically by this application.
- **Challenge planning data:** Opening balances, pickup deadlines, quote capacities, unit costs, and ETAs in `data/pickups.json` are challenge-provided planning figures, not verified live supplier availability.
- **No external AI/ML calls:** Recovery optimization is 100% deterministic using OR-Tools CP-SAT.
