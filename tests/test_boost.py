"""Tests for lib/boost.py against a fake LM Studio."""
import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOOST = os.path.join(ROOT, "lib", "boost.py")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeLMS(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    calls = []
    answers = []  # queue of replies for chat completions

    def log_message(self, *a):
        pass

    def _send(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send({"object": "list", "data": [{"id": "gemma", "object": "model"}, {"id": "text-embedding-nomic", "object": "model"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeLMS.calls.append(body)
        text = FakeLMS.answers.pop(0) if FakeLMS.answers else "plain reply"
        self._send({"choices": [{"message": {"role": "assistant", "content": text}}], "usage": {"total_tokens": 10}})


class BoostTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lms_port, cls.port = free_port(), free_port()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", cls.lms_port), FakeLMS)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        env = dict(os.environ, BOOST_PORT=str(cls.port), LMS_URL=f"http://127.0.0.1:{cls.lms_port}",
                   BOOST_STRATEGIES="cot,sc3,verify", BOOST_PARALLEL="1")
        cls.proc = subprocess.Popen([sys.executable, BOOST], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(300):  # up to 30 s: a busy machine can be slow to start the proxy
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/health", timeout=2) as r:
                    if r.status == 200:
                        break
            except OSError:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(5)
        cls.httpd.shutdown()

    def setUp(self):
        FakeLMS.calls.clear()
        FakeLMS.answers.clear()

    def post(self, body):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/v1/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read().decode(), r.headers.get("Content-Type", "")

    def test_models_lists_virtual_strategies_but_not_for_embeddings(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/v1/models", timeout=60) as r:
            ids = [m["id"] for m in json.loads(r.read())["data"]]
        self.assertIn("gemma", ids)
        self.assertIn("gemma@sc3", ids)
        self.assertIn("gemma@verify", ids)
        self.assertNotIn("text-embedding-nomic@cot", ids)

    def test_plain_model_passes_through_untouched(self):
        out, _ = self.post({"model": "gemma", "messages": [{"role": "user", "content": "hi"}]})
        self.assertIn("plain reply", out)
        self.assertEqual(len(FakeLMS.calls), 1)
        self.assertEqual(FakeLMS.calls[0]["messages"], [{"role": "user", "content": "hi"}])

    def test_cot_adds_reasoning_instruction(self):
        FakeLMS.answers[:] = ["step 1... Final answer: B"]
        out, _ = self.post({"model": "gemma@cot", "messages": [{"role": "user", "content": "q"}]})
        self.assertIn("Final answer: B", json.loads(out)["choices"][0]["message"]["content"])
        self.assertEqual(FakeLMS.calls[0]["model"], "gemma")
        self.assertEqual(FakeLMS.calls[0]["messages"][0]["role"], "system")

    def test_self_consistency_majority_vote(self):
        FakeLMS.answers[:] = ["... Final answer: C", "... Final answer: A", "... Final answer: C"]
        out, _ = self.post({"model": "gemma@sc3", "messages": [{"role": "user", "content": "q"}]})
        self.assertIn("Final answer: C", json.loads(out)["choices"][0]["message"]["content"])
        self.assertEqual(len(FakeLMS.calls), 3)
        self.assertTrue(all(c["temperature"] > 0 for c in FakeLMS.calls))

    def test_self_consistency_open_ended_asks_model_to_pick(self):
        FakeLMS.answers[:] = ["a poem", "another poem", "third poem", "best combined poem"]
        out, _ = self.post({"model": "gemma@sc3", "messages": [{"role": "user", "content": "write a poem"}]})
        self.assertIn("best combined poem", out)
        self.assertEqual(len(FakeLMS.calls), 4)

    def test_verify_drafts_then_revises(self):
        FakeLMS.answers[:] = ["draft: 2+2=5", "corrected: 2+2=4. Final answer: 4"]
        out, _ = self.post({"model": "gemma@verify", "messages": [{"role": "user", "content": "2+2?"}]})
        self.assertIn("2+2=4", out)
        self.assertIn("draft: 2+2=5", FakeLMS.calls[1]["messages"][-1]["content"])

    def test_streaming_response_is_sse(self):
        FakeLMS.answers[:] = ["x" * 900 + " Final answer: D"]
        out, ctype = self.post({"model": "gemma@cot", "stream": True, "messages": [{"role": "user", "content": "q"}]})
        self.assertIn("text/event-stream", ctype)
        events = [json.loads(l[6:]) for l in out.splitlines() if l.startswith("data: {")]
        text = "".join(e["choices"][0]["delta"].get("content", "") for e in events)
        self.assertTrue(text.endswith("Final answer: D"))
        self.assertIn("data: [DONE]", out)

    def test_unknown_strategy_is_400(self):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.post({"model": "gemma@nope", "messages": [{"role": "user", "content": "q"}]})
        self.assertEqual(cm.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
