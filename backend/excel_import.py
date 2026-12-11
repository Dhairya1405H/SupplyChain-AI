"""Excel (.xlsx) parsing and validation for Warehouse Dispatch uploads."""

from datetime import date, datetime
from io import BytesIO
import re
from typing import Any
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from backend.operations import pickup_board
from backend.optimizer import OptimizationError, validate_scenario

SOURCE_LABEL = "User-uploaded Excel data"

HEADER_ALIASES: dict[str, str] = {
    "dispatch id": "dispatch_id",
    "dispatch_id": "dispatch_id",
    "id": "dispatch_id",
    "transfer": "dispatch_id",
    "transfer id": "dispatch_id",
    "item": "product",
    "product": "product",
    "item/product": "product",
    "item / product": "product",
    "sku": "product",
    "source": "source",
    "warehouse": "source",
    "from": "source",
    "destination": "destination",
    "receiving shop": "destination",
    "shop": "destination",
    "to": "destination",
    "quantity": "quantity",
    "qty": "quantity",
    "units": "quantity",
    "dispatch date": "dispatch_date",
    "dispatch_date": "dispatch_date",
    "dispatch": "dispatch_date",
    "expected arrival": "eta",
    "expected arrival / eta": "eta",
    "expected_arrival": "eta",
    "eta": "eta",
    "arrival": "eta",
    "status": "status",
}

REQUIRED_FIELDS = ("dispatch_id", "source", "destination", "quantity", "eta")


class ExcelParseError(Exception):
    """Raised when an uploaded file cannot be opened as a valid .xlsx workbook."""


def _normalize_header(raw: Any) -> str | None:
    if raw is None:
        return None
    cleaned = " ".join(str(raw).strip().lower().split())
    return HEADER_ALIASES.get(cleaned)


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _parse_quantity(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 1 else None
    if isinstance(value, float):
        if value.is_integer() and value >= 1:
            return int(value)
        return None
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isdecimal():
            parsed = int(stripped)
            return parsed if parsed >= 1 else None
    return None


def _parse_date_or_datetime(value: Any, *, allow_datetime: bool = True) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%dT%H:%M") if allow_datetime else value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            if allow_datetime and ("T" in text or " " in text or ":" in text):
                parsed_dt = datetime.fromisoformat(text)
                return parsed_dt.strftime("%Y-%m-%dT%H:%M")
            parsed_d = date.fromisoformat(text[:10] if len(text) == 10 else text)
            return parsed_d.isoformat()
        except ValueError:
            return None
    return None


def parse_and_validate_excel(content: bytes, filename: str) -> dict[str, Any]:
    """Parse an .xlsx file into normalized dispatch rows and validation errors."""
    if not filename.lower().endswith(".xlsx"):
        raise ExcelParseError("Only .xlsx Excel files are supported.")
    if not content:
        raise ExcelParseError("Uploaded Excel file is empty.")

    try:
        workbook = load_workbook(filename=BytesIO(content), data_only=True, read_only=True)
    except (InvalidFileException, BadZipFile, OSError, ValueError, KeyError) as exc:
        raise ExcelParseError(f"Could not read '{filename}' as a valid .xlsx workbook.") from exc

    try:
        if not workbook.sheetnames:
            raise ExcelParseError("Uploaded workbook contains no worksheets.")
        sheet = workbook[workbook.sheetnames[0]]
        sheet_name = sheet.title

        raw_rows = list(sheet.iter_rows(values_only=True))
    finally:
        workbook.close()

    if not raw_rows:
        raise ExcelParseError("Uploaded worksheet is empty.")

    header_row = raw_rows[0]
    column_map: dict[int, str] = {}
    for idx, cell in enumerate(header_row):
        canonical = _normalize_header(cell)
        if canonical and canonical not in column_map.values():
            column_map[idx] = canonical

    missing_columns = [field for field in REQUIRED_FIELDS if field not in column_map.values()]
    errors: list[dict[str, Any]] = []
    if missing_columns:
        errors.append({
            "row": 1,
            "field": "headers",
            "message": "Missing required columns: " + ", ".join(missing_columns) + ".",
        })
        return {
            "filename": filename,
            "sheet_name": sheet_name,
            "source_label": SOURCE_LABEL,
            "valid": False,
            "total_rows": 0,
            "valid_row_count": 0,
            "error_count": len(errors),
            "errors": errors,
            "rows": [],
        }

    parsed_rows: list[dict[str, Any]] = []
    seen_ids: dict[str, int] = {}
    total_non_empty_rows = 0

    for row_num, raw_row in enumerate(raw_rows[1:], start=2):
        if raw_row is None or all(cell is None or str(cell).strip() == "" for cell in raw_row):
            continue
        total_non_empty_rows += 1

        row_data: dict[str, Any] = {}
        for idx, field_name in column_map.items():
            row_data[field_name] = raw_row[idx] if idx < len(raw_row) else None

        row_has_error = False

        dispatch_id = _clean_text(row_data.get("dispatch_id"))
        if not dispatch_id:
            errors.append({"row": row_num, "field": "dispatch_id", "message": f"Row {row_num}: Dispatch ID is required."})
            row_has_error = True
        elif dispatch_id in seen_ids:
            errors.append({
                "row": row_num,
                "field": "dispatch_id",
                "message": f"Row {row_num}: Duplicate Dispatch ID '{dispatch_id}' (first seen on row {seen_ids[dispatch_id]}).",
            })
            row_has_error = True
        else:
            seen_ids[dispatch_id] = row_num

        source = _clean_text(row_data.get("source"))
        if not source:
            errors.append({"row": row_num, "field": "source", "message": f"Row {row_num}: Source is required."})
            row_has_error = True

        destination = _clean_text(row_data.get("destination"))
        if not destination:
            errors.append({"row": row_num, "field": "destination", "message": f"Row {row_num}: Destination is required."})
            row_has_error = True

        quantity = _parse_quantity(row_data.get("quantity"))
        if quantity is None:
            errors.append({
                "row": row_num,
                "field": "quantity",
                "message": f"Row {row_num}: Quantity must be a whole number >= 1.",
            })
            row_has_error = True

        eta = _parse_date_or_datetime(row_data.get("eta"), allow_datetime=True)
        if eta is None:
            errors.append({
                "row": row_num,
                "field": "eta",
                "message": f"Row {row_num}: Expected Arrival / ETA must be a valid date or timestamp.",
            })
            row_has_error = True

        raw_dispatch_date = row_data.get("dispatch_date")
        dispatch_date = ""
        if raw_dispatch_date is not None and _clean_text(raw_dispatch_date) != "":
            parsed_dispatch = _parse_date_or_datetime(raw_dispatch_date, allow_datetime=True)
            if parsed_dispatch is None:
                errors.append({
                    "row": row_num,
                    "field": "dispatch_date",
                    "message": f"Row {row_num}: Dispatch Date must be a valid date or timestamp.",
                })
                row_has_error = True
            else:
                dispatch_date = parsed_dispatch

        product = _clean_text(row_data.get("product"))
        status = _clean_text(row_data.get("status")) or "uploaded"

        if not row_has_error:
            parsed_rows.append({
                "row_number": row_num,
                "dispatch_id": dispatch_id,
                "product": product,
                "source": source,
                "destination": destination,
                "quantity": quantity,
                "dispatch_date": dispatch_date,
                "eta": eta,
                "status": status,
                "source_label": SOURCE_LABEL,
            })

    if total_non_empty_rows == 0:
        errors.append({
            "row": 2,
            "field": "sheet",
            "message": "Uploaded worksheet contains headers but no data rows.",
        })

    return {
        "filename": filename,
        "sheet_name": sheet_name,
        "source_label": SOURCE_LABEL,
        "valid": len(errors) == 0 and len(parsed_rows) > 0,
        "total_rows": total_non_empty_rows,
        "valid_row_count": len(parsed_rows),
        "error_count": len(errors),
        "errors": errors,
        "rows": parsed_rows,
    }


def confirm_excel_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Re-validate confirmed preview rows before returning them as imported dispatches."""
    if not rows:
        raise ExcelParseError("No validated rows provided for import.")

    seen_ids: set[str] = set()
    confirmed: list[dict[str, Any]] = []
    for idx, row in enumerate(rows, start=1):
        dispatch_id = _clean_text(row.get("dispatch_id"))
        source = _clean_text(row.get("source"))
        destination = _clean_text(row.get("destination"))
        quantity = _parse_quantity(row.get("quantity"))
        eta = _parse_date_or_datetime(row.get("eta"), allow_datetime=True)
        if not dispatch_id or not source or not destination or quantity is None or eta is None:
            raise ExcelParseError(f"Confirmed row {idx} is missing required valid fields.")
        if dispatch_id in seen_ids:
            raise ExcelParseError(f"Duplicate Dispatch ID '{dispatch_id}' in import payload.")
        seen_ids.add(dispatch_id)

        raw_dispatch_date = row.get("dispatch_date")
        dispatch_date = ""
        if raw_dispatch_date is not None and _clean_text(raw_dispatch_date) != "":
            parsed_dispatch = _parse_date_or_datetime(raw_dispatch_date, allow_datetime=True)
            if parsed_dispatch is None:
                raise ExcelParseError(f"Confirmed row {idx} has an invalid Dispatch Date.")
            dispatch_date = parsed_dispatch

        confirmed.append({
            "row_number": row.get("row_number", idx + 1),
            "dispatch_id": dispatch_id,
            "product": _clean_text(row.get("product")),
            "source": source,
            "destination": destination,
            "quantity": quantity,
            "dispatch_date": dispatch_date,
            "eta": eta,
            "status": _clean_text(row.get("status")) or "uploaded",
            "source_label": SOURCE_LABEL,
        })

    return {
        "source_label": SOURCE_LABEL,
        "imported_count": len(confirmed),
        "dispatches": confirmed,
    }


WORKBOOK_REQUIRED_SHEETS = ("Stock", "Pickups", "Deliveries", "Quotes")
WORKBOOK_SOURCE_LABEL = "User-uploaded Excel workbook"

STOCK_ALIASES = {
    "id": "id",
    "location id": "id",
    "location_id": "id",
    "location": "id",
    "name": "name",
    "location name": "name",
    "kind": "kind",
    "type": "kind",
    "stock": "stock",
    "opening stock": "stock",
    "units": "stock",
    "quantity": "stock",
}

PICKUP_ALIASES = {
    "id": "id",
    "order id": "id",
    "order_id": "id",
    "pickup id": "id",
    "location": "location",
    "shop": "location",
    "destination": "location",
    "units": "units",
    "quantity": "units",
    "qty": "units",
    "due": "due",
    "deadline": "due",
    "pickup deadline": "due",
}

DELIVERY_ALIASES = {
    "id": "id",
    "delivery id": "id",
    "delivery_id": "id",
    "location": "location",
    "shop": "location",
    "destination": "location",
    "units": "units",
    "quantity": "units",
    "qty": "units",
    "dispatch": "dispatch",
    "dispatch date": "dispatch",
    "eta": "eta",
    "expected arrival": "eta",
    "status": "status",
    "supplier": "supplier",
}

QUOTE_ALIASES = {
    "id": "id",
    "quote id": "id",
    "quote_id": "id",
    "kind": "kind",
    "type": "kind",
    "source": "source",
    "destinations": "destinations",
    "destination": "destinations",
    "capacity": "capacity",
    "eta": "eta",
    "expected arrival": "eta",
    "costperunit": "costPerUnit",
    "cost per unit": "costPerUnit",
    "cost_per_unit": "costPerUnit",
    "rate": "costPerUnit",
}


def _map_sheet_headers(header_row: tuple[Any, ...], aliases: dict[str, str]) -> dict[int, str]:
    column_map: dict[int, str] = {}
    for idx, cell in enumerate(header_row):
        if cell is None:
            continue
        cleaned = " ".join(str(cell).strip().lower().split())
        canonical = aliases.get(cleaned)
        if canonical and canonical not in column_map.values():
            column_map[idx] = canonical
    return column_map


def _parse_non_negative_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        return int(value) if value.is_integer() and value >= 0 else None
    if isinstance(value, str) and value.strip().isdecimal():
        return int(value.strip())
    return None


def _parse_non_negative_number(value: Any) -> int | float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value if value >= 0 else None
    if isinstance(value, str):
        try:
            num = float(value.strip())
            return int(num) if num.is_integer() and num >= 0 else (num if num >= 0 else None)
        except ValueError:
            return None
    return None


def parse_and_validate_workbook(content: bytes, filename: str) -> dict[str, Any]:
    """Parse and validate a 4-sheet Excel workbook (Stock, Pickups, Deliveries, Quotes)."""
    if not filename.lower().endswith(".xlsx"):
        raise ExcelParseError("Only .xlsx Excel files are supported.")
    if not content:
        raise ExcelParseError("Uploaded Excel file is empty.")

    try:
        workbook = load_workbook(filename=BytesIO(content), data_only=True, read_only=True)
    except (InvalidFileException, BadZipFile, OSError, ValueError, KeyError) as exc:
        raise ExcelParseError(f"Could not read '{filename}' as a valid .xlsx workbook.") from exc

    try:
        sheet_lookup = {name.strip().lower(): name for name in workbook.sheetnames}
        missing_sheets = [
            req for req in WORKBOOK_REQUIRED_SHEETS if req.lower() not in sheet_lookup
        ]
        errors: list[dict[str, Any]] = []
        if missing_sheets:
            errors.append({
                "sheet": "Workbook",
                "row": 1,
                "field": "sheets",
                "message": "Missing required sheets: " + ", ".join(missing_sheets) + ".",
            })
            return {
                "filename": filename,
                "source_label": WORKBOOK_SOURCE_LABEL,
                "valid": False,
                "missing_sheets": missing_sheets,
                "error_count": len(errors),
                "errors": errors,
                "stock": [],
                "pickups": [],
                "deliveries": [],
                "quotes": [],
            }

        def read_rows(sheet_key: str) -> list[tuple[Any, ...]]:
            ws = workbook[sheet_lookup[sheet_key.lower()]]
            return list(ws.iter_rows(values_only=True))

        stock_raw = read_rows("Stock")
        pickups_raw = read_rows("Pickups")
        deliveries_raw = read_rows("Deliveries")
        quotes_raw = read_rows("Quotes")
    finally:
        workbook.close()

    # 1. Validate Stock sheet
    stock_rows: list[dict[str, Any]] = []
    stock_ids: set[str] = set()
    shop_ids: set[str] = set()
    if not stock_raw:
        errors.append({"sheet": "Stock", "row": 1, "field": "headers", "message": "Stock sheet is empty."})
    else:
        col_map = _map_sheet_headers(stock_raw[0], STOCK_ALIASES)
        missing_cols = [c for c in ("id", "kind", "stock") if c not in col_map.values()]
        if missing_cols:
            errors.append({
                "sheet": "Stock",
                "row": 1,
                "field": "headers",
                "message": "Stock sheet missing required columns: " + ", ".join(missing_cols) + ".",
            })
        else:
            for row_num, raw in enumerate(stock_raw[1:], start=2):
                if raw is None or all(c is None or str(c).strip() == "" for c in raw):
                    continue
                data = {f: (raw[i] if i < len(raw) else None) for i, f in col_map.items()}
                loc_id = _clean_text(data.get("id"))
                loc_name = _clean_text(data.get("name")) or loc_id
                kind = _clean_text(data.get("kind")).lower()
                qty = _parse_non_negative_int(data.get("stock"))
                row_err = False
                if not loc_id:
                    errors.append({"sheet": "Stock", "row": row_num, "field": "id", "message": f"Stock row {row_num}: id is required."})
                    row_err = True
                elif loc_id in stock_ids:
                    errors.append({"sheet": "Stock", "row": row_num, "field": "id", "message": f"Stock row {row_num}: duplicate location id '{loc_id}'."})
                    row_err = True
                if kind not in ("shop", "warehouse"):
                    errors.append({"sheet": "Stock", "row": row_num, "field": "kind", "message": f"Stock row {row_num}: kind must be 'shop' or 'warehouse'."})
                    row_err = True
                if qty is None:
                    errors.append({"sheet": "Stock", "row": row_num, "field": "stock", "message": f"Stock row {row_num}: stock must be a non-negative integer."})
                    row_err = True
                if not row_err:
                    stock_ids.add(loc_id)
                    if kind == "shop":
                        shop_ids.add(loc_id)
                    stock_rows.append({"id": loc_id, "name": loc_name, "kind": kind, "stock": qty})

    # 2. Validate Pickups sheet
    pickup_rows: list[dict[str, Any]] = []
    pickup_ids: set[str] = set()
    if not pickups_raw:
        errors.append({"sheet": "Pickups", "row": 1, "field": "headers", "message": "Pickups sheet is empty."})
    else:
        col_map = _map_sheet_headers(pickups_raw[0], PICKUP_ALIASES)
        missing_cols = [c for c in ("id", "location", "units", "due") if c not in col_map.values()]
        if missing_cols:
            errors.append({
                "sheet": "Pickups",
                "row": 1,
                "field": "headers",
                "message": "Pickups sheet missing required columns: " + ", ".join(missing_cols) + ".",
            })
        else:
            for row_num, raw in enumerate(pickups_raw[1:], start=2):
                if raw is None or all(c is None or str(c).strip() == "" for c in raw):
                    continue
                data = {f: (raw[i] if i < len(raw) else None) for i, f in col_map.items()}
                o_id = _clean_text(data.get("id"))
                loc_id = _clean_text(data.get("location"))
                units = _parse_quantity(data.get("units"))
                due = _parse_date_or_datetime(data.get("due"), allow_datetime=True)
                row_err = False
                if not o_id:
                    errors.append({"sheet": "Pickups", "row": row_num, "field": "id", "message": f"Pickups row {row_num}: id is required."})
                    row_err = True
                elif o_id in pickup_ids:
                    errors.append({"sheet": "Pickups", "row": row_num, "field": "id", "message": f"Pickups row {row_num}: duplicate pickup id '{o_id}'."})
                    row_err = True
                if not loc_id or (shop_ids and loc_id not in shop_ids):
                    errors.append({"sheet": "Pickups", "row": row_num, "field": "location", "message": f"Pickups row {row_num}: location '{loc_id}' must be a valid shop in Stock sheet."})
                    row_err = True
                if units is None:
                    errors.append({"sheet": "Pickups", "row": row_num, "field": "units", "message": f"Pickups row {row_num}: units must be >= 1."})
                    row_err = True
                if due is None:
                    errors.append({"sheet": "Pickups", "row": row_num, "field": "due", "message": f"Pickups row {row_num}: due must be a valid date/timestamp."})
                    row_err = True
                if not row_err:
                    pickup_ids.add(o_id)
                    pickup_rows.append({"id": o_id, "location": loc_id, "units": units, "due": due})

    # 3. Validate Deliveries sheet
    delivery_rows: list[dict[str, Any]] = []
    delivery_ids: set[str] = set()
    if not deliveries_raw:
        errors.append({"sheet": "Deliveries", "row": 1, "field": "headers", "message": "Deliveries sheet is empty."})
    else:
        col_map = _map_sheet_headers(deliveries_raw[0], DELIVERY_ALIASES)
        missing_cols = [c for c in ("id", "location", "units", "dispatch", "eta") if c not in col_map.values()]
        if missing_cols:
            errors.append({
                "sheet": "Deliveries",
                "row": 1,
                "field": "headers",
                "message": "Deliveries sheet missing required columns: " + ", ".join(missing_cols) + ".",
            })
        else:
            for row_num, raw in enumerate(deliveries_raw[1:], start=2):
                if raw is None or all(c is None or str(c).strip() == "" for c in raw):
                    continue
                data = {f: (raw[i] if i < len(raw) else None) for i, f in col_map.items()}
                d_id = _clean_text(data.get("id"))
                loc_id = _clean_text(data.get("location"))
                units = _parse_quantity(data.get("units"))
                dispatch = _parse_date_or_datetime(data.get("dispatch"), allow_datetime=True)
                eta = _parse_date_or_datetime(data.get("eta"), allow_datetime=True)
                status = _clean_text(data.get("status")).lower() or "scheduled"
                supplier = _clean_text(data.get("supplier")) or "Uploaded Supplier"
                row_err = False
                if not d_id:
                    errors.append({"sheet": "Deliveries", "row": row_num, "field": "id", "message": f"Deliveries row {row_num}: id is required."})
                    row_err = True
                elif d_id in delivery_ids:
                    errors.append({"sheet": "Deliveries", "row": row_num, "field": "id", "message": f"Deliveries row {row_num}: duplicate delivery id '{d_id}'."})
                    row_err = True
                if not loc_id or (stock_ids and loc_id not in stock_ids):
                    errors.append({"sheet": "Deliveries", "row": row_num, "field": "location", "message": f"Deliveries row {row_num}: location '{loc_id}' not found in Stock sheet."})
                    row_err = True
                if units is None:
                    errors.append({"sheet": "Deliveries", "row": row_num, "field": "units", "message": f"Deliveries row {row_num}: units must be >= 1."})
                    row_err = True
                if dispatch is None:
                    errors.append({"sheet": "Deliveries", "row": row_num, "field": "dispatch", "message": f"Deliveries row {row_num}: dispatch must be a valid date/timestamp."})
                    row_err = True
                if eta is None:
                    errors.append({"sheet": "Deliveries", "row": row_num, "field": "eta", "message": f"Deliveries row {row_num}: eta must be a valid date/timestamp."})
                    row_err = True
                if dispatch is not None and eta is not None and eta < dispatch:
                    errors.append({"sheet": "Deliveries", "row": row_num, "field": "eta", "message": f"Deliveries row {row_num}: eta cannot be earlier than dispatch."})
                    row_err = True
                if status not in ("scheduled", "in transit"):
                    errors.append({"sheet": "Deliveries", "row": row_num, "field": "status", "message": f"Deliveries row {row_num}: status must be 'scheduled' or 'in transit'."})
                    row_err = True
                if not row_err:
                    delivery_ids.add(d_id)
                    delivery_rows.append({
                        "id": d_id,
                        "location": loc_id,
                        "units": units,
                        "dispatch": dispatch,
                        "eta": eta,
                        "status": status,
                        "supplier": supplier,
                    })

    # 4. Validate Quotes sheet
    quote_rows: list[dict[str, Any]] = []
    quote_ids: set[str] = set()
    if not quotes_raw:
        errors.append({"sheet": "Quotes", "row": 1, "field": "headers", "message": "Quotes sheet is empty."})
    else:
        col_map = _map_sheet_headers(quotes_raw[0], QUOTE_ALIASES)
        missing_cols = [c for c in ("id", "kind", "source", "destinations", "capacity", "eta", "costPerUnit") if c not in col_map.values()]
        if missing_cols:
            errors.append({
                "sheet": "Quotes",
                "row": 1,
                "field": "headers",
                "message": "Quotes sheet missing required columns: " + ", ".join(missing_cols) + ".",
            })
        else:
            for row_num, raw in enumerate(quotes_raw[1:], start=2):
                if raw is None or all(c is None or str(c).strip() == "" for c in raw):
                    continue
                data = {f: (raw[i] if i < len(raw) else None) for i, f in col_map.items()}
                q_id = _clean_text(data.get("id"))
                kind = _clean_text(data.get("kind")) or "backup supplier"
                source = _clean_text(data.get("source"))
                dest_raw = _clean_text(data.get("destinations"))
                destinations = [d.strip() for d in re.split(r"[,/]+", dest_raw) if d.strip()]
                capacity = _parse_non_negative_int(data.get("capacity"))
                eta = _parse_date_or_datetime(data.get("eta"), allow_datetime=True)
                cost = _parse_non_negative_number(data.get("costPerUnit"))
                row_err = False
                if not q_id:
                    errors.append({"sheet": "Quotes", "row": row_num, "field": "id", "message": f"Quotes row {row_num}: id is required."})
                    row_err = True
                elif q_id in quote_ids:
                    errors.append({"sheet": "Quotes", "row": row_num, "field": "id", "message": f"Quotes row {row_num}: duplicate quote id '{q_id}'."})
                    row_err = True
                if not source:
                    errors.append({"sheet": "Quotes", "row": row_num, "field": "source", "message": f"Quotes row {row_num}: source is required."})
                    row_err = True
                if not destinations or (shop_ids and any(d not in shop_ids for d in destinations)):
                    errors.append({"sheet": "Quotes", "row": row_num, "field": "destinations", "message": f"Quotes row {row_num}: destinations must reference valid shop IDs."})
                    row_err = True
                if capacity is None:
                    errors.append({"sheet": "Quotes", "row": row_num, "field": "capacity", "message": f"Quotes row {row_num}: capacity must be a non-negative integer."})
                    row_err = True
                if eta is None:
                    errors.append({"sheet": "Quotes", "row": row_num, "field": "eta", "message": f"Quotes row {row_num}: eta must be a valid date/timestamp."})
                    row_err = True
                if cost is None:
                    errors.append({"sheet": "Quotes", "row": row_num, "field": "costPerUnit", "message": f"Quotes row {row_num}: costPerUnit must be a non-negative number."})
                    row_err = True
                if not row_err:
                    quote_ids.add(q_id)
                    quote_rows.append({
                        "id": q_id,
                        "kind": kind,
                        "source": source,
                        "destinations": destinations,
                        "capacity": capacity,
                        "eta": eta,
                        "costPerUnit": cost,
                    })

    return {
        "filename": filename,
        "source_label": WORKBOOK_SOURCE_LABEL,
        "valid": len(errors) == 0 and len(stock_rows) > 0,
        "missing_sheets": [],
        "error_count": len(errors),
        "errors": errors,
        "stock": stock_rows,
        "pickups": pickup_rows,
        "deliveries": delivery_rows,
        "quotes": quote_rows,
    }


def confirm_workbook_import(
    stock: list[dict[str, Any]],
    pickups: list[dict[str, Any]],
    deliveries: list[dict[str, Any]],
    quotes: list[dict[str, Any]],
) -> dict[str, Any]:
    """Validate and evaluate an in-memory 4-sheet workbook import without modifying data/pickups.json."""
    if not stock:
        raise ExcelParseError("Stock sheet must contain at least one location.")

    start_candidates = [p["due"][:10] for p in pickups] + [d["dispatch"][:10] for d in deliveries]
    start_date = min(start_candidates) if start_candidates else date.today().isoformat()
    supplier_name = deliveries[0]["supplier"] if deliveries else "Uploaded Supplier"

    scenario = {
        "name": "User-uploaded Excel Workbook",
        "start": start_date,
        "days": 7,
        "product": "Uploaded Item",
        "supplier": supplier_name,
        "budget": 100000,
        "locations": stock,
        "orders": pickups,
        "deliveries": deliveries,
        "quotes": quotes,
    }
    try:
        validate_scenario(scenario)
    except OptimizationError as exc:
        raise ExcelParseError(f"Workbook validation failed: {exc}") from exc

    board = pickup_board(scenario, cancelled=False)
    at_risk_count = sum(1 for row in board if row["atRisk"])
    return {
        "source_label": WORKBOOK_SOURCE_LABEL,
        "stock_count": len(stock),
        "pickup_count": len(pickups),
        "delivery_count": len(deliveries),
        "quote_count": len(quotes),
        "covered_count": len(board) - at_risk_count,
        "at_risk_count": at_risk_count,
        "scenario": scenario,
        "stock": stock,
        "pickups": pickups,
        "deliveries": deliveries,
        "quotes": quotes,
    }
