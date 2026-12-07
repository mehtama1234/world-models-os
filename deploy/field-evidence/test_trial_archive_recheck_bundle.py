from __future__ import annotations

import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys
import unittest
import zipfile

from test_capture_trial_archive_aws_s3 import TrialArchiveAwsS3CaptureTests
from trial_archive_review import create_review
from trial_archive_recheck_bundle import AUTH_FILE_MEMBERS, export_bundle, verify_bundle
from verify_authorized_trial_archive_review import AUTH_FIELDS


class TrialArchiveRecheckBundleTests(unittest.TestCase):
    def setUp(self):
        self.capture = TrialArchiveAwsS3CaptureTests("test_second_profile_rechecks_same_archive_and_writes_bound_report")
        self.capture.setUp()
        self.addCleanup(self.capture.doCleanups)
        self.archive = self.capture.archive
        self.original = self.capture.parent / "original"
        self.recheck = self.capture.parent / "recheck"
        self.report = self.capture.parent / "recheck-report.json"
        self.assertEqual(self.capture._command(self.original, "--profile", "trial-archive-operator",
            "--region", "us-east-1").returncode, 0)
        self.assertEqual(self.capture._recheck_command(self.original, self.recheck,
            self.report).returncode, 0)
        self.key = self.capture.root / "reviewer-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key)], check=True)
        public = Path(str(self.key) + ".pub").read_text().split()
        self.reviewer = "independent-reviewer"
        self.policy = self.capture.root / "reviewers"
        self.policy.write_text(f"{self.reviewer} {public[0]} {public[1]}\n")
        self.policy.chmod(0o600)
        self.policy_sha = hashlib.sha256(self.policy.read_bytes()).hexdigest()
        self.receipt = self.capture.root / "recheck-review.json"
        create_review(self.report, self.receipt, self.key, principal=self.reviewer,
            policy_sha256=self.policy_sha, decision="ACCEPT", observed_utc="2026-12-07T12:00:00Z",
            qualification_ref="qualification-record-ref", rationale_ref="review-rationale-ref")
        self.trust = dict(self.capture.trust)

    def _export(self, path: Path):
        return export_bundle(archive_path=self.archive, capture_dir=self.original,
            recheck_dir=self.recheck, report_path=self.report, review_path=self.receipt,
            allowed_signers_path=self.policy, output_path=path, trust=self.trust,
            reviewer_principal=self.reviewer, reviewer_policy_sha256=self.policy_sha)

    def test_portable_bundle_replays_and_is_deterministic(self):
        one, two = self.capture.parent / "bundle-one.zip", self.capture.parent / "bundle-two.zip"
        result = self._export(one)
        self._export(two)
        self.assertEqual(one.read_bytes(), two.read_bytes())
        self.assertEqual(stat.S_IMODE(one.stat().st_mode), 0o600)
        self.assertEqual(result["decision"], "EXPORTED_VERIFIED_PACKET")
        verified = verify_bundle(bundle_path=one, trust=self.trust, reviewer_principal=self.reviewer,
            reviewer_policy_sha256=self.policy_sha)
        self.assertEqual(verified["decision"], "PASS")
        self.assertEqual(verified["review_decision"], "ACCEPT")
        self.assertFalse(verified["provider_queried"])
        self.assertFalse(verified["offhost_retention_verified"])
        self.assertEqual(verified["member_count"], 19)

    def test_authorized_portable_bundle_carries_replayable_chain(self):
        authorized_receipt = self.capture.root / "authorized-recheck-review.json"
        create_review(self.report, authorized_receipt, self.key, principal=self.reviewer,
            policy_sha256=self.policy_sha, decision="ACCEPT", observed_utc="2026-12-07T12:00:00Z",
            qualification_ref="qualification-record-ref", qualification_policy_sha256="d" * 64,
            rationale_ref="review-rationale-ref")
        root = self.capture.root
        authority_key = root / "qualification-authority-key"
        checkpoint_key = root / "checkpoint-approver-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(authority_key)], check=True)
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(checkpoint_key)], check=True)
        authority_public = Path(str(authority_key) + ".pub").read_text().split()
        checkpoint_public = Path(str(checkpoint_key) + ".pub").read_text().split()
        status_root, checkpoint_root = root / "status-source", root / "checkpoint-source"
        status_root.mkdir()
        checkpoint_root.mkdir()
        authority_signers = status_root / "allowed-signers"
        checkpoint_signers = checkpoint_root / "allowed-signers"
        authority_signers.write_text(f"qualification-authority {authority_public[0]} {authority_public[1]}\n")
        checkpoint_signers.write_text(f"checkpoint-approver {checkpoint_public[0]} {checkpoint_public[1]}\n")
        authority_policy_sha = hashlib.sha256(authority_signers.read_bytes()).hexdigest()
        checkpoint_policy_sha = hashlib.sha256(checkpoint_signers.read_bytes()).hexdigest()

        credential = root / "reviewer-declaration.json"
        credential.write_text(json.dumps({"schema_version": 1, "credential_id": "review-credential-1",
            "reviewer_principal": self.reviewer, "review_allowed_signers_sha256": self.policy_sha,
            "qualification_ref": "qualification-record-ref", "qualification_policy_sha256": "d" * 64,
            "scopes": ["trial_archive_s3_recheck_review"], "valid_from_utc": "2026-12-01T00:00:00Z",
            "valid_until_utc": "2026-12-31T00:00:00Z"}, sort_keys=True, indent=2) + "\n")
        subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(authority_key), "-n",
            "worldos-reviewer-authorization-v1", str(credential)], check=True, capture_output=True)
        credential_signature = Path(str(credential) + ".sig")

        prior_status = status_root / "prior.json"
        prior_status.write_text(json.dumps({"schema_version": 1, "status_id": "reviewer-status-0", "sequence": 1,
            "previous_status_sha256": None, "issued_utc": "2026-12-07T10:30:00Z",
            "valid_until_utc": "2026-12-07T11:30:00Z", "revoked_credentials": []},
            sort_keys=True, indent=2) + "\n")
        subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(authority_key), "-n",
            "worldos-reviewer-authorization-status-v1", str(prior_status)], check=True, capture_output=True)
        prior_status_signature = Path(str(prior_status) + ".sig")
        prior_status_sha = hashlib.sha256(prior_status.read_bytes()).hexdigest()

        status = status_root / "current.json"
        status.write_text(json.dumps({"schema_version": 1, "status_id": "reviewer-status-1", "sequence": 2,
            "previous_status_sha256": prior_status_sha, "issued_utc": "2026-12-07T11:30:00Z",
            "valid_until_utc": "2026-12-07T12:30:00Z", "revoked_credentials": []},
            sort_keys=True, indent=2) + "\n")
        subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(authority_key), "-n",
            "worldos-reviewer-authorization-status-v1", str(status)], check=True, capture_output=True)
        status_signature = Path(str(status) + ".sig")
        status_sha = hashlib.sha256(status.read_bytes()).hexdigest()
        status_history = status_root / "history.json"
        status_history.write_text(json.dumps({"schema_version": 1, "history_id": "reviewer-status-history-1",
            "qualification_authority_principal": "qualification-authority", "statuses": [{
                "status": prior_status.name, "signature": prior_status_signature.name,
                "allowed_signers": authority_signers.name, "principal": "qualification-authority",
                "allowed_signers_sha256": authority_policy_sha, "expected_sha256": prior_status_sha}, {
                "status": status.name, "signature": status_signature.name,
                "allowed_signers": authority_signers.name, "principal": "qualification-authority",
                "allowed_signers_sha256": authority_policy_sha, "expected_sha256": status_sha}]},
            sort_keys=True, indent=2) + "\n")
        status_history_sha = hashlib.sha256(status_history.read_bytes()).hexdigest()

        prior_checkpoint = checkpoint_root / "prior.json"
        prior_checkpoint.write_text(json.dumps({"schema_version": 1, "checkpoint_id": "reviewer-checkpoint-0",
            "minimum_sequence": 1, "previous_checkpoint_sha256": None,
            "authority_allowed_signers_sha256": authority_policy_sha,
            "status_history_manifest_sha256": status_history_sha, "status_tip_sha256": status_sha,
            "status_tip_sequence": 2, "issued_utc": "2026-12-07T11:30:00Z",
            "valid_until_utc": "2026-12-07T12:30:00Z"}, sort_keys=True, indent=2) + "\n")
        prior_checkpoint_sha = hashlib.sha256(prior_checkpoint.read_bytes()).hexdigest()
        prior_checkpoint_signature = Path(str(prior_checkpoint) + ".sig")
        subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(checkpoint_key), "-n",
            "worldos-reviewer-authorization-status-checkpoint-v1", str(prior_checkpoint)], check=True, capture_output=True)

        checkpoint = checkpoint_root / "current.json"
        checkpoint.write_text(json.dumps({"schema_version": 1, "checkpoint_id": "reviewer-checkpoint-1",
            "minimum_sequence": 2, "previous_checkpoint_sha256": prior_checkpoint_sha,
            "authority_allowed_signers_sha256": authority_policy_sha,
            "status_history_manifest_sha256": status_history_sha, "status_tip_sha256": status_sha,
            "status_tip_sequence": 2, "issued_utc": "2026-12-07T11:30:00Z",
            "valid_until_utc": "2026-12-07T12:30:00Z"}, sort_keys=True, indent=2) + "\n")
        checkpoint_sha = hashlib.sha256(checkpoint.read_bytes()).hexdigest()
        checkpoint_signature = Path(str(checkpoint) + ".sig")
        subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(checkpoint_key), "-n",
            "worldos-reviewer-authorization-status-checkpoint-v1", str(checkpoint)], check=True, capture_output=True)
        checkpoint_history = checkpoint_root / "history.json"
        checkpoint_history.write_text(json.dumps({"schema_version": 1, "history_id": "reviewer-checkpoint-history-1",
            "qualification_authority_principal": "qualification-authority", "checkpoints": [{
                "checkpoint": prior_checkpoint.name, "signature": prior_checkpoint_signature.name,
                "allowed_signers": checkpoint_signers.name, "principal": "checkpoint-approver",
                "allowed_signers_sha256": checkpoint_policy_sha,
                "authority_allowed_signers_sha256": authority_policy_sha,
                "expected_sha256": prior_checkpoint_sha}, {
                "checkpoint": checkpoint.name, "signature": checkpoint_signature.name,
                "allowed_signers": checkpoint_signers.name, "principal": "checkpoint-approver",
                "allowed_signers_sha256": checkpoint_policy_sha,
                "authority_allowed_signers_sha256": authority_policy_sha, "expected_sha256": checkpoint_sha}]},
            sort_keys=True, indent=2) + "\n")
        checkpoint_history_sha = hashlib.sha256(checkpoint_history.read_bytes()).hexdigest()
        auth = {
            "credential": credential, "credential_signature": credential_signature,
            "authority_allowed_signers": authority_signers, "authority_principal": "qualification-authority",
            "authority_allowed_signers_sha256": authority_policy_sha, "checkpoint": checkpoint,
            "checkpoint_sha256": checkpoint_sha, "checkpoint_signature": checkpoint_signature,
            "checkpoint_allowed_signers": checkpoint_signers, "checkpoint_principal": "checkpoint-approver",
            "checkpoint_allowed_signers_sha256": checkpoint_policy_sha,
            "checkpoint_history": checkpoint_history, "checkpoint_history_sha256": checkpoint_history_sha,
            "status_history": status_history, "status_history_sha256": status_history_sha,
            "status": status, "status_signature": status_signature,
        }
        self.assertEqual(set(auth), set(AUTH_FIELDS))

        bundle = self.capture.parent / "authorized-bundle.zip"
        created = export_bundle(archive_path=self.archive, capture_dir=self.original,
            recheck_dir=self.recheck, report_path=self.report, review_path=authorized_receipt,
            allowed_signers_path=self.policy, output_path=bundle, trust=self.trust,
            reviewer_principal=self.reviewer, reviewer_policy_sha256=self.policy_sha,
            authorization=auth)
        verified = verify_bundle(bundle_path=bundle, trust=self.trust,
            reviewer_principal=self.reviewer, reviewer_policy_sha256=self.policy_sha,
            authorization=auth)
        self.assertTrue(created["reviewer_scope_authorized"])
        self.assertTrue(verified["reviewer_scope_authorized"])
        self.assertTrue(verified["reviewer_authorization_credential_signature_verified"])
        self.assertEqual(verified["reviewer_authorization_status_sequence"], 2)
        self.assertFalse(verified["reviewer_identity_verified"])
        self.assertFalse(verified["reviewer_qualification_verified"])
        with zipfile.ZipFile(bundle) as archive:
            self.assertTrue(set(AUTH_FILE_MEMBERS.values()).issubset(archive.namelist()))
            self.assertIn("authorization/status-history/prior.json", archive.namelist())
            self.assertIn("authorization/checkpoint-history/prior.json", archive.namelist())
            self.assertNotEqual(archive.read("authorization/status-history/prior.json"),
                archive.read("authorization/checkpoint-history/prior.json"))
        incomplete = self.capture.parent / "authorized-incomplete-bundle.zip"
        with zipfile.ZipFile(bundle, "r") as source, zipfile.ZipFile(incomplete, "w", zipfile.ZIP_STORED) as target:
            for info in source.infolist():
                if info.filename != AUTH_FILE_MEMBERS["status_history"]:
                    target.writestr(info, source.read(info.filename))
        with self.assertRaisesRegex(ValueError, "incomplete authorization chain inventory"):
            verify_bundle(bundle_path=incomplete, trust=self.trust, reviewer_principal=self.reviewer,
                reviewer_policy_sha256=self.policy_sha, authorization=auth)

        resealed = self.capture.parent / "authorized-history-resealed-bundle.zip"
        with zipfile.ZipFile(bundle, "r") as source:
            manifest = json.loads(source.read("manifest.json"))
            contents = {info.filename: source.read(info.filename) for info in source.infolist()
                if info.filename != "manifest.json"}
        history_member = AUTH_FILE_MEMBERS["status_history"]
        contents[history_member] += b" "
        for item in manifest["members"]:
            if item["path"] == history_member:
                item["sha256"] = hashlib.sha256(contents[history_member]).hexdigest()
                item["size_bytes"] = len(contents[history_member])
        with zipfile.ZipFile(resealed, "w", zipfile.ZIP_STORED) as target:
            for name, content in contents.items():
                target.writestr(name, content)
            target.writestr("manifest.json", json.dumps(manifest, sort_keys=True, indent=2) + "\n")
        with self.assertRaisesRegex(ValueError, "does not match its governed digest"):
            verify_bundle(bundle_path=resealed, trust=self.trust, reviewer_principal=self.reviewer,
                reviewer_policy_sha256=self.policy_sha, authorization=auth)
        for relative in ("status-history/prior.json.sig", "checkpoint-history/prior.json.sig"):
            member = f"authorization/{relative}"
            changed_path = self.capture.parent / ("changed-" + relative.replace("/", "-") + ".zip")
            with zipfile.ZipFile(bundle, "r") as source:
                changed_manifest = json.loads(source.read("manifest.json"))
                changed_contents = {info.filename: source.read(info.filename) for info in source.infolist()
                    if info.filename != "manifest.json"}
            changed_contents[member] = b"not a valid signature\n"
            for item in changed_manifest["members"]:
                if item["path"] == member:
                    item["sha256"] = hashlib.sha256(changed_contents[member]).hexdigest()
                    item["size_bytes"] = len(changed_contents[member])
            with zipfile.ZipFile(changed_path, "w", zipfile.ZIP_STORED) as target:
                for name, content in changed_contents.items():
                    target.writestr(name, content)
                target.writestr("manifest.json", json.dumps(changed_manifest, sort_keys=True, indent=2) + "\n")
            with self.assertRaisesRegex(ValueError, "signature verification failed"):
                verify_bundle(bundle_path=changed_path, trust=self.trust, reviewer_principal=self.reviewer,
                    reviewer_policy_sha256=self.policy_sha, authorization=auth)

        cli_bundle = self.capture.parent / "authorized-cli-bundle.zip"
        cli = Path(__file__).with_name("trial_archive_recheck_bundle.py")
        pins = ["--auditor-principal", self.trust["auditor_principal"],
            "--auditor-policy-sha256", self.trust["auditor_policy_sha256"],
            "--seal-principal", self.trust["seal_principal"],
            "--seal-policy-sha256", self.trust["seal_policy_sha256"],
            "--reviewer-principal", self.reviewer, "--reviewer-policy-sha256", self.policy_sha]
        auth_args = [arg for name in AUTH_FIELDS for arg in (f"--{name.replace('_', '-')}", str(auth[name]))]
        created_cli = subprocess.run([sys.executable, str(cli), "create", "--archive", str(self.archive),
            "--capture-dir", str(self.original), "--recheck-dir", str(self.recheck),
            "--recheck-report", str(self.report), "--review", str(authorized_receipt),
            "--allowed-signers", str(self.policy), "--output", str(cli_bundle), *pins, *auth_args],
            capture_output=True, text=True)
        self.assertEqual(created_cli.returncode, 0, created_cli.stderr)
        self.assertTrue(json.loads(created_cli.stdout)["reviewer_scope_authorized"])
        verified_cli = subprocess.run([sys.executable, str(cli), "verify", "--bundle", str(cli_bundle),
            *pins, *auth_args], capture_output=True, text=True)
        self.assertEqual(verified_cli.returncode, 0, verified_cli.stderr)
        cli_result = json.loads(verified_cli.stdout)
        self.assertEqual(cli_result["decision"], "PASS")
        self.assertTrue(cli_result["reviewer_authorization_credential_signature_verified"])
        self.assertFalse(cli_result["reviewer_identity_verified"])
        self.assertFalse(cli_result["reviewer_qualification_verified"])
        for relative in ("status-history/prior.json.sig", "checkpoint-history/prior.json.sig"):
            changed_path = self.capture.parent / ("changed-" + relative.replace("/", "-") + ".zip")
            rejected_cli = subprocess.run([sys.executable, str(cli), "verify", "--bundle", str(changed_path),
                *pins, *auth_args], capture_output=True, text=True)
            self.assertEqual(rejected_cli.returncode, 1, rejected_cli.stderr)
            self.assertIn("signature verification failed", rejected_cli.stderr)

    def test_portable_bundle_rejects_tampered_member(self):
        bundle = self.capture.parent / "bundle.zip"
        self._export(bundle)
        changed = self.capture.parent / "changed.zip"
        with zipfile.ZipFile(bundle, "r") as source, zipfile.ZipFile(changed, "w", zipfile.ZIP_STORED) as target:
            for info in source.infolist():
                data = source.read(info.filename)
                if info.filename == "review/recheck-report.json":
                    data += b" "
                target.writestr(info, data)
        with self.assertRaisesRegex(ValueError, "member digests"):
            verify_bundle(bundle_path=changed, trust=self.trust, reviewer_principal=self.reviewer,
                reviewer_policy_sha256=self.policy_sha)

    def test_portable_bundle_requires_external_trust_pins(self):
        bundle = self.capture.parent / "bundle.zip"
        self._export(bundle)
        with self.assertRaisesRegex(ValueError, "trust pins"):
            verify_bundle(bundle_path=bundle, trust={**self.trust, "seal_policy_sha256": "0" * 64},
                reviewer_principal=self.reviewer, reviewer_policy_sha256=self.policy_sha)

    def test_portable_bundle_rejects_path_traversal_member(self):
        bundle = self.capture.parent / "bundle.zip"
        self._export(bundle)
        changed = self.capture.parent / "traversal.zip"
        with zipfile.ZipFile(bundle, "r") as source, zipfile.ZipFile(changed, "w", zipfile.ZIP_STORED) as target:
            for info in source.infolist():
                name = "../escape" if info.filename == "review/recheck-report.json" else info.filename
                target.writestr(name, source.read(info.filename))
        with self.assertRaisesRegex(ValueError, "unsafe member paths"):
            verify_bundle(bundle_path=changed, trust=self.trust, reviewer_principal=self.reviewer,
                reviewer_policy_sha256=self.policy_sha)

    def test_cli_create_and_verify_round_trip(self):
        script = Path(__file__).with_name("trial_archive_recheck_bundle.py")
        bundle = self.capture.parent / "cli-bundle.zip"
        pins = ["--auditor-principal", self.trust["auditor_principal"],
            "--auditor-policy-sha256", self.trust["auditor_policy_sha256"],
            "--seal-principal", self.trust["seal_principal"],
            "--seal-policy-sha256", self.trust["seal_policy_sha256"],
            "--reviewer-principal", self.reviewer, "--reviewer-policy-sha256", self.policy_sha]
        created = subprocess.run([sys.executable, str(script), "create", "--archive", str(self.archive),
            "--capture-dir", str(self.original), "--recheck-dir", str(self.recheck),
            "--recheck-report", str(self.report), "--review", str(self.receipt),
            "--allowed-signers", str(self.policy), "--output", str(bundle), *pins],
            capture_output=True, text=True)
        self.assertEqual(created.returncode, 0, created.stderr)
        self.assertEqual(json.loads(created.stdout)["decision"], "EXPORTED_VERIFIED_PACKET")
        verified = subprocess.run([sys.executable, str(script), "verify", "--bundle", str(bundle), *pins],
            capture_output=True, text=True)
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual(json.loads(verified.stdout)["decision"], "PASS")


if __name__ == "__main__":
    unittest.main()
