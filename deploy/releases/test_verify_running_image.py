import json
from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch

import verify_running_image as verifier
from verify_running_image import verify_running_image


class RunningImageTests(unittest.TestCase):
    def setUp(self):
        self.image_ref = "ghcr.io/example/worldos@sha256:" + "b" * 64
        self.commit = "a" * 40
        self.config_id = "sha256:" + "c" * 64
        self.responses = [
            [{"Id":"container-123", "Name":"/worldos-api", "Image":self.config_id,
              "Config":{"Image":self.image_ref},
              "State":{"Status":"running", "Health":{"Status":"healthy"}}}],
            [{"Id":self.config_id, "RepoDigests":[self.image_ref],
              "Config":{"Labels":{"org.opencontainers.image.revision":self.commit}}}],
        ]
        self.calls = []

    def runner(self, command, **kwargs):
        self.calls.append(command)
        return SimpleNamespace(returncode=0, stdout=json.dumps(self.responses.pop(0)).encode(), stderr=b"")

    def run_verify(self, **kwargs):
        return verify_running_image(container="worldos-api", image_ref=self.image_ref,
            source_commit=self.commit, runner=self.runner,
            observed_at=datetime(2026, 12, 5, tzinfo=timezone.utc), **kwargs)

    def test_verifies_container_digest_and_commit(self):
        report = self.run_verify()
        self.assertTrue(report["verified"])
        self.assertEqual(report["image_ref"], self.image_ref)
        self.assertEqual(report["source_commit"], self.commit)
        self.assertEqual(report["container_id"], "container-123")
        self.assertIn("not remotely authenticated", report["verification_scope"])
        self.assertEqual(len(self.calls), 2)

    def test_rejects_unhealthy_container(self):
        self.responses[0][0]["State"]["Health"]["Status"] = "starting"
        with self.assertRaisesRegex(ValueError, "running and report healthy"):
            self.run_verify()

    def test_rejects_mutable_image_reference(self):
        with self.assertRaisesRegex(ValueError, "immutable image reference"):
            verify_running_image(container="worldos-api", image_ref="ghcr.io/example/worldos:latest",
                source_commit=self.commit, runner=self.runner)

    def test_rejects_image_digest_mismatch(self):
        self.responses[1][0]["RepoDigests"] = ["ghcr.io/example/worldos@sha256:" + "d" * 64]
        with self.assertRaisesRegex(ValueError, "reviewed repository digest"):
            self.run_verify()

    def test_rejects_source_revision_mismatch(self):
        self.responses[1][0]["Config"]["Labels"]["org.opencontainers.image.revision"] = "f" * 40
        with self.assertRaisesRegex(ValueError, "source revision label"):
            self.run_verify()

    def test_rejects_duplicate_json_keys(self):
        self.responses[0] = b'[{"Id":"first","Id":"second"}]'
        self.runner = lambda command, **kwargs: SimpleNamespace(returncode=0, stdout=self.responses.pop(0), stderr=b"")
        with self.assertRaisesRegex(ValueError, "unambiguous JSON"):
            self.run_verify()

    def test_cli_writes_new_report_and_refuses_to_overwrite(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "running-image.json"
            args = ["--container", "worldos-api", "--image-ref", self.image_ref,
                    "--source-commit", self.commit, "--output", str(output)]
            with patch.object(verifier.subprocess, "run", side_effect=self.runner):
                self.assertEqual(verifier.main(args), 0)
                report = json.loads(output.read_text())
                self.assertEqual(report["image_digest"], "sha256:" + "b" * 64)
                self.responses = [
                    [{"Id":"container-123", "Name":"/worldos-api", "Image":self.config_id,
                      "Config":{"Image":self.image_ref}, "State":{"Status":"running", "Health":{"Status":"healthy"}}}],
                    [{"Id":self.config_id, "RepoDigests":[self.image_ref],
                      "Config":{"Labels":{"org.opencontainers.image.revision":self.commit}}}],
                ]
                self.assertEqual(verifier.main(args), 1)
                self.assertEqual(json.loads(output.read_text()), report)


if __name__ == "__main__":
    unittest.main()
