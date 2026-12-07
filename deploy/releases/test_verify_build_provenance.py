import base64
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from verify_build_provenance import verify_build_provenance


REPOSITORY = "mehtama1234/world-models-os"
WORKFLOW = ".github/workflows/worldos-ci.yml"
COMMIT = "a" * 40
IMAGE_DIGEST = "b" * 64
IMAGE_REF = f"ghcr.io/mehtama1234/worldos-api@sha256:{IMAGE_DIGEST}"
SBOM = {"bomFormat": "CycloneDX", "specVersion": "1.6", "components": [{"name": "api"}]}


def envelope(statement):
    payload = json.dumps(statement, separators=(",", ":")).encode()
    return json.dumps([{"payload": base64.b64encode(payload).decode()}]).encode()


def statements(commit=COMMIT, run_id="12345", image_digest=IMAGE_DIGEST, sbom=SBOM):
    repository_url = f"https://github.com/{REPOSITORY}"
    provenance = {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": [{"name": "ghcr.io/mehtama1234/worldos-api", "digest": {"sha256": image_digest}}],
        "predicateType": "https://slsa.dev/provenance/v1",
        "predicate": {
            "buildDefinition": {
                "externalParameters": {"workflow": {
                    "repository": repository_url, "path": WORKFLOW, "ref": "refs/heads/main",
                }},
                "resolvedDependencies": [{
                    "uri": f"git+{repository_url}@refs/heads/main",
                    "digest": {"gitCommit": commit},
                }],
            },
            "runDetails": {"metadata": {
                "invocationId": f"{repository_url}/actions/runs/{run_id}/attempts/1",
            }},
        },
    }
    sbom_statement = {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": [{"name": "ghcr.io/mehtama1234/worldos-api", "digest": {"sha256": image_digest}}],
        "predicateType": "https://cyclonedx.org/bom",
        "predicate": sbom,
    }
    return {"slsaprovenance1": envelope(provenance), "cyclonedx": envelope(sbom_statement)}


class VerifyBuildProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.sbom_path = Path(self.temp.name) / "sbom.json"
        self.sbom_path.write_text(json.dumps(SBOM), encoding="utf-8")

    def run_verify(self, data=None, **kwargs):
        by_type = data or statements()
        calls = []

        def runner(command, **options):
            calls.append((command, options))
            predicate_type = command[command.index("--type") + 1]
            return subprocess.CompletedProcess(command, 0, by_type[predicate_type], b"")

        params = {
            "repository": REPOSITORY,
            "workflow": WORKFLOW,
            "run_id": "12345",
            "source_commit": COMMIT,
            "image_ref": IMAGE_REF,
            "sbom_path": self.sbom_path,
            "runner": runner,
        }
        params.update(kwargs)
        report = verify_build_provenance(**params)
        return report, calls

    def test_verifies_both_signatures_and_cross_binds_source_run_image_and_sbom(self):
        report, calls = self.run_verify()
        self.assertEqual(len(calls), 2)
        self.assertTrue(all("--certificate-oidc-issuer" in call[0] for call in calls))
        self.assertTrue(all("--certificate-identity" in call[0] for call in calls))
        self.assertEqual(report["source_commit"], COMMIT)
        self.assertEqual(report["image_digest"], f"sha256:{IMAGE_DIGEST}")
        self.assertEqual(report["workflow_identity"],
                         f"https://github.com/{REPOSITORY}/{WORKFLOW}@refs/heads/main")
        self.assertTrue(report["verified"])

    def test_rejects_provenance_from_another_commit(self):
        with self.assertRaisesRegex(ValueError, "does not bind"):
            self.run_verify(statements(commit="c" * 40))

    def test_rejects_provenance_from_another_run(self):
        with self.assertRaisesRegex(ValueError, "does not bind"):
            self.run_verify(statements(run_id="54321"))

    def test_rejects_attestations_for_another_image_digest(self):
        with self.assertRaisesRegex(ValueError, "subject does not match"):
            self.run_verify(statements(image_digest="c" * 64))

    def test_rejects_sbom_different_from_signed_predicate(self):
        with self.assertRaisesRegex(ValueError, "does not bind the supplied SBOM"):
            other = {"bomFormat": "CycloneDX", "components": [{"name": "other"}]}
            self.run_verify(statements(sbom=other))

    def test_preserves_the_exact_cosign_verified_responses_without_overwrite(self):
        provenance_path = Path(self.temp.name) / "verified-provenance.json"
        sbom_attestation_path = Path(self.temp.name) / "verified-sbom-attestation.json"
        data = statements()
        self.run_verify(data, response_paths=(provenance_path, sbom_attestation_path))
        self.assertEqual(provenance_path.read_bytes(), data["slsaprovenance1"])
        self.assertEqual(sbom_attestation_path.read_bytes(), data["cyclonedx"])
        with self.assertRaisesRegex(ValueError, "must not overwrite"):
            self.run_verify(data, response_paths=(provenance_path, sbom_attestation_path))

    def test_rejects_cosign_failure(self):
        def runner(command, **options):
            return subprocess.CompletedProcess(command, 1, b"", b"certificate identity mismatch")

        with self.assertRaisesRegex(ValueError, "identity mismatch"):
            verify_build_provenance(
                repository=REPOSITORY, workflow=WORKFLOW, run_id="12345",
                source_commit=COMMIT, image_ref=IMAGE_REF, sbom_path=self.sbom_path,
                runner=runner,
            )

    def test_rejects_mutable_tag_and_duplicate_keys(self):
        with self.assertRaisesRegex(ValueError, "immutable image reference"):
            self.run_verify(image_ref="ghcr.io/mehtama1234/worldos-api:latest")
        self.sbom_path.write_text('{"bomFormat":"CycloneDX","bomFormat":"other"}')
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            self.run_verify()


if __name__ == "__main__":
    unittest.main()
