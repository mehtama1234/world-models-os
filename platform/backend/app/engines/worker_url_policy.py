"""Fail-closed URL policy for server-side HTTP worker calls."""

from __future__ import annotations

import ipaddress
import os
from urllib.parse import urlsplit, urlunsplit


def normalize_worker_endpoint(endpoint: str) -> str:
    """Validate an operator-registered endpoint before storing or calling it.

    Local workers are useful for laptop development and CI. Every non-loopback
    destination must be named exactly in WORLDOS_WORKER_ALLOWED_HOSTS so an
    untrusted registration cannot turn WorldOS into an arbitrary URL fetcher.
    """
    try:
        parsed = urlsplit(endpoint.strip())
        host = parsed.hostname
        port = parsed.port  # Access validates malformed and out-of-range ports.
    except ValueError as exc:
        raise ValueError("Worker endpoint has an invalid host or port.") from exc

    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError("Worker endpoint must use http or https.")
    if not host or parsed.username is not None or parsed.password is not None:
        raise ValueError("Worker endpoint must include a host and cannot contain credentials.")
    if parsed.query or parsed.fragment:
        raise ValueError("Worker endpoint cannot include a query string or fragment.")

    host = host.rstrip(".").lower()
    try:
        address = ipaddress.ip_address(host)
        loopback = address.is_loopback
    except ValueError:
        loopback = host == "localhost"

    true_values = {"1", "true", "yes", "on"}
    false_values = {"0", "false", "no", "off"}
    environment = os.getenv("WORLDOS_ENVIRONMENT", "development").strip().lower()
    if environment not in {"development", "test", "staging", "production"}:
        raise ValueError("WORLDOS_ENVIRONMENT must be development, test, staging, or production.")
    production = environment == "production"
    require_tls = os.getenv("WORLDOS_REQUIRE_WORKER_TLS", "false").strip().lower()
    require_auth = os.getenv("WORLDOS_REQUIRE_WORKER_AUTH", "false").strip().lower()
    if require_tls not in true_values | false_values:
        raise ValueError("WORLDOS_REQUIRE_WORKER_TLS must be a boolean value.")
    if require_auth not in true_values | false_values:
        raise ValueError("WORLDOS_REQUIRE_WORKER_AUTH must be a boolean value.")
    if (
        (production or require_tls in true_values or require_auth in true_values)
        and not loopback
        and parsed.scheme.lower() != "https"
    ):
        raise ValueError(
            "Remote worker endpoints must use HTTPS when authentication or TLS is required."
        )

    allowed_hosts = {
        item.strip().rstrip(".").lower()
        for item in os.getenv("WORLDOS_WORKER_ALLOWED_HOSTS", "").split(",")
        if item.strip()
    }
    if not loopback and host not in allowed_hosts:
        raise ValueError("Worker host is not allowed; configure WORLDOS_WORKER_ALLOWED_HOSTS.")

    netloc_host = f"[{host}]" if ":" in host else host
    netloc = f"{netloc_host}:{port}" if port is not None else netloc_host
    path = parsed.path.rstrip("/")
    return urlunsplit((parsed.scheme.lower(), netloc, path, "", ""))
