"""Tests for Warehouse Dispatch Excel (.xlsx) upload, validation, preview, and import."""

from datetime import datetime
from io import BytesIO
import unittest

from fastapi.testclient import TestClient
from openpyxl import Workbook

from backend.excel_import import (
    SOURCE_LABEL,
    WORKBOOK_SOURCE_LABEL,
    parse_and_validate_excel,
    parse_and_validate_workbook,
)
from backend.main import app


def make_xlsx_bytes(headers: list[str], rows: list[list[object]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Dispatches"
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def make_workbook_bytes(sheets: dict[str, tuple[list[str], list[list[object]]]]) -> bytes:
    wb = Workbook()
    first = True
    for name, (headers, rows) in sheets.items():
        ws = wb.active if first else wb.create_sheet(title=name)
        ws.title = name
        first = False
        ws.append(headers)
        for row in rows:
            ws.append(row)
    buf = BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


class ExcelImportUnitTests(unittest.TestCase):
    def test_valid_xlsx_with_all_supported_fields(self) -> None:
        content = make_xlsx_bytes(
            [
                "Dispatch ID",
                "Item/Product",
                "Source",
                "Destination",
                "Quantity",
                "Dispatch Date",
                "Expected Arrival / ETA",
                "Status",
            ],
            [
                [
                    "XL-101",
                    "USB-C cable · 1 m",
                    "Indore warehouse",
                    "Rau shop",
                    10,
                    datetime(2027, 3, 26, 8, 0),
                    datetime(2027, 3, 26, 10, 30),
                    "scheduled",
                ],
                [
                    "XL-102",
                    "USB-C cable · 1 m",
                    "Indore warehouse",
                    "Vijay Nagar shop",
                    6,
                    "2027-03-26",
                    "2027-03-26T14:00",
                    "in transit",
                ],
            ],
        )
        result = parse_and_validate_excel(content, "dispatches.xlsx")
        self.assertTrue(result["valid"])
        self.assertEqual(result["source_label"], SOURCE_LABEL)
        self.assertEqual(result["valid_row_count"], 2)
        self.assertEqual(result["error_count"], 0)
        self.assertEqual(result["rows"][0]["dispatch_id"], "XL-101")
        self.assertEqual(result["rows"][0]["eta"], "2027-03-26T10:30")
        self.assertEqual(result["rows"][1]["dispatch_date"], "2027-03-26")

    def test_missing_required_columns_fails_validation(self) -> None:
        content = make_xlsx_bytes(["Dispatch ID", "Source"], [["XL-1", "depot"]])
        result = parse_and_validate_excel(content, "missing_cols.xlsx")
        self.assertFalse(result["valid"])
        self.assertEqual(result["rows"], [])
        self.assertIn("Missing required columns", result["errors"][0]["message"])

    def test_missing_values_invalid_quantities_dates_and_duplicates(self) -> None:
        content = make_xlsx_bytes(
            ["Dispatch ID", "Source", "Destination", "Quantity", "Dispatch Date", "ETA"],
            [
                ["XL-1", "depot", "rau", 5, "2027-03-26", "2027-03-26T10:00"],  # valid
                ["XL-1", "depot", "vijay", 0, "bad-date", "not-eta"],  # duplicate + qty 0 + bad dates
                ["", "", "rau", "abc", "", "2027-03-26T12:00"],  # missing id/source + bad qty
            ],
        )
        result = parse_and_validate_excel(content, "errors.xlsx")
        self.assertFalse(result["valid"])
        self.assertEqual(result["valid_row_count"], 1)
        messages = " | ".join(err["message"] for err in result["errors"])
        self.assertIn("Duplicate Dispatch ID 'XL-1'", messages)
        self.assertIn("Quantity must be a whole number >= 1", messages)
        self.assertIn("Dispatch Date must be a valid date", messages)
        self.assertIn("Expected Arrival / ETA must be a valid date", messages)
        self.assertIn("Dispatch ID is required", messages)
        self.assertIn("Source is required", messages)


class ExcelImportApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def test_preview_and_confirm_workflow(self) -> None:
        content = make_xlsx_bytes(
            ["Dispatch ID", "Source", "Destination", "Quantity", "ETA"],
            [["XL-201", "Indore warehouse", "Rau shop", 8, "2027-03-26T10:00"]],
        )
        preview_resp = self.client.post(
            "/api/warehouse/excel/preview",
            files={"file": ("valid.xlsx", content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        self.assertEqual(preview_resp.status_code, 200)
        preview = preview_resp.json()
        self.assertTrue(preview["valid"])
        self.assertEqual(preview["source_label"], SOURCE_LABEL)

        confirm_resp = self.client.post(
            "/api/warehouse/excel/confirm",
            json={"rows": preview["rows"]},
        )
        self.assertEqual(confirm_resp.status_code, 200)
        confirmed = confirm_resp.json()
        self.assertEqual(confirmed["source_label"], SOURCE_LABEL)
        self.assertEqual(confirmed["imported_count"], 1)
        self.assertEqual(confirmed["dispatches"][0]["dispatch_id"], "XL-201")

    def test_non_xlsx_or_corrupt_file_returns_400(self) -> None:
        resp_csv = self.client.post(
            "/api/warehouse/excel/preview",
            files={"file": ("bad.csv", b"a,b\n1,2\n", "text/csv")},
        )
        self.assertEqual(resp_csv.status_code, 400)
        self.assertIn(".xlsx", resp_csv.json()["detail"])

        resp_corrupt = self.client.post(
            "/api/warehouse/excel/preview",
            files={"file": ("corrupt.xlsx", b"not-a-zip", "application/octet-stream")},
        )
        self.assertEqual(resp_corrupt.status_code, 400)

    def test_confirm_rejects_empty_or_duplicate_rows(self) -> None:
        empty_resp = self.client.post("/api/warehouse/excel/confirm", json={"rows": []})
        self.assertEqual(empty_resp.status_code, 400)

        dup_row = {
            "row_number": 2,
            "dispatch_id": "XL-9",
            "product": "",
            "source": "depot",
            "destination": "rau",
            "quantity": 5,
            "dispatch_date": "",
            "eta": "2027-03-26T10:00",
            "status": "uploaded",
            "source_label": SOURCE_LABEL,
        }
        dup_resp = self.client.post("/api/warehouse/excel/confirm", json={"rows": [dup_row, dup_row]})
        self.assertEqual(dup_resp.status_code, 400)
        self.assertIn("Duplicate Dispatch ID", dup_resp.json()["detail"])


class MultiSheetWorkbookTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def _valid_sheets(self) -> dict[str, tuple[list[str], list[list[object]]]]:
        return {
            "Stock": (
                ["id", "name", "kind", "stock"],
                [
                    ["rau", "Rau shop", "shop", 10],
                    ["depot", "Indore warehouse", "warehouse", 12],
                ],
            ),
            "Pickups": (
                ["id", "location", "units", "due"],
                [
                    ["PU-1", "rau", 8, "2027-03-25T17:00"],
                    ["PU-2", "rau", 8, "2027-03-26T12:00"],
                ],
            ),
            "Deliveries": (
                ["id", "location", "units", "dispatch", "eta", "status", "supplier"],
                [
                    ["PO-1", "rau", 10, "2027-03-25T08:00", "2027-03-25T11:00", "scheduled", "Supplier A"],
                ],
            ),
            "Quotes": (
                ["id", "kind", "source", "destinations", "capacity", "eta", "costPerUnit"],
                [
                    ["Q-1", "warehouse transfer", "depot", "rau", 12, "2027-03-26T10:00", 20],
                ],
            ),
        }

    def test_valid_four_sheet_workbook_preview_and_confirm(self) -> None:
        content = make_workbook_bytes(self._valid_sheets())
        preview_resp = self.client.post(
            "/api/excel/workbook/preview",
            files={"file": ("scenario.xlsx", content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        self.assertEqual(preview_resp.status_code, 200)
        preview = preview_resp.json()
        self.assertTrue(preview["valid"])
        self.assertEqual(preview["source_label"], WORKBOOK_SOURCE_LABEL)
        self.assertEqual(len(preview["stock"]), 2)
        self.assertEqual(len(preview["pickups"]), 2)
        self.assertEqual(len(preview["deliveries"]), 1)
        self.assertEqual(len(preview["quotes"]), 1)

        confirm_resp = self.client.post(
            "/api/excel/workbook/confirm",
            json={
                "stock": preview["stock"],
                "pickups": preview["pickups"],
                "deliveries": preview["deliveries"],
                "quotes": preview["quotes"],
            },
        )
        self.assertEqual(confirm_resp.status_code, 200)
        confirmed = confirm_resp.json()
        self.assertEqual(confirmed["source_label"], WORKBOOK_SOURCE_LABEL)
        self.assertEqual(confirmed["covered_count"], 2)
        self.assertEqual(confirmed["at_risk_count"], 0)

    def test_missing_sheet_fails_validation(self) -> None:
        sheets = self._valid_sheets()
        del sheets["Quotes"]
        content = make_workbook_bytes(sheets)
        result = parse_and_validate_workbook(content, "incomplete.xlsx")
        self.assertFalse(result["valid"])
        self.assertEqual(result["missing_sheets"], ["Quotes"])

    def test_invalid_sheet_rows_reported_with_sheet_name(self) -> None:
        sheets = self._valid_sheets()
        sheets["Pickups"][1].append(["PU-BAD", "unknown_shop", 0, "not-a-date"])
        content = make_workbook_bytes(sheets)
        result = parse_and_validate_workbook(content, "bad_rows.xlsx")
        self.assertFalse(result["valid"])
        self.assertTrue(any(err["sheet"] == "Pickups" for err in result["errors"]))

    def test_workbook_eta_earlier_than_dispatch_fails_validation(self) -> None:
        sheets = self._valid_sheets()
        sheets["Deliveries"][1].append(
            ["PO-BAD", "rau", 5, "2027-03-26T12:00", "2027-03-26T08:00", "scheduled", "Supplier A"]
        )
        content = make_workbook_bytes(sheets)
        result = parse_and_validate_workbook(content, "bad_eta.xlsx")
        self.assertFalse(result["valid"])
        self.assertTrue(
            any(
                err["sheet"] == "Deliveries" and err["field"] == "eta" and "earlier than dispatch" in err["message"]
                for err in result["errors"]
            )
        )

    def test_uploaded_workbook_scenario_consistent_across_all_apis(self) -> None:
        content = make_workbook_bytes(self._valid_sheets())
        preview = self.client.post(
            "/api/excel/workbook/preview",
            files={"file": ("scenario.xlsx", content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        ).json()
        confirmed = self.client.post(
            "/api/excel/workbook/confirm",
            json={
                "stock": preview["stock"],
                "pickups": preview["pickups"],
                "deliveries": preview["deliveries"],
                "quotes": preview["quotes"],
            },
        ).json()
        uploaded_scenario = confirmed["scenario"]

        sm = self.client.post(
            "/api/stock-monitor",
            json={"cancelled": True, "demo_clock": "2027-03-25T09:00", "scenario_override": uploaded_scenario},
        )
        self.assertEqual(sm.status_code, 200)
        self.assertEqual(sm.json()["scenario_name"], "User-uploaded Excel Workbook")
        self.assertEqual(sm.json()["product_summary"]["need_by_order_id"], "PU-2")

        dt = self.client.post(
            "/api/deliveries/tracker",
            json={"cancelled": False, "demo_clock": "2027-03-25T09:00", "scenario_override": uploaded_scenario},
        )
        self.assertEqual(dt.status_code, 200)
        self.assertEqual([d["id"] for d in dt.json()["deliveries"]], ["PO-1"])

        rp = self.client.post(
            "/api/recovery/plan",
            json={"supplier_disruption": True, "scenario_override": uploaded_scenario},
        )
        self.assertEqual(rp.status_code, 200)
        self.assertEqual(rp.json()["scenario_name"], "User-uploaded Excel Workbook")
        self.assertEqual(rp.json()["pickup_summary"]["orders_newly_recovered"], 1)


if __name__ == "__main__":
    unittest.main()
