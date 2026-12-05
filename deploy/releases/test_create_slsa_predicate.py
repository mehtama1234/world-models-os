import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from create_slsa_predicate import WORKFLOW_PATH, create_predicate


REPOSITORY = "mehtama1234/world-models-os"
COMMIT = "a" * 40


class CreateSlsaPredicateTests(unittest.TestCase):
    def test_binds_main_workflow_source_and_exact_run_attempt(self):
        predicate = create_predicate(
            repository=REPOSITORY, source_commit=COMMIT, run_id="123456", run_attempt="2",
        )
        workflow = predicate["buildDefinition"]["externalParameters"]["workflow"]
        self.assertEqual(workflow, {
            "repository": f"https://github.com/{REPOSITORY}",
            "path": WORKFLOW_PATH,
            "ref": "refs/heads/main",
        })
        source = predicate["buildDefinition"]["resolvedDependencies"][0]
        self.assertEqual(source["digest"]["gitCommit"], COMMIT)
        self.assertEqual(predicate["runDetails"]["metadata"]["invocationId"],
                         f"https://github.com/{REPOSITORY}/actions/runs/123456/attempts/2")

    def test_rejects_pull_request_fork_and_unpinned_workflows(self):
        variants = [
            {"repository": "owner/name/extra"},
            {"source_commit": "A" * 40},
            {"run_id": "abc"},
            {"run_attempt": "0/1"},
            {"workflow_path": ".github/workflows/untrusted.yml"},
            {"ref": "refs/pull/12/merge"},
        ]
        base = {
            "repository": REPOSITORY,
            "source_commit": COMMIT,
            "run_id": "123",
            "run_attempt": "1",
        }
        for override in variants:
            with self.subTest(override=override), self.assertRaises(ValueError):
                create_predicate(**(base | override))

    def test_cli_writes_deterministic_json_without_overwriting(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "predicate.json"
            script = Path(__file__).with_name("create_slsa_predicate.py")
            command = [
                sys.executable, str(script), "--repository", REPOSITORY,
                "--source-commit", COMMIT, "--run-id", "123", "--run-attempt", "1",
                "--output", str(output),
            ]
            first = subprocess.run(command, check=True, capture_output=True, text=True, timeout=15)
            raw = output.read_bytes()
            self.assertIn("sha256=", first.stdout)
            self.assertEqual(json.loads(raw), create_predicate(
                repository=REPOSITORY, source_commit=COMMIT, run_id="123", run_attempt="1",
            ))
            with self.assertRaises(subprocess.CalledProcessError):
                subprocess.run(command, check=True, capture_output=True, timeout=15)
            self.assertEqual(output.read_bytes(), raw)


if __name__ == "__main__":
    unittest.main()
