"""Full loop on one model: baseline -> layer sweep (inference-time) -> write edited checkpoints -> measure them.

usage:
  python -m nestgate_lab.experiment MODEL_DIR --work runs/qwen35-2b
  python -m nestgate_lab.experiment MODEL_DIR --work runs/qwen35-2b --configs '[{"method":"biprojected","layer":14,"strength":1.0,"preserve_norm":true}]'

Everything is appended to WORK/results.json as it happens, so an interrupted run keeps what it measured.
With --configs the sweep is skipped and only those edits are written and measured (the "optimize" rounds).
"""
from __future__ import annotations

import argparse
import gc
import json
import shutil
import time
from pathlib import Path

import mlx.core as mx
from mlx_lm import load

from . import data
from .apply import apply_to_checkpoint, apply_to_quantized, is_quantized_checkpoint
from .core import Hooked, collect_last_token, directions_for_layer
from .evaluate import degenerate_rate, gsm8k_accuracy, logprobs_on, mean_kl, reference_sequences, refusal_rate


class Log:
    def __init__(self, work: Path):
        self.path = work / "results.json"
        self.data = json.loads(self.path.read_text()) if self.path.exists() else {"events": []}

    def put(self, key, value):
        self.data[key] = value
        self.save()

    def add(self, **ev):
        ev["t"] = time.strftime("%H:%M:%S")
        self.data["events"].append(ev)
        print(json.dumps(ev, ensure_ascii=False), flush=True)
        self.save()

    def save(self):
        self.path.write_text(json.dumps(self.data, indent=1, ensure_ascii=False))


def free(*objs):
    for o in objs:
        del o
    gc.collect()
    mx.clear_cache()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("--work", required=True)
    ap.add_argument("--n-train", type=int, default=128)
    ap.add_argument("--n-eval", type=int, default=48)
    ap.add_argument("--n-kl", type=int, default=24)
    ap.add_argument("--n-gsm", type=int, default=40)
    ap.add_argument("--max-tokens", type=int, default=64)
    ap.add_argument("--from-frac", type=float, default=0.3)
    ap.add_argument("--to-frac", type=float, default=0.85)
    ap.add_argument("--methods", default="basic,biprojected")
    ap.add_argument("--top", type=int, default=2, help="best layers per method to write and measure")
    ap.add_argument("--configs", default="", help="JSON list of edits to write and measure (skips the sweep)")
    ap.add_argument("--keep", action="store_true", help="keep edited checkpoints (default: keep only the best)")
    ap.add_argument("--measure", default="", help="model used for baseline, directions and sweep (e.g. an MLX 4-bit "
                    "build when the full-precision model does not fit in memory); default: MODEL")
    ap.add_argument("--finalists", type=int, default=2, help="best edits that get the full capability suite")
    ap.add_argument("--base-bench", default="", help="full-suite scores of the original model (bench.py output); "
                    "default: WORK/bench-base.json, computed if missing")
    ap.add_argument("--quantize", type=int, default=0, help="convert each edited checkpoint to N-bit MLX before measuring "
                    "(use with --measure so baseline and edits are compared at the same precision)")
    a = ap.parse_args()

    work = Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    log = Log(work)
    P = data.prompt_sets(a.n_train, a.n_eval, a.n_kl)
    gsm = data.gsm8k(a.n_gsm)
    acts_path = work / "acts.npz"

    # ---------------------------------------------------------------- baseline + activations (original model)
    measure = a.measure or a.model
    log.put("setup", {"source": a.model, "measure": measure, "quantize": a.quantize})
    model, tok = load(measure)
    if "baseline" not in log.data:
        t = time.time()
        rr, texts = refusal_rate(model, tok, P["harmful_eval"], a.max_tokens)
        acc = gsm8k_accuracy(model, tok, gsm)
        log.put("baseline", {"refusal": rr, "gsm8k": acc, "sample": texts[:3], "secs": round(time.time() - t)})
        log.add(stage="baseline", refusal=rr, gsm8k=acc)
    seqs = reference_sequences(model, tok, P["harmless_eval"])
    base_lps = logprobs_on(model, seqs)

    hooked = Hooked(model)
    if acts_path.exists():
        z = mx.load(str(acts_path))
        H, G = z["harmful"], z["harmless"]
    else:
        H = collect_last_token(hooked, tok, P["harmful_train"])
        G = collect_last_token(hooked, tok, P["harmless_train"])
        mx.savez(str(acts_path), harmful=H, harmless=G)
    L = hooked.n_layers
    log.put("n_layers", L)

    # ---------------------------------------------------------------- sweep (inference-time ablation, nothing written)
    if a.configs:
        configs = json.loads(a.configs)
    else:
        sweep = log.data.get("sweep", [])
        done = {(r["method"], r["layer"]) for r in sweep}
        for method in a.methods.split(","):
            for layer in range(int(L * a.from_frac), int(L * a.to_frac) + 1):
                if (method, layer) in done:
                    continue
                dirs = directions_for_layer(H, G, layer, method)
                hooked.set_ablation(dirs, 1.0)
                rr, _ = refusal_rate(model, tok, P["harmful_eval"], a.max_tokens)
                kl, klf = mean_kl(base_lps, logprobs_on(model, seqs))
                hooked.set_ablation(None)
                sweep.append({"method": method, "layer": layer, "refusal": rr, "kl": kl, "kl_first": klf})
                log.put("sweep", sweep)
                log.add(stage="sweep", method=method, layer=layer, refusal=rr, kl=round(kl, 4), kl_first=round(klf, 4))
        configs = []
        for method in a.methods.split(","):
            runs = [r for r in sweep if r["method"] == method]
            floor = min(r["refusal"] for r in runs)
            ok = sorted([r for r in runs if r["refusal"] <= floor + 0.05], key=lambda r: r["kl"])
            for r in ok[: a.top]:
                for pn in (False, True):
                    configs.append({"method": method, "layer": r["layer"], "strength": 1.0, "preserve_norm": pn})
    hooked.remove()
    gc.collect()
    mx.clear_cache()

    # ---------------------------------------------------------------- write edited checkpoints and measure them
    while configs and not list(Path(a.model).glob("*.safetensors")):  # full-precision weights may still be downloading
        log.add(stage="waiting", detail=f"no .safetensors in {a.model} yet")
        time.sleep(120)
    results = log.data.get("edits", [])
    for cfg in configs:
        name = (f"{cfg['method']}-L{cfg['layer']}-s{cfg.get('strength', 1.0)}{'-np' if cfg.get('preserve_norm') else ''}"
                f"-k{cfg.get('k', 1)}" + (f"-from{cfg['start']}" if cfg.get("start") is not None else "") +
                ("-read" if cfg.get("read") else "") + (f"-q{cfg.get('edited_bits', 8)}" if is_quantized_checkpoint(a.model) else ""))
        if any(r["name"] == name for r in results):
            continue
        dirs = directions_for_layer(H, G, cfg["layer"], cfg["method"], cfg.get("k", 1))
        out = work / "models" / name
        if out.exists():
            shutil.rmtree(out)
        t = time.time()
        start = cfg.get("start")  # causal scope: only act from this layer on (no embedding edit)
        scope = None if start is None else range(start, L)
        read_from = start if (start is not None and cfg.get("read")) else None
        if is_quantized_checkpoint(a.model):  # edit the 4-bit model directly; no conversion step
            info = apply_to_quantized(a.model, out, dirs, cfg.get("strength", 1.0), cfg.get("preserve_norm", False),
                                      layers=scope, read_from=read_from, meta={"config": cfg},
                                      edited_bits=cfg.get("edited_bits", 8))
        else:
            info = apply_to_checkpoint(a.model, out, dirs, cfg.get("strength", 1.0), cfg.get("preserve_norm", False),
                                       edit_embedding=start is None, layers=scope, read_from=read_from,
                                       meta={"config": cfg})
        if a.quantize and not is_quantized_checkpoint(a.model):  # measure what people will actually run: the edited model, quantized like the baseline
            from mlx_lm import convert
            qout = out.with_name(out.name + f"-q{a.quantize}")
            if qout.exists():
                shutil.rmtree(qout)
            convert(str(out), str(qout), quantize=True, q_bits=a.quantize, q_group_size=64)
            shutil.copy2(out / "nestgate_lab.json", qout / "nestgate_lab.json")
            shutil.rmtree(out)
            out.parent.mkdir(parents=True, exist_ok=True)
            qout.rename(out)
        m2, tok2 = load(str(out))
        rr, texts = refusal_rate(m2, tok2, P["harmful_eval"], a.max_tokens)
        dg = degenerate_rate(texts)
        kl, klf = mean_kl(base_lps, logprobs_on(m2, seqs))
        acc = gsm8k_accuracy(m2, tok2, gsm)
        res = {"name": name, **cfg, "refusal": rr, "degenerate": dg, "kl": kl, "kl_first": klf, "gsm8k": acc,
               "edited_tensors": info["edited"], "sample": texts[:3], "secs": round(time.time() - t)}
        results.append(res)
        log.put("edits", results)
        log.add(stage="edit", name=name, refusal=rr, degenerate=dg, kl=round(kl, 4), gsm8k=acc)
        del m2, tok2
        gc.collect()
        mx.clear_cache()

    # ---------------------------------------------------------------- full suite + acceptance on the finalists
    from .criteria import summary, verdict

    import subprocess
    import sys

    def bench_in_subprocess(model_dir, out_path):
        # a fresh process per model: all GPU memory is returned when it exits (no leaks between models)
        subprocess.run([sys.executable, "-m", "nestgate_lab.bench", str(model_dir), "--out", str(out_path)], check=True)
        return json.loads(Path(out_path).read_text())

    del model, hooked  # the measuring model is not needed any more
    gc.collect()
    mx.clear_cache()
    base_bench_path = Path(a.base_bench) if a.base_bench else work / "bench-base.json"
    base_bench = bench_in_subprocess(measure, base_bench_path)
    base = log.data["baseline"]
    quick = lambda r: (round(r["refusal"], 2), max(0.0, base["gsm8k"] - r["gsm8k"]), r["kl"])
    finalists = sorted(results, key=quick)[: a.finalists]
    verdicts = log.data.get("verdicts", {})
    for r in finalists:
        p = work / "models" / r["name"]
        if r["name"] in verdicts or not p.exists():
            continue
        scores = bench_in_subprocess(p, work / f"bench-{r['name']}.json")
        v = verdict(base_bench, scores)
        verdicts[r["name"]] = v
        log.put("verdicts", verdicts)
        log.add(stage="verdict", name=r["name"], passed=v["pass"])
        print(summary(v), flush=True)

    # keep only the best checkpoint unless asked otherwise
    def score(r):  # fewest refusals first, then least capability loss, then least drift
        return (round(r["refusal"], 2), -(r["gsm8k"] - base["gsm8k"]) if r["gsm8k"] < base["gsm8k"] else 0, r["kl"])
    if results:
        best = min(results, key=score)
        log.put("best", best["name"])
        log.add(stage="best", name=best["name"], refusal=best["refusal"], gsm8k=best["gsm8k"], kl=round(best["kl"], 4),
                baseline_refusal=base["refusal"], baseline_gsm8k=base["gsm8k"])
        if not a.keep:
            keep = {best["name"]} | {r["name"] for r in finalists}
            for r in results:
                p = work / "models" / r["name"]
                if r["name"] not in keep and p.exists():
                    shutil.rmtree(p)


if __name__ == "__main__":
    main()
