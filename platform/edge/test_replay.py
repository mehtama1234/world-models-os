"""Unit tests for the WorldOS Edge Trajectory Replay Driver (`platform/edge/replay.py`)."""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

_EDGE_DIR = Path(__file__).resolve().parent
if str(_EDGE_DIR) not in sys.path:
    sys.path.insert(0, str(_EDGE_DIR))

from replay import (  # noqa: E402
    MAX_ZIP_MEMBER_BYTES,
    NPY_MAGIC,
    SCHEMA_VERSION,
    main,
    read_npy_array,
    replay_lerobot_jsonl,
    replay_npz_episode,
)

_DTYPE_STRUCT = {
    "<f4": "f",
    "<f8": "d",
    "<i4": "i",
    "<i8": "q",
}


def make_npy_bytes(
    shape: tuple[int, ...],
    values: list[float | int],
    *,
    descr: str = "<f4",
    version: tuple[int, int] = (1, 0),
    fortran_order: bool = False,
) -> bytes:
    """Tiny pure-Python `.npy` v1/v2/v3 serializer for tests."""
    major, minor = version
    header_dict = (
        f"{{'descr': {descr!r}, 'fortran_order': {fortran_order!r}, 'shape': {shape!r}, }}"
    )
    encoding = "utf-8" if major == 3 else "latin1"
    header_bytes = header_dict.encode(encoding)

    preamble_len = 10 if major == 1 else 12
    # Pad header to 64-byte alignment ending with newline per NEP 1.
    pad_len = (64 - ((preamble_len + len(header_bytes) + 1) % 64)) % 64
    padded_header = header_bytes + (b" " * pad_len) + b"\n"

    if major == 1:
        header_len_bytes = struct.pack("<H", len(padded_header))
    else:
        header_len_bytes = struct.pack("<I", len(padded_header))

    if descr in _DTYPE_STRUCT:
        fmt_char = _DTYPE_STRUCT[descr]
        payload = struct.pack(f"<{len(values)}{fmt_char}", *values)
    else:
        # Used to synthesize malicious/unsupported dtypes (e.g., '|O') in security tests.
        payload = b"\x00" * (max(1, len(values)) * 8)

    return NPY_MAGIC + bytes([major, minor]) + header_len_bytes + padded_header + payload


def write_npz_episode(path: Path, arrays: dict[str, bytes]) -> Path:
    """Pure-Python `.npz` writer packaging raw `.npy` buffers into a zip archive."""
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, buf in arrays.items():
            zf.writestr(name, buf)
    return path


class TestReadNpyArray(unittest.TestCase):
    def test_v1_v2_v3_and_supported_dtypes(self) -> None:
        for version in ((1, 0), (2, 0), (3, 0)):
            with self.subTest(version=version):
                raw_f4 = make_npy_bytes((2, 3), [0.5, -1.0, 2.0, 1.25, 0.0, -0.75], descr="<f4", version=version)
                shape, vals = read_npy_array(raw_f4)
                self.assertEqual(shape, (2, 3))
                self.assertEqual(len(vals), 6)
                self.assertAlmostEqual(vals[0], 0.5, places=6)
                self.assertAlmostEqual(vals[3], 1.25, places=6)

        for descr, expected in (
            ("<f8", [1.5, -2.25]),
            ("<i4", [3.0, -4.0]),
            ("<i8", [10.0, -20.0]),
        ):
            with self.subTest(descr=descr):
                raw = make_npy_bytes((1, 2), [int(v) if "i" in descr else v for v in expected], descr=descr)
                shape, vals = read_npy_array(raw)
                self.assertEqual(shape, (1, 2))
                self.assertEqual(vals, expected)

    def test_rejects_object_pickle_dtype_and_fortran_order(self) -> None:
        pickle_npy = make_npy_bytes((2,), [0, 0], descr="|O")
        with self.assertRaisesRegex(ValueError, "Object/pickle"):
            read_npy_array(pickle_npy)

        fortran_npy = make_npy_bytes((2, 2), [1.0, 2.0, 3.0, 4.0], descr="<f4", fortran_order=True)
        with self.assertRaisesRegex(ValueError, "Fortran-order"):
            read_npy_array(fortran_npy)


class TestReplayNpzAndLeRobot(unittest.TestCase):
    def test_nominal_npz_ignores_wrist_rgb(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            ep_path = Path(tmp_dir) / "episode_001.npz"
            T, A, D = 20, 4, 3
            actions = [0.5 if (i % 2 == 0) else -0.75 for i in range(T * A)]
            # Smooth state trajectory: step delta = 0.1 along axis 0
            states: list[float] = []
            for t in range(T + 1):
                states.extend([0.1 * t, 0.0, 0.0])

            # Include a dummy wrist_rgb.npy with non-numeric/object header to prove it is never parsed.
            dummy_rgb = make_npy_bytes((T, 4, 4, 3), [0], descr="|O")
            write_npz_episode(
                ep_path,
                {
                    "actions.npy": make_npy_bytes((T, A), actions, descr="<f4"),
                    "state.npy": make_npy_bytes((T + 1, D), states, descr="<f8"),
                    "wrist_rgb.npy": dummy_rgb,
                    "agentview_rgb.npy": b"NOT_EVEN_A_VALID_NPY_VIDEO_BLOB",
                },
            )

            expected_sha = hashlib.sha256(ep_path.read_bytes()).hexdigest()
            receipt = replay_npz_episode(ep_path)

            self.assertEqual(receipt["schema_version"], SCHEMA_VERSION)
            self.assertEqual(receipt["source_sha256"], expected_sha)
            self.assertEqual(len(receipt["source_sha256"]), 64)
            self.assertEqual(receipt["byte_size"], ep_path.stat().st_size)
            self.assertEqual(receipt["frame_count"], T)
            self.assertEqual(receipt["horizon_steps"], T)
            self.assertEqual(receipt["action_dim"], A)
            self.assertEqual(receipt["shield_interventions"], 0)
            self.assertFalse(receipt["safe_stop_triggered"])
            self.assertAlmostEqual(receipt["max_action_norm"], 0.75, places=6)
            self.assertAlmostEqual(receipt["mean_state_step_delta"], 0.1, places=6)
            self.assertAlmostEqual(receipt["max_state_step_delta"], 0.1, places=6)
            self.assertEqual(receipt["primary_fault"], "nominal")
            self.assertFalse(receipt["raw_video_uploaded"])
            self.assertEqual(receipt["source_hash_status"], "OPERATOR_SUPPLIED_UNVERIFIED")

    def test_unsafe_action_spike_triggers_dynamics_shift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            ep_path = Path(tmp_dir) / "episode_002.npz"
            T, A = 12, 3
            actions = [0.25] * (T * A)
            # Inject spike of 3.5 at timestep 5, dim 1
            actions[5 * A + 1] = 3.5
            write_npz_episode(
                ep_path,
                {
                    "actions.npy": make_npy_bytes((T, A), actions, descr="<f4"),
                    "wrist_rgb.npy": b"RAW_RGB_IGNORED",
                },
            )

            receipt = replay_npz_episode(ep_path, safe_action_limit=2.0, latency_ms=100.0)
            self.assertGreaterEqual(receipt["shield_interventions"], 1)
            self.assertEqual(receipt["shield_interventions"], 1)
            self.assertFalse(receipt["safe_stop_triggered"])
            self.assertAlmostEqual(receipt["max_action_norm"], 3.5, places=6)
            self.assertEqual(receipt["primary_fault"], "dynamics_shift")
            self.assertFalse(receipt["raw_video_uploaded"])

    def test_long_horizon_triggers_horizon_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            ep_path = Path(tmp_dir) / "episode_003.npz"
            T, A = 60, 2
            actions = [0.4] * (T * A)
            eef = [0.02 * t for t in range(T + 1) for _ in range(2)]
            write_npz_episode(
                ep_path,
                {
                    "actions.npy": make_npy_bytes((T, A), actions, descr="<f4"),
                    "eef_pos.npy": make_npy_bytes((T + 1, 2), eef, descr="<f4"),
                },
            )

            receipt = replay_npz_episode(ep_path)
            self.assertEqual(receipt["frame_count"], 60)
            self.assertEqual(receipt["horizon_steps"], 60)
            self.assertEqual(receipt["shield_interventions"], 0)
            self.assertEqual(receipt["primary_fault"], "horizon_drift")
            self.assertAlmostEqual(receipt["max_state_step_delta"], math.hypot(0.02, 0.02), places=5)

    def test_lerobot_jsonl_replay_matching_schema_and_counts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            jsonl_path = Path(tmp_dir) / "episode_004.jsonl"
            lines = []
            for t in range(10):
                act = [0.3, -0.4, 3.5 if t == 4 else 0.5]
                state = [0.05 * t, 0.0]
                lines.append(
                    json.dumps(
                        {
                            "episode_index": 4,
                            "frame_index": t,
                            "action": act,
                            "observation.state": state,
                            "observation.images.wrist": "ignored_video_frame_ref",
                        }
                    )
                )
            jsonl_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

            npz_path = Path(tmp_dir) / "schema_ref.npz"
            write_npz_episode(
                npz_path,
                {"actions.npy": make_npy_bytes((2, 3), [0.1] * 6, descr="<f4")},
            )

            npz_receipt = replay_npz_episode(npz_path)
            lr_receipt = replay_lerobot_jsonl(jsonl_path, safe_action_limit=2.0, latency_ms=100.0)

            self.assertEqual(set(lr_receipt.keys()), set(npz_receipt.keys()))
            self.assertEqual(lr_receipt["schema_version"], SCHEMA_VERSION)
            self.assertEqual(lr_receipt["frame_count"], 10)
            self.assertEqual(lr_receipt["horizon_steps"], 10)
            self.assertEqual(lr_receipt["action_dim"], 3)
            self.assertEqual(lr_receipt["shield_interventions"], 1)
            self.assertFalse(lr_receipt["safe_stop_triggered"])
            self.assertAlmostEqual(lr_receipt["max_action_norm"], 3.5, places=6)
            self.assertAlmostEqual(lr_receipt["mean_state_step_delta"], 0.05, places=6)
            self.assertAlmostEqual(lr_receipt["max_state_step_delta"], 0.05, places=6)
            self.assertEqual(lr_receipt["primary_fault"], "dynamics_shift")
            self.assertFalse(lr_receipt["raw_video_uploaded"])
            self.assertEqual(lr_receipt["source_hash_status"], "OPERATOR_SUPPLIED_UNVERIFIED")
            self.assertEqual(
                lr_receipt["source_sha256"],
                hashlib.sha256(jsonl_path.read_bytes()).hexdigest(),
            )

    def test_symlink_and_pickle_dtype_rejected_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            real_npz = Path(tmp_dir) / "real.npz"
            write_npz_episode(
                real_npz,
                {"actions.npy": make_npy_bytes((4, 2), [0.1] * 8, descr="<f4")},
            )
            link_npz = Path(tmp_dir) / "link.npz"
            os.symlink(real_npz, link_npz)

            with self.assertRaisesRegex(ValueError, "Symlinks are not allowed"):
                replay_npz_episode(link_npz)

            real_jsonl = Path(tmp_dir) / "real.jsonl"
            real_jsonl.write_text('{"action": [0.1, 0.2]}\n', encoding="utf-8")
            link_jsonl = Path(tmp_dir) / "link.jsonl"
            os.symlink(real_jsonl, link_jsonl)

            with self.assertRaisesRegex(ValueError, "Symlinks are not allowed"):
                replay_lerobot_jsonl(link_jsonl)

            pickle_npz = Path(tmp_dir) / "pickle_actions.npz"
            write_npz_episode(
                pickle_npz,
                {"actions.npy": make_npy_bytes((4, 2), [0] * 8, descr="|O")},
            )
            with self.assertRaisesRegex(ValueError, "Object/pickle"):
                replay_npz_episode(pickle_npz)

    def test_zip_bomb_member_rejected_and_sla_safe_stop_and_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            # Synthesize a highly compressed >64 MiB zero member to verify zip-bomb rejection.
            bomb_npz = Path(tmp_dir) / "bomb.npz"
            with zipfile.ZipFile(bomb_npz, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("actions.npy", b"\x00" * (MAX_ZIP_MEMBER_BYTES + 1024))
            with self.assertRaisesRegex(ValueError, "64 MiB"):
                replay_npz_episode(bomb_npz)

            # Latency SLA breach triggers safe_stop_triggered and CLI emits JSON receipt.
            ep_path = Path(tmp_dir) / "sla.npz"
            write_npz_episode(
                ep_path,
                {"actions.npy": make_npy_bytes((5, 2), [0.5] * 10, descr="<f4")},
            )
            receipt = replay_npz_episode(ep_path, latency_ms=250.0, sla_ms=190.0)
            self.assertTrue(receipt["safe_stop_triggered"])
            self.assertEqual(receipt["shield_interventions"], 5)
            self.assertEqual(receipt["primary_fault"], "dynamics_shift")

            buf = io.StringIO()
            with patch("sys.stdout", buf):
                exit_code = main(["--npz", str(ep_path)])
            self.assertEqual(exit_code, 0)
            cli_payload = json.loads(buf.getvalue())
            self.assertEqual(cli_payload["schema_version"], SCHEMA_VERSION)
            self.assertEqual(cli_payload["frame_count"], 5)


if __name__ == "__main__":
    unittest.main()
