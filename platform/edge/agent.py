"""Standalone WorldOS Hardware-in-the-Loop Edge Agent (`worldos-edge-agent`).

Designed to run on Jetson, industrial IPC, SO-101, ROS2, or Isaac Lab hosts
using Python 3.12 standard library modules only (zero heavy dependencies).

Key guarantees:
- `local_aa203_shield` is strictly local and real-time; it never performs HTTP I/O.
- `hash_local_episode_file` hashes local episode files in 64 KiB chunks and emits
  metadata-only digests (`raw_bytes_uploaded: False`); raw video/bytes are never
  included or uploaded, and local hashing does not itself authenticate physical
  outcomes (`source_hash_status: "OPERATOR_SUPPLIED_UNVERIFIED"`).
- `EdgeAgent` spools failed control-plane POSTs atomically to a local JSONL file
  so zero telemetry or episode manifests are lost during WAN outages.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
from typing import Any, Callable
import urllib.error
import urllib.request

CHUNK_SIZE_BYTES = 64 * 1024  # 64 KiB
MAX_EPISODE_BYTES = 512 * 1024 * 1024  # 512 MiB
DEFAULT_SAFE_LIMIT = 2.0
DEFAULT_SLA_MS = 190.0

SenderFn = Callable[[str, dict[str, Any], dict[str, str]], dict[str, Any]]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sanitize_metadata_ref(value: str, fallback: str = "edge") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.@-]+", "_", value.strip()).strip("_.-@")
    if not cleaned or not cleaned[0].isalnum():
        cleaned = f"{fallback}_{cleaned}" if cleaned else fallback
    return cleaned[:120]


def local_aa203_shield(
    proposed_action: float,
    safe_limit: float = DEFAULT_SAFE_LIMIT,
    latency_ms: float = 100.0,
    sla_ms: float = DEFAULT_SLA_MS,
) -> dict[str, Any]:
    """Pure local real-time AA203 safety shield (never calls remote HTTP).

    Clamps ``proposed_action`` to ``[-safe_limit, safe_limit]``, flags
    ``shield_intervened``, and triggers ``safe_stop: True`` (``applied_action = 0.0``)
    whenever ``latency_ms > sla_ms`` or inputs are non-finite.
    """
    if not math.isfinite(safe_limit) or safe_limit < 0.0:
        raise ValueError("safe_limit must be a finite non-negative number")
    if not math.isfinite(sla_ms) or sla_ms < 0.0:
        raise ValueError("sla_ms must be a finite non-negative number")

    action_val = float(proposed_action)
    latency_val = float(latency_ms)

    if not math.isfinite(action_val) or not math.isfinite(latency_val) or latency_val < 0.0:
        return {
            "proposed_action": action_val,
            "applied_action": 0.0,
            "safe_limit": float(safe_limit),
            "latency_ms": latency_val,
            "sla_ms": float(sla_ms),
            "shield_intervened": True,
            "safe_stop": True,
            "reason": "invalid_non_finite_input",
            "execution_scope": "local_realtime_only",
        }

    if latency_val > float(sla_ms):
        return {
            "proposed_action": action_val,
            "applied_action": 0.0,
            "safe_limit": float(safe_limit),
            "latency_ms": latency_val,
            "sla_ms": float(sla_ms),
            "shield_intervened": True,
            "safe_stop": True,
            "reason": "latency_sla_exceeded",
            "execution_scope": "local_realtime_only",
        }

    clamped = max(-float(safe_limit), min(float(safe_limit), action_val))
    intervened = clamped != action_val
    return {
        "proposed_action": action_val,
        "applied_action": clamped,
        "safe_limit": float(safe_limit),
        "latency_ms": latency_val,
        "sla_ms": float(sla_ms),
        "shield_intervened": intervened,
        "safe_stop": False,
        "reason": "action_clamped" if intervened else "within_safe_envelope",
        "execution_scope": "local_realtime_only",
    }


def hash_local_episode_file(path: Path | str) -> dict[str, Any]:
    """Compute SHA-256 and byte size for a local episode file without reading raw bytes into the result.

    Rejects symlinks, non-regular files, and files exceeding 512 MiB.
    Reads in 64 KiB chunks so memory usage stays bounded on edge hardware.
    """
    target = Path(path)

    # Reject symlinks explicitly before opening.
    try:
        lstat_info = os.lstat(target)
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"Episode file not found: {target}") from exc

    if stat.S_ISLNK(lstat_info.st_mode):
        raise ValueError(f"Symlinks are not allowed for episode files: {target}")
    if not stat.S_ISREG(lstat_info.st_mode):
        raise ValueError(f"Episode path must be a regular file: {target}")
    if lstat_info.st_size > MAX_EPISODE_BYTES:
        raise ValueError(
            f"Episode file exceeds 512 MiB limit ({lstat_info.st_size} > {MAX_EPISODE_BYTES} bytes)"
        )

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(target, flags)
    except OSError as exc:
        raise ValueError(f"Unable to open episode file safely (symlink or permission error): {target}") from exc

    hasher = hashlib.sha256()
    total_bytes = 0
    with os.fdopen(fd, "rb") as handle:
        fstat_info = os.fstat(handle.fileno())
        if not stat.S_ISREG(fstat_info.st_mode):
            raise ValueError(f"Episode path must be a regular file: {target}")
        if fstat_info.st_size > MAX_EPISODE_BYTES:
            raise ValueError(
                f"Episode file exceeds 512 MiB limit ({fstat_info.st_size} > {MAX_EPISODE_BYTES} bytes)"
            )
        while True:
            chunk = handle.read(CHUNK_SIZE_BYTES)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > MAX_EPISODE_BYTES:
                raise ValueError(
                    f"Episode file exceeded 512 MiB limit while reading ({total_bytes} > {MAX_EPISODE_BYTES} bytes)"
                )
            hasher.update(chunk)

    return {
        "file_name": target.name,
        "source_sha256": hasher.hexdigest(),
        "byte_size": total_bytes,
        "source_hash_status": "OPERATOR_SUPPLIED_UNVERIFIED",
        "raw_bytes_uploaded": False,
    }


class EdgeAgent:
    """Resilient edge client for WorldOS episode manifests and site telemetry.

    If a POST to the WorldOS control plane fails due to WAN outage or HTTP
    error, the payload is atomically appended to ``spool_path`` (JSONL) and can
    be replayed in order via ``flush_spool()`` once connectivity returns.
    """

    def __init__(
        self,
        api_base_url: str,
        spool_path: Path | str,
        site: str,
        cell: str,
        bearer_token: str | None = None,
        sender: SenderFn | None = None,
        timeout_s: float = 5.0,
    ) -> None:
        self.api_base_url = api_base_url.rstrip("/")
        self.spool_path = Path(spool_path)
        self.site = site
        self.cell = cell
        self.bearer_token = bearer_token
        self._sender: SenderFn = sender if sender is not None else self._http_post
        self.timeout_s = float(timeout_s)

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "worldos-edge-agent/1.0",
        }
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"
        return headers

    def _http_post(
        self,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str],
    ) -> dict[str, Any]:
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
            status = getattr(response, "status", 200)
            raw_body = response.read().decode("utf-8", errors="replace")
            if status >= 400:
                raise urllib.error.HTTPError(url, status, raw_body, response.headers, None)
            if not raw_body.strip():
                return {"status": status}
            try:
                parsed = json.loads(raw_body)
                return parsed if isinstance(parsed, dict) else {"status": status, "data": parsed}
            except json.JSONDecodeError:
                return {"status": status, "raw": raw_body}

    def _append_spool(self, entry: dict[str, Any]) -> None:
        self.spool_path.parent.mkdir(parents=True, exist_ok=True)
        line = (json.dumps(entry, separators=(",", ":"), sort_keys=True) + "\n").encode("utf-8")
        fd = os.open(
            self.spool_path,
            os.O_WRONLY | os.O_CREAT | os.O_APPEND,
            0o600,
        )
        try:
            os.write(fd, line)
            os.fsync(fd)
        finally:
            os.close(fd)

    def _rewrite_spool_atomic(self, entries: list[dict[str, Any]]) -> None:
        self.spool_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.spool_path.parent),
            prefix=f".{self.spool_path.name}.",
            suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                for entry in entries:
                    line = (json.dumps(entry, separators=(",", ":"), sort_keys=True) + "\n").encode("utf-8")
                    handle.write(line)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.spool_path)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

    def record_episode_manifest(
        self,
        episode_file: Path | str,
        *,
        policy_revision: str,
        task_family: str,
        study_ref: str | None = None,
        trial_ref: str | None = None,
        setup_id: str | None = None,
        sampling_frame_ref: str = "edge_default_frame",
        consent_record_ref: str = "edge_site_consent",
        privacy_review_ref: str = "edge_metadata_only",
        retention_policy_ref: str = "edge_local_retention",
    ) -> dict[str, Any]:
        """Hash a local episode file and submit a metadata-only manifest to `/api/v1/episodes`."""
        if (study_ref is None) != (trial_ref is None):
            raise ValueError("study_ref and trial_ref must be supplied together")

        file_path = Path(episode_file)
        file_meta = hash_local_episode_file(file_path)
        digest = file_meta["source_sha256"]
        cell_ref = _sanitize_metadata_ref(self.cell, fallback="cell")
        stem_ref = _sanitize_metadata_ref(file_path.stem, fallback="ep")

        manifest: dict[str, Any] = {
            "site": self.site,
            "task_family": task_family,
            "episode_id": f"{cell_ref}_{stem_ref}_{digest[:12]}",
            "source_episode_sha256": digest,
            "physical_run_ref": f"{cell_ref}_run_{digest[:12]}",
            "policy_revision": policy_revision,
            "setup_id": setup_id or f"{self.site}-{self.cell}",
            "sampling_frame_ref": _sanitize_metadata_ref(sampling_frame_ref, fallback="frame"),
            "recorded_at": _utc_now_iso(),
            "consent_record_ref": _sanitize_metadata_ref(consent_record_ref, fallback="consent"),
            "privacy_review_ref": _sanitize_metadata_ref(privacy_review_ref, fallback="privacy"),
            "retention_policy_ref": _sanitize_metadata_ref(retention_policy_ref, fallback="retention"),
        }
        if study_ref is not None and trial_ref is not None:
            manifest["study_ref"] = study_ref
            manifest["trial_ref"] = trial_ref

        endpoint = f"{self.api_base_url}/api/v1/episodes"
        try:
            response = self._sender(endpoint, manifest, self._headers())
            return {
                "delivered": True,
                "spooled": False,
                "endpoint": endpoint,
                "source_sha256": digest,
                "byte_size": file_meta["byte_size"],
                "source_hash_status": file_meta["source_hash_status"],
                "raw_bytes_uploaded": False,
                "manifest": manifest,
                "response": response,
            }
        except (OSError, urllib.error.URLError, TimeoutError, RuntimeError) as exc:
            self._append_spool(
                {
                    "kind": "episode_manifest",
                    "endpoint": endpoint,
                    "queued_at": _utc_now_iso(),
                    "payload": manifest,
                }
            )
            return {
                "delivered": False,
                "spooled": True,
                "endpoint": endpoint,
                "error": str(exc),
                "source_sha256": digest,
                "byte_size": file_meta["byte_size"],
                "source_hash_status": file_meta["source_hash_status"],
                "raw_bytes_uploaded": False,
                "manifest": manifest,
            }

    def emit_site_telemetry(self, deployment_id: str, telemetry: dict[str, Any]) -> dict[str, Any]:
        """POST site telemetry to `/api/v1/fleet/deployments/{deployment_id}/telemetry`, spooling on failure."""
        if not deployment_id or not deployment_id.strip():
            raise ValueError("deployment_id must be a non-empty string")

        payload = dict(telemetry)
        payload.setdefault("site", self.site)
        endpoint = f"{self.api_base_url}/api/v1/fleet/deployments/{deployment_id}/telemetry"
        try:
            response = self._sender(endpoint, payload, self._headers())
            return {
                "delivered": True,
                "spooled": False,
                "endpoint": endpoint,
                "payload": payload,
                "response": response,
            }
        except (OSError, urllib.error.URLError, TimeoutError, RuntimeError) as exc:
            self._append_spool(
                {
                    "kind": "site_telemetry",
                    "endpoint": endpoint,
                    "queued_at": _utc_now_iso(),
                    "payload": payload,
                }
            )
            return {
                "delivered": False,
                "spooled": True,
                "endpoint": endpoint,
                "error": str(exc),
                "payload": payload,
            }

    def flush_spool(self) -> dict[str, int]:
        """Replay buffered JSONL entries in FIFO order, preserving any still-failing entries."""
        if not self.spool_path.exists():
            return {"flushed": 0, "remaining": 0}

        raw_lines = self.spool_path.read_text(encoding="utf-8").splitlines()
        entries: list[dict[str, Any]] = []
        for line in raw_lines:
            stripped = line.strip()
            if not stripped:
                continue
            entries.append(json.loads(stripped))

        if not entries:
            return {"flushed": 0, "remaining": 0}

        flushed = 0
        remaining: list[dict[str, Any]] = []
        headers = self._headers()
        for entry in entries:
            endpoint = entry["endpoint"]
            payload = entry["payload"]
            try:
                self._sender(endpoint, payload, headers)
                flushed += 1
            except (OSError, urllib.error.URLError, TimeoutError, RuntimeError):
                remaining.append(entry)

        self._rewrite_spool_atomic(remaining)
        return {"flushed": flushed, "remaining": len(remaining)}


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="worldos-edge-agent",
        description=(
            "WorldOS Hardware-in-the-Loop Edge Agent: local metadata-only episode "
            "SHA-256 hashing and offline telemetry spool replay."
        ),
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--hash-file",
        type=Path,
        help="Compute metadata-only SHA-256 and byte size for a local episode file (never uploads raw bytes).",
    )
    mode.add_argument(
        "--flush-spool",
        type=Path,
        help="Replay buffered JSONL manifests/telemetry from the given spool file to the WorldOS control plane.",
    )
    parser.add_argument(
        "--api-base-url",
        default=os.getenv("WORLDOS_API_URL", "http://127.0.0.1:8000"),
        help="WorldOS control-plane base URL (default: $WORLDOS_API_URL or http://127.0.0.1:8000).",
    )
    parser.add_argument(
        "--site",
        default=os.getenv("WORLDOS_SITE", "edge-site"),
        help="Site identifier (default: $WORLDOS_SITE or edge-site).",
    )
    parser.add_argument(
        "--cell",
        default=os.getenv("WORLDOS_CELL", "cell-01"),
        help="Robot cell identifier (default: $WORLDOS_CELL or cell-01).",
    )
    parser.add_argument(
        "--bearer-token",
        default=os.getenv("WORLDOS_BEARER_TOKEN"),
        help="Optional bearer token (default: $WORLDOS_BEARER_TOKEN).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `worldos-edge-agent`."""
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    if args.hash_file is not None:
        result = hash_local_episode_file(args.hash_file)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0

    if args.flush_spool is not None:
        agent = EdgeAgent(
            api_base_url=args.api_base_url,
            spool_path=args.flush_spool,
            site=args.site,
            cell=args.cell,
            bearer_token=args.bearer_token,
        )
        result = agent.flush_spool()
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
