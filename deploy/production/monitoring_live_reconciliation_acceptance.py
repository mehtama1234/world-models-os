"""Live disposable mTLS acceptance for loaded monitoring semantic reconciliation."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import ssl
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

PROMETHEUS_IMAGE = "prom/prometheus:v3.5.0@sha256:63805ebb8d2b3920190daf1cb14a60871b16fd38bed42b857a3182bc621f4996"
ALERTMANAGER_IMAGE = "prom/alertmanager:v0.28.1@sha256:27c475db5fb156cab31d5c18a4251ac7ed567746a2483ff264516437a39b15ba"


def run(args: list[str], *, check: bool = True, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, check=check, capture_output=True, text=True, timeout=timeout)


def write_receipt(path: Path, raw: bytes) -> None:
    if not path.is_absolute():
        raise ValueError("live reconciliation receipt output must be an absolute path")
    parent = path.parent.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or stat.S_ISLNK(parent.st_mode)
            or stat.S_IMODE(parent.st_mode) & 0o077):
        raise ValueError("live reconciliation receipt parent must be a real mode-0700 directory")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)


def validate_receipt(report: dict, *, source_commit: str, repository: str,
                     workflow_run_id: int | None) -> None:
    digest = lambda value: isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)
    expected_fields = {
        "schema_version", "decision", "repository", "source_commit", "workflow_run_id",
        "observer_image_id", "acceptance_script_sha256", "prometheus_image_ref", "alertmanager_image_ref",
        "tls_preflight_report_sha256", "collection_window", "components", "components_reconciled",
        "services", "runtime_identity", "assertions_authenticated", "scope",
    }
    if not isinstance(report, dict) or set(report) != expected_fields:
        raise ValueError("live reconciliation receipt fields do not match the digest-only schema")
    if (report.get("schema_version") != 1 or report.get("decision") != "PASS"
            or report.get("source_commit") != source_commit or report.get("repository") != repository
            or report.get("workflow_run_id") != workflow_run_id
            or report.get("runtime_identity") != "UNKNOWN"
            or report.get("assertions_authenticated") is not False
            or report.get("components_reconciled") != 3
            or report.get("scope") != "disposable same-host monitoring API acceptance; not production identity, source-system authentication, observer qualification, or field evidence"):
        raise ValueError("live reconciliation receipt identity, decision, or scope is invalid")
    observer_image_id = report.get("observer_image_id")
    if (not digest(report.get("tls_preflight_report_sha256"))
            or not isinstance(observer_image_id, str)
            or not digest(observer_image_id.removeprefix("sha256:"))
            or not digest(report.get("acceptance_script_sha256"))
            or report.get("prometheus_image_ref") != PROMETHEUS_IMAGE
            or report.get("alertmanager_image_ref") != ALERTMANAGER_IMAGE):
        raise ValueError("live reconciliation receipt must bind TLS preflight and observer image digests")
    window = report.get("collection_window")
    if not isinstance(window, dict) or set(window) != {"from_utc", "until_utc"}:
        raise ValueError("live reconciliation receipt must include the bounded collection window")
    if not all(isinstance(window.get(field), str) for field in ("from_utc", "until_utc")):
        raise ValueError("live reconciliation receipt collection window is invalid")
    try:
        parsed_window = [datetime.fromisoformat(window[field].replace("Z", "+00:00"))
                         for field in ("from_utc", "until_utc")]
    except (TypeError, ValueError) as exc:
        raise ValueError("live reconciliation receipt collection window is invalid") from exc
    if (any(item.tzinfo is None for item in parsed_window) or parsed_window[0] > parsed_window[1]):
        raise ValueError("live reconciliation receipt collection window is invalid")
    components = report.get("components")
    if not isinstance(components, dict) or set(components) != {"prometheus_config", "alert_rules", "alertmanager_config"}:
        raise ValueError("live reconciliation receipt must contain exactly three components")
    for component in components.values():
        if (not isinstance(component, dict)
                or set(component) != {"source_bytes_sha256", "source_semantic_sha256", "loaded_semantic_sha256", "semantic_match"}
                or component.get("semantic_match") is not True
                or not all(digest(component.get(field)) for field in
                           ("source_bytes_sha256", "source_semantic_sha256", "loaded_semantic_sha256"))
                or component["source_semantic_sha256"] != component["loaded_semantic_sha256"]):
            raise ValueError("live reconciliation receipt contains an invalid component result")
    expected_paths = {"prometheus": {"/api/v1/status/config", "/api/v1/rules", "/api/v1/status/runtimeinfo"},
                      "alertmanager": {"/api/v2/status"}}
    services = report.get("services")
    if not isinstance(services, dict) or set(services) != set(expected_paths):
        raise ValueError("live reconciliation receipt must contain both monitoring API services")
    for service, paths in expected_paths.items():
        item = services[service]
        responses = item.get("responses") if isinstance(item, dict) else None
        if (not isinstance(item, dict) or set(item) != {"peer_certificate_sha256", "responses"}
                or not digest(item.get("peer_certificate_sha256"))
                or not isinstance(responses, list) or len(responses) != len(paths)
                or any(not isinstance(response, dict) for response in responses)
                or {response.get("path") for response in responses} != paths):
            raise ValueError(f"live reconciliation receipt is missing {service} response evidence")
        for response in responses:
            if (set(response) != {"path", "http_status", "response_bytes", "response_sha256"}
                    or response.get("http_status") != 200 or not isinstance(response.get("response_bytes"), int)
                    or isinstance(response.get("response_bytes"), bool) or response.get("response_bytes") < 0
                    or not digest(response.get("response_sha256"))):
                raise ValueError(f"live reconciliation receipt contains an invalid {service} response")


def certs(root: Path) -> tuple[Path, Path, Path, Path, Path, Path]:
    server_ca_key, server_ca, client_ca_key, client_ca = (
        root / "server-ca.key", root / "server-ca.crt", root / "client-ca.key", root / "client-ca.crt"
    )
    run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-keyout",
         str(server_ca_key), "-out", str(server_ca), "-subj", "/CN=WorldOS test monitoring server CA",
         "-addext", "basicConstraints=critical,CA:TRUE"])
    run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-keyout",
         str(client_ca_key), "-out", str(client_ca), "-subj", "/CN=WorldOS test monitoring client CA",
         "-addext", "basicConstraints=critical,CA:TRUE"])
    server_certs, server_keys = {}, {}
    for name in ("prometheus", "alertmanager"):
        key, request, cert, ext = (root / f"{name}.{suffix}" for suffix in ("key", "csr", "crt", "ext"))
        run(["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(request),
             "-subj", f"/CN={name}"])
        ext.write_text(f"subjectAltName=DNS:{name}\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n")
        run(["openssl", "x509", "-req", "-in", str(request), "-CA", str(server_ca), "-CAkey", str(server_ca_key),
             "-CAcreateserial", "-days", "2", "-sha256", "-extfile", str(ext), "-out", str(cert)])
        server_certs[name], server_keys[name] = cert, key
    client_key, client_csr, client_cert, client_ext = (root / f"observer.{suffix}" for suffix in ("key", "csr", "crt", "ext"))
    run(["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", str(client_key), "-out", str(client_csr),
         "-subj", "/CN=WorldOS disposable observer"])
    client_ext.write_text("extendedKeyUsage=clientAuth\nbasicConstraints=CA:FALSE\n")
    run(["openssl", "x509", "-req", "-in", str(client_csr), "-CA", str(client_ca), "-CAkey", str(client_ca_key),
         "-CAcreateserial", "-days", "2", "-sha256", "-extfile", str(client_ext), "-out", str(client_cert)])
    return server_ca, client_ca, client_cert, client_key, server_certs["prometheus"], server_certs["alertmanager"]


class LiveMonitoringReconciliationTests(unittest.TestCase):
    def test_receipt_validation_rejects_identity_and_response_tampering(self):
        digest = "a" * 64
        report = {
            "schema_version": 1, "decision": "PASS", "repository": "owner/repo",
            "source_commit": "b" * 40, "workflow_run_id": 42, "runtime_identity": "UNKNOWN",
            "assertions_authenticated": False, "components_reconciled": 3,
            "scope": "disposable same-host monitoring API acceptance; not production identity, source-system authentication, observer qualification, or field evidence",
            "tls_preflight_report_sha256": digest, "observer_image_id": "sha256:" + digest,
            "acceptance_script_sha256": digest,
            "prometheus_image_ref": PROMETHEUS_IMAGE, "alertmanager_image_ref": ALERTMANAGER_IMAGE,
            "collection_window": {"from_utc": "2026-12-06T00:00:00Z", "until_utc": "2026-12-06T00:00:01Z"},
            "components": {name: {"semantic_match": True, "source_bytes_sha256": digest,
                "source_semantic_sha256": digest, "loaded_semantic_sha256": digest}
                for name in ("prometheus_config", "alert_rules", "alertmanager_config")},
            "services": {
                "prometheus": {"peer_certificate_sha256": digest, "responses": [
                    {"path": path, "http_status": 200, "response_bytes": 10, "response_sha256": digest}
                    for path in ("/api/v1/status/config", "/api/v1/rules", "/api/v1/status/runtimeinfo")]},
                "alertmanager": {"peer_certificate_sha256": digest, "responses": [
                    {"path": "/api/v2/status", "http_status": 200, "response_bytes": 10, "response_sha256": digest}]},
            },
        }
        validate_receipt(report, source_commit="b" * 40, repository="owner/repo", workflow_run_id=42)
        for field, value in (("workflow_run_id", 43), ("source_commit", "not-a-commit")):
            changed = dict(report)
            changed[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_receipt(changed, source_commit="b" * 40, repository="owner/repo", workflow_run_id=42)
        changed = json.loads(json.dumps(report))
        changed["services"]["prometheus"]["responses"].pop()
        with self.assertRaises(ValueError):
            validate_receipt(changed, source_commit="b" * 40, repository="owner/repo", workflow_run_id=42)

    def test_receipt_writer_protects_permissions_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory(prefix="worldos-monitoring-receipt-") as temporary:
            root = Path(temporary)
            os.chmod(root, 0o700)
            output = root / "receipt.json"
            write_receipt(output, b"{}\n")
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
            with self.assertRaises(FileExistsError):
                write_receipt(output, b"replacement\n")

    def test_mtls_loaded_api_projections_match_exact_staged_files(self):
        if not shutil.which("docker") or not shutil.which("openssl"):
            self.fail("live monitoring acceptance requires Docker and OpenSSL")
        run(["docker", "info"], timeout=30)
        with tempfile.TemporaryDirectory(prefix="worldos-monitoring-live-") as temporary:
            root = Path(temporary)
            os.chmod(root, 0o700)
            suffix = hashlib.sha256(os.urandom(16)).hexdigest()[:10]
            network, prometheus, alertmanager = (f"worldos-monitoring-{suffix}-{name}" for name in ("net", "prom", "am"))
            observer_image = os.environ.get("WORLDOS_API_IMAGE", "worldos-api:acceptance")
            observer_image_id = run(["docker", "image", "inspect", "--format", "{{.Id}}", observer_image]).stdout.strip()
            source_commit = (os.environ.get("WORLDOS_SOURCE_COMMIT") or os.environ.get("GITHUB_SHA")
                             or run(["git", "rev-parse", "HEAD"], timeout=10).stdout.strip())
            repository = os.environ.get("GITHUB_REPOSITORY") or "local/workspace"
            workflow_run = os.environ.get("GITHUB_RUN_ID", "")
            workflow_run_id = int(workflow_run) if workflow_run.isdigit() else None
            started: list[str] = []
            server_ca, client_ca, client_cert, client_key, prom_cert, am_cert = certs(root)
            prom_config = root / "prometheus.yml"
            rules = root / "rules.yml"
            am_config = root / "alertmanager.yml"
            prom_web, am_web = root / "prometheus-web.yml", root / "alertmanager-web.yml"
            prom_config.write_text("global:\n  scrape_interval: 15s\n  evaluation_interval: 15s\nrule_files:\n  - /etc/prometheus/worldos-alerts.yml\nscrape_configs:\n  - job_name: worldos-test\n    static_configs:\n      - targets: ['localhost:9090']\n")
            rules.write_text("groups:\n  - name: worldos-live\n    interval: 1m\n    rules:\n      - alert: WorldOSLiveReconciliation\n        expr: up == 0\n        for: 30s\n        labels:\n          severity: page\n        annotations:\n          summary: live config reconciliation\n")
            am_config.write_text('route:\n  receiver: "null"\nreceivers:\n  - name: "null"\n')
            for path, name, cert in ((prom_web, "prometheus", prom_cert), (am_web, "alertmanager", am_cert)):
                key = root / f"{name}.key"
                path.write_text(f"tls_server_config:\n  cert_file: /run/secrets/{name}.crt\n  key_file: /run/secrets/{name}.key\n  client_auth_type: RequireAndVerifyClientCert\n  client_ca_file: /run/secrets/client-ca.crt\n")
                # The collector checks the exact server certificate fingerprint from this report.
                self.assertTrue(cert.is_file())
            for path in root.iterdir():
                if path.is_file():
                    # All generated keys are disposable, and the containing directory is private.
                    # Prometheus/Alertmanager run as non-root users and need read access to the bind mounts.
                    os.chmod(path, 0o644)
            os.chmod(client_key, 0o600)
            run(["docker", "network", "create", "--internal", network])
            started.append(network)
            common_mounts = [
                "--mount", f"type=bind,src={client_ca},dst=/run/secrets/client-ca.crt,readonly",
            ]
            # Each service gets a private config bundle with the paths used by its own web config.
            prom_run = ["docker", "run", "--detach", "--name", prometheus, "--network", network,
                        "--network-alias", "prometheus", "--mount", f"type=bind,src={prom_config},dst=/etc/prometheus/prometheus.yml,readonly",
                        "--mount", f"type=bind,src={rules},dst=/etc/prometheus/worldos-alerts.yml,readonly",
                        "--mount", f"type=bind,src={prom_web},dst=/run/secrets/web.yml,readonly",
                        "--mount", f"type=bind,src={prom_cert},dst=/run/secrets/prometheus.crt,readonly",
                        "--mount", f"type=bind,src={root / 'prometheus.key'},dst=/run/secrets/prometheus.key,readonly",
                        *common_mounts, PROMETHEUS_IMAGE, "--config.file=/etc/prometheus/prometheus.yml",
                        "--storage.tsdb.path=/prometheus", "--web.config.file=/run/secrets/web.yml"]
            am_run = ["docker", "run", "--detach", "--name", alertmanager, "--network", network,
                      "--network-alias", "alertmanager", "--mount", f"type=bind,src={am_config},dst=/etc/alertmanager/alertmanager.yml,readonly",
                      "--mount", f"type=bind,src={am_web},dst=/run/secrets/web.yml,readonly",
                      "--mount", f"type=bind,src={am_cert},dst=/run/secrets/alertmanager.crt,readonly",
                      "--mount", f"type=bind,src={root / 'alertmanager.key'},dst=/run/secrets/alertmanager.key,readonly",
                      *common_mounts, ALERTMANAGER_IMAGE, "--config.file=/etc/alertmanager/alertmanager.yml",
                      "--storage.path=/alertmanager", "--web.listen-address=0.0.0.0:9093",
                      "--web.config.file=/run/secrets/web.yml"]
            try:
                run(prom_run)
                started.append(prometheus)
                run(am_run)
                started.append(alertmanager)
                fingerprints = {}
                for name, cert in (("prometheus", prom_cert), ("alertmanager", am_cert)):
                    fingerprints[name] = hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).hexdigest()
                preflight = {
                    "schema_version": 2, "decision": "PASS", "runtime_identity": "UNKNOWN",
                    "assertions_authenticated": False,
                    "server_ca_bundle_sha256": hashlib.sha256(server_ca.read_bytes()).hexdigest(),
                    "client_ca_bundle_sha256": hashlib.sha256(client_ca.read_bytes()).hexdigest(),
                    "deployment": {"deployment_ref": "deployment://disposable/live-monitoring",
                                   "source_commit": source_commit, "image_digest": "sha256:" + "b" * 64},
                    "services": {name: {"server_name": name, "client_certificate_required": True,
                                         "server_certificate_sha256": fingerprints[name]}
                                 for name in fingerprints},
                }
                preflight_path = root / "tls-preflight.json"
                preflight_path.write_text(json.dumps(preflight))
                os.chmod(preflight_path, 0o644)
                observer_code = r'''import hashlib,json,os,sys
from pathlib import Path
sys.path.insert(0,"/workspace/deploy")
sys.path.insert(0,"/workspace/deploy/releases")
from production.collect_runtime_monitoring import collect
from verify_monitoring_semantics import reconcile
root=Path("/evidence")
collection=collect(tls_preflight_report=root/"tls-preflight.json",server_ca_path=root/"server-ca.crt",
 client_ca_path=root/"client-ca.crt",client_cert_path=root/"observer.crt",
 client_key_path=root/"observer.key",prometheus_url="https://prometheus:9090",
 alertmanager_url="https://alertmanager:9093")
files={"prometheus_config":root/"prometheus.yml","alert_rules":root/"rules.yml",
 "alertmanager_config":root/"alertmanager.yml"}
attestation={"schema_version":1,"decision":"PASS","signature_verified":True,
 "assertions_authenticated":False,"config_files_verified":3,"record_sha256":"c"*64,
 **collection["deployment"],
 "prometheus_config_sha256":hashlib.sha256(files["prometheus_config"].read_bytes()).hexdigest(),
 "alert_rules_sha256":hashlib.sha256(files["alert_rules"].read_bytes()).hexdigest(),
 "alertmanager_config_sha256":hashlib.sha256(files["alertmanager_config"].read_bytes()).hexdigest()}
attestation_raw=json.dumps(attestation,sort_keys=True).encode()
collection_raw=json.dumps(collection,sort_keys=True).encode()
report=reconcile(attestation,collection,files,attestation_raw,collection_raw)
script_sha256=hashlib.sha256(Path("/workspace/deploy/production/monitoring_live_reconciliation_acceptance.py").read_bytes()).hexdigest()
services={name:{"peer_certificate_sha256": next(item["peer_certificate_sha256"] for item in entries),
 "responses":[{key:item[key] for key in ("path","http_status","response_bytes","response_sha256")}
              for item in entries]} for name,entries in collection["services"].items()}
receipt={"schema_version":1,"decision":"PASS","repository":os.environ.get("ACCEPTANCE_REPOSITORY","local/workspace"),
 "source_commit":collection["deployment"]["source_commit"],
 "workflow_run_id":int(os.environ["ACCEPTANCE_RUN_ID"]) if os.environ.get("ACCEPTANCE_RUN_ID","").isdigit() else None,
 "observer_image_id":os.environ["ACCEPTANCE_OBSERVER_IMAGE_ID"],
 "acceptance_script_sha256":script_sha256,
 "prometheus_image_ref":os.environ["ACCEPTANCE_PROMETHEUS_IMAGE"],
 "alertmanager_image_ref":os.environ["ACCEPTANCE_ALERTMANAGER_IMAGE"],
 "tls_preflight_report_sha256":collection["tls_preflight_report_sha256"],
 "collection_window":{"from_utc":collection["checked_from_utc"],"until_utc":collection["checked_until_utc"]},
 "components":report["components"],"components_reconciled":report["components_reconciled"],
 "services":services,"runtime_identity":collection["runtime_identity"],
 "assertions_authenticated":report["assertions_authenticated"],
 "scope":"disposable same-host monitoring API acceptance; not production identity, source-system authentication, observer qualification, or field evidence"}
print(json.dumps(receipt,sort_keys=True))'''
                receipt_env = {
                    "ACCEPTANCE_REPOSITORY": repository,
                    "ACCEPTANCE_RUN_ID": str(workflow_run_id or ""),
                    "ACCEPTANCE_OBSERVER_IMAGE_ID": observer_image_id,
                    "ACCEPTANCE_PROMETHEUS_IMAGE": PROMETHEUS_IMAGE,
                    "ACCEPTANCE_ALERTMANAGER_IMAGE": ALERTMANAGER_IMAGE,
                }
                output = run(["docker", "run", "--rm", "--network", network,
                              "--user", f"{os.getuid()}:{os.getgid()}",
                              *[part for key,value in receipt_env.items() for part in ("--env", f"{key}={value}")],
                              "--mount", f"type=bind,src={ROOT},dst=/workspace,readonly",
                              "--mount", f"type=bind,src={root},dst=/evidence,readonly",
                              "--entrypoint", "python", observer_image, "-c", observer_code], check=False, timeout=90)
                self.assertEqual(output.returncode, 0, f"observer failed: {output.stderr[-4000:]}")
                result = json.loads(output.stdout)
                validate_receipt(result, source_commit=source_commit, repository=repository,
                                 workflow_run_id=workflow_run_id)
                receipt_raw = (json.dumps(result, sort_keys=True, indent=2) + "\n").encode()
                output_env = os.environ.get("WORLDOS_MONITORING_SEMANTICS_ACCEPTANCE_REPORT_OUTPUT")
                receipt_path = Path(output_env) if output_env else root / "live-reconciliation-receipt.json"
                write_receipt(receipt_path, receipt_raw)
                self.assertEqual(stat.S_IMODE(receipt_path.stat().st_mode), 0o600)
                self.assertNotIn(b"WorldOSLiveReconciliation", receipt_raw)
                self.assertNotIn(b"up == 0", receipt_raw)
            finally:
                for name in (alertmanager, prometheus):
                    run(["docker", "rm", "--force", name], check=False)
                run(["docker", "network", "rm", network], check=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
