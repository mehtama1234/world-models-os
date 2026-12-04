import json
import sys
import tempfile
import unittest
from pathlib import Path

from python_lock_sbom import create_bom, main, read_locked_packages, serialize_bom


class PythonLockSbomTests(unittest.TestCase):
    def test_current_lock_produces_stable_cyclonedx_inventory(self):
        root = Path(__file__).resolve().parents[2]
        lock = (root / "platform/backend/requirements-prod.lock").read_bytes()
        bom = create_bom(lock)
        self.assertEqual(bom["bomFormat"], "CycloneDX")
        self.assertEqual(bom["specVersion"], "1.6")
        self.assertEqual(serialize_bom(bom), serialize_bom(create_bom(lock)))
        self.assertEqual(bom["metadata"]["properties"][0]["value"], "locked-python-distributions-only")
        self.assertGreater(len(bom["components"]), 20)

    def test_lock_parser_requires_hashes_and_rejects_duplicate_names(self):
        with self.assertRaisesRegex(ValueError, "no SHA-256"):
            read_locked_packages(b"demo_pkg==1.0 \\\n")
        lock = (
            "demo_pkg==1.0 \\\n    --hash=sha256:" + "a" * 64 + "\n"
            "demo-pkg==1.0 \\\n    --hash=sha256:" + "b" * 64 + "\n"
        ).encode()
        with self.assertRaisesRegex(ValueError, "duplicate package"):
            read_locked_packages(lock)

    def test_verifier_rejects_stale_or_modified_inventory(self):
        root = Path(__file__).resolve().parents[2]
        lock_path = root / "platform/backend/requirements-prod.lock"
        with tempfile.TemporaryDirectory() as directory:
            bom_path = Path(directory) / "bom.json"
            bom_path.write_bytes(serialize_bom(create_bom(lock_path.read_bytes())))
            self.assertEqual(main(["--lock", str(lock_path), "--verify", str(bom_path)]), 0)
            bom = json.loads(bom_path.read_text())
            bom["components"].pop()
            bom_path.write_text(json.dumps(bom), encoding="utf-8")
            self.assertEqual(main(["--lock", str(lock_path), "--verify", str(bom_path)]), 1)


if __name__ == "__main__":
    unittest.main()
