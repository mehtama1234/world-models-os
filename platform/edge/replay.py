"""Real `episode_*.npz` & LeRobot v3.0 Trajectory Replay Driver (`worldos-edge-replay`).

Zero-dependency (Python 3.12 stdlib only — no NumPy) edge replay driver that:
- Parses C-contiguous `.npy` v1/v2/v3 numeric arrays (`<f4`, `<f8`, `<i4`, `<i8`)
  while fail-closed rejecting object/pickle dtypes (`|O`), Fortran-order arrays,
  and zip-bomb members (> 64 MiB).
- Reuses `hash_local_episode_file` (symlink rejection, 512 MiB cap, SHA-256) and
  `local_aa203_shield` from `platform/edge/agent.py`.
- Explicitly skips/ignores all RGB image/video arrays (`agentview_rgb.npy`,
  `wrist_rgb.npy`, etc.) so raw video is never loaded or uploaded.
- Supports both `.npz` episode archives and LeRobot JSONL trajectory metadata,
  emitting a unified `EpisodeReplayReceipt` (`worldos-edge-replay/v1`).
"""

from __future__ import annotations

import argparse
import ast
import json
import math
from pathlib import Path
import struct
from typing import Any, Sequence
import zipfile

try:
    from .agent import (
        DEFAULT_SAFE_LIMIT,
        DEFAULT_SLA_MS,
        hash_local_episode_file,
        local_aa203_shield,
    )
except ImportError:  # pragma: no cover - direct script/unittest discovery import
    from agent import (  # type: ignore[no-redef]
        DEFAULT_SAFE_LIMIT,
        DEFAULT_SLA_MS,
        hash_local_episode_file,
        local_aa203_shield,
    )

SCHEMA_VERSION = "worldos-edge-replay/v1"
NPY_MAGIC = b"\x93NUMPY"
MAX_ZIP_MEMBER_BYTES = 64 * 1024 * 1024  # 64 MiB

# Allowed little-endian numeric dtypes -> (struct format char, itemsize in bytes).
_ALLOWED_DTYPES: dict[str, tuple[str, int]] = {
    "<f4": ("f", 4),
    "<f8": ("d", 8),
    "<i4": ("i", 4),
    "<i8": ("q", 8),
}

_MEDIA_MEMBER_TOKENS = (
    "rgb",
    "image",
    "img",
    "video",
    "camera",
    "cam",
    "depth",
    "pixels",
)


def _is_media_member(member_name: str) -> bool:
    """Return True if an archive member name corresponds to RGB/image/video data."""
    lower_name = Path(member_name).name.lower()
    return any(token in lower_name for token in _MEDIA_MEMBER_TOKENS)


def read_npy_array(data: bytes) -> tuple[tuple[int, ...], list[float]]:
    """Parse a C-contiguous NumPy `.npy` (v1, v2, or v3) buffer into `(shape, flat_floats)`.

    Supports little-endian `float32` (`<f4`), `float64` (`<f8`), `int32` (`<i4`),
    and `int64` (`<i8`) arrays only. Rejects object/pickle dtypes (`|O`), structured
    dtypes, Fortran-order arrays, and malformed or truncated payloads fail-closed.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError("data must be a bytes-like object")

    raw = bytes(data)
    if len(raw) < 10 or raw[:6] != NPY_MAGIC:
        raise ValueError("Invalid .npy header: missing NUMPY magic bytes")

    major = raw[6]
    minor = raw[7]
    if major == 1:
        header_len = struct.unpack_from("<H", raw, 8)[0]
        header_start = 10
        encoding = "latin1"
    elif major == 2:
        if len(raw) < 12:
            raise ValueError("Truncated .npy v2 header")
        header_len = struct.unpack_from("<I", raw, 8)[0]
        header_start = 12
        encoding = "latin1"
    elif major == 3:
        if len(raw) < 12:
            raise ValueError("Truncated .npy v3 header")
        header_len = struct.unpack_from("<I", raw, 8)[0]
        header_start = 12
        encoding = "utf-8"
    else:
        raise ValueError(f"Unsupported .npy format version: {major}.{minor}")

    header_end = header_start + header_len
    if header_end > len(raw):
        raise ValueError("Truncated .npy header length exceeds buffer size")

    try:
        header_text = raw[header_start:header_end].decode(encoding).strip()
        header = ast.literal_eval(header_text)
    except (UnicodeDecodeError, SyntaxError, ValueError) as exc:
        raise ValueError(f"Malformed .npy header dictionary: {exc}") from exc

    if not isinstance(header, dict):
        raise ValueError("Malformed .npy header: expected a dictionary")

    for required_key in ("descr", "fortran_order", "shape"):
        if required_key not in header:
            raise ValueError(f"Malformed .npy header: missing '{required_key}'")

    descr = header["descr"]
    fortran_order = header["fortran_order"]
    shape = header["shape"]

    if not isinstance(descr, str):
        raise ValueError("Structured or non-string .npy dtypes are not supported")

    if "O" in descr:
        raise ValueError(f"Object/pickle dtype '{descr}' is rejected for security")

    if descr not in _ALLOWED_DTYPES:
        raise ValueError(
            f"Unsupported .npy dtype '{descr}'; allowed dtypes: {sorted(_ALLOWED_DTYPES)}"
        )

    if not isinstance(fortran_order, bool):
        raise ValueError("Malformed .npy header: 'fortran_order' must be a bool")
    if fortran_order:
        raise ValueError("Fortran-order .npy arrays are not supported; expected C-contiguous")

    if not isinstance(shape, tuple) or any(
        isinstance(dim, bool) or not isinstance(dim, int) or dim < 0 for dim in shape
    ):
        raise ValueError(f"Malformed .npy shape: {shape!r}")

    fmt_char, itemsize = _ALLOWED_DTYPES[descr]
    num_elements = math.prod(shape) if shape else 1
    expected_bytes = num_elements * itemsize
    payload = raw[header_end:]

    if len(payload) != expected_bytes:
        raise ValueError(
            f".npy payload size mismatch: expected {expected_bytes} bytes for shape {shape}, "
            f"got {len(payload)} bytes"
        )

    if num_elements == 0:
        return shape, []

    unpacked = struct.unpack(f"<{num_elements}{fmt_char}", payload)
    if fmt_char in ("f", "d"):
        return shape, list(unpacked)
    return shape, [float(v) for v in unpacked]


def _read_zip_member_bounded(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    """Read a zip member while enforcing the 64 MiB zip-bomb cap on header and stream."""
    if info.file_size > MAX_ZIP_MEMBER_BYTES:
        raise ValueError(
            f"Zip member '{info.filename}' exceeds 64 MiB safety cap "
            f"({info.file_size} > {MAX_ZIP_MEMBER_BYTES} bytes)"
        )
    with zf.open(info, "r") as handle:
        data = handle.read(MAX_ZIP_MEMBER_BYTES + 1)
    if len(data) > MAX_ZIP_MEMBER_BYTES:
        raise ValueError(
            f"Zip member '{info.filename}' decompressed beyond 64 MiB safety cap"
        )
    return data


def _evaluate_trajectory(
    *,
    file_meta: dict[str, Any],
    action_rows: Sequence[Sequence[float]],
    state_rows: Sequence[Sequence[float]] | None,
    safe_action_limit: float,
    latency_ms: float,
    sla_ms: float,
) -> dict[str, Any]:
    """Run local AA203 shield and dynamics/horizon checks over a parsed trajectory."""
    frame_count = len(action_rows)
    if frame_count == 0:
        raise ValueError("Trajectory must contain at least one action timestep")

    action_dim = len(action_rows[0])
    if action_dim == 0:
        raise ValueError("Action vector dimension must be >= 1")

    shield_interventions = 0
    safe_stop_triggered = False
    max_action_norm = 0.0

    for row in action_rows:
        if len(row) != action_dim:
            raise ValueError(
                f"Inconsistent action dimension: expected {action_dim}, got {len(row)}"
            )
        if any(not math.isfinite(val) for val in row):
            step_max_abs = math.nan
        else:
            step_max_abs = max(abs(float(val)) for val in row)
            if step_max_abs > max_action_norm:
                max_action_norm = step_max_abs

        shield_result = local_aa203_shield(
            proposed_action=step_max_abs,
            safe_limit=safe_action_limit,
            latency_ms=latency_ms,
            sla_ms=sla_ms,
        )
        if shield_result["shield_intervened"]:
            shield_interventions += 1
        if shield_result["safe_stop"]:
            safe_stop_triggered = True

    mean_state_step_delta = 0.0
    max_state_step_delta = 0.0
    if state_rows is not None and len(state_rows) >= 2:
        state_dim = len(state_rows[0])
        if state_dim == 0:
            raise ValueError("State vector dimension must be >= 1")
        deltas: list[float] = []
        for idx in range(len(state_rows) - 1):
            prev_state = state_rows[idx]
            curr_state = state_rows[idx + 1]
            if len(prev_state) != state_dim or len(curr_state) != state_dim:
                raise ValueError("Inconsistent state dimension across timesteps")
            if any(not math.isfinite(v) for v in prev_state) or any(
                not math.isfinite(v) for v in curr_state
            ):
                raise ValueError("Non-finite value detected in state trajectory")
            deltas.append(math.dist(prev_state, curr_state))
        mean_state_step_delta = sum(deltas) / len(deltas)
        max_state_step_delta = max(deltas)

    horizon_steps = frame_count
    if horizon_steps > 50:
        primary_fault = "horizon_drift"
    elif max_state_step_delta > 0.5 or shield_interventions > 0:
        primary_fault = "dynamics_shift"
    else:
        primary_fault = "nominal"

    return {
        "schema_version": SCHEMA_VERSION,
        "source_sha256": file_meta["source_sha256"],
        "byte_size": file_meta["byte_size"],
        "frame_count": frame_count,
        "horizon_steps": horizon_steps,
        "action_dim": action_dim,
        "shield_interventions": shield_interventions,
        "safe_stop_triggered": safe_stop_triggered,
        "max_action_norm": max_action_norm,
        "mean_state_step_delta": mean_state_step_delta,
        "max_state_step_delta": max_state_step_delta,
        "primary_fault": primary_fault,
        "raw_video_uploaded": False,
        "source_hash_status": file_meta["source_hash_status"],
    }


def _reshape_2d(shape: tuple[int, ...], flat: list[float], name: str) -> list[list[float]]:
    if len(shape) != 2 or shape[0] <= 0 or shape[1] <= 0:
        raise ValueError(f"Expected 2D non-empty array for '{name}', got shape {shape}")
    rows, cols = shape
    return [flat[i * cols : (i + 1) * cols] for i in range(rows)]


def replay_npz_episode(
    npz_path: Path | str,
    *,
    safe_action_limit: float = DEFAULT_SAFE_LIMIT,
    latency_ms: float = 100.0,
    sla_ms: float = DEFAULT_SLA_MS,
) -> dict[str, Any]:
    """Replay a local `.npz` episode file through `local_aa203_shield` without loading raw RGB video."""
    target = Path(npz_path)
    file_meta = hash_local_episode_file(target)

    actions_rows: list[list[float]] | None = None
    state_rows: list[list[float]] | None = None

    with zipfile.ZipFile(target, "r") as zf:
        members_by_name: dict[str, zipfile.ZipInfo] = {}
        for info in zf.infolist():
            # Explicitly skip/ignore RGB image and video arrays so raw video is never read.
            if _is_media_member(info.filename):
                continue
            if info.file_size > MAX_ZIP_MEMBER_BYTES:
                raise ValueError(
                    f"Zip member '{info.filename}' exceeds 64 MiB safety cap "
                    f"({info.file_size} > {MAX_ZIP_MEMBER_BYTES} bytes)"
                )
            members_by_name[Path(info.filename).name] = info

        if "actions.npy" not in members_by_name:
            raise ValueError("Required member 'actions.npy' not found in .npz archive")

        actions_bytes = _read_zip_member_bounded(zf, members_by_name["actions.npy"])
        actions_shape, actions_flat = read_npy_array(actions_bytes)
        actions_rows = _reshape_2d(actions_shape, actions_flat, "actions.npy")

        state_member = members_by_name.get("state.npy") or members_by_name.get("eef_pos.npy")
        if state_member is not None:
            state_bytes = _read_zip_member_bounded(zf, state_member)
            state_shape, state_flat = read_npy_array(state_bytes)
            state_rows = _reshape_2d(state_shape, state_flat, state_member.filename)

    return _evaluate_trajectory(
        file_meta=file_meta,
        action_rows=actions_rows,
        state_rows=state_rows,
        safe_action_limit=safe_action_limit,
        latency_ms=latency_ms,
        sla_ms=sla_ms,
    )


def _coerce_numeric_vector(value: Any, field_name: str, line_number: int) -> list[float]:
    if not isinstance(value, list) or not value:
        raise ValueError(f"Line {line_number}: '{field_name}' must be a non-empty list of numbers")
    result: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ValueError(f"Line {line_number}: '{field_name}' elements must be numeric")
        result.append(float(item))
    return result


def replay_lerobot_jsonl(
    jsonl_path: Path | str,
    *,
    safe_action_limit: float = DEFAULT_SAFE_LIMIT,
    latency_ms: float = 100.0,
    sla_ms: float = DEFAULT_SLA_MS,
) -> dict[str, Any]:
    """Replay a LeRobot v3.0 JSONL trajectory metadata file and emit an `EpisodeReplayReceipt`."""
    target = Path(jsonl_path)
    file_meta = hash_local_episode_file(target)

    action_rows: list[list[float]] = []
    state_rows: list[list[float]] = []
    saw_state = False

    with target.open("r", encoding="utf-8") as handle:
        for line_number, raw_line in enumerate(handle, start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                record = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Line {line_number}: invalid JSON: {exc}") from exc
            if not isinstance(record, dict):
                raise ValueError(f"Line {line_number}: expected JSON object per line")
            if "action" not in record:
                raise ValueError(f"Line {line_number}: missing required 'action' field")

            action_rows.append(_coerce_numeric_vector(record["action"], "action", line_number))
            if "observation.state" in record and record["observation.state"] is not None:
                saw_state = True
                state_rows.append(
                    _coerce_numeric_vector(
                        record["observation.state"], "observation.state", line_number
                    )
                )

    return _evaluate_trajectory(
        file_meta=file_meta,
        action_rows=action_rows,
        state_rows=state_rows if saw_state else None,
        safe_action_limit=safe_action_limit,
        latency_ms=latency_ms,
        sla_ms=sla_ms,
    )


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="worldos-edge-replay",
        description=(
            "WorldOS Edge Trajectory Replay Driver: local zero-dependency `.npz` and "
            "LeRobot JSONL replay through the AA203 safety shield (never uploads raw video)."
        ),
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--npz",
        type=Path,
        help="Path to a local episode `.npz` archive (ignores RGB/video arrays).",
    )
    mode.add_argument(
        "--lerobot-jsonl",
        type=Path,
        help="Path to a local LeRobot v3.0 JSONL trajectory metadata file.",
    )
    parser.add_argument(
        "--safe-action-limit",
        type=float,
        default=DEFAULT_SAFE_LIMIT,
        help=f"Symmetric AA203 action magnitude limit (default: {DEFAULT_SAFE_LIMIT}).",
    )
    parser.add_argument(
        "--latency-ms",
        type=float,
        default=100.0,
        help="Observed control loop latency in ms (default: 100.0).",
    )
    parser.add_argument(
        "--sla-ms",
        type=float,
        default=DEFAULT_SLA_MS,
        help=f"AA203 latency SLA threshold in ms (default: {DEFAULT_SLA_MS}).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `worldos-edge-replay`."""
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    if args.npz is not None:
        receipt = replay_npz_episode(
            args.npz,
            safe_action_limit=args.safe_action_limit,
            latency_ms=args.latency_ms,
            sla_ms=args.sla_ms,
        )
    elif args.lerobot_jsonl is not None:
        receipt = replay_lerobot_jsonl(
            args.lerobot_jsonl,
            safe_action_limit=args.safe_action_limit,
            latency_ms=args.latency_ms,
            sla_ms=args.sla_ms,
        )
    else:  # pragma: no cover - guarded by required mutually_exclusive_group
        return 2

    print(json.dumps(receipt, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
