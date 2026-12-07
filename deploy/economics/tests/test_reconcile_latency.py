import importlib.util
import json
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("reconcile_latency", ROOT / "reconcile_latency.py")
module = importlib.util.module_from_spec(spec)
assert spec and spec.loader
sys.modules[spec.name] = module
spec.loader.exec_module(module)


class LatencyReconcileTests(unittest.TestCase):
    def sample_document(self):
        return {
            "schema_version": 1,
            "measurement_id": "synthetic-measurement",
            "deployment_id": "synthetic-deployment",
            "source_commit": "a" * 40,
            "policy_revision": "policy-v1",
            "site": "site-a",
            "task_family": "pick",
            "verified_setup_id": "setup-a",
            "start_utc": "2026-01-01T00:00:00Z",
            "end_utc": "2026-01-01T01:00:00Z",
            "sample_plan_frozen_utc": "2025-12-31T23:00:00Z",
            "planned_sample_ids": [f"sample-{i}" for i in range(1, 5)],
            "telemetry_complete": True,
            "samples": [
                {"sample_id": f"sample-{i}", "observed_utc": f"2026-01-01T00:0{i}:00Z",
                 "end_to_end_ms": i * 10, "queue_ms": i, "outcome": outcome,
                 "safety_intervention": i == 3}
                for i, outcome in enumerate(("ISSUED", "ISSUED", "FAILED", "HOLD"), start=1)
            ],
        }

    def test_computes_nearest_rank_percentiles_and_preserves_scope(self):
        report = module.reconcile(self.sample_document(), "b" * 64)
        self.assertEqual(report["status"], "READY_FOR_REVIEW")
        self.assertEqual(report["end_to_end_ms"], {"p50": "20.000", "p95": "40.000", "p99": "40.000"})
        self.assertEqual(report["queue_ms"], {"p50": "2.000", "p95": "4.000", "p99": "4.000"})
        self.assertEqual(report["error_count"], 1)
        self.assertEqual(report["safety_intervention_count"], 1)
        self.assertEqual(report["outcome_counts"]["ISSUED"], 2)
        self.assertEqual(report["source_sha256"], "b" * 64)
        self.assertTrue(report["sample_inventory_complete"])
        self.assertFalse(report["source_authenticity_verified"])

    def test_incomplete_telemetry_remains_unknown(self):
        doc = self.sample_document()
        doc["telemetry_complete"] = False
        report = module.reconcile(doc, "b" * 64)
        self.assertEqual(report["status"], "UNKNOWN")
        self.assertFalse(report["telemetry_complete_operator_assertion"])

    def test_rejects_duplicate_ids_bad_scope_and_out_of_window_samples(self):
        doc = self.sample_document()
        doc["samples"].append(doc["samples"][0])
        self.assertEqual(module.reconcile(doc, "b" * 64)["status"], "INVALID")
        doc = self.sample_document()
        doc["samples"][0]["observed_utc"] = "2026-01-01T02:00:00Z"
        self.assertTrue(any("within the frozen UTC window" in e for e in module.reconcile(doc, "b" * 64)["errors"]))

    def test_missing_planned_sample_keeps_status_unknown(self):
        doc = self.sample_document()
        doc["samples"].pop()
        report = module.reconcile(doc, "b" * 64)
        self.assertEqual(report["status"], "UNKNOWN")
        self.assertEqual(report["missing_sample_ids"], ["sample-4"])
        self.assertFalse(report["sample_inventory_complete"])

    def test_rejects_unplanned_samples_and_late_frozen_sample_plan(self):
        doc = self.sample_document()
        doc["samples"][0]["sample_id"] = "unexpected"
        self.assertTrue(any("absent from the frozen sample plan" in e
                            for e in module.reconcile(doc, "b" * 64)["errors"]))
        doc = self.sample_document()
        doc["sample_plan_frozen_utc"] = "2026-01-01T00:00:00Z"
        self.assertTrue(any("must precede the measurement start" in e
                            for e in module.reconcile(doc, "b" * 64)["errors"]))

    def test_rejects_negative_latency_and_unexpected_fields(self):
        doc = self.sample_document()
        doc["samples"][0]["queue_ms"] = -1
        self.assertEqual(module.reconcile(doc, "b" * 64)["status"], "INVALID")
        doc = self.sample_document()
        doc["extra"] = "not allowed"
        self.assertEqual(module.reconcile(doc, "b" * 64)["status"], "INVALID")

    def test_cli_reads_exact_source_bytes_and_writes_private_report_once(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "samples.json"
            source.write_text(json.dumps(self.sample_document()), encoding="utf-8")
            output = root / "report.json"
            command = [sys.executable, str(ROOT / "reconcile_latency.py"), str(source), "--output", str(output)]
            first = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(report["source_sha256"], __import__("hashlib").sha256(source.read_bytes()).hexdigest())
            second = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertEqual(second.returncode, 2)
            self.assertIn("refusing overwrite", second.stderr)

    def test_cli_rejects_symlink_input(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "target.json"
            target.write_text(json.dumps(self.sample_document()), encoding="utf-8")
            link = root / "linked.json"
            link.symlink_to(target)
            result = subprocess.run([sys.executable, str(ROOT / "reconcile_latency.py"), str(link)],
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 2)
            self.assertIn("regular non-symlink", result.stdout)


if __name__ == "__main__":
    unittest.main()
