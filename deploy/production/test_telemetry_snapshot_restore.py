#!/usr/bin/env python3
"""Exercise a disposable Prometheus snapshot, archive, and restore round trip.

The admin API is enabled only on this temporary test container. Its published
port is bound to host loopback and the test network/resources are removed.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import stat
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


IMAGE = os.environ.get(
    "WORLDOS_PROMETHEUS_IMAGE",
    "prom/prometheus:v3.5.0@sha256:63805ebb8d2b3920190daf1cb14a60871b16fd38bed42b857a3182bc621f4996",
)
EXPORTER_IMAGE = os.environ.get(
    "WORLDOS_TELEMETRY_TEST_EXPORTER_IMAGE",
    "python:3.12-alpine@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89",
)
METRIC_NAME = "worldos_acceptance_telemetry_restore_value"
METRIC_VALUE = "913.5"


def _run(args: list[str], *, capture: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, check=True, text=True, capture_output=capture, timeout=90)


def _request(url: str, *, method: str = "GET", timeout: float = 2) -> tuple[int, bytes]:
    request = urllib.request.Request(url, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _wait_ready(base_url: str, container: str) -> None:
    deadline = time.monotonic() + 60
    last_error = ""
    while time.monotonic() < deadline:
        try:
            status, body = _request(base_url + "/-/ready", timeout=2)
            if status == 200:
                return
            last_error = f"HTTP {status}: {body[-300:].decode(errors='replace')}"
        except (OSError, urllib.error.URLError) as exc:
            last_error = str(exc)
        time.sleep(0.5)
    logs = subprocess.run(["docker", "logs", container], check=False, capture_output=True, text=True)
    raise RuntimeError(f"Prometheus did not become ready: {last_error}\n{logs.stdout[-2000:]}\n{logs.stderr[-2000:]}")


def _query_value(base_url: str) -> str | None:
    query = urllib.parse.urlencode({"query": METRIC_NAME})
    status, body = _request(base_url + "/api/v1/query?" + query, timeout=5)
    if status != 200:
        raise RuntimeError(f"Prometheus query failed: HTTP {status}: {body[-300:].decode(errors='replace')}")
    result = json.loads(body)
    if result.get("status") != "success":
        raise RuntimeError("Prometheus returned an unsuccessful query response")
    series = result.get("data", {}).get("result", [])
    return series[0]["value"][1] if series else None


def _wait_for_scrape(base_url: str, container: str) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if _query_value(base_url) == METRIC_VALUE:
            return
        time.sleep(1)
    targets_status, targets_body = _request(base_url + "/api/v1/targets?state=active", timeout=5)
    logs = subprocess.run(["docker", "logs", container], check=False, capture_output=True, text=True)
    raise RuntimeError(
        "Prometheus did not ingest the synthetic metrics fixture; "
        f"targets HTTP {targets_status}: {targets_body[-1200:].decode(errors='replace')}\n"
        f"logs: {logs.stdout[-1200:]} {logs.stderr[-1200:]}"
    )


def _start_prometheus(
    *, name: str, network: str, config: Path, data_dir: Path,
) -> str:
    data_dir.mkdir(parents=True, exist_ok=True)
    data_dir.chmod(0o777)
    _run([
        "docker", "run", "--detach", "--name", name, "--network", network,
        "--user", f"{os.getuid()}:{os.getgid()}",
        "--publish", "127.0.0.1::9090",
        "--volume", f"{config}:/etc/prometheus/prometheus.yml:ro",
        "--volume", f"{data_dir}:/prometheus",
        IMAGE,
        "--config.file=/etc/prometheus/prometheus.yml",
        "--storage.tsdb.path=/prometheus",
        "--storage.tsdb.retention.time=15d",
        "--web.listen-address=0.0.0.0:9090",
        "--web.enable-admin-api",
        "--log.level=error",
    ], capture=True)
    port_text = _run(["docker", "port", name, "9090/tcp"], capture=True).stdout.strip()
    host_port = port_text.rsplit(":", 1)[-1]
    base_url = f"http://127.0.0.1:{host_port}"
    _wait_ready(base_url, name)
    return base_url


def _create_archive(snapshot_dir: Path, archive: Path) -> str:
    if not snapshot_dir.is_dir() or not any(snapshot_dir.iterdir()):
        raise RuntimeError("Prometheus returned an empty TSDB snapshot")
    with tarfile.open(archive, "w:gz") as bundle:
        for child in sorted(snapshot_dir.iterdir()):
            bundle.add(child, arcname=child.name, recursive=True)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if archive.stat().st_size == 0:
        raise RuntimeError("Prometheus snapshot archive is empty")
    return digest


def _restore_archive(archive: Path, restore_dir: Path) -> None:
    restore_dir.mkdir(parents=True, exist_ok=True)
    restore_dir.chmod(0o777)
    with tarfile.open(archive, "r:gz") as bundle:
        members = bundle.getmembers()
        for member in members:
            target = (restore_dir / member.name).resolve()
            if not target.is_relative_to(restore_dir.resolve()):
                raise RuntimeError("snapshot archive contains a path outside the restore directory")
            if member.issym() or member.islnk() or member.isdev():
                raise RuntimeError("snapshot archive contains an unsafe member type")
        bundle.extractall(restore_dir, members=members, filter="data")


def _write_report(path: Path, report: dict[str, object]) -> None:
    """Create a private, immutable-by-default acceptance report file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as output:
        output.write(json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n")
        output.flush()
        os.fsync(output.fileno())
    if stat.S_IMODE(path.stat().st_mode) != 0o600:
        raise RuntimeError("telemetry restore report permissions are not mode 0600")


def main() -> int:
    network = "worldos-prom-snapshot-" + secrets.token_hex(5)
    source_name = network + "-source"
    restore_name = network + "-restore"
    exporter_name = network + "-exporter"
    created_containers: list[str] = []
    try:
        with tempfile.TemporaryDirectory(prefix="worldos-prom-snapshot-") as directory:
            root = Path(directory)
            root.chmod(0o755)
            config = root / "prometheus.yml"
            config.write_text(
                "global:\n  scrape_interval: 1s\n"
                "scrape_configs:\n  - job_name: archive-fixture\n"
                "    static_configs:\n      - targets: ['fixture-exporter:9108']\n",
                encoding="utf-8",
            )
            config.chmod(0o644)
            source_data = root / "source-data"
            restore_data = root / "restored-data"
            archive = root / "prometheus-snapshot.tar.gz"
            _run(["docker", "network", "create", "--driver", "bridge", network], capture=True)

            exporter_code = (
                "from http.server import BaseHTTPRequestHandler,HTTPServer; "
                f"metric='{METRIC_NAME}'; value='{METRIC_VALUE}'; "
                "H=type('H',(BaseHTTPRequestHandler,),{" 
                "'do_GET':lambda s:(s.send_response(200),s.send_header('Content-Type','text/plain; version=0.0.4'),"
                "s.end_headers(),s.wfile.write((f'# TYPE {metric} gauge\\n{metric}{{fixture=\\\"snapshot-restore\\\"}} {value}\\n').encode())),"
                "'log_message':lambda *a:None}); HTTPServer(('0.0.0.0',9108),H).serve_forever()"
            )
            created_containers.append(exporter_name)
            _run(["docker", "run", "--detach", "--name", exporter_name, "--network", network,
                  "--network-alias", "fixture-exporter", EXPORTER_IMAGE, "python", "-u", "-c", exporter_code],
                 capture=True)

            created_containers.append(source_name)
            source_url = _start_prometheus(name=source_name, network=network, config=config, data_dir=source_data)
            _wait_for_scrape(source_url, source_name)

            status, body = _request(source_url + "/api/v1/admin/tsdb/snapshot?skip_head=false", method="POST", timeout=30)
            if status != 200:
                raise RuntimeError(f"Prometheus snapshot API failed: HTTP {status}: {body[-500:].decode(errors='replace')}")
            snapshot_result = json.loads(body)
            if snapshot_result.get("status") != "success":
                raise RuntimeError("Prometheus snapshot API did not return success")
            snapshot_name = snapshot_result.get("data", {}).get("name")
            if not isinstance(snapshot_name, str) or not snapshot_name or Path(snapshot_name).name != snapshot_name:
                raise RuntimeError("Prometheus returned an invalid snapshot name")
            snapshot_dir = source_data / "snapshots" / snapshot_name
            archive_sha256 = _create_archive(snapshot_dir, archive)
            source_value = _query_value(source_url)
            if source_value != METRIC_VALUE:
                raise RuntimeError("source TSDB lost the synthetic metric before snapshot restore")

            _run(["docker", "rm", "--force", source_name], capture=True)
            created_containers.remove(source_name)
            _restore_archive(archive, restore_data)
            created_containers.append(restore_name)
            restored_url = _start_prometheus(name=restore_name, network=network, config=config, data_dir=restore_data)
            restored_value = _query_value(restored_url)
            if restored_value != METRIC_VALUE:
                raise RuntimeError(
                    f"restored TSDB query returned {restored_value!r}; expected archived value {METRIC_VALUE}"
                )
            analyze = _run(["docker", "exec", restore_name, "promtool", "tsdb", "analyze", "/prometheus"], capture=True)
            report: dict[str, object] = {
                "schema_version": 1,
                "decision": "PASS",
                "scope": "disposable pinned Prometheus image; synthetic metric only",
                "prometheus_image": IMAGE,
                "fixture_exporter_image": EXPORTER_IMAGE,
                "snapshot_name": snapshot_name,
                "archive_sha256": archive_sha256,
                "archive_size_bytes": archive.stat().st_size,
                "restored_query_value": restored_value,
                "promtool_analysis": analyze.stdout.strip().splitlines()[-1:] or ["completed"],
                "provider_facts_authenticated": False,
                "production_restore_proven": False,
                "source_commit": os.environ.get("GITHUB_SHA"),
                "repository": os.environ.get("GITHUB_REPOSITORY"),
                "workflow_run_id": os.environ.get("GITHUB_RUN_ID"),
                "workflow_run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
                "workflow_run_url": (
                    f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}"
                    f"/actions/runs/{os.environ['GITHUB_RUN_ID']}"
                    if all(os.environ.get(key) for key in (
                        "GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID"
                    )) else None
                ),
                "test_script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            }
            report_path = os.environ.get("WORLDOS_TELEMETRY_RESTORE_REPORT")
            if report_path:
                _write_report(Path(report_path), report)
            print(json.dumps(report, sort_keys=True))
        return 0
    except Exception:
        for name in created_containers:
            subprocess.run(["docker", "rm", "--force", name], check=False, capture_output=True)
        raise
    finally:
        for name in created_containers:
            subprocess.run(["docker", "rm", "--force", name], check=False, capture_output=True)
        subprocess.run(["docker", "network", "rm", network], check=False, capture_output=True)


if __name__ == "__main__":
    raise SystemExit(main())
