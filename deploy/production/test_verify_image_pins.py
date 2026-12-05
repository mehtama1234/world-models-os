import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("verify_image_pins.py")
SHA = "a" * 64
IMAGES = {
    "WORLDOS_API_IMAGE": f"registry.example/worldos-api@sha256:{SHA}",
    "WORLDOS_POSTGRES_IMAGE": f"postgres@sha256:{SHA}",
    "WORLDOS_PROMETHEUS_IMAGE": f"prom/prometheus@sha256:{SHA}",
    "WORLDOS_ALERTMANAGER_IMAGE": f"prom/alertmanager@sha256:{SHA}",
}


class ImagePinTests(unittest.TestCase):
    def run_check(self, env, report):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--report", str(report)],
            env=env, capture_output=True, text=True, check=False,
        )

    def test_records_all_digest_pinned_images_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "preflight.json"
            result = self.run_check({**os.environ, **IMAGES}, report)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(report.stat().st_mode & 0o777, 0o600)
            self.assertEqual(len(__import__("json").loads(report.read_text())["images"]), 4)
            again = self.run_check({**os.environ, **IMAGES}, report)
            self.assertEqual(again.returncode, 2)
            self.assertIn("File exists", again.stderr)

    def test_rejects_tagged_or_missing_image(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {**os.environ, **IMAGES, "WORLDOS_POSTGRES_IMAGE": "postgres:16"}
            result = self.run_check(env, Path(directory) / "preflight.json")
            self.assertEqual(result.returncode, 2)
            self.assertIn("postgres", result.stderr)
            env.pop("WORLDOS_ALERTMANAGER_IMAGE")
            result = self.run_check(env, Path(directory) / "other.json")
            self.assertEqual(result.returncode, 2)
            self.assertIn("WORLDOS_ALERTMANAGER_IMAGE", result.stderr)

    def test_repository_owned_container_images_are_digest_pinned(self):
        root = SCRIPT.parents[2]
        paths = (
            root / ".github/workflows/worldos-ci.yml",
            root / "deploy/production/compose.yaml",
            root / "deploy/production/test_stack.sh",
        )
        tag_only = re.compile(
            r"(?:postgres:16|prom/prometheus:v3\.5\.0|"
            r"prom/alertmanager:v0\.28\.1|python:3\.12-alpine)"
            r"(?!@sha256:[0-9a-f]{64})"
        )
        for path in paths:
            self.assertIsNone(tag_only.search(path.read_text(encoding="utf-8")), str(path))


if __name__ == "__main__":
    unittest.main()
