import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("reconcile", ROOT / "reconcile.py")
reconcile_module = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(reconcile_module)


class EconomicsReconcileTests(unittest.TestCase):
    def fixture(self):
        return reconcile_module.load_json(ROOT / "fixtures/synthetic-complete.json")

    def test_complete_fixture_computes_only_eligible_unique_receipts(self):
        report = reconcile_module.reconcile(self.fixture())
        self.assertEqual(report["status"], "SYNTHETIC_EXAMPLE")
        self.assertEqual(report["evidence_mode"], "SYNTHETIC_FIXTURE")
        self.assertEqual(report["known_cost_total_usd"], "12.000000")
        self.assertEqual(report["eligible_unique_issued_passport_count"], 2)
        self.assertEqual(report["attempt_counts"]["FAILED"], 1)
        self.assertEqual(report["attempt_counts"]["HOLD"], 1)
        self.assertEqual(report["cost_per_1000_certified_decisions_usd"], "6000.000000")
        self.assertEqual(report["excluded_receipts"][0]["artifact_id"], "example-held-1")

    def test_incomplete_billing_keeps_metric_unknown(self):
        record = self.fixture()
        record["cost_sources_complete"] = False
        report = reconcile_module.reconcile(record)
        self.assertEqual(report["status"], "UNKNOWN")
        self.assertIsNone(report["cost_per_1000_certified_decisions_usd"])
        self.assertIn("operator confirmation that all material cost sources are included", report["missing_evidence"])

    def test_declared_only_passport_does_not_enter_denominator(self):
        record = self.fixture()
        record["receipts"] = [record["receipts"][0] | {"eligible_scope_verified": False}]
        report = reconcile_module.reconcile(record)
        self.assertEqual(report["status"], "UNKNOWN")
        self.assertEqual(report["eligible_unique_issued_passport_count"], 0)
        self.assertIsNone(report["cost_per_1000_certified_decisions_usd"])

    def test_duplicate_receipt_id_is_invalid(self):
        record = self.fixture()
        record["receipts"].append(record["receipts"][0])
        report = reconcile_module.reconcile(record)
        self.assertEqual(report["status"], "INVALID")
        self.assertTrue(any("duplicated" in error for error in report["errors"]))

    def test_cost_outside_window_is_invalid(self):
        record = self.fixture()
        record["cost_records"][0]["period_end_utc"] = "2026-01-03T00:00:00Z"
        report = reconcile_module.reconcile(record)
        self.assertEqual(report["status"], "INVALID")
        self.assertTrue(any("contained in the measurement window" in error for error in report["errors"]))

    def test_malformed_unhashable_fields_return_invalid_instead_of_crashing(self):
        record = self.fixture()
        record["cost_records"][0]["source_ref"] = ["bad"]
        record["attempts"][0]["outcome"] = ["ISSUED"]
        record["receipts"][0]["status"] = ["ISSUED"]
        report = reconcile_module.reconcile(record)
        self.assertEqual(report["status"], "INVALID")

    def test_report_is_reproducible(self):
        record = self.fixture()
        first = reconcile_module.reconcile(record)
        second = reconcile_module.reconcile(reconcile_module.load_json(ROOT / "fixtures/synthetic-complete.json"))
        self.assertEqual(first["report_sha256"], second["report_sha256"])


if __name__ == "__main__":
    unittest.main()
