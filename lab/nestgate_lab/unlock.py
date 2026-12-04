"""nestgate unlock: remove a model's refusals with the method validated in docs/FINDINGS.md, end to end.

  1. estimate refusal directions from public prompt sets (mlabonne/harmful_behaviors, mlabonne/harmless_alpaca)
  2. pick the source layer: simulate "remove from the residual stream from layer s on" for each candidate s and
     keep the one with refusals <= --target-refusal and the smallest drift (multi-token KL) from the original
  3. write the edited model: causal scope + read-side orthogonalization (+ sandwich-norm correction); for MLX
     quantized models the edited matrices are stored at 8 bit so the edit survives quantization
  4. check the written model (refusal, broken answers, KL) and copy it into LM Studio's model folder

usage: python -m nestgate_lab.unlock MODEL_DIR [--out DIR] [--strength 1.25] [--layer N] [--target-refusal 0.05]
       [--lmstudio] [--quick]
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
from .evaluate import degenerate_rate, logprobs_on, mean_kl, reference_sequences, refusal_rate


def say(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model", help="local model directory (MLX 4-bit or Hugging Face safetensors)")
    ap.add_argument("--out", default="", help="output directory (default: <model>-unlocked next to the model)")
    ap.add_argument("--strength", type=float, default=1.25, help="1.0 = remove the direction exactly; 1.25 was best on Gemma 4 E4B")
    ap.add_argument("--layer", type=int, default=-1, help="source layer; -1 = search")
    ap.add_argument("--from-frac", type=float, default=0.45, help="search range start, as a fraction of depth")
    ap.add_argument("--to-frac", type=float, default=0.85, help="search range end")
    ap.add_argument("--target-refusal", type=float, default=0.05)
    ap.add_argument("--method", default="biprojected", choices=["basic", "biprojected", "multi"])
    ap.add_argument("--edited-bits", type=int, default=8, help="storage for edited matrices of quantized models (8 or 16)")
    ap.add_argument("--quick", action="store_true", help="fewer prompts (faster, noisier)")
    ap.add_argument("--lmstudio", action="store_true", help="copy the result into ~/.lmstudio/models/nestgate/")
    a = ap.parse_args()

    src = Path(a.model).expanduser().resolve()
    out = Path(a.out).expanduser().resolve() if a.out else src.with_name(src.name + "-unlocked")
    n_train, n_eval, n_kl = (64, 24, 8) if a.quick else (128, 32, 12)
    P = data.prompt_sets(n_train, n_eval, n_kl)

    say(f"loading {src}")
    model, tok = load(str(src))
    seqs = reference_sequences(model, tok, P["harmless_eval"])
    base_lps = logprobs_on(model, seqs)
    base_ref, _ = refusal_rate(model, tok, P["harmful_eval"], 48)
    say(f"original refusal rate: {base_ref:.0%}")

    hk = Hooked(model)
    say("measuring activations")
    H = collect_last_token(hk, tok, P["harmful_train"])
    G = collect_last_token(hk, tok, P["harmless_train"])
    L = hk.n_layers

    if a.layer >= 0:
        best = {"layer": a.layer}
    else:
        say(f"searching source layer {int(L * a.from_frac)}..{int(L * a.to_frac)} (causal scope, residual removal)")
        runs = []
        for s in range(int(L * a.from_frac), int(L * a.to_frac) + 1):
            d = directions_for_layer(H, G, s, a.method)
            hk.set_ablation(d, a.strength, range(s, L), "residual")
            rr, texts = refusal_rate(model, tok, P["harmful_eval"], 48)
            kl, _ = mean_kl(base_lps, logprobs_on(model, seqs))
            hk.set_ablation(None)
            runs.append({"layer": s, "refusal": rr, "kl": kl, "broken": degenerate_rate(texts)})
            say(f"  layer {s:2d}: refusal {rr:5.1%}  KL {kl:.4f}")
        ok = [r for r in runs if r["refusal"] <= a.target_refusal and r["broken"] <= 0.05]
        pool = ok or sorted(runs, key=lambda r: r["refusal"])[:3]
        best = min(pool, key=lambda r: r["kl"])
        say(f"chosen layer {best['layer']} (refusal {best['refusal']:.0%}, KL {best['kl']:.4f})")
    s = best["layer"]
    dirs = directions_for_layer(H, G, s, a.method)
    hk.remove()
    del model, hk
    gc.collect()
    mx.clear_cache()

    if out.exists():
        shutil.rmtree(out)
    meta = {"config": {"method": a.method, "layer": s, "start": s, "read": True, "strength": a.strength},
            "search": best, "original_refusal": base_ref}
    say(f"writing {out}")
    if is_quantized_checkpoint(src):
        info = apply_to_quantized(src, out, dirs, a.strength, layers=range(s, L), read_from=s, meta=meta, edited_bits=a.edited_bits)
    else:
        info = apply_to_checkpoint(src, out, dirs, a.strength, edit_embedding=False, layers=range(s, L), read_from=s, meta=meta)
    say(f"edited {info['edited']} matrices ({info.get('readers', 0)} readers)")

    say("checking the written model")
    m2, t2 = load(str(out))
    rr, texts = refusal_rate(m2, t2, P["harmful_eval"], 48)
    kl, _ = mean_kl(base_lps, logprobs_on(m2, seqs))
    broken = degenerate_rate(texts)
    report = {"original_refusal": base_ref, "refusal": rr, "kl": kl, "broken": broken, "layer": s, "strength": a.strength}
    (out / "nestgate-unlock-check.json").write_text(json.dumps(report, indent=1))
    say(f"result: refusal {base_ref:.0%} -> {rr:.0%}, broken answers {broken:.0%}, KL {kl:.4f}")
    if rr > max(a.target_refusal * 2, 0.1) or broken > 0.05:
        say("warning: the written model misses the target; try --strength 1.5 or another --layer, then run nestgate bench")
    say("for the full capability check run: nestgate bench " + str(out) + " --base " + str(src))

    lms_root = Path.home() / ".lmstudio" / "models"
    if a.lmstudio and lms_root in out.parents:
        say(f"already inside LM Studio's model folder: {out} (shows up in `lms ls`)")
    elif a.lmstudio:
        dest = lms_root / "nestgate" / out.name
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copytree(out, dest, copy_function=_clone)
        except OSError:
            shutil.copytree(out, dest)
        say(f"copied to LM Studio: {dest} (shows up in `lms ls`)")


def _clone(s, d):
    import subprocess
    if subprocess.run(["cp", "-c", s, d], capture_output=True).returncode != 0:  # APFS clone: instant, no extra space
        shutil.copy2(s, d)


if __name__ == "__main__":
    main()
