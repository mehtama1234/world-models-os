"""Turnkey Edge Offline-Spooled Sync Bridge (`worldos-edge-sync`).

Pure Python 3.12 stdlib (zero third-party dependencies) bridge that:
- Replays local `.npz` episodes and LeRobot v3.0 JSONL trajectories via
  `platform/edge/replay.py` without ever loading or uploading raw RGB video.
- Enforces a strict privacy/bandwidth guard refusing any payload containing
  raw media arrays (`rgb`, `image`, `frames`, `pixels`) or `raw_video_uploaded: True`.
- Computes a deterministic SHA-256 `idempotency_key` over the canonical
  sanitized summary and sends `X-WorldOS-Idempotency-Key` (plus optional
  `Authorization: Bearer <token>`) to the WorldOS control plane.
- Atomically spools unsent summaries (`tmp -> os.replace`) into
  `<spool_dir>/<idempotency_key>.json` whenever the control plane is unreachable
  or returns HTTP 5xx, and replays them deterministically via `flush_spool(...)`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

try:
    from .agent import DEFAULT_SAFE_LIMIT, DEFAULT_SLA_MS
    from .replay import replay_lerobot_jsonl, replay_npz_episode
except ImportError:  # pragma: no cover - direct script/unittest discovery import
    from agent import DEFAULT_SAFE_LIMIT, DEFAULT_SLA_MS  # type: ignore[no-redef]
    from replay import replay_lerobot_jsonl, replay_npz_episode  # type: ignore[no-redef]

DEFAULT_ENDPOINT = "/api/v1/episodes"
DEFAULT_TIMEOUT_S = 5.0
IDEMPOTENCY_HEADER = "X-WorldOS-Idempotency-Key"

# Key tokens that indicate raw image/video/pixel payloads prohibited on the wire.
_FORBIDDEN_MEDIA_KEY_TOKENS = frozenset(
    {
        "rgb",
        "image",
        "images",
        "frames",
        "pixels",
        "video",
    }
)
_EXEMPT_KEYS = frozenset({"raw_video_uploaded", "frame_count"})


class RawMediaGuardError(ValueError):
    """Raised when a payload violates the edge metadata-only privacy/bandwidth guard."""


def _key_tokens(key: str) -> set[str]:
    return {tok for tok in re.split(r"[^a-z0-9]+", key.lower()) if tok}


def validate_sanitized_payload(payload: dict[str, Any]) -> None:
    """Fail-closed privacy and bandwidth guard for edge-to-control-plane payloads.

    Refuses any payload that:
    - Is not a JSON-compatible dictionary.
    - Sets `raw_video_uploaded` to anything other than `False` (when present).
    - Contains any key referencing raw media arrays (`rgb`, `image`, `frames`,
      `pixels`, `video`, etc.) at any nesting depth.
    - Contains raw binary buffers (`bytes`, `bytearray`, `memoryview`).
    """
    if not isinstance(payload, dict):
        raise RawMediaGuardError("Sync payload must be a dictionary")

    if "raw_video_uploaded" in payload and payload["raw_video_uploaded"] is not False:
        raise RawMediaGuardError(
            "Refusing to transmit payload: 'raw_video_uploaded' must be False"
        )

    def _walk(node: Any, path: str) -> None:
        if isinstance(node, (bytes, bytearray, memoryview)):
            raise RawMediaGuardError(
                f"Refusing to transmit raw binary buffer at '{path or '<root>'}'"
            )
        if isinstance(node, dict):
            for k, v in node.items():
                if not isinstance(k, str):
                    raise RawMediaGuardError(
                        f"Payload keys must be strings; got {type(k).__name__} at '{path}'"
                    )
                child_path = f"{path}.{k}" if path else k
                k_lower = k.lower()
                if k_lower == "raw_video_uploaded":
                    if v is not False:
                        raise RawMediaGuardError(
                            f"Refusing to transmit payload: '{child_path}' must be False"
                        )
                elif k_lower not in _EXEMPT_KEYS:
                    tokens = _key_tokens(k_lower)
                    bad = tokens.intersection(_FORBIDDEN_MEDIA_KEY_TOKENS)
                    if bad:
                        raise RawMediaGuardError(
                            f"Refusing to transmit raw media field '{child_path}' "
                            f"(prohibited token(s): {sorted(bad)})"
                        )
                _walk(v, child_path)
        elif isinstance(node, (list, tuple)):
            for idx, item in enumerate(node):
                _walk(item, f"{path}[{idx}]")

    _walk(payload, "")


def canonical_payload_bytes(payload: dict[str, Any]) -> bytes:
    """Serialize a sanitized payload into deterministic canonical UTF-8 JSON bytes."""
    validate_sanitized_payload(payload)
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")


def compute_idempotency_key(payload: dict[str, Any]) -> str:
    """Compute the deterministic SHA-256 idempotency key for a sanitized summary."""
    return hashlib.sha256(canonical_payload_bytes(payload)).hexdigest()


def replay_episode_path(
    episode_path: Path | str,
    *,
    safe_action_limit: float = DEFAULT_SAFE_LIMIT,
    latency_ms: float = 100.0,
    sla_ms: float = DEFAULT_SLA_MS,
) -> dict[str, Any]:
    """Replay a local `.npz` or LeRobot `.jsonl` episode via `replay.py`."""
    target = Path(episode_path)
    suffix = target.suffix.lower()
    if suffix == ".npz":
        receipt = replay_npz_episode(
            target,
            safe_action_limit=safe_action_limit,
            latency_ms=latency_ms,
            sla_ms=sla_ms,
        )
    elif suffix in (".jsonl", ".ndjson"):
        receipt = replay_lerobot_jsonl(
            target,
            safe_action_limit=safe_action_limit,
            latency_ms=latency_ms,
            sla_ms=sla_ms,
        )
    else:
        raise ValueError(
            f"Unsupported episode file extension '{target.suffix}'; expected '.npz' or '.jsonl'"
        )
    validate_sanitized_payload(receipt)
    return receipt


def _resolve_target_url(target_url: str, endpoint: str | None = None) -> str:
    """Combine a base URL and endpoint path without duplicating an explicit path."""
    cleaned_target = target_url.strip()
    if not cleaned_target:
        raise ValueError("target_url must be a non-empty URL")
    parsed = urllib.parse.urlsplit(cleaned_target)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"target_url must be an http(s) URL: {target_url!r}")

    if endpoint is not None:
        cleaned_endpoint = "/" + endpoint.strip().lstrip("/")
        if parsed.path in ("", "/"):
            return f"{cleaned_target.rstrip('/')}{cleaned_endpoint}"
        if parsed.path.rstrip("/") == cleaned_endpoint.rstrip("/"):
            return cleaned_target
        return f"{cleaned_target.rstrip('/')}{cleaned_endpoint}"

    if parsed.path in ("", "/"):
        return f"{cleaned_target.rstrip('/')}{DEFAULT_ENDPOINT}"
    return cleaned_target


class SpoolQueue:
    """Atomic filesystem spool queue storing one sanitized JSON summary per file."""

    def __init__(self, spool_dir: Path | str) -> None:
        self.spool_dir = Path(spool_dir)

    def enqueue(
        self,
        payload: dict[str, Any],
        *,
        idempotency_key: str | None = None,
    ) -> tuple[str, Path]:
        """Atomically write a sanitized summary to `<spool_dir>/<idempotency_key>.json`."""
        raw_bytes = canonical_payload_bytes(payload)
        computed_key = hashlib.sha256(raw_bytes).hexdigest()
        key = idempotency_key if idempotency_key is not None else computed_key
        if not re.fullmatch(r"[0-9a-f]{64}", key):
            raise ValueError(f"Invalid idempotency_key format: {key!r}")

        self.spool_dir.mkdir(parents=True, exist_ok=True)
        dest_path = self.spool_dir / f"{key}.json"

        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.spool_dir),
            prefix=f".{key}.",
            suffix=".tmp",
        )
        try:
            os.chmod(tmp_name, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw_bytes)
                handle.write(b"\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, dest_path)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

        return key, dest_path

    def list_pending(self) -> list[Path]:
        """Return spooled `.json` files in deterministic lexicographical order."""
        if not self.spool_dir.exists():
            return []
        return sorted(
            p
            for p in self.spool_dir.iterdir()
            if p.is_file() and p.suffix == ".json" and not p.name.startswith(".")
        )

    def remove(self, path: Path | str) -> None:
        """Remove a delivered or already-present spooled file."""
        Path(path).unlink(missing_ok=True)

    def count(self) -> int:
        """Return the number of pending spooled files."""
        return len(self.list_pending())


def _post_json(
    url: str,
    body_bytes: bytes,
    *,
    idempotency_key: str,
    bearer_token: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> tuple[int, dict[str, Any]]:
    """POST canonical JSON bytes with idempotency header and optional Bearer auth."""
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "worldos-edge-sync/1.0",
        IDEMPOTENCY_HEADER: idempotency_key,
    }
    if bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"

    req = urllib.request.Request(url, data=body_bytes, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            status = int(getattr(resp, "status", 200))
            raw = resp.read().decode("utf-8", errors="replace").strip()
            return status, _decode_response_body(raw, status)
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace").strip() if err.fp else ""
        if err.code == 409:
            return 409, _decode_response_body(raw, 409)
        raise


def _decode_response_body(raw: str, status: int) -> dict[str, Any]:
    if not raw:
        return {"status": status}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {"status": status, "data": parsed}
    except json.JSONDecodeError:
        return {"status": status, "raw": raw}


def sync_payload(
    payload: dict[str, Any],
    target_url: str,
    *,
    spool_dir: Path | str | None = None,
    endpoint: str | None = None,
    bearer_token: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    """Send a sanitized summary payload to the control plane, spooling atomically on outage/5xx."""
    body_bytes = canonical_payload_bytes(payload)
    idempotency_key = hashlib.sha256(body_bytes).hexdigest()
    full_url = _resolve_target_url(target_url, endpoint=endpoint)

    try:
        status_code, response_body = _post_json(
            full_url,
            body_bytes,
            idempotency_key=idempotency_key,
            bearer_token=bearer_token,
            timeout_s=timeout_s,
        )
    except urllib.error.HTTPError as err:
        if 500 <= err.code < 600 and spool_dir is not None:
            queue = SpoolQueue(spool_dir)
            _, spool_path = queue.enqueue(payload, idempotency_key=idempotency_key)
            return {
                "status": "spooled",
                "idempotency_key": idempotency_key,
                "spool_path": str(spool_path),
                "http_status": err.code,
                "error": str(err),
            }
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        if spool_dir is not None:
            queue = SpoolQueue(spool_dir)
            _, spool_path = queue.enqueue(payload, idempotency_key=idempotency_key)
            return {
                "status": "spooled",
                "idempotency_key": idempotency_key,
                "spool_path": str(spool_path),
                "error": str(exc),
            }
        raise

    if status_code == 409:
        return {
            "status": "already_present",
            "http_status": 409,
            "idempotency_key": idempotency_key,
            "url": full_url,
            "response": response_body,
        }

    return {
        "status": "sent",
        "http_status": status_code,
        "idempotency_key": idempotency_key,
        "url": full_url,
        "response": response_body,
    }


def sync_episode(
    episode_path: Path | str,
    target_url: str,
    *,
    spool_dir: Path | str | None = None,
    endpoint: str | None = None,
    bearer_token: str | None = None,
    safe_action_limit: float = DEFAULT_SAFE_LIMIT,
    latency_ms: float = 100.0,
    sla_ms: float = DEFAULT_SLA_MS,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    """Replay a local episode file and sync its sanitized summary to the control plane."""
    receipt = replay_episode_path(
        episode_path,
        safe_action_limit=safe_action_limit,
        latency_ms=latency_ms,
        sla_ms=sla_ms,
    )
    result = sync_payload(
        receipt,
        target_url,
        spool_dir=spool_dir,
        endpoint=endpoint,
        bearer_token=bearer_token,
        timeout_s=timeout_s,
    )
    result["receipt"] = receipt
    return result


def flush_spool(
    spool_dir: Path | str,
    target_url: str,
    *,
    endpoint: str | None = None,
    bearer_token: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    """Replay all spooled JSON summaries in deterministic order, removing each on 2xx or 409."""
    queue = SpoolQueue(spool_dir)
    full_url = _resolve_target_url(target_url, endpoint=endpoint)
    pending = queue.list_pending()

    sent = 0
    already_present = 0
    remaining = 0
    errors: list[dict[str, Any]] = []

    for spool_file in pending:
        try:
            payload = json.loads(spool_file.read_text(encoding="utf-8"))
            body_bytes = canonical_payload_bytes(payload)
            idempotency_key = hashlib.sha256(body_bytes).hexdigest()
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            remaining += 1
            errors.append({"file": spool_file.name, "error": str(exc)})
            continue

        try:
            status_code, _ = _post_json(
                full_url,
                body_bytes,
                idempotency_key=idempotency_key,
                bearer_token=bearer_token,
                timeout_s=timeout_s,
            )
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError) as exc:
            remaining += 1
            errors.append(
                {
                    "file": spool_file.name,
                    "idempotency_key": idempotency_key,
                    "error": str(exc),
                }
            )
            continue

        if 200 <= status_code < 300:
            queue.remove(spool_file)
            sent += 1
        elif status_code == 409:
            queue.remove(spool_file)
            already_present += 1
        else:
            remaining += 1
            errors.append(
                {
                    "file": spool_file.name,
                    "idempotency_key": idempotency_key,
                    "error": f"Unexpected HTTP status {status_code}",
                }
            )

    return {
        "sent": sent,
        "already_present": already_present,
        "remaining": remaining,
        "errors": errors,
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="worldos-edge-sync",
        description=(
            "WorldOS Edge Offline-Spooled Sync Bridge: replays local .npz/.jsonl "
            "episodes into sanitized metadata summaries and syncs with atomic offline spooling."
        ),
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=None,
        help="Path to local `.npz` or LeRobot `.jsonl` episode file to replay and sync.",
    )
    parser.add_argument(
        "--target-url",
        default=os.getenv("WORLDOS_API_URL", "http://127.0.0.1:8000"),
        help="WorldOS control-plane base URL or full endpoint URL (default: $WORLDOS_API_URL or http://127.0.0.1:8000).",
    )
    parser.add_argument(
        "--endpoint",
        default=None,
        help=f"Optional API path appended to base --target-url (default: {DEFAULT_ENDPOINT}).",
    )
    parser.add_argument(
        "--spool-dir",
        type=Path,
        required=True,
        help="Directory for atomic offline spool files (<idempotency_key>.json).",
    )
    parser.add_argument(
        "--flush-only",
        action="store_true",
        help="Replay pending spooled summaries from --spool-dir without reading --input.",
    )
    parser.add_argument(
        "--bearer-token",
        default=os.getenv("WORLDOS_BEARER_TOKEN"),
        help="Optional Bearer token sent in Authorization header (default: $WORLDOS_BEARER_TOKEN).",
    )
    parser.add_argument(
        "--safe-action-limit",
        type=float,
        default=DEFAULT_SAFE_LIMIT,
        help=f"Symmetric AA203 action limit (default: {DEFAULT_SAFE_LIMIT}).",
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
    parser.add_argument(
        "--timeout-s",
        type=float,
        default=DEFAULT_TIMEOUT_S,
        help=f"HTTP request timeout in seconds (default: {DEFAULT_TIMEOUT_S}).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `worldos-edge-sync`."""
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    if args.flush_only:
        if args.input is not None:
            parser.error("--input cannot be combined with --flush-only")
        result = flush_spool(
            args.spool_dir,
            args.target_url,
            endpoint=args.endpoint,
            bearer_token=args.bearer_token,
            timeout_s=args.timeout_s,
        )
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0

    if args.input is None:
        parser.error("Either --input or --flush-only is required")

    result = sync_episode(
        args.input,
        args.target_url,
        spool_dir=args.spool_dir,
        endpoint=args.endpoint,
        bearer_token=args.bearer_token,
        safe_action_limit=args.safe_action_limit,
        latency_ms=args.latency_ms,
        sla_ms=args.sla_ms,
        timeout_s=args.timeout_s,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
