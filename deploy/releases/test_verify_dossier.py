import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import verify_dossier  # noqa: E402


def build_valid_dossier(**overrides: Any) -> dict[str, Any]:
    """Construct a valid, hash-pinned worldos-decision-dossier/v1 fixture."""
    dossier: dict[str, Any] = {
        "schema_version": verify_dossier.SCHEMA_VERSION,
        "job_label": "warehouse-shelf-inspection-001",
        "policy_revision": "policy-rev-2026-12-07",
        "epistemic_boundaries": {
            "draft_only": True,
            "assertions_authenticated": False,
            "note": "Offline artifact only; does not prove field truth.",
        },
        "software_readiness": {
            "ci_gate": "PASS_LOCAL_DRAFT",
            "zero_gpu_labs": "PASS_LOCAL_DRAFT",
        },
        "technical_evidence": {
            "planner_mode": "deterministic_replay",
            "metrics": {"constraint_violations": 0, "latency_ms": 14.2},
        },
        "human_meaning_review": {
            "review_status": "draft_awaiting_meaning_review",
            "findings_ledger_claims_allowed": False,
            "governed_review_receipt_sha256": None,
        },
        "external_validation_boundary": {
            "gates": [
                {
                    "id": gate_id,
                    "status": "NOT_RUN",
                    "governed_evidence_ref": None,
                    "evidence_sha256": None,
                }
                for gate_id in verify_dossier.REQUIRED_EXTERNAL_GATE_IDS
            ]
        },
    }
    dossier.update(overrides)
    dossier["dossier_sha256"] = verify_dossier.compute_dossier_sha256(dossier)
    return dossier


class VerifyDossierTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_json(self, name: str, payload: dict[str, Any]) -> Path:
        path = self.root / name
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return path

    def _run_cli(self, *args: str) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            exit_code = verify_dossier.main(list(args))
        return exit_code, stdout.getvalue(), stderr.getvalue()

    def test_1_valid_dossier_passes_with_exit_0_and_draft_only_verdict(self) -> None:
        dossier = build_valid_dossier()
        path = self._write_json("valid_dossier.json", dossier)

        # Text output mode
        code, out, err = self._run_cli(str(path))
        self.assertEqual(code, 0, msg=f"unexpected stderr: {err}")
        self.assertEqual(err, "")
        self.assertIn("INTEGRITY_VERIFIED_DRAFT_ONLY", out)
        self.assertIn("assertions_authenticated: false", out)
        self.assertIn(dossier["dossier_sha256"], out)
        self.assertIn("does NOT prove identity, production operation, or physical field truth", out)

        # JSON output mode
        code_json, out_json, err_json = self._run_cli(str(path), "--json")
        self.assertEqual(code_json, 0, msg=f"unexpected stderr: {err_json}")
        self.assertEqual(err_json, "")
        report = json.loads(out_json)
        self.assertEqual(report["verdict"], "INTEGRITY_VERIFIED_DRAFT_ONLY")
        self.assertFalse(report["assertions_authenticated"])
        self.assertEqual(report["dossier_sha256"], dossier["dossier_sha256"])
        self.assertEqual(
            report["external_gates_not_run"],
            sorted(verify_dossier.REQUIRED_EXTERNAL_GATE_IDS),
        )
        self.assertIn("physical field truth", report["boundary_note"])

    def test_2_single_byte_tamper_in_job_label_or_technical_evidence_fails_closed(self) -> None:
        base = build_valid_dossier()

        # Tamper 1: single character change in job_label
        tampered_label = copy.deepcopy(base)
        tampered_label["job_label"] = "warehouse-shelf-inspection-002"
        path_label = self._write_json("tampered_label.json", tampered_label)
        code, out, err = self._run_cli(str(path_label))
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("dossier_sha256 mismatch", err)

        # Tamper 2: single-byte change in technical_evidence
        tampered_tech = copy.deepcopy(base)
        tampered_tech["technical_evidence"]["metrics"]["constraint_violations"] = 1
        path_tech = self._write_json("tampered_tech.json", tampered_tech)
        code, out, err = self._run_cli(str(path_tech))
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("dossier_sha256 mismatch", err)

    def test_3_duplicate_json_key_fails_closed(self) -> None:
        dossier = build_valid_dossier()
        serialized = json.dumps(dossier)
        # Inject a duplicate top-level key before the closing brace
        dup_text = serialized[:-1] + ', "job_label": "injected-duplicate-label"}'
        path = self.root / "duplicate_key.json"
        path.write_text(dup_text, encoding="utf-8")

        code, out, err = self._run_cli(str(path))
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("duplicate JSON key", err)

    def test_4_forged_findings_ledger_claims_allowed_without_governed_receipt_fails_closed(self) -> None:
        for bad_receipt in (None, "", "   ", "not-a-sha256", "A" * 64):
            with self.subTest(bad_receipt=bad_receipt):
                dossier = build_valid_dossier(
                    human_meaning_review={
                        "review_status": "accepted_forged",
                        "findings_ledger_claims_allowed": True,
                        "governed_review_receipt_sha256": bad_receipt,
                    }
                )
                path = self._write_json("forged_claims.json", dossier)
                code, out, err = self._run_cli(str(path))
                self.assertEqual(code, 1)
                self.assertEqual(out, "")
                self.assertIn("governed_review_receipt_sha256", err)

    def test_5_forged_external_gate_pass_without_governed_evidence_fails_closed(self) -> None:
        cases = [
            ("missing_both", None, None),
            ("missing_hash", "s3://governed-bucket/evidence-001.json", None),
            ("missing_ref", "", "a" * 64),
            ("bad_hash_format", "s3://governed-bucket/evidence-001.json", "z" * 64),
        ]
        for label, ref, digest in cases:
            with self.subTest(case=label):
                gates = [
                    {
                        "id": gate_id,
                        "status": "NOT_RUN",
                        "governed_evidence_ref": None,
                        "evidence_sha256": None,
                    }
                    for gate_id in verify_dossier.REQUIRED_EXTERNAL_GATE_IDS
                ]
                gates[0]["status"] = "PASS"
                gates[0]["governed_evidence_ref"] = ref
                gates[0]["evidence_sha256"] = digest
                dossier = build_valid_dossier(external_validation_boundary={"gates": gates})
                path = self._write_json(f"forged_pass_{label}.json", dossier)
                code, out, err = self._run_cli(str(path))
                self.assertEqual(code, 1)
                self.assertEqual(out, "")
                self.assertIn("claims PASS without", err)

    def test_6_missing_required_external_gate_fails_closed(self) -> None:
        incomplete_gates = [
            {
                "id": gate_id,
                "status": "NOT_RUN",
                "governed_evidence_ref": None,
                "evidence_sha256": None,
            }
            for gate_id in verify_dossier.REQUIRED_EXTERNAL_GATE_IDS[:-1]
        ]
        dossier = build_valid_dossier(external_validation_boundary={"gates": incomplete_gates})
        path = self._write_json("missing_gate.json", dossier)

        code, out, err = self._run_cli(str(path))
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("missing required external validation gate", err)
        self.assertIn("qualified_independent_human_review", err)

    def test_rejects_oversized_file_and_symlink(self) -> None:
        # Oversized file (> 2 MiB)
        oversized = self.root / "oversized.json"
        oversized.write_bytes(b" " * (verify_dossier.MAX_DOSSIER_BYTES + 1))
        code, _, err = self._run_cli(str(oversized))
        self.assertEqual(code, 1)
        self.assertIn("exceeds maximum size", err)

        # Symlink rejection
        target = self._write_json("real.json", build_valid_dossier())
        link = self.root / "link.json"
        os.symlink(target, link)
        code, _, err = self._run_cli(str(link))
        self.assertEqual(code, 1)
        self.assertIn("symlink", err)

    def test_accepts_governed_pass_gate_and_governed_review_receipt_when_valid(self) -> None:
        gates = {
            gate_id: {
                "status": "NOT_RUN",
                "governed_evidence_ref": None,
                "evidence_sha256": None,
            }
            for gate_id in verify_dossier.REQUIRED_EXTERNAL_GATE_IDS
        }
        gates["oidc_identity_gateway"] = {
            "status": "PASS",
            "governed_evidence_ref": "gov://oidc/receipt-2026-12-07",
            "evidence_sha256": "b" * 64,
        }
        dossier = build_valid_dossier(
            human_meaning_review={
                "review_status": "accepted",
                "findings_ledger_claims_allowed": True,
                "governed_review_receipt_sha256": "c" * 64,
            },
            external_validation_boundary=gates,
        )
        path = self._write_json("governed_valid.json", dossier)
        code, out, err = self._run_cli(str(path), "--json")
        self.assertEqual(code, 0, msg=f"unexpected stderr: {err}")
        report = json.loads(out)
        self.assertEqual(report["verdict"], "INTEGRITY_VERIFIED_DRAFT_ONLY")
        self.assertFalse(report["assertions_authenticated"])
        self.assertNotIn("oidc_identity_gateway", report["external_gates_not_run"])
        self.assertEqual(len(report["external_gates_not_run"]), 5)


if __name__ == "__main__":
    unittest.main()
