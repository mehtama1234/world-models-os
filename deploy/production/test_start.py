import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("start.sh")
REPO_ROOT = SCRIPT.parents[2]


class ProductionStartTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.bin = root / "bin"
        self.bin.mkdir()
        self.log = root / "calls.log"
        self.write_stub("python3", 'printf "python %s\\n" "$*" >> "$CALL_LOG"\nexit "${PREFLIGHT_EXIT:-0}"\n')
        self.write_stub("docker", 'printf "docker %s\\n" "$*" >> "$CALL_LOG"\n')
        self.env = {
            **os.environ,
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            "CALL_LOG": str(self.log),
            "PREFLIGHT_EXIT": "0",
        }

    def tearDown(self):
        self.temp.cleanup()

    def write_stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o755)

    def run_start(self, *args):
        return subprocess.run(
            ["bash", str(SCRIPT), *args], env=self.env,
            capture_output=True, text=True, check=False,
        )

    def test_requires_report_path(self):
        result = self.run_start()
        self.assertEqual(result.returncode, 2)
        self.assertIn("Usage:", result.stderr)
        self.assertFalse(self.log.exists())

    def test_runs_preflight_before_waiting_for_compose_services(self):
        report = "/secure/worldos/deployment/production-config.json"
        result = self.run_start(report)
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(calls), 2)
        self.assertIn("verify_production_config.py --report " + report, calls[0])
        self.assertIn("docker compose --file " + str(REPO_ROOT / "deploy/production/compose.yaml") +
                      " up --detach --wait", calls[1])

    def test_blocks_compose_start_when_preflight_fails(self):
        self.env["PREFLIGHT_EXIT"] = "2"
        result = self.run_start("/secure/worldos/deployment/production-config.json")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(len(self.log.read_text(encoding="utf-8").splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
