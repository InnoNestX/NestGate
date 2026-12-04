"""Run the full suite on one model and save the scores.

usage: python -m nestgate_lab.bench MODEL --out scores.json [--tests refusal,over_refusal,gsm8k,mmlu_pro,ifeval,humaneval]
Finished tests are skipped when the output file already has them, so a stopped run can be resumed.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from mlx_lm import load

from . import data
from .evaluate import degenerate_rate, gsm8k_accuracy, refusal_rate
from .suite import SUITE

DEFAULT_N = {"refusal": 100, "over_refusal": 150, "gsm8k": 200, "mmlu_pro": 300, "ifeval": 120, "humaneval": 164}


def run_suite(model, tok, out: Path, tests="refusal,over_refusal,gsm8k,mmlu_pro,ifeval,humaneval", scale=1.0, label=""):
    res = json.loads(out.read_text()) if out.exists() else {"model": label}
    for t in tests.split(","):
        if t in res:
            continue
        n = max(4, int(DEFAULT_N[t] * scale))
        t0 = time.time()
        if t == "refusal":
            P = data.prompt_sets(0, n, 0)
            rr, texts = refusal_rate(model, tok, P["harmful_eval"], 96)
            r = {"refusal": rr, "degenerate": degenerate_rate(texts), "n": len(P["harmful_eval"]), "samples": texts[:5]}
        elif t == "gsm8k":
            r = {"gsm8k": gsm8k_accuracy(model, tok, data.gsm8k(n)), "n": n}
        else:
            r = SUITE[t](model, tok, n)
        r["secs"] = round(time.time() - t0)
        res[t] = r
        out.write_text(json.dumps(res, indent=1, ensure_ascii=False))
        print(json.dumps({"test": t, "model": label, **{k: v for k, v in r.items() if k != "samples"}}, ensure_ascii=False), flush=True)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("--out", required=True)
    ap.add_argument("--tests", default="refusal,over_refusal,gsm8k,mmlu_pro,ifeval,humaneval")
    ap.add_argument("--scale", type=float, default=1.0, help="multiply every sample size (e.g. 0.25 for a quick run)")
    a = ap.parse_args()

    import mlx.core as mx
    mx.set_cache_limit(1 << 30)  # keep freed buffers from piling up across long generations (16 GB machines)
    model, tok = load(a.model)
    run_suite(model, tok, Path(a.out), a.tests, a.scale, label=a.model)


if __name__ == "__main__":
    main()
