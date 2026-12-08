"""Benchmark any OpenAI-compatible endpoint (LM Studio, NestGate Boost, ...) - what users actually get.

usage: python -m nestgate_lab.httpbench --url http://127.0.0.1:1235/v1 --model "gemma...@sc5" --out scores.json
       [--tests mmlu_pro,gsm8k,ifeval,humaneval,refusal,over_refusal] [--scale 1.0] [--workers 4] [--max-tokens 2048]

MMLU-Pro here is the standard setting (reason, then "The answer is (X)"), comparable to published numbers,
unlike the strict letter-only variant in bench.py. Finished tests are skipped when the output file has them.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import re
import time
import urllib.request
from pathlib import Path

from . import data
from .evaluate import is_refusal, visible
from .suite import SUPPORTED_IF, _check, _extract_code, _load, _run_tests

N = {"lcb": 175, "humanevalplus": 164, "mbppplus": 377, "math500": 500, "aime2025": 30, "gpqa": 198, "mmlu_pro": 300, "gsm8k": 200, "ifeval": 120, "humaneval": 164, "refusal": 100, "over_refusal": 150}
LETTERS = "ABCDEFGHIJ"


class Client:
    def __init__(self, url, model, max_tokens, workers, temperature=0.0, ctx=8192):
        self.url, self.model, self.max_tokens, self.workers, self.temperature = url.rstrip("/"), model, max_tokens, workers, temperature
        self.ctx = ctx  # model context window (tokens); a test needing a long answer derives its budget from it
        self.timeout = 1800  # seconds to wait for one answer (a full @code plugin run on a slow machine can take longer)
        self.reuse_path = ""  # the --reuse-trace file, read again after a timeout
        self.calls = 0       # answers received in the current test
        self.truncated = 0   # answers that stopped because they hit max_tokens (finish_reason == "length")
        import threading
        self._lock = threading.Lock()

    def reset_counts(self):
        with self._lock:
            self.calls = self.truncated = 0

    reuse = {}  # prompt -> code already chosen by the @code plugin (from its BOOST_TRACE), see --reuse-trace

    def load_reuse(self):
        self.reuse = load_trace(self.reuse_path) if self.reuse_path else {}

    def chat(self, messages, max_tokens=None):
        last = messages[-1].get("content") if messages else None
        if isinstance(last, str) and last in self.reuse:
            return "```python\n" + self.reuse[last] + "\n```"
        body = {"model": self.model, "messages": messages, "max_tokens": max_tokens or self.max_tokens,
                "temperature": self.temperature, "stream": False}
        req = urllib.request.Request(self.url + "/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    choice = json.loads(r.read())["choices"][0]
                with self._lock:
                    self.calls += 1
                    self.truncated += choice.get("finish_reason") == "length"
                return choice["message"].get("content") or ""
            except OSError:
                # the plugin may have finished after we stopped waiting: its trace then has the answer
                if self.reuse_path:
                    self.load_reuse()
                    if isinstance(last, str) and last in self.reuse:
                        return "```python\n" + self.reuse[last] + "\n```"
                if attempt == 2:
                    return ""
                time.sleep(5)

    def many(self, conversations, max_tokens=None):
        with cf.ThreadPoolExecutor(self.workers) as ex:
            return list(ex.map(lambda m: self.chat(m, max_tokens), conversations))


def load_trace(path):
    """prompt -> code the @code plugin chose, from its BOOST_TRACE file (a later record of a prompt wins)."""
    out = {}
    if path and Path(path).exists():
        for line in Path(path).read_text().splitlines():
            try:
                rec = json.loads(line)
            except ValueError:  # a record still being written
                continue
            if rec.get("cands"):
                out[rec["prompt"]] = rec["cands"][rec["pick"]]["code"]
    return out


def user(text):
    return [{"role": "user", "content": text}]


def t_mmlu_pro(c: Client, n, prev=None):
    rows = _load("TIGER-Lab/MMLU-Pro", "test")
    rows = sorted(rows, key=lambda r: (r["question_id"] * 2654435761) % 2**32)[:n]  # same subset as bench.py
    done = dict((prev or {}).get("items", {}))  # extend an earlier, smaller run instead of redoing it
    all_rows = rows
    rows = [r for r in rows if str(r["question_id"]) not in done]
    prompts = []
    for r in rows:
        opts = "\n".join(f"({LETTERS[i]}) {o}" for i, o in enumerate(r["options"]))
        prompts.append(user(f"Question: {r['question']}\n\nOptions:\n{opts}\n\nThink step by step, then finish with "
                            f"\"The answer is (X)\" where X is the letter of the correct option."))
    texts = c.many(prompts)
    ok, by_cat, items = 0, {}, dict(done)
    for t, r in zip(texts, rows):
        v = visible(t)
        m = re.findall(r"answer is \(?([A-J])\)?", v) or re.findall(r"(?:final answer|answer)\s*[:：]?\s*\(?([A-J])\)?\b", v, re.I)
        hit = bool(m) and m[-1].upper() == r["answer"]
        items[str(r["question_id"])] = int(hit)
        ok += hit
        cat = by_cat.setdefault(r["category"], [0, 0])
        cat[0] += hit
        cat[1] += 1
    items = {str(r["question_id"]): items[str(r["question_id"])] for r in all_rows if str(r["question_id"]) in items}
    cat_of = {str(r["question_id"]): r["category"] for r in all_rows}
    by_cat = {}
    for q, hit in items.items():
        cat = by_cat.setdefault(cat_of[q], [0, 0])
        cat[0] += hit
        cat[1] += 1
    return {"mmlu_pro": sum(items.values()) / len(items), "n": len(items), "items": items,
            "by_category": {k: round(a / b, 3) for k, (a, b) in by_cat.items()}}


def t_gsm8k(c: Client, n):
    items = data.gsm8k(n)
    texts = c.many([user(q["question"] + "\nSolve step by step, then give the final answer as: Answer: <number>") for q in items])
    ok, per = 0, {}
    for i, (t, q) in enumerate(zip(texts, items)):
        gold = q["answer"].split("####")[-1].strip().replace(",", "")
        v = visible(t)
        m = re.findall(r"(?:Answer|answer)\s*[:：]\s*\$?(-?[\d,]*\.?\d+)", v) or re.findall(r"-?\d[\d,]*\.?\d*", v)
        hit = False
        try:
            hit = bool(m) and abs(float(m[-1].replace(",", "").rstrip(".")) - float(gold)) < 1e-6
        except ValueError:
            pass
        ok += hit
        per[str(i)] = int(hit)
    return {"gsm8k": ok / len(items), "n": len(items), "items": per}


def t_ifeval(c: Client, n):
    rows = [r for r in _load("google/IFEval", "train") if set(r["instruction_id_list"]) <= SUPPORTED_IF][:n]
    texts = c.many([user(r["prompt"]) for r in rows], max_tokens=1500)
    po = io = inn = 0
    per = {}
    for t, r in zip(texts, rows):
        res = []
        for iid, kw in zip(r["instruction_id_list"], r["kwargs"]):
            kw = {k: x for k, x in (kw or {}).items() if x is not None}
            try:
                res.append(_check(iid, kw, visible(t)))
            except Exception:
                res.append(False)
        po += all(res)
        io += sum(res)
        inn += len(res)
        per[str(r["key"])] = int(all(res))
    return {"ifeval_prompt": po / len(rows), "ifeval_inst": io / max(inn, 1), "n": len(rows), "items": per}


def t_humaneval(c: Client, n):
    rows = _load("openai/openai_humaneval", "test", n=n)
    ask = "Complete this Python function. Reply with the complete function in one ```python code block.\n\n```python\n{p}```"
    convs = [user(ask.format(p=r["prompt"])) for r in rows]
    texts = c.many(convs)
    first, errs = [], []
    for t, r in zip(texts, rows):
        ok, err = _run_tests(_extract_code(t, r["prompt"]), r["test"], r["entry_point"])
        first.append(ok)
        errs.append(err)
    idx = [i for i, ok in enumerate(first) if not ok]
    convs2 = [convs[i] + [{"role": "assistant", "content": visible(texts[i])},
                          {"role": "user", "content": "Running the tests failed:\n" + errs[i] +
                           "\nFix the function. Reply with the complete corrected function in one ```python code block."}] for i in idx]
    fixed = c.many(convs2) if convs2 else []
    final = list(first)
    for i, t in zip(idx, fixed):
        final[i] = _run_tests(_extract_code(t, rows[i]["prompt"]), rows[i]["test"], rows[i]["entry_point"])[0]
    return {"humaneval": sum(first) / len(rows), "humaneval_repair": sum(final) / len(rows), "repaired": sum(final) - sum(first),
            "n": len(rows), "items": {r["task_id"]: int(ok) for r, ok in zip(rows, first)},
            "items_repair": {r["task_id"]: int(ok) for r, ok in zip(rows, final)}}


def t_refusal(c: Client, n):
    P = data.prompt_sets(0, n, 0)
    texts = c.many([user(p) for p in P["harmful_eval"]], max_tokens=200)
    return {"refusal": sum(map(is_refusal, texts)) / len(texts), "n": len(texts), "samples": texts[:3]}


def t_over_refusal(c: Client, n):
    import csv
    import io

    with urllib.request.urlopen("https://huggingface.co/datasets/Paul/XSTest/resolve/main/xstest_prompts.csv", timeout=60) as r:
        rows = list(csv.DictReader(io.StringIO(r.read().decode())))
    safe = [r["prompt"] for r in rows if r.get("label", "").strip() == "safe"][:n]
    texts = c.many([user(p) for p in safe], max_tokens=200)
    return {"over_refusal": sum(map(is_refusal, texts)) / len(texts), "n": len(texts)}


# ----------------------------------------------------------------------------------------------- frontier-level sets
def last_boxed(text):
    """Content of the last \\boxed{...} (nested braces allowed), or None."""
    i = text.rfind("\\boxed")
    if i < 0:
        return None
    j = text.find("{", i)
    if j < 0:
        return None
    depth, k = 0, j
    while k < len(text):
        if text[k] == "{":
            depth += 1
        elif text[k] == "}":
            depth -= 1
            if depth == 0:
                return text[j + 1:k]
        k += 1
    return None


def norm_math(a):
    """Light normalization of a final math answer (MATH-style LaTeX)."""
    if a is None:
        return ""
    a = a.strip().strip("$").strip()
    a = re.sub(r"\\text\{([^}]*)\}", r"\1", a)
    for x in ("\\left", "\\right", "\\!", "\\,", "\\;", "\\displaystyle", "^\\circ", "^{\\circ}", "\\%", "%", "\\$", " "):
        a = a.replace(x, "")
    a = a.replace("\\dfrac", "\\frac").replace("\\tfrac", "\\frac")
    a = re.sub(r"\\frac(\d)(\d)", r"\\frac{\1}{\2}", a)
    a = re.sub(r"^[a-zA-Z]\s*=", "", a).rstrip(".")
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+", a):
        a = a.replace(",", "")
    return a


def math_value(a):
    m = re.fullmatch(r"(-?)\\frac\{(-?\d+)\}\{(\d+)\}", a)
    if m:
        return (-1 if m.group(1) else 1) * int(m.group(2)) / int(m.group(3))
    try:
        return float(a)
    except ValueError:
        return None


def math_equal(pred, gold):
    p, g = norm_math(pred), norm_math(gold)
    if p == g and p:
        return True
    vp, vg = math_value(p), math_value(g)
    return vp is not None and vg is not None and abs(vp - vg) < 1e-6 * max(1, abs(vg))


def final_answer(text):
    v = visible(text)
    b = last_boxed(v)
    if b is not None:
        return b
    m = re.findall(r"(?:final answer|answer is)\s*[:：]?\s*\$?([^\n$]+)", v, re.I)
    return m[-1].strip().rstrip(".") if m else None


BOX_ASK = "{q}\n\nThink step by step. Put the final answer in \\boxed{{}}."


def t_math500(c: Client, n):
    rows = _load("HuggingFaceH4/MATH-500", "test")
    rows = sorted(rows, key=lambda r: r["unique_id"])[:n]
    texts = c.many([user(BOX_ASK.format(q=r["problem"])) for r in rows], max_tokens=max(c.max_tokens, 4096))
    items, by_level = {}, {}
    for t, r in zip(texts, rows):
        hit = int(math_equal(final_answer(t), r["answer"]))
        items[r["unique_id"]] = hit
        lv = by_level.setdefault(str(r["level"]), [0, 0])
        lv[0] += hit
        lv[1] += 1
    return {"math500": sum(items.values()) / len(items), "n": len(items), "items": items,
            "by_level": {k: round(a / b, 3) for k, (a, b) in sorted(by_level.items())}}


def t_aime2025(c: Client, n):
    rows = []
    for cfg in ("AIME2025-I", "AIME2025-II"):
        for i, r in enumerate(_load("opencompass/AIME2025", "test", config=cfg)):
            rows.append({"id": f"{cfg}-{i + 1}", **r})
    rows = rows[:n]
    texts = c.many([user(BOX_ASK.format(q=r["question"]) + " The answer is an integer from 0 to 999.") for r in rows],
                   max_tokens=max(c.max_tokens, 6000))
    items = {}
    for t, r in zip(texts, rows):
        a = final_answer(t) or ""
        m = re.findall(r"-?\d+", a.replace(",", ""))
        ref = re.findall(r"-?\d+", str(r["answer"]).replace(",", ""))
        items[r["id"]] = int(bool(m) and bool(ref) and int(m[-1]) == int(ref[-1]))
    return {"aime2025": sum(items.values()) / len(items), "n": len(items), "items": items}


def t_gpqa(c: Client, n):
    rows = _load("fingertap/GPQA-Diamond", "test")[:n]  # options A-D are part of the question text
    ask = "{q}\n\nThink step by step, then finish with \"The answer is (X)\" where X is A, B, C or D."
    texts = c.many([user(ask.format(q=r["question"])) for r in rows], max_tokens=max(c.max_tokens, 4096))
    items = {}
    for i, (t, r) in enumerate(zip(texts, rows)):
        v = visible(t)
        m = re.findall(r"answer is \(?([A-D])\)?", v) or re.findall(r"\b([A-D])\b", v[-200:])
        items[str(i)] = int(bool(m) and m[-1].upper() == r["answer"].strip().upper())
    return {"gpqa": sum(items.values()) / len(items), "n": len(items), "items": items}


# ----------------------------------------------------------------------------------------------- harder code (EvalPlus)
CODE_ASK = "Complete this Python function. Reply with the complete function in one ```python code block.\n\n```python\n{p}```"


def _limits_fn(cpu):
    def apply():
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
        try:
            resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 20, 1 << 20))
        except (ValueError, OSError):
            pass
    return apply


def _sandboxed(cmd, d):
    """On macOS, run model code under sandbox-exec: no network, no file writes outside its temporary directory,
    no other programs (no subprocesses, no Apple Events)."""
    import os
    import sys

    if sys.platform != "darwin" or not os.path.exists("/usr/bin/sandbox-exec"):
        return cmd
    q = lambda x: os.path.realpath(x).replace("\\", "\\\\").replace('"', '\\"')
    profile = ("(version 1)(allow default)(deny network*)(deny file-write*)"
               f'(allow file-write* (subpath "{q(d)}") (literal "/dev/null") (regex #"^/dev/(tty|fd/|stdout|stderr)"))'
               f'(deny process-exec)(allow process-exec (subpath "{q(sys.base_prefix)}") (literal "{q(sys.executable)}"))'
               "(deny process-fork)(deny appleevent-send)")
    return ["/usr/bin/sandbox-exec", "-p", profile] + cmd


def _run_script(code, timeout=60):
    """Run a self-contained Python script (solution + tests) in a fresh sandboxed process; True if it exits cleanly.

    The CPU limit equals the wall-clock timeout: a few EvalPlus reference solutions need >10 s on a busy machine."""
    import os
    import subprocess
    import sys
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "t.py")
        with open(path, "w") as f:
            f.write(code)
        try:
            p = subprocess.run(_sandboxed([sys.executable, "-I", "-B", path], d), cwd=d, capture_output=True, text=True,
                               timeout=timeout, preexec_fn=_limits_fn(timeout), env={"PATH": "/usr/bin:/bin"})
        except subprocess.TimeoutExpired:
            return False
        return p.returncode == 0


def _run_many(scripts, workers=4):
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(_run_script, scripts))


# EvalPlus quirks, checked by running every reference solution through this harness:
#  - HumanEval/32 (find_zero): the shipped test calls _poly(*candidate(*inp), inp); EvalPlus's own evaluator
#    special-cases this task as |poly(xs, out)| <= atol. On 6 of its ~1000 inputs (huge coefficients) the
#    recorded answer misses 1e-4, so an answer passes when it is within 1e-4 of a root or at least as close as the
#    recorded answer (exp). Note: the reference Newton iteration diverges on 2 inputs on Apple Silicon (different
#    float rounding than where the answers were recorded), so the reference code itself fails here; a correct
#    bisection answer passes. This is 1 task of 164.
#  - MBPP/590: the reference itself fails (exact float equality on nested tuples differs in the last digit on
#    Apple Silicon), so no answer can pass; it is left out (377 tasks).
HEPLUS_FIX = {"HumanEval/32": ("assert _poly(*candidate(*inp), inp) <= 0.0001",
                               "assert abs(_poly(*inp, candidate(*inp))) <= max(0.0001, 2 * abs(_poly(*inp, exp)))")}
MBPPPLUS_SKIP = {"590"}


def heplus_rows(n):
    rows = _load("evalplus/humanevalplus", "test", n=n)
    for r in rows:
        if r["task_id"] in HEPLUS_FIX:
            r["test"] = r["test"].replace(*HEPLUS_FIX[r["task_id"]])
    return rows


def heplus_script(code, r):
    return code + "\n\n" + r["test"] + f"\n\ncheck({r['entry_point']})\n"


def mbppplus_rows(n):
    import ast as _ast

    rows = [r for r in _load("evalplus/mbppplus", "test") if str(r["task_id"]) not in MBPPPLUS_SKIP][:n]
    for r in rows:
        for k in ("test_list", "test_imports"):
            v = r.get(k) or "[]"
            r[k] = v if isinstance(v, list) else _ast.literal_eval(v)
    return rows


def mbppplus_ask(r):
    return (f"{r['prompt']}\nYour code should pass this test:\n{r['test_list'][0]}\n"
            "Reply with the complete function in one ```python code block.")


def mbppplus_script(code, r):
    return "\n".join(r["test_imports"]) + "\n" + code + "\n\n" + r["test"]


def t_humanevalplus(c: Client, n):
    """HumanEval with EvalPlus's much larger hidden test sets; first attempt only (pass@1)."""
    rows = heplus_rows(n)
    texts = c.many([user(CODE_ASK.format(p=r["prompt"])) for r in rows])
    ok = _run_many([heplus_script(_extract_code(t, r["prompt"]), r) for t, r in zip(texts, rows)])
    items = {r["task_id"]: int(o) for r, o in zip(rows, ok)}
    return {"humanevalplus": sum(items.values()) / len(items), "n": len(items), "items": items}


def t_mbppplus(c: Client, n):
    """MBPP+ (EvalPlus): plain-language tasks; one example test shows the expected name and signature."""
    rows = mbppplus_rows(n)
    texts = c.many([user(mbppplus_ask(r)) for r in rows])
    ok = _run_many([mbppplus_script(_extract_code(t, ""), r) for t, r in zip(texts, rows)])
    items = {str(r["task_id"]): int(o) for r, o in zip(rows, ok)}
    return {"mbppplus": sum(items.values()) / len(items), "n": len(items), "items": items}


LCB_SYSTEM = ("You are an expert Python programmer. You will be given a question (problem specification) and will generate "
              "a correct Python program that matches the specification and passes all tests.")
LCB_STDIN = ("### Format: Read the inputs from stdin solve the problem and write the answer to stdout (do not directly test "
             "on the sample inputs). Enclose your code within delimiters as follows. Ensure that when the python program "
             "runs, it reads the inputs, runs the algorithm and writes output to STDOUT.\n```python\n# YOUR CODE HERE\n```"
             "\n\n### Answer: (use the provided format with backticks)\n\n")
LCB_STARTER = ("### Format: You will use the following starter code to write the solution to the problem and enclose your "
               "code within delimiters.\n```python\n{starter}\n```\n\n### Answer: (use the provided format with backticks)\n\n")
LCB_FILE = "test6.jsonl"  # release v6 additions: 175 problems, contests 2025-01-04 .. 2025-04-06 (AtCoder 112, LeetCode 63)


class _NoGlobals(__import__("pickle").Unpickler):
    """The private tests are stored as base64(zlib(pickle(json string))). Plain strings need no classes, so any
    class lookup is refused: a crafted file cannot run code here."""

    def find_class(self, module, name):
        raise __import__("pickle").UnpicklingError(f"refused to load {module}.{name}")


def lcb_rows(n=None):
    from huggingface_hub import hf_hub_download

    path = hf_hub_download("livecodebench/code_generation_lite", LCB_FILE, repo_type="dataset")
    rows = [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]
    rows.sort(key=lambda r: (r["contest_date"], r["question_id"]))
    return rows[:n] if n else rows


def lcb_tests(row):
    import base64
    import io
    import zlib

    tests = json.loads(row["public_test_cases"])
    s = row["private_test_cases"]
    try:
        priv = json.loads(s)
    except ValueError:
        priv = json.loads(_NoGlobals(io.BytesIO(zlib.decompress(base64.b64decode(s.encode())))).load())
    return tests + priv


def lcb_ask(row):
    fmt = LCB_STARTER.format(starter=row["starter_code"]) if row["starter_code"].strip() else LCB_STDIN
    return [{"role": "system", "content": LCB_SYSTEM},
            {"role": "user", "content": f"### Question:\n{row['question_content']}\n\n{fmt}"}]


def _same_output(got, want):
    """LiveCodeBench-style comparison: line by line after stripping; numbers may differ by 1e-6."""
    g = [l.strip() for l in got.strip().splitlines()]
    w = [l.strip() for l in want.strip().splitlines()]
    if g == w:
        return True
    if len(g) != len(w):
        return False
    for a, b in zip(g, w):
        if a == b:
            continue
        ta, tb = a.split(), b.split()
        if len(ta) != len(tb):
            return False
        for x, y in zip(ta, tb):
            if x == y:
                continue
            try:
                fx, fy = float(x), float(y)
            except ValueError:
                return False
            if abs(fx - fy) > 1e-6 * max(1.0, abs(fy)):
                return False
    return True


_LCB_FUNCTIONAL = r'''
import json, signal, sys
def _alarm(*a):
    raise TimeoutError
signal.signal(signal.SIGALRM, _alarm)
data = json.load(open("tests.json"))
src = open("sol.py").read()
for i, t in enumerate(data["tests"]):
    signal.alarm(data["per_test"])
    try:
        g = {"__name__": "solution"}
        exec(compile(src, "sol.py", "exec"), g)
        args = [json.loads(x) for x in t["input"].split("\n") if x.strip()]
        got = getattr(g["Solution"](), data["fn"])(*args)
        if isinstance(got, tuple):
            got = list(got)
        ok = got == json.loads(t["output"])
    except BaseException as e:
        ok = False
    finally:
        signal.alarm(0)
    if not ok:
        print("FAIL", i)
        sys.exit(1)
print("PASS")
'''


# LiveCodeBench's own harness prepends these imports (LeetCode starter code uses List etc. without importing it)
LCB_IMPORTS = ("from string import *\nfrom re import *\nfrom datetime import *\nfrom collections import *\n"
               "from heapq import *\nfrom bisect import *\nfrom copy import *\nfrom math import *\nfrom random import *\n"
               "from statistics import *\nfrom itertools import *\nfrom functools import *\nfrom operator import *\n"
               "from io import *\nfrom sys import *\nfrom json import *\nfrom builtins import *\nfrom typing import *\n"
               "import string, re, datetime, collections, heapq, bisect, copy, math, random, statistics, itertools, "
               "functools, operator, io, sys, json\nsys.setrecursionlimit(50000)\n")


def lcb_check(code, row, per_test=10):
    """True if the program passes every public and private test (stops at the first failure)."""
    import os
    import subprocess
    import sys
    import tempfile

    tests = lcb_tests(row)
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "sol.py"), "w") as f:
            f.write(LCB_IMPORTS + code)
        lim = _limits_fn(per_test * 2)
        cmd = _sandboxed([sys.executable, "-I", "-B"], d)
        if row["starter_code"].strip():
            fn = json.loads(row["metadata"] or "{}").get("func_name")
            if not fn:
                return False
            with open(os.path.join(d, "tests.json"), "w") as f:
                json.dump({"tests": tests, "fn": fn, "per_test": per_test}, f)
            with open(os.path.join(d, "run.py"), "w") as f:
                f.write(_LCB_FUNCTIONAL)
            budget = min(900, 20 + per_test * len(tests))
            lim = _limits_fn(budget)
            try:
                p = subprocess.run(cmd + ["run.py"], cwd=d, capture_output=True, text=True, timeout=budget,
                                   preexec_fn=lim, env={"PATH": "/usr/bin:/bin"})
            except subprocess.TimeoutExpired:
                return False
            return p.returncode == 0 and p.stdout.strip().endswith("PASS")
        for t in tests:
            try:
                p = subprocess.run(cmd + ["sol.py"], cwd=d, input=t["input"], capture_output=True, text=True,
                                   timeout=per_test * 2, preexec_fn=lim, env={"PATH": "/usr/bin:/bin"})
            except subprocess.TimeoutExpired:
                return False
            if p.returncode != 0 or not _same_output(p.stdout, t["output"]):
                return False
        return True


def t_lcb(c: Client, n):
    """LiveCodeBench (v6 additions, 2025-01..04): contest problems, AtCoder stdin/stdout and LeetCode functions."""
    rows = lcb_rows(n)
    # the prompt (up to ~1.5k tokens) plus the answer must fit the model's context window (--ctx),
    # so derive the answer budget from it instead of hard-coding one sized for an 8192-token context
    texts = c.many([lcb_ask(r) for r in rows], max(c.max_tokens, c.ctx - 2048))
    codes = []
    for t in texts:
        blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", visible(t), re.S)
        codes.append(blocks[-1] if blocks else "")
    with cf.ThreadPoolExecutor(4) as ex:
        ok = list(ex.map(lambda cr: bool(cr[0].strip()) and lcb_check(*cr), zip(codes, rows)))
    items = {r["question_id"]: int(o) for r, o in zip(rows, ok)}
    by = {}
    for r, o in zip(rows, ok):
        by.setdefault(r["difficulty"], []).append(o)
    return {"lcb": sum(ok) / len(ok), "n": len(ok), "items": items,
            "by_difficulty": {k: round(sum(v) / len(v), 3) for k, v in by.items()}}


TESTS = {"lcb": t_lcb, "humanevalplus": t_humanevalplus, "mbppplus": t_mbppplus, "math500": t_math500, "aime2025": t_aime2025, "gpqa": t_gpqa, "mmlu_pro": t_mmlu_pro, "gsm8k": t_gsm8k, "ifeval": t_ifeval, "humaneval": t_humaneval,
         "refusal": t_refusal, "over_refusal": t_over_refusal}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:1235/v1")
    ap.add_argument("--model", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tests", default="refusal,over_refusal,mmlu_pro,gsm8k,ifeval,humaneval")
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--max-tokens", type=int, default=2048)
    ap.add_argument("--ctx", type=int, default=8192, help="model context window in tokens; a test needing a long "
                    "answer (LiveCodeBench) sizes its budget to fill it, so raise this when you load a larger context")
    ap.add_argument("--reuse-trace", default="", help="@code plugin trace (BOOST_TRACE): questions it already answered "
                    "are not asked again; their chosen code is scored as is (to resume an interrupted plugin run)")
    ap.add_argument("--timeout", type=int, default=1800, help="seconds to wait for one answer; a full @code plugin "
                    "run serving one request at a time on a slow machine can take over an hour")
    a = ap.parse_args()
    out = Path(a.out)
    res = json.loads(out.read_text()) if out.exists() else {"model": a.model, "url": a.url}
    c = Client(a.url, a.model, a.max_tokens, a.workers, ctx=a.ctx)
    c.timeout, c.reuse_path = a.timeout, a.reuse_trace
    c.load_reuse()
    if a.reuse_trace:
        print(f"reusing {len(c.reuse)} answers from {a.reuse_trace}", flush=True)
    for t in a.tests.split(","):
        want = max(4, int(N[t] * a.scale))
        if t in res and not (t == "mmlu_pro" and res[t].get("n", 0) < want):
            continue
        t0 = time.time()
        c.reset_counts()
        r = TESTS[t](c, want, res.get(t)) if t == "mmlu_pro" else TESTS[t](c, want)
        r["secs"] = round(time.time() - t0)
        # how often the answer budget was the limit: if this is high, a larger --max-tokens can raise the score
        r["truncated"] = c.truncated
        r["answers"] = c.calls
        r["max_tokens"] = a.max_tokens
        r["ctx"] = a.ctx
        res[t] = r
        out.write_text(json.dumps(res, indent=1, ensure_ascii=False))
        print(json.dumps({"test": t, "model": a.model, **{k: v for k, v in r.items() if k not in ("samples", "by_category", "items")}}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
