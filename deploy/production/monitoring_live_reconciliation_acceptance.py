"""Live disposable mTLS acceptance for loaded monitoring semantic reconciliation."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import ssl
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

PROMETHEUS_IMAGE = "prom/prometheus:v3.5.0@sha256:63805ebb8d2b3920190daf1cb14a60871b16fd38bed42b857a3182bc621f4996"
ALERTMANAGER_IMAGE = "prom/alertmanager:v0.28.1@sha256:27c475db5fb156cab31d5c18a4251ac7ed567746a2483ff264516437a39b15ba"


def run(args: list[str], *, check: bool = True, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, check=check, capture_output=True, text=True, timeout=timeout)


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
                                   "source_commit": "a" * 40, "image_digest": "sha256:" + "b" * 64},
                    "services": {name: {"server_name": name, "client_certificate_required": True,
                                         "server_certificate_sha256": fingerprints[name]}
                                 for name in fingerprints},
                }
                preflight_path = root / "tls-preflight.json"
                preflight_path.write_text(json.dumps(preflight))
                os.chmod(preflight_path, 0o644)
                observer_code = r'''import hashlib,json,sys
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
print(json.dumps({"components_reconciled":report["components_reconciled"],
 "semantic_matches":all(v["semantic_match"] for v in report["components"].values()),
 "runtime_identity":collection["runtime_identity"],
 "assertions_authenticated":report["assertions_authenticated"]},sort_keys=True))'''
                output = run(["docker", "run", "--rm", "--network", network,
                              "--user", f"{os.getuid()}:{os.getgid()}",
                              "--mount", f"type=bind,src={ROOT},dst=/workspace,readonly",
                              "--mount", f"type=bind,src={root},dst=/evidence,readonly",
                              "--entrypoint", "python", observer_image, "-c", observer_code], check=False, timeout=90)
                self.assertEqual(output.returncode, 0, f"observer failed: {output.stderr[-4000:]}")
                result = json.loads(output.stdout)
                self.assertEqual(result["components_reconciled"], 3)
                self.assertTrue(result["semantic_matches"])
                self.assertFalse(result["assertions_authenticated"])
                self.assertEqual(result["runtime_identity"], "UNKNOWN")
            finally:
                for name in (alertmanager, prometheus):
                    run(["docker", "rm", "--force", name], check=False)
                run(["docker", "network", "rm", network], check=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
