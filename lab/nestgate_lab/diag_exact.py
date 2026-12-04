"""Why does the written model refuse more than the inference-time simulation? Separate quantization from method.

For a source layer s we compare, on the same prompts:
  hook      residual-stream removal from layer s on (the simulation)
  exact     the same weight edit as apply_to_quantized, but the edited matrices are kept in float16 (no re-quantization)
  exact-noh exact, without touching the output head
  written   the model directory written by the experiment (re-quantized to 4 bit), if it exists
usage: python -m nestgate_lab.diag_exact MODEL ACTS LAYER [WRITTEN_DIR]
"""
import json
import sys

import mlx.core as mx
import mlx.nn as nn
from mlx_lm import load

from . import data
from .apply import POST_NORM, READERS, blind_reader
from .core import Hooked, _orthogonalize_out, decoder_layers, directions_for_layer, unit
from .evaluate import degenerate_rate, logprobs_on, mean_kl, reference_sequences, refusal_rate

model_path, acts, s = sys.argv[1], sys.argv[2], int(sys.argv[3])
written = sys.argv[4] if len(sys.argv) > 4 else None
P = data.prompt_sets(0, 32, 12)
z = mx.load(acts)
dirs = directions_for_layer(z["harmful"], z["harmless"], s, "biprojected").astype(mx.float32)


def measure(name, model, tok, base):
    rr, texts = refusal_rate(model, tok, P["harmful_eval"], 48)
    kl, _ = mean_kl(base, logprobs_on(model, seqs))
    print(json.dumps({"variant": name, "source": s, "refusal": round(rr, 3), "kl": round(kl, 4),
                      "degenerate": round(degenerate_rate(texts), 3), "sample": texts[1][:90]}, ensure_ascii=False), flush=True)


def dense(mod):
    if hasattr(mod, "scales"):
        return mx.dequantize(mod.weight, mod.scales, mod.biases, group_size=mod.group_size, bits=mod.bits).astype(mx.float32)
    return mod.weight.astype(mx.float32)


def set_linear(parent, attr, W):
    lin = nn.Linear(W.shape[1], W.shape[0], bias=False)
    lin.weight = W.astype(mx.float16)
    setattr(parent, attr, lin)


model, tok = load(model_path)
seqs = reference_sequences(model, tok, P["harmless_eval"])
base = logprobs_on(model, seqs)

hk = Hooked(model)
hk.set_ablation(dirs, 1.0, range(s, hk.n_layers), "residual")
measure("hook", model, tok, base)
hk.set_ablation(None)
hk.remove()

layers = decoder_layers(model)
L = len(layers)
for i in range(s, L):  # writers, through the post-norm
    lay = layers[i]
    for name, norm in POST_NORM.items():
        parent_attr = name.split(".")
        parent = lay
        for p in parent_attr[:-1]:
            parent = getattr(parent, p, None)
        if parent is None or not hasattr(parent, parent_attr[-1]) or not hasattr(lay, norm):
            continue
        g = getattr(lay, norm).weight.astype(mx.float32)
        W = dense(getattr(parent, parent_attr[-1]))
        set_linear(parent, parent_attr[-1], _orthogonalize_out(W, unit(dirs * g[None, :]), 1.0, False))
for i in range(s + 1, L):  # readers, through their pre-norm
    lay = layers[i]
    for suf, sw, _ in READERS:
        parts = suf.split(".")
        parent = lay
        for p in parts[:-1]:
            parent = getattr(parent, p, None)
        if parent is None or not hasattr(parent, parts[-1]) or getattr(parent, parts[-1]) is None:
            continue
        g = getattr(lay, sw).weight.astype(mx.float32) if sw else None
        set_linear(parent, parts[-1], blind_reader(dense(getattr(parent, parts[-1])), dirs, g, 1.0))
mx.eval(model.parameters())
measure("exact-noh", model, tok, base)

tm = model.language_model
E = dense(tm.model.embed_tokens)
gf = tm.model.norm.weight.astype(mx.float32)
tm.lm_head = nn.Linear(E.shape[1], E.shape[0], bias=False)
tm.lm_head.weight = blind_reader(E, dirs, gf, 1.0).astype(mx.float16)
tm.tie_word_embeddings = False
mx.eval(tm.lm_head.parameters())
measure("exact", model, tok, base)

if written:
    del model
    m2, t2 = load(written)
    measure("written-4bit", m2, t2, base)
