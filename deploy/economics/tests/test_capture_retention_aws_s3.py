import hashlib
import importlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import sys
import subprocess
from datetime import datetime, timedelta, timezone
from tempfile import TemporaryDirectory
import unittest
from contextlib import redirect_stderr, redirect_stdout
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SPEC = importlib.util.spec_from_file_location("capture_retention_aws_s3", ROOT / "capture_retention_aws_s3.py")
capture_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(capture_module)


FAKE_AWS = r'''#!/usr/bin/env python3
import json, os, shutil, sys
from datetime import datetime, timedelta, timezone
args = sys.argv[1:]
log = os.environ.get("WORLDOS_FAKE_AWS_LOG")
if log:
    with open(log, "a", encoding="utf-8") as stream:
        stream.write(json.dumps(args) + "\n")
if os.environ.get("WORLDOS_FAKE_AWS_FAIL") and os.environ["WORLDOS_FAKE_AWS_FAIL"] in args:
    print("synthetic request failure", file=sys.stderr)
    raise SystemExit(17)
if "--version-id" in args:
    i = args.index("--version-id") + 1
    requested_version = args[i]
else:
    requested_version = "version-42"
op = args[args.index("s3api") + 1] if "s3api" in args else (
    args[args.index("kms") + 1] if "kms" in args else "get-caller-identity"
)
bundle = os.environ.get("WORLDOS_FAKE_AWS_BUNDLE")
size = os.path.getsize(bundle) if bundle else 0
retention_expiry = os.environ["WORLDOS_FAKE_AWS_RETENTION_EXPIRY"]
responses = {
  "get-caller-identity": {"UserId":"AROA123:worldos-capture","Account":"123456789012","Arn":"arn:aws:sts::123456789012:assumed-role/worldos-capture/session"},
  "head-object": {"AcceptRanges":"bytes","ContentLength":size,"ContentType":"application/zip","VersionId":requested_version,"ServerSideEncryption":"aws:kms","SSEKMSKeyId":"arn:aws:kms:us-east-1:123456789012:key/example","ObjectLockMode":"COMPLIANCE","ObjectLockRetainUntilDate":retention_expiry},
  "get-object-retention": {"Retention":{"Mode":"COMPLIANCE","RetainUntilDate":retention_expiry}},
  "get-object-legal-hold": {"LegalHold":{"Status":"OFF"}},
  "get-bucket-versioning": {"Status":"Enabled"},
  "get-object-lock-configuration": {"ObjectLockConfiguration":{"ObjectLockEnabled":"Enabled","Rule":{"DefaultRetention":{"Mode":"COMPLIANCE","Days":365}}}},
  "get-bucket-encryption": {"ServerSideEncryptionConfiguration":{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"aws:kms","KMSMasterKeyID":"arn:aws:kms:us-east-1:123456789012:key/example"}}]}},
  "describe-key": {"KeyMetadata":{"Arn":"arn:aws:kms:us-east-1:123456789012:key/example","KeyId":"1234abcd","KeyState":"Enabled","KeyUsage":"ENCRYPT_DECRYPT","Origin":"AWS_KMS","KeySpec":"SYMMETRIC_DEFAULT","KeyManager":"CUSTOMER"}},
  "get-key-rotation-status": {"KeyRotationEnabled":True},
  "get-public-access-block": {"PublicAccessBlockConfiguration":{"BlockPublicAcls":True,"IgnorePublicAcls":True,"BlockPublicPolicy":True,"RestrictPublicBuckets":True}},
  "get-bucket-policy-status": {"PolicyStatus":{"IsPublic":False}},
  "get-object-acl": {"Owner":{"ID":"canonical-owner"},"Grants":[{"Grantee":{"Type":"CanonicalUser","ID":"canonical-owner"},"Permission":"FULL_CONTROL"}]},
  "get-object": {"AcceptRanges":"bytes","ContentLength":size,"VersionId":requested_version,"ServerSideEncryption":"aws:kms"},
}
if "--profile" in args and args[args.index("--profile") + 1] == "independent-reviewer":
    responses["get-caller-identity"]["Arn"] = "arn:aws:sts::123456789012:assumed-role/worldos-independent-reviewer/session"
if op == "get-object":
    shutil.copyfile(bundle, args[-1])
if op == "get-bucket-policy-status" and os.environ.get("WORLDOS_FAKE_AWS_PUBLIC") == "1":
    responses[op]["PolicyStatus"]["IsPublic"] = True
if op == "get-object-acl" and os.environ.get("WORLDOS_FAKE_AWS_EXTERNAL_ACL") == "1":
    responses[op]["Grants"].append({"Grantee":{"Type":"CanonicalUser","ID":"external-account"},"Permission":"READ"})
if op == "head-object" and os.environ.get("WORLDOS_FAKE_AWS_WRONG_VERSION") == "1":
    responses[op]["VersionId"] = "another-version"
if op == "describe-key" and os.environ.get("WORLDOS_FAKE_AWS_KMS_DISABLED") == "1":
    responses[op]["KeyMetadata"]["KeyState"] = "Disabled"
if op == "get-object-retention" and os.environ.get("WORLDOS_FAKE_AWS_RECHECK_RETENTION") == "1" and \
        "--profile" in args and args[args.index("--profile") + 1] == "independent-reviewer":
    responses[op]["Retention"]["RetainUntilDate"] = (
        datetime.fromisoformat(retention_expiry.replace("Z", "+00:00")) + timedelta(days=1)
    ).isoformat().replace("+00:00", "Z")
print(json.dumps(responses[op]))
'''


class CaptureAwsS3RetentionTests(unittest.TestCase):
    def setUp(self):
        self.case = importlib.import_module("test_retention").EconomicsRetentionTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.parent = self.root / "private"
        self.parent.mkdir(mode=0o700)
        self.aws = self.root / "fake-aws"
        self.aws.write_text(FAKE_AWS)
        self.aws.chmod(0o700)
        self.log_path = self.root / "aws-commands.jsonl"
        self.old_env = {name: os.environ.get(name) for name in (
            "WORLDOS_FAKE_AWS_BUNDLE", "WORLDOS_FAKE_AWS_LOG", "WORLDOS_FAKE_AWS_FAIL",
            "WORLDOS_FAKE_AWS_PUBLIC", "WORLDOS_FAKE_AWS_WRONG_VERSION",
            "WORLDOS_FAKE_AWS_EXTERNAL_ACL",
            "WORLDOS_FAKE_AWS_KMS_DISABLED",
            "WORLDOS_FAKE_AWS_RECHECK_RETENTION",
            "WORLDOS_FAKE_AWS_RETENTION_EXPIRY",
        )}
        os.environ["WORLDOS_FAKE_AWS_BUNDLE"] = str(self.case.bundle)
        os.environ["WORLDOS_FAKE_AWS_LOG"] = str(self.log_path)
        os.environ["WORLDOS_FAKE_AWS_RETENTION_EXPIRY"] = (
            (datetime.now(timezone.utc) + timedelta(days=400)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        )
        for name in ("WORLDOS_FAKE_AWS_FAIL", "WORLDOS_FAKE_AWS_PUBLIC", "WORLDOS_FAKE_AWS_WRONG_VERSION",
                     "WORLDOS_FAKE_AWS_EXTERNAL_ACL"):
            os.environ.pop(name, None)
        os.environ.pop("WORLDOS_FAKE_AWS_KMS_DISABLED", None)
        os.environ.pop("WORLDOS_FAKE_AWS_RECHECK_RETENTION", None)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for name, value in self.old_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def _make_reviewer_authorization(self, *, reviewer, review_signers_sha256,
                                     qualification_ref, qualification_policy_sha256,
                                     reviewed_at):
        def key_pair(stem, principal):
            private = self.parent / f"{stem}.key"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(private)],
                           check=True, capture_output=True, timeout=30)
            public = Path(str(private) + ".pub").read_text().split()
            signers = self.parent / f"{stem}.allowed_signers"
            signers.write_text(f"{principal} {public[0]} {public[1]}\n")
            signers.chmod(0o600)
            return private, signers

        def sign(path, private, namespace):
            subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(private), "-n", namespace, str(path)],
                           check=True, capture_output=True, timeout=30)
            signature = Path(str(path) + ".sig")
            signature.chmod(0o600)
            return signature

        def write_json(name, value):
            path = self.parent / name
            path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n")
            path.chmod(0o600)
            return path

        def digest(path):
            return hashlib.sha256(path.read_bytes()).hexdigest()

        authority_key, authority_signers = key_pair("qualification-authority", "qualification-authority")
        authority_digest = digest(authority_signers)
        credential_id = "s3-retention-review-credential"
        credential = write_json("reviewer-credential.json", {
            "schema_version": 1, "credential_id": credential_id,
            "reviewer_principal": reviewer,
            "review_allowed_signers_sha256": review_signers_sha256,
            "qualification_ref": qualification_ref,
            "qualification_policy_sha256": qualification_policy_sha256,
            "scopes": ["economics_retention_review"],
            "valid_from_utc": (reviewed_at - timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
            "valid_until_utc": (reviewed_at + timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
        })
        credential_signature = sign(credential, authority_key, "worldos-reviewer-authorization-v1")

        issued = reviewed_at.replace(microsecond=0)
        expires = issued + timedelta(hours=1)
        status = write_json("reviewer-status.json", {
            "schema_version": 1, "status_id": "s3-retention-review-status", "sequence": 1,
            "previous_status_sha256": None, "issued_utc": issued.isoformat().replace("+00:00", "Z"),
            "valid_until_utc": expires.isoformat().replace("+00:00", "Z"), "revoked_credentials": [],
        })
        status_signature = sign(status, authority_key, "worldos-reviewer-authorization-status-v1")
        status_history = write_json("reviewer-status-history.json", {
            "schema_version": 1, "history_id": "s3-retention-status-history",
            "qualification_authority_principal": "qualification-authority",
            "statuses": [{"status": status.name, "signature": status_signature.name,
                          "allowed_signers": authority_signers.name,
                          "principal": "qualification-authority",
                          "allowed_signers_sha256": authority_digest,
                          "expected_sha256": digest(status)}],
        })
        status_history_digest = digest(status_history)

        checkpoint_key, checkpoint_signers = key_pair("checkpoint-approver", "checkpoint-approver")
        checkpoint_signers_digest = digest(checkpoint_signers)
        checkpoint = write_json("reviewer-status-checkpoint.json", {
            "schema_version": 1, "checkpoint_id": "s3-retention-review-checkpoint",
            "minimum_sequence": 1, "previous_checkpoint_sha256": None,
            "authority_allowed_signers_sha256": authority_digest,
            "status_history_manifest_sha256": status_history_digest,
            "status_tip_sha256": digest(status), "status_tip_sequence": 1,
            "issued_utc": issued.isoformat().replace("+00:00", "Z"),
            "valid_until_utc": expires.isoformat().replace("+00:00", "Z"),
        })
        checkpoint_signature = sign(
            checkpoint, checkpoint_key, "worldos-reviewer-authorization-status-checkpoint-v1",
        )
        checkpoint_digest = digest(checkpoint)
        checkpoint_history = write_json("reviewer-checkpoint-history.json", {
            "schema_version": 1, "history_id": "s3-retention-checkpoint-history",
            "qualification_authority_principal": "qualification-authority",
            "checkpoints": [{"checkpoint": checkpoint.name, "signature": checkpoint_signature.name,
                             "allowed_signers": checkpoint_signers.name, "principal": "checkpoint-approver",
                             "allowed_signers_sha256": checkpoint_signers_digest,
                             "authority_allowed_signers_sha256": authority_digest,
                             "expected_sha256": checkpoint_digest}],
        })
        return {
            "credential": credential, "credential_signature": credential_signature,
            "authority_allowed_signers": authority_signers, "authority_principal": "qualification-authority",
            "authority_allowed_signers_sha256": authority_digest,
            "checkpoint": checkpoint, "checkpoint_sha256": checkpoint_digest,
            "checkpoint_signature": checkpoint_signature, "checkpoint_allowed_signers": checkpoint_signers,
            "checkpoint_principal": "checkpoint-approver",
            "checkpoint_allowed_signers_sha256": checkpoint_signers_digest,
            "checkpoint_history": checkpoint_history, "checkpoint_history_sha256": digest(checkpoint_history),
            "status_history": status_history, "status_history_sha256": status_history_digest,
            "status": status, "status_signature": status_signature,
        }

    def _capture(self, output_dir=None):
        return capture_module.capture(
            bundle_path=self.case.bundle, output_dir=output_dir or self.parent / "s3-capture",
            bucket="worldos-retention-test", key="economics/portable.zip", version_id="version-42",
            minimum_retention_days=365,
            preparer_allowed_signers_sha256=self.case.preparer_sha,
            reviewer_allowed_signers_sha256=self.case.reviewer_sha, aws_cli=str(self.aws),
            profile="acceptance-fixture", region="us-east-1",
        )

    def test_captures_exact_version_provider_policy_restore_and_record_patch(self):
        output = self.parent / "s3-capture"
        manifest = self._capture(output)
        self.assertTrue(manifest["provider_queried"])
        self.assertFalse(manifest["assertions_authenticated"])
        self.assertFalse(manifest["offhost_retention_verified"])
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o700)
        self.assertEqual(hashlib.sha256((output / "retrieved-economics-evidence.zip").read_bytes()).hexdigest(),
                         hashlib.sha256(self.case.bundle.read_bytes()).hexdigest())
        patch = json.loads((output / "retention-record-patch.json").read_text())
        record = json.loads((output / "retention-record.json").read_text())
        self.assertEqual(patch["object"]["version_id"], "version-42")
        self.assertEqual(patch["protection"]["lock_mode"], "COMPLIANCE")
        self.assertEqual(patch["policy"]["minimum_retention_days"], 365)
        self.assertEqual(patch["operator"]["principal"],
                         "arn:aws:sts::123456789012:assumed-role/worldos-capture/session")
        self.assertFalse(record["provider_queried"])
        self.assertFalse(record["assertions_authenticated"])
        self.assertEqual(record["bundle"]["sha256"], self.case._verify(restored=self.case.restored)["bundle_sha256"])
        self.assertEqual({row["kind"] for row in patch["evidence"]},
                         {"provider_object_capture", "access_policy_capture", "restore_capture"})
        self.assertTrue(all(stat.S_IMODE((output / name).stat().st_mode) == 0o600 for name in (
            "provider-object.json", "access-policy.json", "restore.json", "capture-manifest.json",
            "retention-record.json",
            "retention-record-patch.json", "retrieved-economics-evidence.zip")))
        commands = [json.loads(line) for line in self.log_path.read_text().splitlines()]
        self.assertEqual(len(commands), 13)
        self.assertTrue(all("--profile" in command and "acceptance-fixture" in command for command in commands))
        self.assertTrue(all("--region" in command and "us-east-1" in command for command in commands))
        self.assertIn("version-42", commands[1])
        self.assertIn("version-42", commands[-1])
        self.assertIn("kms", commands[7])
        report = capture_module.retention.verify_record(
            self.case.bundle, output / "retention-record.json", output,
            output / "retrieved-economics-evidence.zip",
            preparer_allowed_signers_sha256=self.case.preparer_sha,
            reviewer_allowed_signers_sha256=self.case.reviewer_sha,
            now=max(self.case.now.replace(day=8), datetime.now(timezone.utc)),
        )
        self.assertEqual(report["decision"], "READY_FOR_INDEPENDENT_REVIEW")
        self.assertFalse(report["provider_queried"])
        self.assertFalse(report["offhost_retention_verified"])
        offline_report = capture_module.verify_capture(
            bundle_path=self.case.bundle, capture_dir=output,
            preparer_allowed_signers_sha256=self.case.preparer_sha,
            reviewer_allowed_signers_sha256=self.case.reviewer_sha,
        )
        self.assertEqual(offline_report["decision"], "READY_FOR_OFFLINE_RECORD_REVIEW")
        self.assertEqual(offline_report["record_decision"], "READY_FOR_INDEPENDENT_REVIEW")
        self.assertFalse(offline_report["provider_queried"])

    def test_offline_verifier_rejects_capture_policy_byte_changes(self):
        output = self.parent / "tamper-capture"
        self._capture(output)
        access_path = output / "access-policy.json"
        access = json.loads(access_path.read_text())
        access["bucket_policy_status"]["PolicyStatus"]["IsPublic"] = True
        access_path.write_text(json.dumps(access))
        access_path.chmod(0o600)
        with self.assertRaisesRegex(capture_module.CaptureError, "policy status is public or unknown"):
            capture_module.verify_capture(
                bundle_path=self.case.bundle, capture_dir=output,
                preparer_allowed_signers_sha256=self.case.preparer_sha,
                reviewer_allowed_signers_sha256=self.case.reviewer_sha,
            )

    def test_offline_verifier_fails_closed_on_malformed_provider_response(self):
        output = self.parent / "malformed-capture"
        self._capture(output)
        provider_path = output / "provider-object.json"
        provider = json.loads(provider_path.read_text())
        provider["head_object"] = []
        provider_path.write_text(json.dumps(provider))
        provider_path.chmod(0o600)
        with self.assertRaisesRegex(capture_module.CaptureError, "malformed response objects"):
            capture_module.verify_capture(
                bundle_path=self.case.bundle, capture_dir=output,
                preparer_allowed_signers_sha256=self.case.preparer_sha,
                reviewer_allowed_signers_sha256=self.case.reviewer_sha,
            )

    def test_offline_cli_writes_private_no_overwrite_report(self):
        cli = importlib.import_module("verify_retention_aws_s3_capture")
        capture_dir = self.parent / "cli-capture"
        self._capture(capture_dir)
        report_path = self.parent / "offline-report.json"
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            result = cli.main([
                "--bundle", str(self.case.bundle), "--capture-dir", str(capture_dir),
                "--preparer-allowed-signers-sha256", self.case.preparer_sha,
                "--reviewer-allowed-signers-sha256", self.case.reviewer_sha,
                "--report-out", str(report_path),
            ])
        self.assertEqual(result, 0)
        self.assertEqual(stat.S_IMODE(report_path.stat().st_mode), 0o600)
        self.assertEqual(json.loads(stdout.getvalue())["decision"], "READY_FOR_OFFLINE_RECORD_REVIEW")
        report_bytes = report_path.read_bytes()
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            result = cli.main([
                "--bundle", str(self.case.bundle), "--capture-dir", str(capture_dir),
                "--preparer-allowed-signers-sha256", self.case.preparer_sha,
                "--reviewer-allowed-signers-sha256", self.case.reviewer_sha,
                "--report-out", str(report_path),
            ])
        self.assertEqual(result, 2)
        self.assertEqual(report_path.read_bytes(), report_bytes)
        self.assertIn('"decision": "NOT_RUN"', stderr.getvalue())

    def test_rejects_public_bucket_policy_and_cleans_partial_capture(self):
        os.environ["WORLDOS_FAKE_AWS_PUBLIC"] = "1"
        output = self.parent / "public-capture"
        with self.assertRaisesRegex(capture_module.CaptureError, "policy status is public"):
            self._capture(output)
        self.assertFalse(output.exists())

    def test_rejects_version_mismatch_and_cleans_partial_capture(self):
        os.environ["WORLDOS_FAKE_AWS_WRONG_VERSION"] = "1"
        output = self.parent / "wrong-version-capture"
        with self.assertRaisesRegex(capture_module.CaptureError, "different version ID"):
            self._capture(output)
        self.assertFalse(output.exists())

    def test_rejects_cross_account_acl_grants(self):
        os.environ["WORLDOS_FAKE_AWS_EXTERNAL_ACL"] = "1"
        output = self.parent / "external-acl-capture"
        with self.assertRaisesRegex(capture_module.CaptureError, "beyond the bucket owner's full control"):
            self._capture(output)
        self.assertFalse(output.exists())

    def test_rejects_disabled_kms_key(self):
        os.environ["WORLDOS_FAKE_AWS_KMS_DISABLED"] = "1"
        output = self.parent / "disabled-kms-capture"
        with self.assertRaisesRegex(capture_module.CaptureError, "KMS key is mismatched, disabled"):
            self._capture(output)
        self.assertFalse(output.exists())

    def test_independent_profile_rechecks_exact_version_and_policy(self):
        original = self.parent / "original-capture"
        recheck = self.parent / "independent-capture"
        self._capture(original)
        report = capture_module.recheck_capture(
            bundle_path=self.case.bundle, capture_dir=original, recheck_dir=recheck,
            preparer_allowed_signers_sha256=self.case.preparer_sha,
            reviewer_allowed_signers_sha256=self.case.reviewer_sha,
            aws_cli=str(self.aws), profile="independent-reviewer", region="us-east-1",
        )
        self.assertEqual(report["decision"], "READY_FOR_INDEPENDENT_PROVIDER_RECHECK")
        self.assertTrue(report["distinct_caller_principal_claimed"])
        self.assertNotEqual(report["original_caller_arn"], report["recheck_caller_arn"])
        self.assertEqual(report["recheck_capture_offline_decision"], "READY_FOR_OFFLINE_RECORD_REVIEW")
        for field in ("original_capture_manifest_sha256", "recheck_capture_manifest_sha256"):
            self.assertEqual(len(report[field]), 64)
        self.assertFalse(report["provider_responses_authenticated"])

    def test_cli_recheck_report_can_bind_an_accept_review(self):
        original = self.parent / "cli-original-capture"
        independent = self.parent / "cli-independent-capture"
        provider_report = self.parent / "cli-provider-recheck.json"
        self._capture(original)

        cli = importlib.import_module("verify_retention_aws_s3_capture")
        result = cli.main([
            "--bundle", str(self.case.bundle), "--capture-dir", str(original),
            "--preparer-allowed-signers-sha256", self.case.preparer_sha,
            "--reviewer-allowed-signers-sha256", self.case.reviewer_sha,
            "--recheck-profile", "independent-reviewer",
            "--recheck-output-dir", str(independent), "--region", "us-east-1",
            "--aws-cli", str(self.aws), "--report-out", str(provider_report),
        ])
        self.assertEqual(result, 0)

        operator_report = capture_module.retention.verify_record(
            self.case.bundle, original / "retention-record.json", original,
            original / "retrieved-economics-evidence.zip",
            preparer_allowed_signers_sha256=self.case.preparer_sha,
            reviewer_allowed_signers_sha256=self.case.reviewer_sha,
            now=max(self.case.now.replace(day=8), datetime.now(timezone.utc)),
        )
        operator_report_path = self.parent / "cli-retention-verification.json"
        operator_report_path.write_text(json.dumps(operator_report, sort_keys=True, indent=2) + "\n")
        operator_report_path.chmod(0o600)

        review_module = importlib.import_module("retention_review")
        reviewed_at = datetime.now(timezone.utc)
        assertion_path = self.parent / "cli-retention-review.json"
        review_cli = ROOT / "retention_review.py"
        prepare_args = [
            sys.executable, str(review_cli), "prepare",
            "--record", str(original / "retention-record.json"), "--report", str(operator_report_path),
            "--reviewer-principal", "retention-e2e-reviewer", "--outcome", "ACCEPT",
            "--review-note", "Reviewed the independently rechecked capture.",
            "--reviewed-utc", reviewed_at.isoformat().replace("+00:00", "Z"),
            "--qualification-ref", "credential:test-reviewer",
            "--qualification-policy-sha256", "f" * 64, "--conflict-check-ref", "conflict-check:test",
            "--provider-recheck-report", str(provider_report), "--assertion-out", str(assertion_path),
            "--bundle", str(self.case.bundle), "--restored-bundle",
            str(original / "retrieved-economics-evidence.zip"), "--evidence-root", str(original),
            "--preparer-allowed-signers-sha256", self.case.preparer_sha,
            "--reviewer-allowed-signers-sha256", self.case.reviewer_sha,
        ]
        prepared = subprocess.run(prepare_args, text=True, capture_output=True)
        self.assertEqual(prepared.returncode, 0, prepared.stderr)
        assertion = assertion_path.read_bytes()
        assertion_data = json.loads(assertion)
        self.assertEqual(assertion_data["outcome"], "ACCEPT")
        self.assertEqual(assertion_data["provider_recheck_report_sha256"],
                         hashlib.sha256(provider_report.read_bytes()).hexdigest())

        forged_report = json.loads(operator_report_path.read_text())
        forged_report["offhost_retention_verified"] = True
        forged_report_path = self.parent / "forged-retention-verification.json"
        forged_report_path.write_text(json.dumps(forged_report, sort_keys=True, indent=2) + "\n")
        forged_report_path.chmod(0o600)
        forged_assertion_path = self.parent / "forged-retention-review.json"
        forged_prepare_args = prepare_args.copy()
        forged_prepare_args[forged_prepare_args.index("--report") + 1] = str(forged_report_path)
        forged_prepare_args[forged_prepare_args.index("--assertion-out") + 1] = str(forged_assertion_path)
        forged_prepared = subprocess.run(forged_prepare_args, text=True, capture_output=True)
        self.assertEqual(forged_prepared.returncode, 2)
        self.assertIn("verification report differs from the deterministic current report", forged_prepared.stderr)
        self.assertFalse(forged_assertion_path.exists())

        review_key, review_signers = self.case.packet_case._make_key("retention-e2e-reviewer")
        signature_path = self.case.packet_case._sign(
            assertion, review_key, review_module.NAMESPACE, "s3-integration-review",
        )
        authorization = {
            **self._make_reviewer_authorization(
                reviewer="retention-e2e-reviewer",
                review_signers_sha256=hashlib.sha256(review_signers.read_bytes()).hexdigest(),
                qualification_ref="credential:test-reviewer",
                qualification_policy_sha256="f" * 64, reviewed_at=reviewed_at,
            ),
        }
        review_signers.chmod(0o600)
        signature_path.chmod(0o600)
        for value in authorization.values():
            if isinstance(value, Path):
                value.chmod(0o600)
        verify_args = [
            sys.executable, str(review_cli), "verify",
            "--bundle", str(self.case.bundle), "--restored-bundle", str(original / "retrieved-economics-evidence.zip"),
            "--record", str(original / "retention-record.json"), "--evidence-root", str(original),
            "--report", str(operator_report_path), "--assertion", str(assertion_path),
            "--signature", str(signature_path), "--allowed-signers", str(review_signers),
            "--preparer-allowed-signers-sha256", self.case.preparer_sha,
            "--reviewer-allowed-signers-sha256", self.case.reviewer_sha,
            "--review-allowed-signers-sha256", hashlib.sha256(review_signers.read_bytes()).hexdigest(),
            "--provider-recheck-report", str(provider_report), "--report-out", str(self.parent / "signed-review-report.json"),
        ]
        for arg_name, auth_key in (
            ("reviewer-credential", "credential"),
            ("reviewer-credential-signature", "credential_signature"),
            ("qualification-authority-allowed-signers", "authority_allowed_signers"),
            ("qualification-authority-principal", "authority_principal"),
            ("qualification-authority-allowed-signers-sha256", "authority_allowed_signers_sha256"),
            ("reviewer-status-checkpoint", "checkpoint"),
            ("reviewer-status-checkpoint-sha256", "checkpoint_sha256"),
            ("reviewer-status-checkpoint-signature", "checkpoint_signature"),
            ("reviewer-status-checkpoint-allowed-signers", "checkpoint_allowed_signers"),
            ("reviewer-status-checkpoint-principal", "checkpoint_principal"),
            ("reviewer-status-checkpoint-allowed-signers-sha256", "checkpoint_allowed_signers_sha256"),
            ("reviewer-status-checkpoint-history", "checkpoint_history"),
            ("reviewer-status-checkpoint-history-sha256", "checkpoint_history_sha256"),
            ("reviewer-status-history", "status_history"),
            ("reviewer-status-history-sha256", "status_history_sha256"),
            ("reviewer-status", "status"),
            ("reviewer-status-signature", "status_signature"),
        ):
            verify_args.extend((f"--{arg_name}", str(authorization[auth_key])))
        verified_run = subprocess.run(verify_args, text=True, capture_output=True)
        self.assertEqual(verified_run.returncode, 0, verified_run.stderr)
        verified = json.loads((self.parent / "signed-review-report.json").read_text())
        self.assertEqual(verified["decision"], "SIGNED_RETENTION_REVIEW_BOUND")
        self.assertTrue(verified["provider_recheck_verified"])
        self.assertEqual(verified["provider_recheck_report_sha256"], assertion_data["provider_recheck_report_sha256"])
        self.assertTrue(verified["reviewer_authorization_credential_signature_verified"])
        self.assertEqual(verified["reviewer_authorization_status_sequence"], "1")
        self.assertEqual(verified["reviewer_authorization_checkpoint_sha256"], authorization["checkpoint_sha256"])
        self.assertFalse(verified["reviewer_identity_verified"])
        self.assertFalse(verified["reviewer_qualification_verified"])

        handoff_module = importlib.import_module("retention_review_bundle")
        handoff_path = self.parent / "portable-retention-review.zip"
        review_policy_sha = hashlib.sha256(review_signers.read_bytes()).hexdigest()
        handoff_policy_pins = {
            "preparer_allowed_signers_sha256": self.case.preparer_sha,
            "reviewer_allowed_signers_sha256": self.case.reviewer_sha,
            "review_allowed_signers_sha256": review_policy_sha,
            "authority_allowed_signers_sha256": authorization["authority_allowed_signers_sha256"],
            "checkpoint_allowed_signers_sha256": authorization["checkpoint_allowed_signers_sha256"],
        }
        handoff_sha, handoff_manifest = handoff_module.export_bundle(
            bundle_path=self.case.bundle,
            restored_bundle_path=original / "retrieved-economics-evidence.zip",
            recheck_evidence_root=independent,
            record_path=original / "retention-record.json", evidence_root=original,
            retention_report_path=operator_report_path, provider_recheck_report_path=provider_report,
            assertion_path=assertion_path, signature_path=signature_path,
            allowed_signers_path=review_signers, authorization=authorization,
            preparer_allowed_signers_sha256=self.case.preparer_sha,
            reviewer_allowed_signers_sha256=self.case.reviewer_sha,
            review_allowed_signers_sha256=review_policy_sha, output_path=handoff_path,
        )
        self.assertEqual(handoff_manifest["decision"], "PORTABLE_SIGNED_RETENTION_REVIEW")
        self.assertEqual(handoff_sha, hashlib.sha256(handoff_path.read_bytes()).hexdigest())
        self.assertEqual(stat.S_IMODE(handoff_path.stat().st_mode), 0o600)
        handoff_report_path = self.parent / "portable-retention-review-verification.json"
        handoff_report = handoff_module.verify_bundle(
            handoff_path, policy_pins=handoff_policy_pins, report_out=handoff_report_path,
        )
        self.assertEqual(handoff_report["decision"], "VERIFIED_PORTABLE_SIGNED_RETENTION_REVIEW")
        self.assertEqual(handoff_report["review_outcome"], "ACCEPT")
        self.assertTrue(handoff_report["reviewer_authorization_credential_signature_verified"])
        self.assertFalse(handoff_report["provider_responses_authenticated"])
        self.assertFalse(handoff_report["offhost_retention_verified"])
        self.assertEqual(stat.S_IMODE(handoff_report_path.stat().st_mode), 0o600)

        cli_handoff_path = self.parent / "portable-retention-review-cli.zip"
        export_args = ["export"]
        for flag, value in (
            ("bundle", self.case.bundle),
            ("restored-bundle", original / "retrieved-economics-evidence.zip"),
            ("record", original / "retention-record.json"), ("evidence-root", original),
            ("recheck-evidence-root", independent), ("report", operator_report_path),
            ("provider-recheck-report", provider_report), ("assertion", assertion_path),
            ("signature", signature_path), ("allowed-signers", review_signers),
            ("preparer-allowed-signers-sha256", self.case.preparer_sha),
            ("reviewer-allowed-signers-sha256", self.case.reviewer_sha),
            ("review-allowed-signers-sha256", review_policy_sha),
        ):
            export_args.extend((f"--{flag}", str(value)))
        for auth_key, value in authorization.items():
            export_args.extend((f"--{handoff_module.AUTH_FLAGS[auth_key]}", str(value)))
        export_args.extend(("--output", str(cli_handoff_path)))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(handoff_module.main(export_args), 0)
        self.assertEqual(hashlib.sha256(cli_handoff_path.read_bytes()).hexdigest(), handoff_sha)
        cli_handoff_report = self.parent / "portable-retention-review-cli-verification.json"
        verify_cli_args = ["verify", "--bundle", str(cli_handoff_path)]
        for key, value in handoff_policy_pins.items():
            verify_cli_args.extend((f"--{key.replace('_', '-')}", value))
        verify_cli_args.extend(("--report-out", str(cli_handoff_report)))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(handoff_module.main(verify_cli_args), 0)
        self.assertEqual(json.loads(cli_handoff_report.read_text()), handoff_report)

        untrusted_policy_pins = handoff_policy_pins.copy()
        untrusted_policy_pins["review_allowed_signers_sha256"] = "0" * 64
        untrusted_report_path = self.parent / "untrusted-retention-review-verification.json"
        with self.assertRaisesRegex(handoff_module.HandoffError, "out-of-band trust-anchor pins"):
            handoff_module.verify_bundle(
                handoff_path, policy_pins=untrusted_policy_pins, report_out=untrusted_report_path,
            )
        self.assertFalse(untrusted_report_path.exists())

        tampered_handoff = self.parent / "tampered-portable-retention-review.zip"
        with zipfile.ZipFile(handoff_path) as source:
            source_infos = {info.filename: info for info in source.infolist()}
            contents = {info.filename: source.read(info.filename) for info in source.infolist()}
        changed = json.loads(contents["provider-recheck-report.json"])
        changed["recheck_caller_arn"] = "arn:aws:iam::999999999999:user/forged"
        contents["provider-recheck-report.json"] = json.dumps(changed, sort_keys=True, indent=2).encode() + b"\n"
        handoff_manifest_data = json.loads(contents["manifest.json"])
        for member in handoff_manifest_data["members"]:
            if member["path"] == "provider-recheck-report.json":
                member["sha256"] = hashlib.sha256(contents["provider-recheck-report.json"]).hexdigest()
                member["size_bytes"] = len(contents["provider-recheck-report.json"])
                break
        contents["manifest.json"] = json.dumps(handoff_manifest_data, sort_keys=True, indent=2).encode() + b"\n"
        with zipfile.ZipFile(tampered_handoff, "w") as target:
            for name in sorted(contents):
                target.writestr(source_infos[name], contents[name])
        tampered_handoff.chmod(0o600)
        rejected_handoff = self.parent / "tampered-handoff-report.json"
        with self.assertRaisesRegex(handoff_module.HandoffError, "provider recheck report differs from the deterministic capture comparison"):
            handoff_module.verify_bundle(
                tampered_handoff, policy_pins=handoff_policy_pins, report_out=rejected_handoff,
            )
        self.assertFalse(rejected_handoff.exists())

        tampered_recheck = json.loads(provider_report.read_text())
        tampered_recheck["original_capture_manifest_sha256"] = "0" * 64
        provider_report.write_text(json.dumps(tampered_recheck, sort_keys=True, indent=2) + "\n")
        provider_report.chmod(0o600)
        tampered_args = verify_args.copy()
        tampered_args[tampered_args.index("--report-out") + 1] = str(self.parent / "tampered-review-report.json")
        rejected = subprocess.run(tampered_args, text=True, capture_output=True)
        self.assertEqual(rejected.returncode, 2)
        self.assertIn("review assertion does not bind the supplied provider recheck report", rejected.stderr)
        self.assertFalse((self.parent / "tampered-review-report.json").exists())

    def test_independent_recheck_rejects_same_caller(self):
        original = self.parent / "same-caller-original"
        recheck = self.parent / "same-caller-recheck"
        self._capture(original)
        with self.assertRaisesRegex(capture_module.CaptureError, "distinct caller ARN"):
            capture_module.recheck_capture(
                bundle_path=self.case.bundle, capture_dir=original, recheck_dir=recheck,
                preparer_allowed_signers_sha256=self.case.preparer_sha,
                reviewer_allowed_signers_sha256=self.case.reviewer_sha,
                aws_cli=str(self.aws), profile="acceptance-fixture",
            )
        self.assertTrue(recheck.exists())

    def test_independent_recheck_rejects_changed_retention_declaration(self):
        original = self.parent / "retention-drift-original"
        recheck = self.parent / "retention-drift-recheck"
        self._capture(original)
        os.environ["WORLDOS_FAKE_AWS_RECHECK_RETENTION"] = "1"
        with self.assertRaisesRegex(capture_module.CaptureError, "different object protection"):
            capture_module.recheck_capture(
                bundle_path=self.case.bundle, capture_dir=original, recheck_dir=recheck,
                preparer_allowed_signers_sha256=self.case.preparer_sha,
                reviewer_allowed_signers_sha256=self.case.reviewer_sha,
                aws_cli=str(self.aws), profile="independent-reviewer", region="us-east-1",
            )

    def test_rejects_malformed_bucket_names_before_provider_calls(self):
        for bucket in ("worldos..retention", "worldos.-retention", "192.0.2.10"):
            with self.subTest(bucket=bucket), self.assertRaisesRegex(
                capture_module.CaptureError, "valid lowercase S3 bucket name"
            ):
                capture_module.capture(
                    bundle_path=self.case.bundle, output_dir=self.parent / "invalid-bucket",
                    bucket=bucket, key="economics/portable.zip", version_id="version-42",
                    minimum_retention_days=365, preparer_allowed_signers_sha256=self.case.preparer_sha,
                    reviewer_allowed_signers_sha256=self.case.reviewer_sha, aws_cli=str(self.aws),
                )
        self.assertFalse(self.log_path.exists())

    def test_rejects_failed_provider_request_without_leaking_cli_stderr(self):
        os.environ["WORLDOS_FAKE_AWS_FAIL"] = "get-object-retention"
        output = self.parent / "failed-capture"
        with self.assertRaisesRegex(capture_module.CaptureError, "exit 17") as error:
            self._capture(output)
        self.assertNotIn("synthetic request failure", str(error.exception))
        self.assertFalse(output.exists())

    def test_rejects_unversioned_objects_and_existing_output_directories(self):
        with self.assertRaisesRegex(capture_module.CaptureError, "immutable non-null version"):
            capture_module.capture(
                bundle_path=self.case.bundle, output_dir=self.parent / "unversioned",
                bucket="worldos-retention-test", key="economics/portable.zip", version_id="null",
                minimum_retention_days=365, preparer_allowed_signers_sha256=self.case.preparer_sha,
                reviewer_allowed_signers_sha256=self.case.reviewer_sha, aws_cli=str(self.aws),
            )
        existing = self.parent / "existing"
        existing.mkdir(mode=0o700)
        marker = existing / "keep"
        marker.write_text("preserve")
        with self.assertRaisesRegex(capture_module.CaptureError, "must be new"):
            self._capture(existing)
        self.assertEqual(marker.read_text(), "preserve")


if __name__ == "__main__":
    unittest.main()
