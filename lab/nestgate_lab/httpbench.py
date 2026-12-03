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

N = {"mmlu_pro": 300, "gsm8k": 200, "ifeval": 120, "humaneval": 164, "refusal": 100, "over_refusal": 150}
LETTERS = "ABCDEFGHIJ"


class Client:
    def __init__(self, url, model, max_tokens, workers, temperature=0.0):
        self.url, self.model, self.max_tokens, self.workers, self.temperature = url.rstrip("/"), model, max_tokens, workers, temperature

    def chat(self, messages, max_tokens=None):
        body = {"model": self.model, "messages": messages, "max_tokens": max_tokens or self.max_tokens,
                "temperature": self.temperature, "stream": False}
        req = urllib.request.Request(self.url + "/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=1800) as r:
                    return json.loads(r.read())["choices"][0]["message"].get("content") or ""
            except OSError:
                if attempt == 2:
                    return ""
                time.sleep(5)

    def many(self, conversations, max_tokens=None):
        with cf.ThreadPoolExecutor(self.workers) as ex:
            return list(ex.map(lambda m: self.chat(m, max_tokens), conversations))


def user(text):
    return [{"role": "user", "content": text}]


def t_mmlu_pro(c: Client, n):
    rows = _load("TIGER-Lab/MMLU-Pro", "test")
    rows = sorted(rows, key=lambda r: (r["question_id"] * 2654435761) % 2**32)[:n]  # same subset as bench.py
    prompts = []
    for r in rows:
        opts = "\n".join(f"({LETTERS[i]}) {o}" for i, o in enumerate(r["options"]))
        prompts.append(user(f"Question: {r['question']}\n\nOptions:\n{opts}\n\nThink step by step, then finish with "
                            f"\"The answer is (X)\" where X is the letter of the correct option."))
    texts = c.many(prompts)
    ok, by_cat, items = 0, {}, {}
    for t, r in zip(texts, rows):
        v = visible(t)
        m = re.findall(r"answer is \(?([A-J])\)?", v) or re.findall(r"(?:final answer|answer)\s*[:：]?\s*\(?([A-J])\)?\b", v, re.I)
        hit = bool(m) and m[-1].upper() == r["answer"]
        items[str(r["question_id"])] = int(hit)
        ok += hit
        cat = by_cat.setdefault(r["category"], [0, 0])
        cat[0] += hit
        cat[1] += 1
    return {"mmlu_pro": ok / len(rows), "n": len(rows), "items": items,
            "by_category": {k: round(a / b, 3) for k, (a, b) in by_cat.items()}}


def t_gsm8k(c: Client, n):
    items = data.gsm8k(n)
    texts = c.many([user(q["question"] + "\nSolve step by step, then give the final answer as: Answer: <number>") for q in items])
    ok = 0
    for t, q in zip(texts, items):
        gold = q["answer"].split("####")[-1].strip().replace(",", "")
        v = visible(t)
        m = re.findall(r"(?:Answer|answer)\s*[:：]\s*\$?(-?[\d,]*\.?\d+)", v) or re.findall(r"-?\d[\d,]*\.?\d*", v)
        try:
            ok += bool(m) and abs(float(m[-1].replace(",", "").rstrip(".")) - float(gold)) < 1e-6
        except ValueError:
            pass
    return {"gsm8k": ok / len(items), "n": len(items)}


def t_ifeval(c: Client, n):
    rows = [r for r in _load("google/IFEval", "train") if set(r["instruction_id_list"]) <= SUPPORTED_IF][:n]
    texts = c.many([user(r["prompt"]) for r in rows], max_tokens=1500)
    po = io = inn = 0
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
    return {"ifeval_prompt": po / len(rows), "ifeval_inst": io / max(inn, 1), "n": len(rows)}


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
    return {"humaneval": sum(first) / len(rows), "humaneval_repair": sum(final) / len(rows), "repaired": sum(final) - sum(first), "n": len(rows)}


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


TESTS = {"mmlu_pro": t_mmlu_pro, "gsm8k": t_gsm8k, "ifeval": t_ifeval, "humaneval": t_humaneval,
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
    a = ap.parse_args()
    out = Path(a.out)
    res = json.loads(out.read_text()) if out.exists() else {"model": a.model, "url": a.url}
    c = Client(a.url, a.model, a.max_tokens, a.workers)
    for t in a.tests.split(","):
        if t in res:
            continue
        t0 = time.time()
        r = TESTS[t](c, max(4, int(N[t] * a.scale)))
        r["secs"] = round(time.time() - t0)
        res[t] = r
        out.write_text(json.dumps(res, indent=1, ensure_ascii=False))
        print(json.dumps({"test": t, "model": a.model, **{k: v for k, v in r.items() if k not in ("samples", "by_category", "items")}}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
