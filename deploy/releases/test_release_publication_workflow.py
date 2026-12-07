import re
import unittest
from pathlib import Path


WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "worldos-ci.yml"


class ReleasePublicationWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.content = WORKFLOW.read_text(encoding="utf-8")
        cls.job = cls.content.split("  publish-release-image:\n", 1)[1]

    def test_every_external_action_is_pinned_to_a_full_commit_sha(self):
        action_lines = [line.strip() for line in self.content.splitlines() if "uses:" in line]
        self.assertTrue(action_lines)
        for line in action_lines:
            self.assertRegex(
                line,
                r"uses: [A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+@[0-9a-f]{40} # .+",
                msg=f"workflow action is not immutably pinned: {line}",
            )

    def test_publication_is_explicit_manual_opt_in_from_main(self):
        inputs = self.content.split("      publish_release_image:\n", 1)[1].split("\n  permissions:", 1)[0]
        self.assertIn("type: boolean", inputs)
        self.assertIn("default: false", inputs)
        self.assertIn("github.event_name == 'workflow_dispatch'", self.job)
        self.assertIn("inputs.publish_release_image", self.job)
        self.assertIn("github.ref == 'refs/heads/main'", self.job)

    def test_publication_waits_for_every_required_acceptance_job(self):
        needs = self.job.split("    runs-on:", 1)[0]
        for job_id in ("postgres-backup-integration", "zero-gpu-labs", "platform-acceptance"):
            self.assertIn(f"      - {job_id}", needs)
        permissions = self.job.split("    permissions:\n", 1)[1].split("    env:\n", 1)[0]
        self.assertIn("packages: write", permissions)
        self.assertIn("id-token: write", permissions)

    def test_image_is_commit_run_scoped_and_signed_provenance_is_verified(self):
        self.assertRegex(self.job, r"tags:.*\$\{\{ github\.sha \}\}.*\$\{\{ github\.run_id \}\}.*\$\{\{ github\.run_attempt \}\}")
        self.assertIn("cosign attest --yes --type slsaprovenance", self.job)
        self.assertIn("cosign attest --yes --type cyclonedx", self.job)
        self.assertIn("deploy/releases/verify_build_provenance.py", self.job)
        self.assertIn("reconcile_image_dependencies.py", self.job)
        self.assertIn("worldos-frontend", self.job)
        self.assertIn("publish-frontend.outputs.digest", self.job)
        self.assertIn("worldos-release-frontend-image-sbom.cdx.json", self.job)
        self.assertIn("worldos-release-frontend-provenance-verified.json", self.job)
        self.assertIn("worldos-signed-release-", self.job)


if __name__ == "__main__":
    unittest.main()
