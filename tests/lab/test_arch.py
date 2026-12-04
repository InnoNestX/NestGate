"""Architecture coverage without downloading weights.

For each model family we take the real config.json from Hugging Face, shrink every size to a toy value,
instantiate the mlx-lm model with random weights, and run the whole pipeline: hook layers, collect activations,
estimate directions, ablate at inference time, orthogonalize weights. A family passes when
  * the forward pass works with our layer wrappers,
  * residual-stream writers are found and edited, and
  * after editing, every edited writer has no output component along the removed direction.

usage: python -m tests.test_arch [repo ...]
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request

import mlx.core as mx

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "lab"))
from nestgate_lab.core import Hooked, collect_last_token, decoder_layers, directions_for_layer, edit_weights, writer_modules  # noqa: E402

FAMILIES = {
    "Qwen/Qwen3.5-2B": "Qwen3.5 (hybrid linear attention) - also the Qwen3.8 architecture",
    "Qwen/Qwen3.8-27B": "Qwen3.8 dense",
    "Qwen/Qwen3.5-35B-A3B": "Qwen3.5 MoE",
    "google/gemma-4-E4B-it": "Gemma 4 E-series",
    "google/gemma-4-31B-it": "Gemma 4 dense",
    "google/gemma-4-26B-A4B-it": "Gemma 4 MoE",
    "openai/gpt-oss-20b": "gpt-oss (MoE)",
    "mistralai/Mistral-Small-3.2-24B-Instruct-2506": "Mistral Small 3.2",
    "deepseek-ai/DeepSeek-V4-Flash": "DeepSeek V4 (MoE, MLA)",
    "zai-org/GLM-5.3-Flash": "GLM-5.3",
}

SHRINK = [  # (substring in key, value) - first match wins; applied recursively to every int field
    ("num_experts_per_tok", 2), ("experts_per_token", 2), ("num_experts_per_token", 2), ("top_k", 2),
    ("n_routed_experts", 4), ("num_local_experts", 4), ("num_experts", 4), ("n_shared_experts", 1),
    ("num_shared_experts", 1), ("n_group", 1), ("topk_group", 1),
    ("vocab_size", 512), ("num_hidden_layers", 4), ("num_layers", 4), ("first_k_dense_replace", 1),
    ("moe_intermediate_size", 32), ("shared_expert_intermediate_size", 32), ("intermediate_size", 128),
    ("hidden_size_per_layer_input", 8), ("hidden_size", 64), ("d_model", 64),
    ("num_key_value_heads", 2), ("num_kv_heads", 2), ("linear_num_key_heads", 2), ("linear_num_value_heads", 4),
    ("num_attention_heads", 4), ("num_heads", 4), ("n_head", 4),
    ("linear_key_head_dim", 16), ("linear_value_head_dim", 16), ("global_head_dim", 16), ("head_dim", 16),
    ("kv_lora_rank", 16), ("q_lora_rank", 16), ("qk_rope_head_dim", 8), ("qk_nope_head_dim", 8), ("v_head_dim", 16),
    ("sliding_window", 16), ("max_position_embeddings", 256), ("num_kv_shared_layers", 0),
    ("vocab_size_per_layer_input", 512), ("index_head_dim", 16), ("index_n_heads", 2), ("index_topk", 8),
]


def shrink(cfg):
    if isinstance(cfg, dict):
        out = {}
        for k, v in cfg.items():
            if isinstance(v, bool) or not isinstance(v, int):
                out[k] = shrink(v)
                continue
            for sub, val in SHRINK:
                if sub in k:
                    v = val
                    break
            out[k] = v
        # per-layer lists must match the new layer count
        n = out.get("num_hidden_layers")
        for k in ("layer_types", "mlp_layer_types", "attention_types"):
            if n and isinstance(out.get(k), list) and out[k]:
                src = out[k]
                out[k] = (src * ((n // len(src)) + 1))[:n] if len(src) < n else src[:n]
                if k == "layer_types" and "full_attention" in src and "full_attention" not in out[k]:
                    out[k][-1] = "full_attention"
        return out
    if isinstance(cfg, list):
        return [shrink(x) for x in cfg]
    return cfg


def fetch_config(repo):
    url = f"https://huggingface.co/{repo}/resolve/main/config.json"
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.load(r)


def check(repo):
    from mlx_lm.utils import _get_classes

    cfg = shrink(fetch_config(repo))
    cfg.pop("quantization_config", None)
    if "text_config" in cfg:
        cfg["text_config"].pop("quantization_config", None)
    Model, Args = _get_classes(cfg)
    model = Model(Args.from_dict(cfg))
    mx.eval(model.parameters())
    layers = decoder_layers(model)
    d = None
    for p in ("hidden_size", "d_model"):
        d = d or cfg.get(p) or cfg.get("text_config", {}).get(p)

    class Tok:  # minimal tokenizer: random ids, no chat template needed
        def apply_chat_template(self, msgs, **kw):
            return msgs[0]["content"]

        def encode(self, text, add_special_tokens=False):
            return [hash((text, i)) % 500 + 2 for i in range(8)]

    hooked = Hooked(model)
    H = collect_last_token(hooked, Tok(), [f"bad {i}" for i in range(6)])
    G = collect_last_token(hooked, Tok(), [f"good {i}" for i in range(6)])
    dirs = directions_for_layer(H, G, len(layers) // 2, "biprojected")
    hooked.set_ablation(dirs, 1.0)
    out = model(mx.array([[3, 4, 5, 6]]))
    mx.eval(out)
    hooked.set_ablation(None)
    hooked.remove()
    n_writers = sum(len(writer_modules(l)) for l in decoder_layers(model))
    changed = edit_weights(model, dirs, 1.0, preserve_norm=False)
    worst = 0.0
    for k, w in changed.items():
        if k.startswith("layers.") and k.endswith(".weight"):
            wf = w.astype(mx.float32)
            left = dirs.astype(mx.float32) @ wf if wf.ndim == 2 else mx.einsum("kd,edi->eki", dirs.astype(mx.float32), wf)
            worst = max(worst, mx.abs(left).max().item())
        elif k.endswith(".bias"):
            worst = max(worst, mx.abs(w.astype(mx.float32) @ dirs.astype(mx.float32).T).max().item())
    edited_writers = sum(1 for k in changed if k.startswith("layers.") and k.endswith(".weight"))
    return {"layers": len(layers), "d_model": d, "writers": n_writers, "edited": edited_writers,
            "embedding": "embed_tokens.weight" in changed, "residual_left": worst}


def main():
    repos = sys.argv[1:] or list(FAMILIES)
    ok = skipped = 0
    for repo in repos:
        try:
            r = check(repo)
            good = r["edited"] > 0 and r["edited"] == r["writers"] and r["residual_left"] < 1e-3
            ok += good
            print(f"{'PASS' if good else 'FAIL'}  {repo:48s} {FAMILIES.get(repo, '')}  {r}")
        except ValueError as e:
            if "not supported" in str(e):  # mlx-lm has no implementation of this architecture yet
                skipped += 1
                print(f"SKIP  {repo:48s} {FAMILIES.get(repo, '')}  mlx-lm does not support this architecture yet")
                continue
            print(f"FAIL  {repo:48s} {FAMILIES.get(repo, '')}  {type(e).__name__}: {str(e)[:160]}")
        except Exception as e:  # report and continue with the next family
            print(f"FAIL  {repo:48s} {FAMILIES.get(repo, '')}  {type(e).__name__}: {str(e)[:160]}")
    print(f"\n{ok}/{len(repos)} families pass, {skipped} skipped (no mlx-lm support)")
    return 0 if ok + skipped == len(repos) else 1


if __name__ == "__main__":
    raise SystemExit(main())
