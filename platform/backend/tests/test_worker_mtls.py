from __future__ import annotations

import json
import os
import ssl
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from app.engines.adapters import HTTPAdapter


def _openssl(*args: str) -> None:
    subprocess.run(["openssl", *args], check=True, capture_output=True, text=True)


def _make_certificates(root: Path) -> tuple[Path, Path, Path, Path, Path]:
    ca_key, ca_cert = root / "ca.key", root / "ca.crt"
    _openssl("req", "-x509", "-newkey", "rsa:2048", "-sha256", "-nodes", "-days", "1",
             "-keyout", str(ca_key), "-out", str(ca_cert), "-subj", "/CN=WorldOS test CA",
             "-addext", "basicConstraints=critical,CA:TRUE")

    server_key, server_csr, server_cert = root / "server.key", root / "server.csr", root / "server.crt"
    _openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", str(server_key),
             "-out", str(server_csr), "-subj", "/CN=localhost")
    server_extensions = root / "server.ext"
    server_extensions.write_text(
        "subjectAltName=DNS:localhost\nextendedKeyUsage=serverAuth\n"
        "keyUsage=digitalSignature,keyEncipherment\nbasicConstraints=CA:FALSE\n",
        encoding="utf-8",
    )
    _openssl("x509", "-req", "-in", str(server_csr), "-CA", str(ca_cert), "-CAkey", str(ca_key),
             "-CAcreateserial", "-out", str(server_cert), "-days", "1", "-sha256",
             "-extfile", str(server_extensions))

    client_key, client_csr, client_cert = root / "client.key", root / "client.csr", root / "client.crt"
    _openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", str(client_key),
             "-out", str(client_csr), "-subj", "/CN=WorldOS test gateway")
    client_extensions = root / "client.ext"
    client_extensions.write_text(
        "extendedKeyUsage=clientAuth\nkeyUsage=digitalSignature,keyEncipherment\n"
        "basicConstraints=CA:FALSE\n",
        encoding="utf-8",
    )
    _openssl("x509", "-req", "-in", str(client_csr), "-CA", str(ca_cert), "-CAkey", str(ca_key),
             "-CAcreateserial", "-out", str(client_cert), "-days", "1", "-sha256",
             "-extfile", str(client_extensions))
    return ca_cert, server_cert, server_key, client_cert, client_key


class _WorkerHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        request = json.loads(self.rfile.read(int(self.headers["content-length"])))
        body = json.dumps({
            "version": 2,
            "request_id": request["request_id"],
            "revision": request["revision"],
            "result": {"status": "probe_ok"},
        }).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        return


def test_http_adapter_uses_client_certificate_for_mutual_tls(tmp_path, monkeypatch):
    ca_cert, server_cert, server_key, client_cert, client_key = _make_certificates(tmp_path)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _WorkerHandler)
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(server_cert, server_key)
    server_context.verify_mode = ssl.CERT_REQUIRED
    server_context.load_verify_locations(cafile=str(ca_cert))
    server.socket = server_context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("WORLDOS_WORKER_ALLOWED_HOSTS", "localhost")
        monkeypatch.setenv("WORLDOS_REQUIRE_WORKER_TLS", "true")
        monkeypatch.setenv("WORLDOS_WORKER_TLS_CA_FILE", str(ca_cert))
        monkeypatch.setenv("WORLDOS_WORKER_TLS_CLIENT_CERT_FILE", str(client_cert))
        monkeypatch.setenv("WORLDOS_WORKER_TLS_CLIENT_KEY_FILE", str(client_key))
        adapter = HTTPAdapter(
            "mtls-worker", "revision-1", ("probe",),
            f"https://localhost:{server.server_port}/invoke",
        )

        result = adapter.invoke("probe", {"axis": "closed_loop_utility"})

        assert result == {"status": "probe_ok"}

        monkeypatch.delenv("WORLDOS_WORKER_TLS_CLIENT_CERT_FILE")
        monkeypatch.delenv("WORLDOS_WORKER_TLS_CLIENT_KEY_FILE")
        no_client_identity = HTTPAdapter(
            "missing-identity", "revision-1", ("probe",),
            f"https://localhost:{server.server_port}/invoke",
        )
        with pytest.raises(httpx.TransportError):
            no_client_identity.invoke("probe", {"axis": "closed_loop_utility"})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_http_adapter_rejects_incomplete_or_non_https_tls_files(tmp_path, monkeypatch):
    (tmp_path / "client.crt").write_text("placeholder", encoding="utf-8")
    monkeypatch.setenv("WORLDOS_WORKER_TLS_CLIENT_CERT_FILE", str(tmp_path / "client.crt"))
    monkeypatch.delenv("WORLDOS_WORKER_TLS_CLIENT_KEY_FILE", raising=False)
    monkeypatch.delenv("WORLDOS_WORKER_TLS_CA_FILE", raising=False)

    with pytest.raises(ValueError, match="configured together"):
        HTTPAdapter("worker", "revision-1", ("probe",), "https://localhost/invoke")

    monkeypatch.setenv("WORLDOS_WORKER_TLS_CLIENT_KEY_FILE", str(tmp_path / "client.key"))
    with pytest.raises(ValueError, match="require an HTTPS endpoint"):
        HTTPAdapter("worker", "revision-1", ("probe",), "http://localhost/invoke")

    monkeypatch.setenv("WORLDOS_WORKER_TLS_CA_FILE", str(tmp_path / "missing-ca.pem"))
    with pytest.raises(ValueError, match="files are invalid"):
        HTTPAdapter("worker", "revision-1", ("probe",), "https://localhost/invoke")
