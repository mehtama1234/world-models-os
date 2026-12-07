"""Unit tests for the standalone WorldOS Hardware-in-the-Loop Edge Agent."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

_EDGE_DIR = Path(__file__).resolve().parent
if str(_EDGE_DIR) not in sys.path:
    sys.path.insert(0, str(_EDGE_DIR))

from agent import (  # noqa: E402
    MAX_EPISODE_BYTES,
    EdgeAgent,
    hash_local_episode_file,
    local_aa203_shield,
    main,
)


class TestLocalAA203Shield(unittest.TestCase):
    def test_within_safe_envelope(self) -> None:
        t0 = time.perf_counter()
        result = local_aa203_shield(proposed_action=1.25, safe_limit=2.0, latency_ms=85.0, sla_ms=190.0)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        self.assertLess(elapsed_ms, 5.0)
        self.assertEqual(result["applied_action"], 1.25)
        self.assertFalse(result["shield_intervened"])
        self.assertFalse(result["safe_stop"])
        self.assertEqual(result["execution_scope"], "local_realtime_only")

    def test_clamps_positive_and_negative_actions(self) -> None:
        t0 = time.perf_counter()
        pos = local_aa203_shield(proposed_action=4.75, safe_limit=2.0, latency_ms=100.0, sla_ms=190.0)
        neg = local_aa203_shield(proposed_action=-3.5, safe_limit=2.0, latency_ms=100.0, sla_ms=190.0)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        self.assertLess(elapsed_ms, 5.0)
        self.assertEqual(pos["applied_action"], 2.0)
        self.assertTrue(pos["shield_intervened"])
        self.assertFalse(pos["safe_stop"])

        self.assertEqual(neg["applied_action"], -2.0)
        self.assertTrue(neg["shield_intervened"])
        self.assertFalse(neg["safe_stop"])

    def test_safe_stop_on_latency_sla_breach(self) -> None:
        t0 = time.perf_counter()
        result = local_aa203_shield(proposed_action=1.1, safe_limit=2.0, latency_ms=190.5, sla_ms=190.0)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        self.assertLess(elapsed_ms, 5.0)
        self.assertEqual(result["applied_action"], 0.0)
        self.assertTrue(result["safe_stop"])
        self.assertTrue(result["shield_intervened"])
        self.assertEqual(result["reason"], "latency_sla_exceeded")

    def test_safe_stop_on_non_finite_action(self) -> None:
        result = local_aa203_shield(proposed_action=float("nan"), safe_limit=2.0, latency_ms=50.0)
        self.assertEqual(result["applied_action"], 0.0)
        self.assertTrue(result["safe_stop"])
        self.assertTrue(result["shield_intervened"])


class TestLocalEpisodeHashing(unittest.TestCase):
    def test_hash_local_episode_file_metadata_only(self) -> None:
        sentinel = b"RAW_VIDEO_FRAME_SECRET_DO_NOT_UPLOAD_" * 4096
        with tempfile.TemporaryDirectory() as tmpdir:
            ep_path = Path(tmpdir) / "so101_run_001.mcap"
            ep_path.write_bytes(sentinel)

            result = hash_local_episode_file(ep_path)

            self.assertEqual(result["source_sha256"], hashlib.sha256(sentinel).hexdigest())
            self.assertEqual(result["byte_size"], len(sentinel))
            self.assertEqual(result["source_hash_status"], "OPERATOR_SUPPLIED_UNVERIFIED")
            self.assertIs(result["raw_bytes_uploaded"], False)

            serialized = json.dumps(result)
            self.assertNotIn("RAW_VIDEO_FRAME_SECRET_DO_NOT_UPLOAD", serialized)

    def test_rejects_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            real_file = Path(tmpdir) / "real.mcap"
            real_file.write_bytes(b"episode-bytes")
            link_path = Path(tmpdir) / "link.mcap"
            link_path.symlink_to(real_file)

            with self.assertRaises(ValueError):
                hash_local_episode_file(link_path)

    def test_rejects_oversized_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            big_file = Path(tmpdir) / "too_big.mcap"
            with open(big_file, "wb") as handle:
                handle.truncate(MAX_EPISODE_BYTES + 1)

            with self.assertRaises(ValueError):
                hash_local_episode_file(big_file)


class TestEdgeAgentSpooling(unittest.TestCase):
    def test_offline_spool_and_flush_recovery(self) -> None:
        raw_sentinel = b"CAMERA_RGB_BYTES_MUST_STAY_LOCAL_999"
        delivered_calls: list[tuple[str, dict, dict]] = []
        network_up = False

        def fake_sender(url: str, payload: dict, headers: dict) -> dict:
            if not network_up:
                raise ConnectionError("WAN link down")
            delivered_calls.append((url, payload, headers))
            return {"ok": True}

        with tempfile.TemporaryDirectory() as tmpdir:
            spool_path = Path(tmpdir) / "spool" / "edge.jsonl"
            ep_file = Path(tmpdir) / "ep_42.mcap"
            ep_file.write_bytes(raw_sentinel)

            agent = EdgeAgent(
                api_base_url="https://worldos.test",
                spool_path=spool_path,
                site="austin-site-1",
                cell="so101-cell-a",
                bearer_token="edge-secret-token",
                sender=fake_sender,
            )

            # While offline, both calls should spool cleanly without raising.
            ep_res = agent.record_episode_manifest(
                ep_file,
                policy_revision="pol-v6.1",
                task_family="bin_picking",
                study_ref="study_01",
                trial_ref="trial_01",
            )
            self.assertFalse(ep_res["delivered"])
            self.assertTrue(ep_res["spooled"])
            self.assertIs(ep_res["raw_bytes_uploaded"], False)
            self.assertEqual(ep_res["source_sha256"], hashlib.sha256(raw_sentinel).hexdigest())

            tel_res = agent.emit_site_telemetry(
                "dep_007",
                {"latency_ms": 92.4, "shield_intervened_count": 0, "total_ticks": 100},
            )
            self.assertFalse(tel_res["delivered"])
            self.assertTrue(tel_res["spooled"])

            # Verify spool has 2 entries and contains zero raw episode bytes.
            spool_text = spool_path.read_text(encoding="utf-8")
            self.assertEqual(len(spool_text.splitlines()), 2)
            self.assertNotIn("CAMERA_RGB_BYTES_MUST_STAY_LOCAL", spool_text)

            # Recover network and flush spool.
            network_up = True
            flush_summary = agent.flush_spool()
            self.assertEqual(flush_summary, {"flushed": 2, "remaining": 0})
            self.assertEqual(len(delivered_calls), 2)
            self.assertEqual(delivered_calls[0][0], "https://worldos.test/api/v1/episodes")
            self.assertEqual(
                delivered_calls[1][0],
                "https://worldos.test/api/v1/fleet/deployments/dep_007/telemetry",
            )
            self.assertEqual(delivered_calls[0][2]["Authorization"], "Bearer edge-secret-token")

            # Subsequent flush is a clean no-op.
            self.assertEqual(agent.flush_spool(), {"flushed": 0, "remaining": 0})

    def test_partial_flush_preserves_still_failing_entries(self) -> None:
        call_count = 0

        def flaky_sender(url: str, payload: dict, headers: dict) -> dict:
            nonlocal call_count
            call_count += 1
            if call_count <= 2:
                raise ConnectionError("initial outage")
            if url.endswith("/telemetry"):
                raise ConnectionError("telemetry endpoint still down")
            return {"ok": True}

        with tempfile.TemporaryDirectory() as tmpdir:
            spool_path = Path(tmpdir) / "edge.jsonl"
            ep_file = Path(tmpdir) / "ep_01.mcap"
            ep_file.write_bytes(b"ep-content")

            agent = EdgeAgent(
                api_base_url="https://worldos.test",
                spool_path=spool_path,
                site="austin-site-1",
                cell="cell-01",
                sender=flaky_sender,
            )
            agent.record_episode_manifest(ep_file, policy_revision="pol-v1", task_family="picking")
            agent.emit_site_telemetry("dep_1", {"latency_ms": 80.0})

            summary = agent.flush_spool()
            self.assertEqual(summary, {"flushed": 1, "remaining": 1})
            remaining_lines = spool_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(remaining_lines), 1)
            self.assertIn("/telemetry", remaining_lines[0])


class TestEdgeAgentCLI(unittest.TestCase):
    def test_cli_hash_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ep_file = Path(tmpdir) / "cli_ep.mcap"
            payload = b"cli-test-bytes"
            ep_file.write_bytes(payload)

            stdout = io.StringIO()
            with patch("sys.stdout", stdout):
                code = main(["--hash-file", str(ep_file)])

            self.assertEqual(code, 0)
            parsed = json.loads(stdout.getvalue())
            self.assertEqual(parsed["source_sha256"], hashlib.sha256(payload).hexdigest())
            self.assertIs(parsed["raw_bytes_uploaded"], False)

    def test_cli_flush_spool_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            spool_file = Path(tmpdir) / "missing.jsonl"
            stdout = io.StringIO()
            with patch("sys.stdout", stdout):
                code = main(["--flush-spool", str(spool_file)])

            self.assertEqual(code, 0)
            self.assertEqual(json.loads(stdout.getvalue()), {"flushed": 0, "remaining": 0})


if __name__ == "__main__":
    unittest.main()
