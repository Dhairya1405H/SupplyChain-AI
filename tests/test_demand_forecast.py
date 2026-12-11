"""Focused backend tests for hybrid demand forecasting, leakage checks, fallback, W1-P08, and dataset separation."""

import csv
from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.config import DEFAULT_PICKUPS_PATH
from backend.demand_forecast import (
    DEFAULT_DEMAND_CSV_PATH,
    DemandForecastError,
    _assert_chronological_disjoint,
    clear_demand_forecast_cache,
    generate_demand_forecast,
)
from backend.main import app
from backend.schemas import DemandForecastResponse


class DemandForecastUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_demand_forecast_cache()

    def test_w1_p08_selected_and_captures_weekend_spike(self) -> None:
        result = generate_demand_forecast(horizon_days=7)

        self.assertEqual(result["history_start"], "2026-12-23")
        self.assertEqual(result["history_end"], "2027-03-22")
        self.assertEqual(result["history_days"], 90)
        self.assertEqual(result["total_training_rows"], 3240)
        self.assertEqual(result["forecast_start"], "2027-03-23")
        self.assertEqual(result["forecast_end"], "2027-03-29")
        self.assertEqual(result["horizon_days"], 7)
        self.assertEqual(result["series_count"], 36)

        # Only W1-P08 clears > 0.25 in BOTH MAE and RMSE on chronological inner validation.
        self.assertEqual(result["ml_selected_count"], 1)
        self.assertEqual(result["historical_mean_fallback_count"], 35)
        self.assertEqual(
            result["validation_summary"]["inner_validation_gate"]["ml_selected_series"],
            ["W1-P08"],
        )

        by_id = {item["series_id"]: item for item in result["series_forecasts"]}
        w1_p08 = by_id["W1-P08"]
        self.assertEqual(w1_p08["selected_model"], "HistGradientBoostingRegressor")
        self.assertGreater(
            w1_p08["inner_val_baseline_mae"] - w1_p08["inner_val_hgbr_mae"], 0.25
        )
        self.assertGreater(
            w1_p08["inner_val_baseline_rmse"] - w1_p08["inner_val_hgbr_rmse"], 0.25
        )
        self.assertGreater(w1_p08["weekend_avg_predicted"], 20.0)
        self.assertLess(w1_p08["weekday_avg_predicted"], 7.0)
        self.assertEqual(len(w1_p08["daily_forecasts"]), 7)
        self.assertIsNotNone(w1_p08.get("explainability"))
        self.assertTrue(w1_p08["explainability"]["passed_mae_gate"])
        self.assertTrue(w1_p08["explainability"]["passed_rmse_gate"])
        self.assertGreater(w1_p08["explainability"]["historical_weekend_delta"], 20.0)
        self.assertIn("weekend", w1_p08["explainability"]["primary_driver"].lower())

        # Model-level explainability: permutation importances & honest limitations.
        exp = result.get("model_explainability")
        self.assertIsNotNone(exp)
        self.assertEqual(len(exp["feature_importances"]), 4)
        self.assertAlmostEqual(
            sum(f["importance_share_pct"] for f in exp["feature_importances"]),
            100.0,
            delta=0.5,
        )
        self.assertGreaterEqual(len(exp["model_limitations"]), 4)
        limitations_joined = " ".join(exp["model_limitations"]).lower()
        self.assertIn("no live supplier feeds", limitations_joined)
        self.assertIn("not guaranteed future accuracy", limitations_joined)
        self.assertIn("real-world generalization", limitations_joined)
        self.assertIn("w1-p08", exp["ml_selection_summary"].lower())
        self.assertIn("35 of 36", exp["fallback_selection_summary"])

        # Honest out-of-sample holdout check confirms hybrid beats baseline without test leakage.
        holdout = result["validation_summary"]["out_of_sample_holdout"]
        self.assertIsNotNone(holdout)
        self.assertEqual(holdout["ml_selected_series"], ["W1-P08"])
        self.assertLess(holdout["hybrid_mae"], holdout["baseline_mae"])
        self.assertLess(holdout["hybrid_rmse"], holdout["baseline_rmse"])
        self.assertLessEqual(holdout["hybrid_mae"], holdout["hgbr_mae"])

    def test_non_seasonal_and_constant_series_fall_back_to_historical_mean(self) -> None:
        result = generate_demand_forecast(horizon_days=7)
        by_id = {item["series_id"]: item for item in result["series_forecasts"]}

        for sid in ("W1-P06", "W1-P07", "W2-P09", "W3-P10", "W1-P01", "W2-P05"):
            item = by_id[sid]
            self.assertEqual(item["selected_model"], "historical_mean")
            for day in item["daily_forecasts"]:
                self.assertEqual(day["predicted_units"], item["historical_mean"])

    def test_gate_requires_both_mae_and_rmse_above_threshold(self) -> None:
        # Using real data/demand.csv: if threshold exceeds W1-P08's observed gain, all 36 series fall back.
        default_res = generate_demand_forecast(horizon_days=7, improvement_threshold=0.25)
        self.assertEqual(default_res["ml_selected_count"], 1)

        high_thresh_res = generate_demand_forecast(horizon_days=7, improvement_threshold=10.0)
        self.assertEqual(high_thresh_res["ml_selected_count"], 0)
        self.assertEqual(high_thresh_res["historical_mean_fallback_count"], 36)
        self.assertTrue(
            all(item["selected_model"] == "historical_mean" for item in high_thresh_res["series_forecasts"])
        )

    def test_leakage_checks_and_future_target_invariance(self) -> None:
        # Overlapping or reversed splits must raise DemandForecastError.
        with self.assertRaises(DemandForecastError):
            _assert_chronological_disjoint(
                [{"date": date(2027, 3, 10)}],
                [{"date": date(2027, 3, 10)}],
                "overlap_test",
            )
        with self.assertRaises(DemandForecastError):
            _assert_chronological_disjoint(
                [{"date": date(2027, 3, 11)}],
                [{"date": date(2027, 3, 10)}],
                "reversed_test",
            )

        # Mutating future/holdout rows (days 71..90) must not alter outer_train ML gate selection (days 57..70).
        base_res = generate_demand_forecast(horizon_days=7)
        with tempfile.TemporaryDirectory() as tmpdir:
            mutated_csv = Path(tmpdir) / "demand_mutated_future.csv"
            with DEFAULT_DEMAND_CSV_PATH.open("r", encoding="utf-8", newline="") as src:
                rows = list(csv.DictReader(src))
            for r in rows:
                if r["date"] >= "2027-03-03":
                    r["units"] = "999"
            with mutated_csv.open("w", encoding="utf-8", newline="") as dst:
                writer = csv.DictWriter(dst, fieldnames=["date", "warehouse", "product", "units"])
                writer.writeheader()
                writer.writerows(rows)

            mut_res = generate_demand_forecast(horizon_days=7, csv_path=mutated_csv)
            self.assertEqual(
                mut_res["validation_summary"]["out_of_sample_holdout"]["ml_selected_series"],
                base_res["validation_summary"]["out_of_sample_holdout"]["ml_selected_series"],
            )
            self.assertTrue(all(base_res["leakage_checks"].values()))

    def test_missing_or_invalid_csv_raises_forecast_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            missing = Path(tmpdir) / "does_not_exist.csv"
            with self.assertRaises(DemandForecastError) as missing_ctx:
                generate_demand_forecast(csv_path=missing)
            self.assertNotIn(str(tmpdir), str(missing_ctx.exception))

            bad_csv = Path(tmpdir) / "bad.csv"
            bad_csv.write_text("date,warehouse,product\n2027-01-01,W1,P01\n", encoding="utf-8")
            with self.assertRaises(DemandForecastError) as bad_ctx:
                generate_demand_forecast(csv_path=bad_csv)
            self.assertIn("missing required columns", str(bad_ctx.exception).lower())

    def test_dataset_separation_and_advisory_flags(self) -> None:
        pickups_before = DEFAULT_PICKUPS_PATH.read_text(encoding="utf-8")
        result = generate_demand_forecast(horizon_days=7)
        pickups_after = DEFAULT_PICKUPS_PATH.read_text(encoding="utf-8")

        self.assertEqual(pickups_before, pickups_after)
        self.assertFalse(result["connected_to_pickup_recovery"])
        self.assertFalse(result["connected_to_automatic_orders"])
        self.assertFalse(result["uses_external_ai_apis"])
        self.assertFalse(result["uses_synthetic_data"])
        self.assertIn("data/demand.csv", result["dataset_source"])
        self.assertIn("Advisory forecast", result["advisory_disclaimer"])


class DemandForecastApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)

    def test_get_demand_forecast_endpoint_and_pickup_isolation(self) -> None:
        resp = self.client.get("/api/demand-forecast")
        self.assertEqual(resp.status_code, 200)
        parsed = DemandForecastResponse(**resp.json())

        self.assertEqual(parsed.series_count, 36)
        self.assertEqual(parsed.horizon_days, 7)
        self.assertEqual(parsed.ml_selected_count, 1)
        self.assertEqual(parsed.historical_mean_fallback_count, 35)
        self.assertFalse(parsed.connected_to_pickup_recovery)
        self.assertFalse(parsed.connected_to_automatic_orders)

        # Verify Pickup Desk and OR-Tools recovery endpoints remain completely isolated & untouched.
        pickups_resp = self.client.get("/api/pickups?cancelled=true")
        self.assertEqual(pickups_resp.status_code, 200)
        self.assertEqual(pickups_resp.json()["scenario"]["product"], "USB-C cable · 1 m")

        rec_resp = self.client.post(
            "/api/recovery/plan",
            json={"supplier_disruption": True},
            headers={"X-User-Role": "purchasing"},
        )
        self.assertEqual(rec_resp.status_code, 200)
        rec_data = rec_resp.json()
        self.assertEqual(rec_data["pickup_summary"]["orders_fully_covered_after_recovery"], 6)
        self.assertEqual(rec_data["total_recovery_cost"], 720)

    def test_endpoint_validates_horizon_and_role(self) -> None:
        bad_horizon = self.client.get("/api/demand-forecast?horizon_days=99")
        self.assertEqual(bad_horizon.status_code, 422)

        bad_role = self.client.get(
            "/api/demand-forecast",
            headers={"X-User-Role": "unauthorized_guest"},
        )
        self.assertEqual(bad_role.status_code, 403)

    def test_endpoint_sanitizes_400_and_500_errors(self) -> None:
        with patch(
            "backend.main.generate_demand_forecast",
            side_effect=DemandForecastError("Historical demand dataset (demand.csv) is not available."),
        ):
            res_400 = self.client.get("/api/demand-forecast")
            self.assertEqual(res_400.status_code, 400)
            self.assertEqual(
                res_400.json()["detail"],
                "Historical demand dataset (demand.csv) is not available.",
            )

        with patch(
            "backend.main.generate_demand_forecast",
            side_effect=RuntimeError("Traceback C:\\secret\\path\\leak"),
        ):
            res_500 = self.client.get("/api/demand-forecast")
            self.assertEqual(res_500.status_code, 500)
            detail = res_500.json()["detail"]
            self.assertNotIn("Traceback", detail)
            self.assertNotIn("secret", detail)
            self.assertEqual(detail, "Demand forecast service failed due to an internal error.")
