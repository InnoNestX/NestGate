"""Security tests for lib/gate.py: only requests with the shared secret reach the upstream."""
import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATE = os.path.join(ROOT, "lib", "gate.py")
SECRET = "s" * 40


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Upstream(BaseHTTPRequestHandler):
    """Echoes what it received so tests can inspect forwarded headers and bodies."""
    protocol_version = "HTTP/1.1"
    seen = []

    def log_message(self, *a):
        pass

    def _reply(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Upgrade", "").lower() == "websocket":
            Upstream.seen.append({"path": self.path, "headers": dict(self.headers)})
            self.send_response(101)
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "Upgrade")
            self.end_headers()
            self.wfile.flush()
            data = self.rfile.read(4)          # echo 4 raw bytes, like a tiny websocket peer
            self.wfile.write(data[::-1])
            self.wfile.flush()
            self.close_connection = True
            return
        Upstream.seen.append({"path": self.path, "headers": dict(self.headers)})
        self._reply({"status": True, "path": self.path})

    def do_POST(self):
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            body = b""
            while True:
                size = int(self.rfile.readline().split(b";")[0], 16)
                if size == 0:
                    self.rfile.readline()
                    break
                body += self.rfile.read(size)
                self.rfile.readline()
        else:
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        Upstream.seen.append({"path": self.path, "headers": dict(self.headers), "body": body.decode()})
        self._reply({"len": len(body)})


class GateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.up_port, cls.gate_port = free_port(), free_port()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", cls.up_port), Upstream)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        env = dict(os.environ, GATE_SECRET=SECRET, GATE_PORT=str(cls.gate_port), WEBUI_PORT=str(cls.up_port))
        cls.proc = subprocess.Popen([sys.executable, GATE], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", cls.gate_port), 0.2).close()
                break
            except OSError:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(5)
        cls.httpd.shutdown()

    def setUp(self):
        Upstream.seen.clear()

    def req(self, method="GET", path="/health", headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.gate_port, timeout=5)
        c.request(method, path, body=body, headers=headers or {})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def test_no_secret_is_rejected_and_never_reaches_upstream(self):
        r, _ = self.req()
        self.assertEqual(r.status, 403)
        self.assertEqual(r.getheader("X-Gate"), "deny")
        self.assertEqual(Upstream.seen, [])

    def test_wrong_secret_is_rejected(self):
        r, _ = self.req(headers={"X-Gateway-Secret": "nope"})
        self.assertEqual(r.status, 403)
        r, _ = self.req(headers={"X-Gateway-Secret": SECRET + "x"})
        self.assertEqual(r.status, 403)
        self.assertEqual(Upstream.seen, [])

    def test_correct_secret_passes_and_secret_is_not_forwarded(self):
        r, data = self.req(path="/health?x=1", headers={"X-Gateway-Secret": SECRET, "X-Auth-Email": "a@b.c"})
        self.assertEqual(r.status, 200)
        self.assertEqual(json.loads(data)["path"], "/health?x=1")
        fwd = {k.lower(): v for k, v in Upstream.seen[0]["headers"].items()}
        self.assertNotIn("x-gateway-secret", fwd)
        self.assertEqual(fwd["x-auth-email"], "a@b.c")

    def test_post_body_is_forwarded(self):
        r, data = self.req("POST", "/api/x", {"X-Gateway-Secret": SECRET, "Content-Type": "text/plain"}, b"hello world")
        self.assertEqual(r.status, 200)
        self.assertEqual(Upstream.seen[0]["body"], "hello world")

    def test_chunked_body_is_forwarded(self):
        c = http.client.HTTPConnection("127.0.0.1", self.gate_port, timeout=5)
        c.putrequest("POST", "/upload")
        c.putheader("X-Gateway-Secret", SECRET)
        c.putheader("Transfer-Encoding", "chunked")
        c.endheaders()
        for part in (b"abc", b"defgh"):
            c.send(b"%x\r\n%s\r\n" % (len(part), part))
        c.send(b"0\r\n\r\n")
        r = c.getresponse()
        r.read()
        self.assertEqual(r.status, 200)
        self.assertEqual(Upstream.seen[0]["body"], "abcdefgh")

    def test_every_request_on_a_connection_is_checked(self):
        # request smuggling attempt: a valid request followed by a second one without the secret
        s = socket.create_connection(("127.0.0.1", self.gate_port), 5)
        s.sendall(b"GET /one HTTP/1.1\r\nHost: x\r\nX-Gateway-Secret: " + SECRET.encode() + b"\r\n\r\n"
                  b"GET /two HTTP/1.1\r\nHost: x\r\n\r\n")
        data = b""
        s.settimeout(2)
        try:
            while True:
                d = s.recv(65536)
                if not d:
                    break
                data += d
        except socket.timeout:
            pass
        s.close()
        self.assertEqual([x["path"] for x in Upstream.seen], ["/one"])

    def test_websocket_upgrade_requires_secret(self):
        hs = b"GET /ws/socket.io/ HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
        s = socket.create_connection(("127.0.0.1", self.gate_port), 5)
        s.sendall(hs + b"\r\n")
        self.assertIn(b"403", s.recv(1024))
        s.close()
        self.assertEqual(Upstream.seen, [])

        s = socket.create_connection(("127.0.0.1", self.gate_port), 5)
        s.sendall(hs + b"X-Gateway-Secret: " + SECRET.encode() + b"\r\n\r\n")
        head = b""
        while b"\r\n\r\n" not in head:
            head += s.recv(1024)
        self.assertIn(b"101", head.split(b"\r\n")[0])
        s.sendall(b"ping")
        self.assertEqual(s.recv(4), b"gnip")
        s.close()


if __name__ == "__main__":
    unittest.main()
