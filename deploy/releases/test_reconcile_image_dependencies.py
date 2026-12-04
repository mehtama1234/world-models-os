import json
import tempfile
import unittest
from pathlib import Path

from reconcile_image_dependencies import (
    image_python_packages,
    locked_packages_for_target,
    reconcile,
)


def lock_entry(name, version, marker=None, digest="a"):
    marker_text = f" ; {marker}" if marker else ""
    return f"{name}=={version}{marker_text} \\\n    --hash=sha256:{digest * 64}\n"


class ReconcileImageDependenciesTests(unittest.TestCase):
    def test_lock_markers_classify_linux_cpython_packages(self):
        lock = (
            lock_entry("demo", "1.0")
            + lock_entry("uvloop", "0.23.0", "platform_python_implementation != 'PyPy' and sys_platform != 'win32'", "b")
            + lock_entry("tzdata", "2026.6", "sys_platform == 'win32'", "c")
        ).encode()
        packages, excluded = locked_packages_for_target(lock)
        self.assertEqual(packages, {"demo": "1.0", "uvloop": "0.23.0"})
        self.assertEqual(excluded, {"tzdata": "sys_platform == 'win32'"})

    def test_image_sbom_reconciles_exact_python_package_set(self):
        lock = (lock_entry("demo", "1.0") + lock_entry("tzdata", "2026.6", "sys_platform == 'win32'", "b")).encode()
        sbom = {
            "bomFormat": "CycloneDX",
            "specVersion": "1.7",
            "components": [
                {"name": "demo", "version": "1.0", "purl": "pkg:pypi/demo@1.0"},
                {"name": "debian-base", "version": "1", "purl": "pkg:deb/debian/base@1"},
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            lock_path = Path(directory) / "requirements.lock"
            sbom_path = Path(directory) / "image.cdx.json"
            lock_path.write_bytes(lock)
            sbom_path.write_text(json.dumps(sbom), encoding="utf-8")
            report = reconcile(lock_path, sbom_path)
        self.assertEqual(report["decision"], "PASS")
        self.assertEqual(report["matched_package_count"], 1)
        self.assertIn("tzdata", report["lock_entries_excluded_by_platform_marker"])

    def test_rejects_unlocked_packages_missing_packages_and_version_drift(self):
        lock = (lock_entry("demo", "1.0") + lock_entry("missing", "2.0", digest="b")).encode()
        with tempfile.TemporaryDirectory() as directory:
            lock_path = Path(directory) / "requirements.lock"
            sbom_path = Path(directory) / "image.cdx.json"
            lock_path.write_bytes(lock)
            sbom_path.write_text(json.dumps({
                "bomFormat": "CycloneDX",
                "specVersion": "1.6",
                "components": [
                    {"name": "demo", "version": "1.1", "purl": "pkg:pypi/demo@1.1"},
                    {"name": "extra", "version": "3.0", "purl": "pkg:pypi/extra@3.0"},
                ],
            }), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing locked packages.*unlocked Python packages.*version mismatches"):
                reconcile(lock_path, sbom_path)

    def test_rejects_unknown_marker_grammar(self):
        expression = "python_version >= '3.12'"
        with self.assertRaisesRegex(ValueError, "unsupported production lock marker"):
            from reconcile_image_dependencies import marker_applies
            marker_applies(expression)


if __name__ == "__main__":
    unittest.main()
