"""Low-cardinality monitoring for mounted worker TLS certificate validity."""

from __future__ import annotations

import hashlib
import os
import re
import ssl
import tempfile
import time
from pathlib import Path

MAX_RUNTIME_BUNDLE_BYTES = 5 * 1024 * 1024
MAX_RUNTIME_CERTIFICATES = 128
CERTIFICATE_BLOCK = re.compile(
    rb"-----BEGIN CERTIFICATE-----\s+.*?-----END CERTIFICATE-----",
    re.DOTALL,
)
TLS_FILES = {
    "worker_ca": "WORLDOS_WORKER_TLS_CA_FILE",
    "gateway_client": "WORLDOS_WORKER_TLS_CLIENT_CERT_FILE",
}
KEY_FILE_ENV = "WORLDOS_WORKER_TLS_CLIENT_KEY_FILE"
MIN_VALIDITY_ENV = "WORLDOS_WORKER_TLS_MIN_VALIDITY_SECONDS"
DEFAULT_MIN_VALIDITY_SECONDS = 604800
MAX_MIN_VALIDITY_SECONDS = 31536000


def _configuration() -> tuple[dict[str, str], str | None, int]:
    files = {name: os.getenv(variable, "").strip() for name, variable in TLS_FILES.items()}
    key_file = os.getenv(KEY_FILE_ENV, "").strip() or None
    raw_window = os.getenv(MIN_VALIDITY_ENV, str(DEFAULT_MIN_VALIDITY_SECONDS)).strip()
    if not raw_window.isascii() or not raw_window.isdecimal():
        raise ValueError("worker TLS renewal window is invalid")
    window = int(raw_window)
    if not 60 <= window <= MAX_MIN_VALIDITY_SECONDS:
        raise ValueError("worker TLS renewal window is invalid")
    return files, key_file, window


def _certificate_expiries(raw: bytes) -> list[int]:
    if not raw or len(raw) > MAX_RUNTIME_BUNDLE_BYTES:
        raise ValueError("worker TLS certificate bundle is empty or too large")
    blocks = CERTIFICATE_BLOCK.findall(raw)
    if not blocks or len(blocks) > MAX_RUNTIME_CERTIFICATES:
        raise ValueError("worker TLS certificate bundle has an invalid certificate count")
    remainder = CERTIFICATE_BLOCK.sub(b"", raw)
    if remainder.strip():
        raise ValueError("worker TLS certificate bundle contains unsupported data")
    expiries: list[int] = []
    for block in blocks:
        with tempfile.NamedTemporaryFile(mode="wb", suffix=".pem") as certificate_file:
            certificate_file.write(block + b"\n")
            certificate_file.flush()
            decoded = ssl._ssl._test_decode_cert(certificate_file.name)
        expiries.append(ssl.cert_time_to_seconds(decoded["notAfter"]))
    return expiries


class WorkerTLSMetrics:
    """Expose certificate expiry and rotation drift without certificate material."""

    def __init__(self) -> None:
        self._startup_fingerprints: tuple[str, ...] | None = None
        self._expiry_cache: dict[str, tuple[str, int]] = {}

    @staticmethod
    def _fingerprints(files: dict[str, str], key_file: str | None) -> tuple[str, ...]:
        values = [files["worker_ca"], files["gateway_client"], key_file or ""]
        return tuple(
            hashlib.sha256(Path(value).read_bytes()).hexdigest() if value else ""
            for value in values
        )

    def initialize(self) -> None:
        """Remember the protected material visible when the API process starts."""
        try:
            files, key_file, _ = _configuration()
            if files["worker_ca"] and files["gateway_client"] and key_file:
                self._startup_fingerprints = self._fingerprints(files, key_file)
            else:
                self._startup_fingerprints = None
        except (OSError, ValueError):
            self._startup_fingerprints = None

    def render(self) -> str:
        try:
            files, key_file, window = _configuration()
            configured = any(files.values()) or bool(key_file)
            enabled = bool(
                os.getenv("WORLDOS_REQUIRE_WORKER_TLS", "false").strip().lower()
                in {"1", "true", "yes", "on"}
                and files["worker_ca"] and files["gateway_client"] and key_file
            )
            if configured and not enabled:
                raise ValueError("worker TLS material is only partially configured")
            fingerprints = self._fingerprints(files, key_file) if enabled else None
            expiries: dict[str, int] = {}
            if enabled:
                for bundle, path in files.items():
                    raw = Path(path).read_bytes()
                    digest = hashlib.sha256(raw).hexdigest()
                    cached = self._expiry_cache.get(bundle)
                    if cached is not None and cached[0] == digest:
                        expiries[bundle] = cached[1]
                    else:
                        earliest = min(_certificate_expiries(raw))
                        self._expiry_cache[bundle] = (digest, earliest)
                        expiries[bundle] = earliest
            status = 1
            changed = {
                "worker_ca": int(
                    enabled
                    and self._startup_fingerprints is not None
                    and fingerprints[0] != self._startup_fingerprints[0]
                ),
                "gateway_client": int(
                    enabled
                    and self._startup_fingerprints is not None
                    and fingerprints[1:] != self._startup_fingerprints[1:]
                ),
            }
        except (OSError, ValueError, KeyError, ssl.SSLError):
            files = {name: "" for name in TLS_FILES}
            enabled = int(any(os.getenv(variable, "").strip() for variable in (*TLS_FILES.values(), KEY_FILE_ENV)))
            status = 0
            changed = {bundle: 0 for bundle in TLS_FILES}
            expiries = {}
            window = DEFAULT_MIN_VALIDITY_SECONDS

        lines = [
            "# HELP worldos_worker_tls_certificate_monitor_enabled Whether worker TLS certificate monitoring is configured.",
            "# TYPE worldos_worker_tls_certificate_monitor_enabled gauge",
            f"worldos_worker_tls_certificate_monitor_enabled {int(enabled)}",
            "# HELP worldos_worker_tls_certificate_monitor_status Whether configured certificate files were read and parsed successfully.",
            "# TYPE worldos_worker_tls_certificate_monitor_status gauge",
            f"worldos_worker_tls_certificate_monitor_status {status}",
            "# HELP worldos_worker_tls_certificate_material_changed Whether mounted TLS file bytes differ from API process startup.",
            "# TYPE worldos_worker_tls_certificate_material_changed gauge",
            "# HELP worldos_worker_tls_certificate_validity_seconds Seconds until the earliest certificate in a mounted bundle expires.",
            "# TYPE worldos_worker_tls_certificate_validity_seconds gauge",
        ]
        for bundle, value in sorted(changed.items()):
            lines.append(
                f'worldos_worker_tls_certificate_material_changed{{bundle="{bundle}"}} {value}'
            )
        now = time.time()
        for bundle, expiry in sorted(expiries.items()):
            lines.append(
                f'worldos_worker_tls_certificate_validity_seconds{{bundle="{bundle}"}} {expiry - now:.3f}'
            )
        lines.extend([
            "# HELP worldos_worker_tls_certificate_renewal_window_seconds Configured renewal threshold for mounted worker TLS certificates.",
            "# TYPE worldos_worker_tls_certificate_renewal_window_seconds gauge",
            f"worldos_worker_tls_certificate_renewal_window_seconds {window}",
        ])
        return "\n".join(lines) + "\n"


worker_tls_metrics = WorkerTLSMetrics()
