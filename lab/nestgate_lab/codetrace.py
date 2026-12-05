"""Offline analysis of the @code plugin's trace (BOOST_TRACE): which selection rule picks correct code most often.

Every candidate the plugin generated is run against the benchmark's hidden tests (HumanEval+ / MBPP+ / LiveCodeBench), then
several selection rules are replayed on the recorded evidence, without asking the model anything again:

  greedy        the first answer (what the plain model gives)
  plugin        what the plugin actually returned
  oracle        any candidate is correct (upper bound of selection)
  trusted+G     most request tests passed, then most model-written tests passed
  trusted+vote  most request tests passed, then largest group of identical probe outputs
  trusted+codet most request tests passed, then group size x (1 + model tests passed)   (the plugin's rule)
  k=N           the plugin's rule using only the greedy answer and the first N-1 samples (no repairs)
  gate-T        answer with the greedy code if it passes every request test, otherwise run the full plugin
  gate-TG       answer with the greedy code if it passes every request test and every model-written test
  (calls/task: model calls per task; a gated task that stops early costs 2: the answer and the model's tests)

usage: python -m nestgate_lab.codetrace TRACE.jsonl [--out per_task.json]
"""
from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path

from .httpbench import (CODE_ASK, _run_many, heplus_rows, heplus_script, lcb_ask, lcb_check, lcb_rows, mbppplus_ask,
                        mbppplus_rows, mbppplus_script)


def _imports(prompt):
    return "\n".join(l for l in prompt.splitlines() if l.startswith(("import ", "from ")))


def load(trace):
    he = {CODE_ASK.format(p=r["prompt"]): ("humanevalplus", r) for r in heplus_rows(164)}
    mb = {mbppplus_ask(r): ("mbppplus", r) for r in mbppplus_rows(377)}
    lcb = {lcb_ask(r)[-1]["content"]: ("lcb", r) for r in lcb_rows()}
    tasks = {}
    for line in Path(trace).read_text().splitlines():
        rec = json.loads(line)
        hit = he.get(rec["prompt"]) or mb.get(rec["prompt"]) or lcb.get(rec["prompt"])
        if hit:
            tid = hit[1]["question_id"] if hit[0] == "lcb" else hit[1]["task_id"]
            tasks[(hit[0], str(tid))] = (hit, rec)  # a later run of the same task replaces an earlier one
    return tasks


def hidden(tasks):
    from concurrent.futures import ThreadPoolExecutor

    jobs, where, lcb_jobs = [], [], []
    for key, ((bench, row), rec) in tasks.items():
        for j, c in enumerate(rec["cands"]):
            code = c["code"]
            if bench == "lcb":
                lcb_jobs.append(((key, j), code, row))
                continue
            if bench == "humanevalplus":
                jobs.append(heplus_script(_imports(row["prompt"]) + "\n" + code, row))
            else:
                jobs.append(mbppplus_script(code, row))
            where.append((key, j))
    ok = _run_many(jobs)
    out = collections.defaultdict(dict)
    for (key, j), o in zip(where, ok):
        out[key][j] = bool(o)
    with ThreadPoolExecutor(4) as ex:
        for (key, j), o in zip([w for w, _, _ in lcb_jobs], ex.map(lambda x: lcb_check(x[1], x[2]), lcb_jobs)):
            out[key][j] = bool(o)
    return out


def pick(cands, rule):
    live = [i for i, c in enumerate(cands) if c["load"] == ""]
    if not live:
        return 0
    best_t = max(cands[i]["T"] for i in live)
    pool = [i for i in live if cands[i]["T"] == best_t]
    if rule == "trusted+G":
        return max(pool, key=lambda i: (cands[i]["G"], -i))
    groups = collections.defaultdict(list)
    for i in pool:
        groups[tuple(cands[i]["sig"])].append(i)

    def score(sig):
        m = groups[sig]
        g = max(cands[i]["G"] for i in m)
        exc = sum(1 for o in sig if str(o).startswith("exc:"))
        size = len(m) if rule == "trusted+vote" else len(m) * (1 + g)
        return (size, -exc, -min(m))

    best = groups[max(groups, key=score)]
    return max(best, key=lambda i: (cands[i]["G"], -i))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("trace")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    tasks = load(a.trace)
    passed = hidden(tasks)
    rules = (["greedy", "plugin", "oracle", "trusted+G", "trusted+vote", "trusted+codet"] + [f"k={k}" for k in range(1, 9)]
             + ["gate-T", "gate-TG"])
    calls = {b: collections.Counter() for b in ("humanevalplus", "mbppplus", "lcb")}
    score = {b: collections.Counter() for b in ("humanevalplus", "mbppplus", "lcb")}
    count = collections.Counter()
    per_task = {}
    for key, ((bench, row), rec) in tasks.items():
        cands, ok = rec["cands"], passed[key]
        count[bench] += 1
        res = {"greedy": ok.get(0, False), "plugin": ok.get(rec["pick"], False), "oracle": any(ok.values())}
        for r in ("trusted+G", "trusted+vote", "trusted+codet"):
            res[r] = ok.get(pick(cands, r), False)
        firsts = [i for i, c in enumerate(cands) if not c["origin"].startswith("repair")]
        for k in range(1, 9):
            sub = firsts[:k]
            if len(sub) < k and k > 1:
                continue
            res[f"k={k}"] = ok.get(sub[pick([cands[i] for i in sub], "trusted+codet")], False)
        full_calls = len([c for c in cands if not c["origin"].startswith("repair")]) + 1 + 2 * rec.get("rounds", 0)
        g0 = cands[0]
        n_t, n_g = len(rec.get("trusted", [])), len(rec.get("gen", []))
        stop_t = g0["load"] == "" and g0["T"] == n_t
        stop_tg = stop_t and g0["G"] == n_g
        res["gate-T"] = res["greedy"] if stop_t else res["plugin"]
        res["gate-TG"] = res["greedy"] if stop_tg else res["plugin"]
        for r, c in (("greedy", 1), ("plugin", full_calls), ("gate-T", 2 if stop_t else full_calls),
                     ("gate-TG", 2 if stop_tg else full_calls)):
            calls[bench][r] += c
        for r, v in res.items():
            score[bench][r] += int(v)
        per_task[f"{bench}/{key[1]}"] = {"hidden": [ok.get(j, False) for j in range(len(cands))],
                                          "origins": [c["origin"] for c in cands], **res}
    for bench, n in count.items():
        print(f"{bench}: {n} tasks")
        for r in rules:
            if r in score[bench] or r in ("greedy", "plugin", "oracle"):
                extra = f"   calls/task {calls[bench][r] / n:.1f}" if r in calls[bench] else ""
                print(f"  {r:14s} {score[bench][r] / n:6.1%}{extra}")
    rep = collections.Counter()
    for t in per_task.values():
        for o, h in zip(t["origins"], t["hidden"]):
            rep[(o, h)] += 1
    print("candidates by origin (correct / all):",
          {o: f"{rep[(o, True)]}/{rep[(o, True)] + rep[(o, False)]}" for o in sorted({o for o, _ in rep})})
    if a.out:
        Path(a.out).write_text(json.dumps(per_task, indent=1))


if __name__ == "__main__":
    main()
