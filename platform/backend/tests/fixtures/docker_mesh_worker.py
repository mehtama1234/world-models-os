"""Minimal HTTPAdapter v2 probe endpoint for Docker network acceptance."""

import hmac
import json
import os
import re
import socket
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


WORKER_ID = os.environ["WORLDOS_MESH_WORKER_ID"]
TOKEN = os.environ["COSMO_WORKER_TOKEN"]
PREVIOUS_TOKEN = os.getenv("COSMO_WORKER_PREVIOUS_TOKEN")
PREVIOUS_TOKEN_EXPIRES_AT = os.getenv("COSMO_WORKER_PREVIOUS_TOKEN_EXPIRES_AT")
if (PREVIOUS_TOKEN is None) != (PREVIOUS_TOKEN_EXPIRES_AT is None):
    raise ValueError("previous token and expiry must be configured together")
PREVIOUS_EXPIRY = (
    datetime.fromisoformat(PREVIOUS_TOKEN_EXPIRES_AT.replace("Z", "+00:00"))
    if PREVIOUS_TOKEN_EXPIRES_AT else None
)
REVISION = "docker-mesh-r1"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def _send(self, status, body):
        encoded = json.dumps(body, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self):
        if self.path == "/health":
            self._send(200, {
                "status": "ok", "name": "Docker_Mesh_Probe",
                "revision": REVISION, "operations": ["probe"],
            })
            return
        self._send(404, {"detail": "not found"})

    def do_POST(self):
        if self.path != "/invoke":
            self._send(404, {"detail": "not found"})
            return
        supplied = self.headers.get("Authorization", "")
        matches = hmac.compare_digest(supplied, f"Bearer {TOKEN}")
        if PREVIOUS_TOKEN and PREVIOUS_EXPIRY and datetime.now(timezone.utc) < PREVIOUS_EXPIRY:
            matches = hmac.compare_digest(supplied, f"Bearer {PREVIOUS_TOKEN}") | matches
        if not matches:
            self._send(401, {"detail": "Worker authentication required"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            envelope = json.loads(self.rfile.read(length))
        except (ValueError, json.JSONDecodeError):
            self._send(400, {"detail": "invalid JSON"})
            return
        if (envelope.get("version") != 2 or envelope.get("revision") != REVISION
                or not isinstance(envelope.get("request_id"), str)
                or re.fullmatch(r"[0-9a-f]{32}", envelope["request_id"]) is None):
            self._send(409, {"detail": "revision mismatch"})
            return
        if envelope.get("operation") != "probe":
            self._send(422, {"detail": "unsupported operation"})
            return
        self._send(200, {
            "version": 2,
            "request_id": envelope.get("request_id"),
            "revision": REVISION,
            "result": {
                "worker_id": WORKER_ID,
                "container_hostname": socket.gethostname(),
                "accepted_operation": envelope["operation"],
                "payload": envelope["payload"],
            },
        })


ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
