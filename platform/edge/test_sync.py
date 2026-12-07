"""Unit and local-HTTP integration tests for `platform/edge/sync.py`."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import socket
import struct
import sys
import tempfile
import threading
from typing import Any
import unittest
from unittest.mock import patch
import zipfile

_EDGE_DIR = Path(__file__).resolve().parent
if str(_EDGE_DIR) not in sys.path:
    sys.path.insert(0, str(_EDGE_DIR))

from replay import NPY_MAGIC  # noqa: E402
from sync import (  # noqa: E402
    IDEMPOTENCY_HEADER,
    RawMediaGuardError,
    SpoolQueue,
    compute_idempotency_key,
    flush_spool,
    main,
    sync_episode,
    sync_payload,
    validate_sanitized_payload,
)


def _make_npy_f4(shape: tuple[int, ...], values: list[float]) -> bytes:
    header = f"{{'descr': '<f4', 'fortran_order': False, 'shape': {shape!r}, }}".encode("latin1")
    pad_len = (64 - ((10 + len(header) + 1) % 64)) % 64
    padded_header = header + (b" " * pad_len) + b"\n"
    payload = struct.pack(f"<{len(values)}f", *values)
    return NPY_MAGIC + bytes([1, 0]) + struct.pack("<H", len(padded_header)) + padded_header + payload


def _write_sample_npz(path: Path, timesteps: int = 12) -> Path:
    actions = [0.25 if (i % 2 == 0) else -0.35 for i in range(timesteps * 4)]
    states = [0.05 * t for t in range(timesteps) for _ in range(3)]
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("actions.npy", _make_npy_f4((timesteps, 4), actions))
        zf.writestr("state.npy", _make_npy_f4((timesteps, 3), states))
        # Dummy RGB member that replay.py must skip and sync.py must never receive/transmit.
        zf.writestr("wrist_rgb.npy", b"FAKE_RAW_RGB_VIDEO_BYTES_NEVER_UPLOADED" * 32)
    return path


def _unused_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _MockControlPlane:
    """Real local ThreadingHTTPServer simulating WorldOS control-plane ingestion."""

    def __init__(self, *, force_status: int | None = None) -> None:
        self.received: list[dict[str, Any]] = []
        self.seen_keys: set[str] = set()
        self.force_status = force_status
        self._lock = threading.Lock()

        parent = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw_body = self.rfile.read(length) if length > 0 else b""
                idem_key = self.headers.get(IDEMPOTENCY_HEADER, "")
                auth_header = self.headers.get("Authorization")

                if parent.force_status is not None:
                    status = parent.force_status
                    resp_obj = {"status": "forced", "code": status}
                else:
                    body_json = json.loads(raw_body.decode("utf-8"))
                    with parent._lock:
                        if idem_key and idem_key in parent.seen_keys:
                            status = 409
                            resp_obj = {"status": "duplicate", "idempotency_key": idem_key}
                        else:
                            if idem_key:
                                parent.seen_keys.add(idem_key)
                            parent.received.append(
                                {
                                    "path": self.path,
                                    "idempotency_key": idem_key,
                                    "authorization": auth_header,
                                    "payload": body_json,
                                }
                            )
                            status = 201
                            resp_obj = {"status": "accepted", "idempotency_key": idem_key}

                encoded = json.dumps(resp_obj).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host, self.port = self.server.server_address
        self.base_url = f"http://{self.host}:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> "_MockControlPlane":
        self._thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=3.0)


class TestEdgeSyncBridge(unittest.TestCase):
    def test_online_npz_replay_syncs_with_idempotency_key_and_no_raw_video(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir, _MockControlPlane() as server:
            ep_path = _write_sample_npz(Path(tmp_dir) / "episode_001.npz")
            spool_dir = Path(tmp_dir) / "spool"

            result = sync_episode(
                ep_path,
                server.base_url,
                spool_dir=spool_dir,
                bearer_token="edge-test-token-123",
            )

            self.assertEqual(result["status"], "sent")
            self.assertEqual(result["http_status"], 201)
            self.assertEqual(len(server.received), 1)

            delivered = server.received[0]
            self.assertEqual(delivered["path"], "/api/v1/episodes")
            self.assertEqual(delivered["authorization"], "Bearer edge-test-token-123")
            self.assertFalse(delivered["payload"]["raw_video_uploaded"])
            expected_key = compute_idempotency_key(delivered["payload"])
            self.assertEqual(delivered["idempotency_key"], expected_key)
            self.assertEqual(result["idempotency_key"], expected_key)
            self.assertEqual(SpoolQueue(spool_dir).count(), 0)

    def test_offline_spooling_then_flush_delivers_and_drains_spool(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            ep_path = _write_sample_npz(Path(tmp_dir) / "episode_offline.npz")
            spool_dir = Path(tmp_dir) / "spool"
            dead_port = _unused_loopback_port()
            unreachable_url = f"http://127.0.0.1:{dead_port}"

            spooled = sync_episode(
                ep_path,
                unreachable_url,
                spool_dir=spool_dir,
                timeout_s=1.0,
            )

            self.assertEqual(spooled["status"], "spooled")
            spool_file = Path(spooled["spool_path"])
            self.assertTrue(spool_file.is_file())
            self.assertEqual(spool_file.name, f"{spooled['idempotency_key']}.json")
            self.assertEqual(SpoolQueue(spool_dir).count(), 1)

            # Control plane comes online; flush_spool delivers and drains spool to 0.
            with _MockControlPlane() as server:
                flushed = flush_spool(spool_dir, server.base_url, bearer_token="flush-token")
                self.assertEqual(flushed["sent"], 1)
                self.assertEqual(flushed["already_present"], 0)
                self.assertEqual(flushed["remaining"], 0)
                self.assertEqual(flushed["errors"], [])
                self.assertEqual(SpoolQueue(spool_dir).count(), 0)
                self.assertEqual(len(server.received), 1)
                self.assertEqual(server.received[0]["idempotency_key"], spooled["idempotency_key"])
                self.assertFalse(server.received[0]["payload"]["raw_video_uploaded"])

    def test_http_5xx_spools_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir, _MockControlPlane(force_status=503) as server:
            ep_path = _write_sample_npz(Path(tmp_dir) / "episode_503.npz")
            spool_dir = Path(tmp_dir) / "spool"

            result = sync_episode(ep_path, server.base_url, spool_dir=spool_dir)
            self.assertEqual(result["status"], "spooled")
            self.assertEqual(result["http_status"], 503)
            self.assertEqual(SpoolQueue(spool_dir).count(), 1)

    def test_duplicate_409_removed_from_spool_without_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir, _MockControlPlane() as server:
            ep_path = _write_sample_npz(Path(tmp_dir) / "episode_dup.npz")
            spool_dir = Path(tmp_dir) / "spool"

            # First delivery succeeds and registers the idempotency key on the server.
            first = sync_episode(ep_path, server.base_url, spool_dir=spool_dir)
            self.assertEqual(first["status"], "sent")
            self.assertEqual(len(server.received), 1)

            # Re-spool the exact same sanitized receipt (simulating a retry after lost ACK).
            queue = SpoolQueue(spool_dir)
            key, spooled_path = queue.enqueue(first["receipt"])
            self.assertEqual(key, first["idempotency_key"])
            self.assertTrue(spooled_path.is_file())

            # Flushing encounters HTTP 409 and cleanly removes the duplicate from spool.
            flushed = flush_spool(spool_dir, server.base_url)
            self.assertEqual(flushed["sent"], 0)
            self.assertEqual(flushed["already_present"], 1)
            self.assertEqual(flushed["remaining"], 0)
            self.assertEqual(flushed["errors"], [])
            self.assertEqual(queue.count(), 0)
            self.assertEqual(len(server.received), 1)

    def test_strict_raw_video_rejection_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir, _MockControlPlane() as server:
            spool_dir = Path(tmp_dir) / "spool"

            bad_payloads = [
                {"source_sha256": "abc", "raw_video_uploaded": True},
                {"source_sha256": "abc", "raw_video_uploaded": False, "rgb": [[255, 0, 0]]},
                {"source_sha256": "abc", "raw_video_uploaded": False, "agentview_rgb": [1, 2, 3]},
                {"source_sha256": "abc", "raw_video_uploaded": False, "nested": {"image": "base64..."}},
                {"source_sha256": "abc", "raw_video_uploaded": False, "frames": [1, 2]},
                {"source_sha256": "abc", "raw_video_uploaded": False, "pixels": [0, 1]},
            ]

            for payload in bad_payloads:
                with self.subTest(payload=payload):
                    with self.assertRaises(RawMediaGuardError):
                        validate_sanitized_payload(payload)
                    with self.assertRaises(RawMediaGuardError):
                        sync_payload(payload, server.base_url, spool_dir=spool_dir)

            self.assertEqual(len(server.received), 0)
            self.assertEqual(SpoolQueue(spool_dir).count(), 0)

    def test_cli_sync_and_flush_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            ep_path = _write_sample_npz(Path(tmp_dir) / "episode_cli.npz")
            spool_dir = Path(tmp_dir) / "spool"
            dead_port = _unused_loopback_port()

            buf1 = io.StringIO()
            with patch("sys.stdout", buf1):
                rc1 = main(
                    [
                        "--input",
                        str(ep_path),
                        "--target-url",
                        f"http://127.0.0.1:{dead_port}",
                        "--spool-dir",
                        str(spool_dir),
                        "--timeout-s",
                        "1.0",
                    ]
                )
            self.assertEqual(rc1, 0)
            out1 = json.loads(buf1.getvalue())
            self.assertEqual(out1["status"], "spooled")

            with _MockControlPlane() as server:
                buf2 = io.StringIO()
                with patch("sys.stdout", buf2):
                    rc2 = main(
                        [
                            "--flush-only",
                            "--target-url",
                            server.base_url,
                            "--spool-dir",
                            str(spool_dir),
                        ]
                    )
                self.assertEqual(rc2, 0)
                out2 = json.loads(buf2.getvalue())
                self.assertEqual(out2["sent"], 1)
                self.assertEqual(out2["remaining"], 0)


if __name__ == "__main__":
    unittest.main()
