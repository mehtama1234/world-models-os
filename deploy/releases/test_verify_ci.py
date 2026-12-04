import io
import json
import unittest
from verify_ci import REQUIRED_JOBS, WORKFLOW_NAME, WORKFLOW_PATH, verify_run


REPOSITORY = "mehtama1234/world-models-os"
RUN_ID = "123456"
COMMIT = "a" * 40


def response(payload):
    return io.BytesIO(json.dumps(payload).encode())


def run_payload(**updates):
    return {
        "name": WORKFLOW_NAME,
        "path": WORKFLOW_PATH,
        "event": "push",
        "head_branch": "main",
        "head_repository": {"full_name": REPOSITORY},
        "head_sha": COMMIT,
        "status": "completed",
        "conclusion": "success",
        **updates,
    }


def jobs_payload(**updates):
    return {
        "jobs": [
            {"name": name, "status": "completed", "conclusion": "success"}
            for name in REQUIRED_JOBS.values()
        ],
        **updates,
    }


class HostedCIVerificationTests(unittest.TestCase):
    def make_opener(self, run=None, jobs=None):
        payloads = [run or run_payload(), jobs or jobs_payload()]
        captured = []

        def opener(request, timeout):
            captured.append((request, timeout))
            return response(payloads.pop(0))

        return opener, captured

    def test_verifies_exact_run_and_required_job_conclusions(self):
        opener, captured = self.make_opener()
        result = verify_run(REPOSITORY, RUN_ID, COMMIT, opener=opener)
        self.assertEqual(result["repository"], REPOSITORY)
        self.assertEqual(result["run_id"], int(RUN_ID))
        self.assertEqual(result["source_commit"], COMMIT)
        self.assertEqual(result["jobs"], {key: "success" for key in REQUIRED_JOBS})
        self.assertEqual(len(captured), 2)
        self.assertTrue(captured[0][0].full_url.endswith(f"/actions/runs/{RUN_ID}"))
        self.assertTrue(captured[1][0].full_url.endswith(f"/actions/runs/{RUN_ID}/jobs?per_page=100"))

    def test_rejects_mismatched_commit(self):
        opener, _ = self.make_opener(run=run_payload(head_sha="b" * 40))
        with self.assertRaisesRegex(ValueError, "does not match"):
            verify_run(REPOSITORY, RUN_ID, COMMIT, opener=opener)

    def test_rejects_different_workflow(self):
        opener, _ = self.make_opener(run=run_payload(path=".github/workflows/other.yml"))
        with self.assertRaisesRegex(ValueError, "pinned WorldOS CI workflow"):
            verify_run(REPOSITORY, RUN_ID, COMMIT, opener=opener)

    def test_rejects_non_main_branch_or_pull_request_event(self):
        for updates in ({"head_branch": "feature/release"}, {"event": "pull_request"}):
            with self.subTest(updates=updates):
                opener, _ = self.make_opener(run=run_payload(**updates))
                with self.assertRaises(ValueError):
                    verify_run(REPOSITORY, RUN_ID, COMMIT, opener=opener)

    def test_rejects_fork_origin(self):
        opener, _ = self.make_opener(
            run=run_payload(head_repository={"full_name": "contributor/world-models-os"})
        )
        with self.assertRaisesRegex(ValueError, "not a fork"):
            verify_run(REPOSITORY, RUN_ID, COMMIT, opener=opener)

    def test_rejects_incomplete_or_failed_workflow(self):
        for run in (run_payload(status="in_progress", conclusion=None),
                    run_payload(conclusion="failure")):
            with self.subTest(run=run):
                opener, _ = self.make_opener(run=run)
                with self.assertRaisesRegex(ValueError, "completed with success"):
                    verify_run(REPOSITORY, RUN_ID, COMMIT, opener=opener)

    def test_rejects_missing_or_duplicate_required_job(self):
        for jobs in (
            jobs_payload(jobs=[]),
            jobs_payload(jobs=jobs_payload()["jobs"] + [jobs_payload()["jobs"][0]]),
        ):
            with self.subTest(jobs=jobs):
                opener, _ = self.make_opener(jobs=jobs)
                with self.assertRaisesRegex(ValueError, "must appear exactly once"):
                    verify_run(REPOSITORY, RUN_ID, COMMIT, opener=opener)

    def test_rejects_failed_or_running_required_job(self):
        for status, conclusion in (("completed", "failure"), ("in_progress", None)):
            jobs = jobs_payload()
            jobs["jobs"][0].update(status=status, conclusion=conclusion)
            opener, _ = self.make_opener(jobs=jobs)
            with self.subTest(status=status, conclusion=conclusion):
                with self.assertRaisesRegex(ValueError, "must be completed with success"):
                    verify_run(REPOSITORY, RUN_ID, COMMIT, opener=opener)

    def test_rejects_malformed_identifiers_before_network_access(self):
        opener, captured = self.make_opener()
        for repository, run_id, commit in (
            ("mehtama1234/world-models-os?x=1", RUN_ID, COMMIT),
            ("mehtama1234/..", RUN_ID, COMMIT),
            (REPOSITORY, "1/2", COMMIT),
            (REPOSITORY, "1" * 21, COMMIT),
            (REPOSITORY, RUN_ID, "A" * 40),
        ):
            with self.subTest(repository=repository, run_id=run_id, commit=commit):
                with self.assertRaises(ValueError):
                    verify_run(repository, run_id, commit, opener=opener)
        self.assertEqual(captured, [])


if __name__ == "__main__":
    unittest.main()
