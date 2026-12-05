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
    responder = None  # or a function(body) -> reply, for plugins that send requests in parallel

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
        if FakeLMS.responder:
            text = FakeLMS.responder(body)
        else:
            text = FakeLMS.answers.pop(0) if FakeLMS.answers else "plain reply"
        self._send({"choices": [{"message": {"role": "assistant", "content": text}}], "usage": {"total_tokens": 10}})


class BoostTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lms_port, cls.port = free_port(), free_port()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", cls.lms_port), FakeLMS)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        env = dict(os.environ, BOOST_PORT=str(cls.port), LMS_URL=f"http://127.0.0.1:{cls.lms_port}",
                   BOOST_STRATEGIES="think,cot,sc3,verify,think-sc3,math,code,check,auto", BOOST_PARALLEL="1")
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
        FakeLMS.responder = None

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

    def test_think_switches_on_gemma_native_reasoning(self):
        FakeLMS.answers[:] = ["<|channel>thought ...<channel|>The answer is (A)"]
        self.post({"model": "gemma@think", "messages": [{"role": "user", "content": "q"}]})
        sent = FakeLMS.calls[0]
        self.assertEqual(sent["messages"][0], {"role": "system", "content": "<|think|>"})
        self.assertGreaterEqual(sent["max_tokens"], 4096)

    def test_think_combines_with_self_consistency(self):
        FakeLMS.answers[:] = ["Final answer: B", "Final answer: B", "Final answer: C"]
        out, _ = self.post({"model": "gemma@think-sc3", "messages": [{"role": "user", "content": "q"}]})
        self.assertIn("Final answer: B", out)
        self.assertEqual(len(FakeLMS.calls), 3)
        self.assertTrue(all(c["messages"][0]["content"].startswith("<|think|>") for c in FakeLMS.calls))

    def test_math_plugin_runs_program_and_answers_from_output(self):
        FakeLMS.answers[:] = ["```python\nprint(17 * 23)\n```", "The program computed 391. Answer: 391"]
        out, _ = self.post({"model": "gemma@math", "messages": [{"role": "user", "content": "What is 17 times 23?"}]})
        self.assertIn("Answer: 391", out)
        self.assertIn("Your program printed:\n391", FakeLMS.calls[1]["messages"][-1]["content"])

    def test_math_plugin_refuses_unsafe_code_and_falls_back(self):
        FakeLMS.answers[:] = ["```python\nimport os\nprint(os.listdir('/'))\n```",
                              "```python\nimport subprocess\n```", "step by step... Final answer: 4"]
        out, _ = self.post({"model": "gemma@math", "messages": [{"role": "user", "content": "2+2?"}]})
        self.assertIn("Final answer: 4", out)
        self.assertIn("Refused to run", FakeLMS.calls[1]["messages"][-1]["content"])

    ADD_TASK = "Write a Python function add(a, b).\n>>> add(2, 3)\n5\n"
    BAD = "```python\ndef add(a, b):\n    return a - b\n```"
    GOOD = "```python\ndef add(a, b):\n    return a + b\n```"

    @staticmethod
    def last(body):
        return body["messages"][-1]["content"]

    def test_code_plugin_repairs_with_the_failing_example(self):
        def reply(body):
            if "fails this test" in self.last(body):
                return self.GOOD
            if "Do not write the solution" in self.last(body):
                return "```python\nassert add(1, 1) == 2\n```"
            return self.BAD
        FakeLMS.responder = reply
        out, _ = self.post({"model": "gemma@code", "messages": [{"role": "user", "content": self.ADD_TASK}]})
        self.assertIn("return a + b", out)
        repairs = [c for c in FakeLMS.calls if "fails this test" in self.last(c)]
        self.assertTrue(repairs)
        self.assertIn("expected 5, got -1", self.last(repairs[0]))

    def test_code_plugin_picks_the_candidate_that_passes_the_examples(self):
        FakeLMS.responder = lambda b: self.BAD if b.get("temperature") == 0 else self.GOOD
        out, _ = self.post({"model": "gemma@code", "temperature": 0, "messages": [{"role": "user", "content": self.ADD_TASK}]})
        self.assertIn("return a + b", out)
        self.assertFalse([c for c in FakeLMS.calls if "fails this test" in self.last(c)])

    def test_code_plugin_follows_agreement_when_the_task_has_no_examples(self):
        def reply(body):
            if "Do not write the solution" in self.last(body):
                return "```python\nassert sq(3) == 9\nassert sq(-2) == 4\n```"
            if body.get("temperature") == 0:
                return "```python\ndef sq(x):\n    return x * 2\n```"
            return "```python\ndef sq(x):\n    return x ** 2\n```"
        FakeLMS.responder = reply
        out, _ = self.post({"model": "gemma@code3", "temperature": 0,
                            "messages": [{"role": "user", "content": "Write a Python function sq(x) that returns x squared."}]})
        self.assertIn("x ** 2", out)
        self.assertEqual(len(FakeLMS.calls), 4)  # greedy + 2 samples + model-written tests

    @unittest.skipUnless(sys.platform == "darwin" and os.path.exists("/usr/bin/sandbox-exec"), "stdin programs need the macOS sandbox")
    def test_code_plugin_program_mode_checks_sample_input_and_output(self):
        task = "Print the square of A + B.\n\nSample Input 1\n\n20 25\n\nSample Output 1\n\n2025\n\n(20+25)^2=2025.\n"
        def reply(body):
            if "Do not write the solution" in self.last(body):
                return "<input>\n1 1\n</input>\n<output>\n4\n</output>"
            if body.get("temperature") == 0:
                return "```python\na, b = map(int, input().split())\nprint(a + b)\n```"
            return "```python\nimport sys\na, b = map(int, sys.stdin.read().split())\nprint((a + b) ** 2)\n```"
        FakeLMS.responder = reply
        out, _ = self.post({"model": "gemma@code3", "temperature": 0, "messages": [{"role": "user", "content": task}]})
        self.assertIn("** 2", out)

    def test_code_plugin_method_mode_uses_leetcode_examples(self):
        task = ("Return a + b.\n\nExample 1:\n\nInput: a = 2, b = 3\nOutput: 5\n\n"
                "```python\nclass Solution:\n    def addTwo(self, a: int, b: int) -> int:\n        \n```")
        bad = "```python\nclass Solution:\n    def addTwo(self, a: int, b: int) -> int:\n        return a - b\n```"
        good = bad.replace("a - b", "a + b")
        FakeLMS.responder = lambda b: good if "fails this test" in self.last(b) else bad
        out, _ = self.post({"model": "gemma@code3", "messages": [{"role": "user", "content": task}]})
        self.assertIn("return a + b", out)
        repairs = [c for c in FakeLMS.calls if "fails this test" in self.last(c)]
        self.assertIn("expected 5, got -1", self.last(repairs[0]))

    def test_code_quick_stops_when_the_first_answer_passes_every_test(self):
        FakeLMS.responder = lambda b: ("```python\nassert add(1, 1) == 2\n```" if "Do not write the solution" in self.last(b)
                                       else self.GOOD)
        out, _ = self.post({"model": "gemma@code-quick", "messages": [{"role": "user", "content": self.ADD_TASK}]})
        self.assertIn("return a + b", out)
        self.assertEqual(len(FakeLMS.calls), 2)  # the answer and the model's tests, nothing more

    def test_code_quick_writes_more_candidates_when_the_first_fails(self):
        def reply(body):
            if "Do not write the solution" in self.last(body):
                return "```python\nassert add(1, 1) == 2\n```"
            return self.BAD if body.get("temperature") == 0 else self.GOOD
        FakeLMS.responder = reply
        out, _ = self.post({"model": "gemma@code3-quick", "temperature": 0, "messages": [{"role": "user", "content": self.ADD_TASK}]})
        self.assertIn("return a + b", out)
        self.assertEqual(len(FakeLMS.calls), 4)  # answer, tests, then 2 more candidates

    def test_code_plugin_returns_untestable_code_untouched(self):
        FakeLMS.answers[:] = ["```python\nimport requests\nprint(requests.get('https://example.com').text)\n```"]
        out, _ = self.post({"model": "gemma@code", "messages": [{"role": "user", "content": "Fetch a web page in Python."}]})
        self.assertIn("requests.get", out)
        self.assertEqual(len(FakeLMS.calls), 1)

    def test_check_plugin_rewrites_when_constraints_are_broken(self):
        FakeLMS.answers[:] = ["apples, pears and plums", "apples pears and plums"]
        out, _ = self.post({"model": "gemma@check", "messages": [{"role": "user", "content": "List three fruits. Do not use any commas."}]})
        self.assertIn("apples pears and plums", out)
        self.assertIn("commas", FakeLMS.calls[1]["messages"][-1]["content"])

    def test_auto_routes_to_plugins(self):
        FakeLMS.answers[:] = ["```python\nprint(12 * 7)\n```", "Answer: 84"]
        out, _ = self.post({"model": "gemma@auto", "messages": [{"role": "user", "content": "A box holds 12 eggs. How many eggs are in 7 boxes?"}]})
        self.assertIn("Answer: 84", out)
        self.assertEqual(len(FakeLMS.calls), 2)

    def test_unknown_strategy_is_400(self):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.post({"model": "gemma@nope", "messages": [{"role": "user", "content": "q"}]})
        self.assertEqual(cm.exception.code, 400)


class PluginUnitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, os.path.join(ROOT, "lib"))
        import boost_plugins
        cls.bp = boost_plugins

    def test_task_tests_reads_doctests_asserts_and_examples(self):
        bp = self.bp
        doc = 'def f(xs):\n    """\n    >>> f([1, 2])\n    3\n    >>> f([])\n    0\n    """\n'
        self.assertEqual(bp.task_tests(doc), [("eq", "f([1, 2])", "3"), ("eq", "f([])", "0")])
        self.assertEqual(bp.task_tests("Your code should pass:\nassert g(2) == [1, 2]\n"), [("eq", "g(2)", "[1, 2]")])
        ex = "For example:\n    h(3) == 6\n    h(0) \u279e 1\n    h(2) returns [1, 2].\n    h(x) is the result\n"
        self.assertEqual(bp.task_tests(ex, "h"), [("eq", "h(3)", "6"), ("eq", "h(0)", "1"), ("eq", "h(2)", "[1, 2]")])
        arrows = ("def c(a):\n    '''\n    c(1) ==> True\n    c(2) => false\n    c(8)   # returns \"x\"\n"
                  "    c(9) --> 19 - 5 = 14\n    '''\n")
        self.assertEqual(bp.task_tests(arrows, "c"), [("eq", "c(1)", "True"), ("eq", "c(2)", "False"),
                                                      ("eq", "c(8)", '"x"')])
        # "Input: / Output:" examples for a plain function, only when the inputs match its parameters
        io = "def p(arr):\n    '''\n    Input: [4,2,3]\n    Output: [2, 1]\n    Input: 1, 2\n    Output: 3\n    '''\n"
        self.assertEqual(bp.task_tests(io, "p", "p"), [("eq", "p([4, 2, 3])", "[2, 1]")])
        self.assertEqual(bp._arity("class Solution:\n    def f(self, a: List[int], b=2) -> int:", "f"), 2)

    def test_link_chain_follows_every_symbolic_link(self):
        # a virtual environment's python: venv/bin/python -> base/cpython-3.12 (a link) /bin/python3.12
        import tempfile
        bp = self.bp
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            os.makedirs(os.path.join(d, "cpython-3.12.16", "bin"))
            open(os.path.join(d, "cpython-3.12.16", "bin", "python3.12"), "w").close()
            os.symlink(os.path.join(d, "cpython-3.12.16"), os.path.join(d, "cpython-3.12"))
            os.makedirs(os.path.join(d, "venv", "bin"))
            exe = os.path.join(d, "venv", "bin", "python")
            os.symlink(os.path.join(d, "cpython-3.12", "bin", "python3.12"), exe)
            self.assertEqual(bp._link_chain(exe), [exe, os.path.join(d, "cpython-3.12")])

    def test_model_tests_survive_one_bad_line(self):
        bp = self.bp
        text = "```python\nassert f(1) == 2\nassert f(2) == 3 (because 2 + 1)\nassert f(0) == 1\n```"
        self.assertEqual(bp._gen_tests(text, "function"), [("eq", "f(1)", "2"), ("eq", "f(0)", "1")])

    def test_sandbox_allows_everyday_code_and_blocks_escapes(self):
        bp = self.bp
        self.assertIsNone(bp.unsafe_reason("xs = [1, 2]\nxs.remove(1)\nimport hashlib, json"))
        self.assertIsNotNone(bp.unsafe_reason("import calendar\ncalendar.sys.modules"))
        self.assertIsNotNone(bp.unsafe_reason("import os"))
        self.assertIsNotNone(bp.unsafe_reason("open('x', 'w')"))

    def test_sample_io_and_leetcode_examples(self):
        bp = self.bp
        at = "Sample Input 1\r\n\r\n3 4\r\n1 2\r\n\r\nSample Output 1\r\n\r\n7\r\n\r\nExplanation...\n"
        self.assertEqual(bp.sample_io(at), [("io", "3 4\n1 2", "7")])
        lc = "Example 1:\nInput: nums = [1,2], target = 3, flag = true\nOutput: [0,1]\n"
        self.assertEqual(bp.task_tests(lc, "f", "Solution().f"), [("eq", "Solution().f([1, 2], 3, True)", "[0, 1]")])

    def test_relaxed_check_allows_stdin_programs_only(self):
        bp = self.bp
        prog = "import sys\nn = int(input())\ndata = open(0).read()\nexit(0)"
        self.assertIsNotNone(bp.unsafe_reason(prog))
        self.assertIsNone(bp.unsafe_reason(prog, relaxed=True))
        self.assertIsNotNone(bp.unsafe_reason("open('secret.txt').read()", relaxed=True))
        self.assertIsNotNone(bp.unsafe_reason("import os", relaxed=True))

    @unittest.skipUnless(sys.platform == "darwin" and os.path.exists("/usr/bin/sandbox-exec"), "macOS sandbox only")
    def test_os_sandbox_blocks_home_network_and_programs(self):
        bp = self.bp
        for code in ("import os\nos.listdir(os.path.expanduser('~'))",
                     "import socket\nsocket.create_connection(('1.1.1.1', 80), timeout=3)",
                     "import subprocess\nsubprocess.run(['/bin/echo', 'hi'], check=True)",
                     "open(__import__('os').path.expanduser('~/nestgate-sandbox-probe'), 'w')"):
            rc, out, err = bp._run_raw(code)
            self.assertNotEqual(rc, 0, code)
        self.assertFalse(os.path.exists(os.path.expanduser("~/nestgate-sandbox-probe")))

    def test_evaluate_program_mode(self):
        bp = self.bp
        if not bp.OS_SANDBOX:
            self.skipTest("stdin programs need the macOS sandbox")
        tests = [("io", "2 3", "5")]
        ok = bp.evaluate("import sys\na, b = map(int, sys.stdin.buffer.read().split())\nprint(a + b)\n", "", tests, [], ["4 4"], "program")
        self.assertEqual(ok["T"][0][0], True)
        self.assertEqual(ok["P"][0], (True, "8"))
        bad = bp.evaluate("a, b = map(int, open(0).read().split())\nprint(a * b)\n", "", tests, [], [], "program")
        self.assertIn("printed", bad["T"][0][1])
        self.assertIn("6", bad["T"][0][1])

    def test_evaluate_reports_expected_and_got_and_stops_endless_loops(self):
        bp = self.bp
        tests = [("eq", "f(2)", "4")]
        ok = bp.evaluate("def f(x):\n    return x * x\n", "", tests, [], ["f(3)"])
        self.assertEqual(ok["T"][0][0], True)
        self.assertEqual(ok["P"][0], (True, "9"))
        bad = bp.evaluate("def f(x):\n    return x + 1\n", "", tests, [], [])
        self.assertIn("expected 4, got 3", bad["T"][0][1])
        hang = bp.evaluate("def f(x):\n    while True:\n        pass\n", "", tests, [], [])
        self.assertIn("TimeoutError", hang["T"][0][1])
        self.assertIn("SyntaxError", bp.evaluate("def f(x)\n    return 1\n", "", tests, [], [])["load"])


if __name__ == "__main__":
    unittest.main()
