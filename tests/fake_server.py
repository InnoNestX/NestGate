"""Tiny stand-in for LM Studio (/v1/models) and Open WebUI (/health) used by tests/test_cli.sh."""
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

KIND, PORT = sys.argv[1], int(sys.argv[2])

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_GET(self):
        if KIND == "lms" and self.path.startswith("/v1/models"):
            body = {"data": [{"id": "qwen3.5-9b"}, {"id": "text-embedding-nomic-embed-text-v1.5"}], "object": "list"}
        elif KIND == "webui" and self.path.startswith("/health"):
            body = {"status": True}
        else:
            body = {"kind": KIND, "path": self.path}
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

HTTPServer(("127.0.0.1", PORT), H).serve_forever()
