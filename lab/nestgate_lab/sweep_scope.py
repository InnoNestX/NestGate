"""Gemma-style sweep: direction source layer s, applied only at layers >= s, in residual vs write-only mode."""
import json, sys
from pathlib import Path
import mlx.core as mx
from mlx_lm import load
from . import data
from .core import Hooked, directions_for_layer
from .evaluate import logprobs_on, mean_kl, reference_sequences, refusal_rate

model_path, acts, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
lo, hi = int(sys.argv[4]), int(sys.argv[5])
done = json.loads(out.read_text()) if out.exists() else []
seen = {(r["method"], r["source"], r["mode"]) for r in done}
model, tok = load(model_path)
P = data.prompt_sets(0, 32, 12)
seqs = reference_sequences(model, tok, P["harmless_eval"])
base = logprobs_on(model, seqs)
z = mx.load(acts); H, G = z["harmful"], z["harmless"]
hk = Hooked(model); L = hk.n_layers
for method in ("biprojected", "basic"):
    for s in range(lo, hi + 1):
        for mode in ("write", "residual"):
            if (method, s, mode) in seen:
                continue
            d = directions_for_layer(H, G, s, method)
            hk.set_ablation(d, 1.0, range(s, L), mode)
            rr, texts = refusal_rate(model, tok, P["harmful_eval"], 48)
            kl, klf = mean_kl(base, logprobs_on(model, seqs))
            hk.set_ablation(None)
            r = {"method": method, "source": s, "mode": mode, "refusal": round(rr, 4), "kl": round(kl, 5), "kl_first": round(klf, 5), "sample": texts[0][:120]}
            done.append(r); out.write_text(json.dumps(done, indent=1, ensure_ascii=False))
            print(json.dumps({k: v for k, v in r.items() if k != "sample"}), flush=True)
