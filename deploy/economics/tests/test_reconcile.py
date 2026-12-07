import importlib.util
import json
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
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

    def test_shared_cost_requires_hashed_allocation_basis(self):
        record = self.fixture()
        row = record["cost_records"][0]
        row["allocation_mode"] = "SHARED"
        report = reconcile_module.reconcile(record)
        self.assertEqual(report["status"], "INVALID")
        self.assertTrue(any("allocation_basis_ref" in error for error in report["errors"]))
        self.assertTrue(any("allocation_basis_sha256" in error for error in report["errors"]))

    def test_direct_cost_rejects_allocation_basis_metadata(self):
        record = self.fixture()
        row = record["cost_records"][0]
        row["allocation_basis_ref"] = "governed://example/allocation"
        row["allocation_basis_sha256"] = "a" * 64
        report = reconcile_module.reconcile(record)
        self.assertEqual(report["status"], "INVALID")
        self.assertTrue(any("DIRECT cost must not declare an allocation basis" in error
                            for error in report["errors"]))

    def test_malformed_unhashable_fields_return_invalid_instead_of_crashing(self):
        record = self.fixture()
        record["cost_records"][0]["source_ref"] = ["bad"]
        record["cost_records"][0]["allocation_mode"] = ["DIRECT"]
        record["attempts"][0]["outcome"] = ["ISSUED"]
        record["receipts"][0]["status"] = ["ISSUED"]
        report = reconcile_module.reconcile(record)
        self.assertEqual(report["status"], "INVALID")

    def test_report_is_reproducible(self):
        record = self.fixture()
        first = reconcile_module.reconcile(record)
        second = reconcile_module.reconcile(reconcile_module.load_json(ROOT / "fixtures/synthetic-complete.json"))
        self.assertEqual(first["report_sha256"], second["report_sha256"])

    def test_input_reader_rejects_symlinks_directories_and_oversized_files(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "target.json"
            target.write_text("{}", encoding="utf-8")
            link = root / "linked.json"
            link.symlink_to(target)
            with self.assertRaisesRegex(ValueError, "regular non-symlink"):
                reconcile_module.load_json(link)
            with self.assertRaisesRegex(ValueError, "regular non-symlink"):
                reconcile_module.load_json(root)
            oversized = root / "oversized.json"
            oversized.write_bytes(b" " * (reconcile_module.MAX_INPUT_BYTES + 1))
            with self.assertRaisesRegex(ValueError, "exceeds the"):
                reconcile_module.load_json(oversized)

    def test_input_reader_rejects_nonstandard_and_deep_json(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            nonstandard = root / "nan.json"
            nonstandard.write_text('{"amount":NaN}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "invalid JSON constant"):
                reconcile_module.load_json(nonstandard)
            deeply_nested = root / "deep.json"
            deeply_nested.write_text("[" * 10000 + "0" + "]" * 10000, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "valid bounded JSON"):
                reconcile_module.load_json(deeply_nested)

    def test_cli_report_is_private_deterministic_and_never_overwritten(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "report.json"
            command = [sys.executable, str(ROOT / "reconcile.py"),
                       str(ROOT / "fixtures/synthetic-complete.json"), "--output", str(output)]
            first = subprocess.run(command, check=True, capture_output=True, text=True, timeout=30)
            self.assertEqual(first.stdout, "")
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
            original = output.read_bytes()
            second = subprocess.run(command, check=False, capture_output=True, text=True, timeout=30)
            self.assertEqual(second.returncode, 2)
            self.assertIn("refusing overwrite", second.stderr)
            self.assertEqual(output.read_bytes(), original)

    def test_cli_report_rejects_symlink_without_touching_target(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "target.json"
            target.write_text("preserve this\n", encoding="utf-8")
            output = root / "report.json"
            output.symlink_to(target)
            result = subprocess.run(
                [sys.executable, str(ROOT / "reconcile.py"),
                 str(ROOT / "fixtures/synthetic-complete.json"), "--output", str(output)],
                check=False, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("refusing overwrite", result.stderr)
            self.assertEqual(target.read_text(encoding="utf-8"), "preserve this\n")


if __name__ == "__main__":
    unittest.main()
