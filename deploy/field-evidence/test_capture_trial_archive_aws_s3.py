from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from test_trial_evidence_archive import TrialEvidenceArchiveTests


FAKE_AWS = r'''#!/usr/bin/env python3
import json, os, shutil, sys
from datetime import datetime, timedelta, timezone
args=sys.argv[1:]
with open(os.environ["FAKE_AWS_LOG"], "a", encoding="utf-8") as f: f.write(json.dumps(args)+"\n")
if os.environ.get("FAKE_AWS_FAIL") and os.environ["FAKE_AWS_FAIL"] in args: raise SystemExit(19)
op=args[args.index("s3api")+1] if "s3api" in args else "get-caller-identity"
version=args[args.index("--version-id")+1] if "--version-id" in args else "version-42"
size=os.path.getsize(os.environ["TRIAL_ARCHIVE"])
expiry=(datetime.now(timezone.utc)+timedelta(days=400)).replace(microsecond=0).isoformat().replace("+00:00","Z")
responses={
 "get-caller-identity":{"Account":"123456789012","Arn":"arn:aws:sts::123456789012:assumed-role/trial-capture/session"},
 "head-object":{"ContentLength":size,"VersionId":version,"ServerSideEncryption":"AES256","ObjectLockMode":"COMPLIANCE"},
 "get-object-retention":{"Retention":{"Mode":"COMPLIANCE","RetainUntilDate":expiry}},
 "get-object-legal-hold":{"LegalHold":{"Status":"OFF"}},
 "get-bucket-versioning":{"Status":"Enabled"},
 "get-object-lock-configuration":{"ObjectLockConfiguration":{"ObjectLockEnabled":"Enabled"}},
 "get-bucket-encryption":{"ServerSideEncryptionConfiguration":{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}},
 "get-public-access-block":{"PublicAccessBlockConfiguration":{"BlockPublicAcls":True,"IgnorePublicAcls":True,"BlockPublicPolicy":True,"RestrictPublicBuckets":True}},
 "get-bucket-policy-status":{"PolicyStatus":{"IsPublic":False}},
 "get-object-acl":{"Owner":{"ID":"owner"},"Grants":[{"Grantee":{"Type":"CanonicalUser","ID":"owner"},"Permission":"FULL_CONTROL"}]},
 "get-object":{"VersionId":version,"ContentLength":size},
}
if op=="head-object" and os.environ.get("FAKE_AWS_WRONG_VERSION"): responses[op]["VersionId"]="changed-version"
if op=="get-bucket-policy-status" and os.environ.get("FAKE_AWS_PUBLIC"): responses[op]["PolicyStatus"]["IsPublic"]=True
if op=="get-object": shutil.copyfile(os.environ["TRIAL_ARCHIVE"],args[-1])
print(json.dumps(responses[op]))
'''


class TrialArchiveAwsS3CaptureTests(unittest.TestCase):
    def setUp(self):
        self.builder = TrialEvidenceArchiveTests("test_export_is_deterministic_and_replayable")
        self.builder.setUp()
        self.addCleanup(self.builder.f.tearDown)
        self.builder._export()
        self.archive = self.builder.archive
        self.trust = {"auditor_principal": self.builder.f.auditor.principal,
            "auditor_policy_sha256": self.builder.f.auditor.policy_sha256,
            "seal_principal": self.builder.seal_principal,
            "seal_policy_sha256": self.builder.seal_policy_sha256}
        self.temp = tempfile.TemporaryDirectory(prefix="worldos-trial-s3-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.parent = self.root / "private"
        self.parent.mkdir(mode=0o700)
        self.aws = self.root / "fake-aws"
        self.aws.write_text(FAKE_AWS, encoding="utf-8")
        self.aws.chmod(0o700)
        self.log = self.root / "aws-calls.jsonl"
        self.old_env = {k: os.environ.get(k) for k in ("FAKE_AWS_LOG", "TRIAL_ARCHIVE", "FAKE_AWS_FAIL",
            "FAKE_AWS_WRONG_VERSION", "FAKE_AWS_PUBLIC")}
        os.environ["FAKE_AWS_LOG"] = str(self.log)
        os.environ["TRIAL_ARCHIVE"] = str(self.archive)
        for key in ("FAKE_AWS_FAIL", "FAKE_AWS_WRONG_VERSION", "FAKE_AWS_PUBLIC"):
            os.environ.pop(key, None)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for key, value in self.old_env.items():
            if value is None: os.environ.pop(key, None)
            else: os.environ[key] = value

    def _command(self, output: Path, *extra: str):
        script = Path(__file__).with_name("capture_trial_archive_aws_s3.py")
        return subprocess.run([sys.executable, str(script), "--archive", str(self.archive),
            "--output-dir", str(output), "--bucket", "worldos-trial-evidence", "--key", "field/study-001.zip",
            "--version-id", "version-42", "--auditor-principal", self.trust["auditor_principal"],
            "--auditor-policy-sha256", self.trust["auditor_policy_sha256"], "--seal-principal",
            self.trust["seal_principal"], "--seal-policy-sha256", self.trust["seal_policy_sha256"],
            "--aws-cli", str(self.aws), *extra], capture_output=True, text=True)

    def test_captures_one_immutable_version_and_exact_archive_bytes(self):
        output = self.parent / "capture"
        result = self._command(output, "--profile", "trial-archive-operator", "--region", "us-east-1")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["decision"], "READY_FOR_INDEPENDENT_REVIEW")
        self.assertTrue(report["provider_queried"])
        self.assertFalse(report["provider_authenticity_verified"])
        self.assertFalse(report["offhost_retention_verified"])
        self.assertEqual((output / "retrieved-trial-archive.zip").read_bytes(), self.archive.read_bytes())
        record = json.loads((output / "trial-archive-retention-record.json").read_text())
        self.assertEqual({row["kind"] for row in record["evidence"]},
            {"provider_object_capture", "access_policy_capture", "restore_capture"})
        commands = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertTrue(all("--version-id" in args and "version-42" in args for args in commands
            if "--key" in args and any(x in args for x in ("head-object", "get-object-retention", "get-object-legal-hold", "get-object-acl", "get-object"))))
        self.assertFalse(any(any(x.startswith("put-") or x.startswith("delete-") for x in args) for args in commands))
        self.assertEqual(hashlib.sha256((output / "provider-object.json").read_bytes()).hexdigest(),
            next(row["sha256"] for row in record["evidence"] if row["kind"] == "provider_object_capture"))
        call_count = len(self.log.read_text().splitlines())
        script = Path(__file__).with_name("capture_trial_archive_aws_s3.py")
        replay = subprocess.run([sys.executable, str(script), "--verify-capture", "--archive", str(self.archive),
            "--capture-dir", str(output), "--auditor-principal", self.trust["auditor_principal"],
            "--auditor-policy-sha256", self.trust["auditor_policy_sha256"], "--seal-principal",
            self.trust["seal_principal"], "--seal-policy-sha256", self.trust["seal_policy_sha256"]],
            capture_output=True, text=True)
        self.assertEqual(replay.returncode, 0, replay.stderr)
        offline = json.loads(replay.stdout)
        self.assertFalse(offline["provider_queried"])
        self.assertFalse(offline["provider_authenticity_verified"])
        self.assertEqual(len(self.log.read_text().splitlines()), call_count)

    def test_offline_replay_rejects_tampered_provider_capture(self):
        output = self.parent / "capture"
        self.assertEqual(self._command(output).returncode, 0)
        path = output / "provider-object.json"
        value = json.loads(path.read_text())
        value["head_object"]["VersionId"] = "changed-version"
        path.write_text(json.dumps(value))
        script = Path(__file__).with_name("capture_trial_archive_aws_s3.py")
        replay = subprocess.run([sys.executable, str(script), "--verify-capture", "--archive", str(self.archive),
            "--capture-dir", str(output), "--auditor-principal", self.trust["auditor_principal"],
            "--auditor-policy-sha256", self.trust["auditor_policy_sha256"], "--seal-principal",
            self.trust["seal_principal"], "--seal-policy-sha256", self.trust["seal_policy_sha256"]],
            capture_output=True, text=True)
        self.assertEqual(replay.returncode, 1)
        self.assertIn("saved AWS S3 response captures fail consistency checks", replay.stderr)

    def test_offline_replay_rejects_record_object_ref_mismatch(self):
        output = self.parent / "capture"
        self.assertEqual(self._command(output).returncode, 0)
        path = output / "trial-archive-retention-record.json"
        record = json.loads(path.read_text())
        record["destination"]["object_ref"] = "s3://another-bucket/other.zip"
        path.write_text(json.dumps(record))
        script = Path(__file__).with_name("capture_trial_archive_aws_s3.py")
        replay = subprocess.run([sys.executable, str(script), "--verify-capture", "--archive", str(self.archive),
            "--capture-dir", str(output), "--auditor-principal", self.trust["auditor_principal"],
            "--auditor-policy-sha256", self.trust["auditor_policy_sha256"], "--seal-principal",
            self.trust["seal_principal"], "--seal-policy-sha256", self.trust["seal_policy_sha256"]],
            capture_output=True, text=True)
        self.assertEqual(replay.returncode, 1)
        self.assertIn("declarations do not match", replay.stderr)

    def test_rejects_version_mismatch_and_removes_partial_packet(self):
        os.environ["FAKE_AWS_WRONG_VERSION"] = "1"
        output = self.parent / "mismatch"
        result = self._command(output)
        self.assertEqual(result.returncode, 1)
        self.assertFalse(output.exists())

    def test_rejects_public_bucket_policy_and_removes_partial_packet(self):
        os.environ["FAKE_AWS_PUBLIC"] = "1"
        output = self.parent / "public"
        result = self._command(output)
        self.assertEqual(result.returncode, 1)
        self.assertFalse(output.exists())

    def test_cli_does_not_overwrite_capture_directory(self):
        output = self.parent / "capture"
        self.assertEqual(self._command(output).returncode, 0)
        second = self._command(output)
        self.assertEqual(second.returncode, 1)
        self.assertIn("must be new", second.stderr)


if __name__ == "__main__":
    unittest.main()
