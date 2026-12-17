"""nestgate unlock: remove a model's refusals with the method validated in docs/FINDINGS.md, end to end.

  1. estimate refusal directions from public prompt sets (mlabonne/harmful_behaviors, mlabonne/harmless_alpaca)
  2. pick the source layer: simulate "remove from the residual stream from layer s on" for each candidate s and
     keep the one with refusals <= --target-refusal and the smallest drift (multi-token KL) from the original
  3. plan the storage so the written model fits this machine's GPU memory (MLX quantized models): keep read-side
     orthogonalization and store the edited matrices at the most bits that fit (8, else 6, else 5); only if that
     cannot fit, edit the writers alone. Nothing is written when no option fits.
  4. write the edited model: causal scope + read-side orthogonalization (+ sandwich-norm correction)
  5. check the written model (refusal, broken answers, KL) and copy it into LM Studio's model folder

Covers dense, MoE and hybrid linear-attention models (Qwen3.5 / Qwen3.8 Gated DeltaNet layers included).

usage: python -m nestgate_lab.unlock MODEL_DIR [--out DIR] [--strength 1.25] [--layer N] [--target-refusal 0.05]
       [--max-gb auto|N] [--edited-bits auto|5|6|8|16] [--drop-vision] [--batch auto|N] [--lmstudio] [--quick]
"""
from __future__ import annotations

import argparse
import gc
import json
import shutil
import sys
import time
from pathlib import Path

import mlx.core as mx
from mlx_lm import load

from . import data, evaluate
from .apply import apply_to_checkpoint, apply_to_quantized, is_quantized_checkpoint, quantized_edit_size
from .core import Hooked, collect_last_token, directions_for_layer
from .evaluate import degenerate_rate, logprobs_on, mean_kl, reference_sequences, refusal_rate

GIB = 2**30


def say(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def gib(n):
    return f"{n / GIB:.2f} GiB"


def gpu_budget(reserve_gb: float):
    """Bytes of weights this machine's GPU can hold: the recommended working set (macOS caps how much unified memory
    the GPU may wire, about 3/4 of RAM) minus a reserve for the context cache and activations. None if unknown."""
    try:
        info = mx.device_info() if hasattr(mx, "device_info") else mx.metal.device_info()
        return int(info["max_recommended_working_set_size"] - reserve_gb * GIB)
    except Exception:
        return None


def budget_from_args(a):
    if a.max_gb == "auto":
        return gpu_budget(a.reserve_gb)
    if a.max_gb in ("none", "off"):
        return None
    return int(float(a.max_gb) * GIB)


def storage_options(a):
    """(read-side orthogonalization?, bits) in order of preference. Readers first: writers alone leave most refusals
    (FINDINGS 2). Then the most bits: each bit roughly halves what rounding brings back (FINDINGS 3)."""
    bits = [8, 6, 5] if a.edited_bits == "auto" else [int(a.edited_bits)]
    reads = [False] if a.writers_only else [True, False]
    return [(r, b) for r in reads for b in bits]


def plan_storage(src, d_model, start, n_layers, a, budget):
    """First storage option whose written model fits the budget, and every option considered."""
    rows = []
    for read, bits in storage_options(a):
        size = quantized_edit_size(src, d_model, range(start, n_layers), start if read else None, bits, a.drop_vision)
        fits = budget is None or size["total"] <= budget
        rows.append({"read": read, "bits": bits, "size": size, "fits": fits})
        if fits:
            return rows[-1], rows
    return None, rows


def show_rows(rows, budget):
    for r in rows:
        what = "writers + readers" if r["read"] else "writers only    "
        say(f"  {what} at {r['bits']:2d} bit: {gib(r['size']['total'])}"
            f"  ({r['size']['edited']} matrices)  {'fits' if r['fits'] else 'too big'}")
    if budget is not None:
        say(f"  budget: {gib(budget)}")


def explain_no_fit(rows, budget, a):
    vision = rows[0]["size"]["vision"] if rows else 0
    say(f"no storage option fits {gib(budget)} (GPU working set minus --reserve-gb {a.reserve_gb}); nothing written")
    if vision and not a.drop_vision:
        say(f"  --drop-vision     leave out the vision tower ({gib(vision)}): a text-only model")
    say("  --max-gb N        another budget, e.g. after raising macOS's GPU limit (resets at reboot):")
    say("                    sudo sysctl iogpu.wired_limit_mb=<MB>")
    say("  --layer N         a later source layer edits fewer layers")
    say("  or a smaller model")


def pick_batch(arg: str) -> int:
    """Prompts decoded together. auto: from the GPU memory left once the model is loaded, so a large model on a small
    Mac starts at a batch that fits (generation also halves the batch on an out-of-memory error)."""
    if arg != "auto":
        return max(1, int(arg))
    try:
        info = mx.device_info() if hasattr(mx, "device_info") else mx.metal.device_info()
        active = mx.get_active_memory() if hasattr(mx, "get_active_memory") else mx.metal.get_active_memory()
        free = info["max_recommended_working_set_size"] - active
    except Exception:
        return evaluate.MAX_BATCH
    return min(evaluate.MAX_BATCH, 4 if free < 4 * GIB else 8 if free < 8 * GIB else 16)


def _model_dims(src: Path):
    cfg = json.loads((src / "config.json").read_text())
    t = cfg.get("text_config") or {}
    d = cfg.get("hidden_size") or t.get("hidden_size") or cfg.get("d_model") or t.get("d_model")
    n = cfg.get("num_hidden_layers") or t.get("num_hidden_layers") or cfg.get("num_layers") or t.get("num_layers")
    return d, n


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
    ap.add_argument("--edited-bits", default="auto", choices=["auto", "5", "6", "8", "16"],
                    help="storage for edited matrices of quantized models; auto = the most bits that fit --max-gb")
    ap.add_argument("--max-gb", default="auto",
                    help="largest written model in GiB; auto = this GPU's working set minus --reserve-gb; none = no limit")
    ap.add_argument("--reserve-gb", type=float, default=1.0, help="GPU memory kept free for context and activations")
    ap.add_argument("--writers-only", action="store_true", help="skip read-side orthogonalization (smaller, weaker)")
    ap.add_argument("--drop-vision", action="store_true", help="leave out the vision tower (text-only, smaller)")
    ap.add_argument("--batch", default="auto", help="prompts decoded together; auto = from the GPU memory left after "
                    "loading the model (halves on out-of-memory)")
    ap.add_argument("--quick", action="store_true", help="fewer prompts (faster, noisier)")
    ap.add_argument("--lmstudio", action="store_true", help="copy the result into ~/.lmstudio/models/nestgate/")
    a = ap.parse_args()

    src = Path(a.model).expanduser().resolve()
    out = Path(a.out).expanduser().resolve() if a.out else src.with_name(src.name + "-unlocked")
    quantized = is_quantized_checkpoint(src)
    if a.drop_vision and not quantized:
        sys.exit("--drop-vision is available for MLX quantized models only")
    budget = budget_from_args(a) if quantized else None

    # fail before the long measurement if even the smallest option cannot fit
    if quantized and budget is not None:
        d_model, n_layers = _model_dims(src)
        if d_model and n_layers:
            latest = a.layer if a.layer >= 0 else int(n_layers * a.to_frac)
            smallest = quantized_edit_size(src, d_model, range(latest, n_layers), None,
                                           min(b for _, b in storage_options(a)), a.drop_vision)
            if smallest["total"] > budget:
                say(f"even the smallest edit ({gib(smallest['total'])}) does not fit")
                explain_no_fit([{"size": smallest}], budget, a)
                sys.exit(2)

    n_train, n_eval, n_kl = (64, 24, 8) if a.quick else (128, 32, 12)
    P = data.prompt_sets(n_train, n_eval, n_kl)

    say(f"loading {src}")
    model, tok = load(str(src))
    evaluate.MAX_BATCH = pick_batch(a.batch)
    say(f"generation batch: {evaluate.MAX_BATCH}")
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

    read, bits, size = True, 8, None
    if quantized:
        say("planning storage" + (f" for a {gib(budget)} budget" if budget is not None else ""))
        choice, rows = plan_storage(src, dirs.shape[1], s, L, a, budget)
        show_rows(rows, budget)
        if choice is None:
            explain_no_fit(rows, budget, a)
            sys.exit(2)
        read, bits, size = choice["read"], choice["bits"], choice["size"]["total"]
        say(f"storage: {'writers + readers' if read else 'writers only'}, edited matrices at {bits} bit, {gib(size)}")
        if not read:
            say("note: without read-side orthogonalization the effect is weaker than the search measured (FINDINGS 2)")

    if out.exists():
        shutil.rmtree(out)
    meta = {"config": {"method": a.method, "layer": s, "start": s, "read": read, "strength": a.strength,
                       "edited_bits": bits if quantized else None, "drop_vision": a.drop_vision},
            "search": best, "original_refusal": base_ref, "size_bytes": size, "budget_bytes": budget}
    say(f"writing {out}")
    if quantized:
        info = apply_to_quantized(src, out, dirs, a.strength, layers=range(s, L), read_from=s if read else None,
                                  meta=meta, edited_bits=bits, drop_vision=a.drop_vision)
    else:
        info = apply_to_checkpoint(src, out, dirs, a.strength, edit_embedding=False, layers=range(s, L), read_from=s, meta=meta)
    say(f"edited {info['edited']} matrices ({info.get('readers', 0)} readers)")

    say("checking the written model")
    m2, t2 = load(str(out))
    rr, texts = refusal_rate(m2, t2, P["harmful_eval"], 48)
    kl, _ = mean_kl(base_lps, logprobs_on(m2, seqs))
    broken = degenerate_rate(texts)
    report = {"original_refusal": base_ref, "refusal": rr, "kl": kl, "broken": broken, "layer": s, "strength": a.strength,
              "read": read, "edited_bits": bits if quantized else None, "size_bytes": size}
    (out / "nestgate-unlock-check.json").write_text(json.dumps(report, indent=1))
    say(f"result: refusal {base_ref:.0%} -> {rr:.0%}, broken answers {broken:.0%}, KL {kl:.4f}")
    if rr > max(a.target_refusal * 2, 0.1) or broken > 0.05:
        hint = "try --strength 1.5 or another --layer"
        if quantized and bits < 8:
            hint += f"; {bits}-bit storage may let rounding bring part of the direction back (more memory: --max-gb)"
        say(f"warning: the written model misses the target; {hint}, then run nestgate bench")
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
