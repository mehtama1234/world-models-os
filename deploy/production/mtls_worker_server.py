"""Disposable HTTPS worker used by the production Compose acceptance script."""

from __future__ import annotations

import json
import ssl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class WorkerHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        client_certificate = self.connection.getpeercert()
        body = json.dumps({
            "version": 2,
            "request_id": request["request_id"],
            "revision": request["revision"],
            "result": {
                "status": "probe_ok",
                "client_certificate_present": bool(client_certificate),
            },
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        return


context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain("/tmp/server.crt", "/tmp/server.key")
context.verify_mode = ssl.CERT_REQUIRED
context.load_verify_locations(cafile="/tmp/ca.crt")
server = ThreadingHTTPServer(("0.0.0.0", 8443), WorkerHandler)
server.socket = context.wrap_socket(server.socket, server_side=True)
server.serve_forever()
