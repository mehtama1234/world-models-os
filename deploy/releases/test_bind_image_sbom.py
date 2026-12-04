import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bind_image_sbom import create_binding, image_identity, load_cyclonedx, serialize_binding


class BindImageSbomTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.sbom_path = Path(self.directory.name) / "image.cdx.json"
        self.sbom_bytes = (
            '{"bomFormat":"CycloneDX","specVersion":"1.6",'
            '"metadata":{"component":{"name":"worldos-api:ci"}},'
            '"components":[{"type":"library","name":"fastapi"}]}'
        ).encode()
        self.sbom_path.write_bytes(self.sbom_bytes)
        self.image_id = "sha256:" + "a" * 64
        self.commit = "b" * 40

    def test_binding_stably_binds_image_commit_and_sbom_bytes(self):
        binding = create_binding(
            image="worldos-api:acceptance",
            image_id=self.image_id,
            image_revision=self.commit,
            source_commit=self.commit,
            repository="owner/repository",
            run_id="123456",
            sbom_path=self.sbom_path,
            syft_version="v1.57.2",
        )
        self.assertEqual(binding["subject"]["docker_image_id"], self.image_id)
        self.assertEqual(binding["subject"]["sbom_sha256"], hashlib.sha256(self.sbom_bytes).hexdigest())
        self.assertEqual(serialize_binding(binding), serialize_binding(binding))
        self.assertEqual(binding["sbom"]["component_count"], 1)

    def test_rejects_source_revision_mismatch(self):
        with self.assertRaisesRegex(ValueError, "revision label"):
            create_binding(
                image="worldos-api:acceptance",
                image_id=self.image_id,
                image_revision="c" * 40,
                source_commit=self.commit,
                repository="owner/repository",
                run_id="123456",
                sbom_path=self.sbom_path,
                syft_version="v1.57.2",
            )

    def test_rejects_empty_or_non_cyclonedx_sbom(self):
        self.sbom_path.write_text('{"bomFormat":"SPDX","components":[]}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "bomFormat"):
            load_cyclonedx(self.sbom_path)

    def test_accepts_current_cyclonedx_17_output(self):
        bom = json.loads(self.sbom_bytes)
        bom["specVersion"] = "1.7"
        self.sbom_path.write_text(json.dumps(bom), encoding="utf-8")
        _, parsed = load_cyclonedx(self.sbom_path)
        self.assertEqual(parsed["specVersion"], "1.7")

    def test_docker_identity_requires_immutable_id_and_revision_label(self):
        inspected = {
            "Id": self.image_id,
            "Config": {"Labels": {"org.opencontainers.image.revision": self.commit}},
        }
        runner = lambda *args, **kwargs: SimpleNamespace(stdout=json.dumps(inspected))
        self.assertEqual(image_identity("worldos-api:acceptance", runner=runner), (self.image_id, self.commit))
        inspected["Config"]["Labels"].pop("org.opencontainers.image.revision")
        with self.assertRaisesRegex(ValueError, "revision label"):
            image_identity("worldos-api:acceptance", runner=runner)


if __name__ == "__main__":
    unittest.main()
