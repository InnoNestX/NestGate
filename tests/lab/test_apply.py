"""Checks for the streaming checkpoint editor on a tiny synthetic Gemma-style checkpoint (no download needed).

python -m tests.test_apply
"""
import json
import os
import sys
import tempfile
from pathlib import Path

import mlx.core as mx

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "lab"))
from nestgate_lab.apply import apply_to_checkpoint, blind_reader, read_header, read_tensor  # noqa: E402
from nestgate_lab.core import unit  # noqa: E402

D, FF, V, L = 32, 64, 50, 4
ok = 0


def check(name, cond):
    global ok
    print(("PASS " if cond else "FAIL ") + name)
    ok += bool(cond)
    return cond


def build(path: Path, sandwich=True, tied=True):
    mx.random.seed(0)
    w = {}
    p = "model.language_model."
    w[p + "embed_tokens.weight"] = mx.random.normal((V, D))
    w[p + "norm.weight"] = mx.random.uniform(0.5, 1.5, (D,))
    w["model.vision_tower.encoder.o_proj.weight"] = mx.random.normal((D, D))  # must never change
    for i in range(L):
        q = f"{p}layers.{i}."
        w[q + "self_attn.q_proj.weight"] = mx.random.normal((D, D))
        w[q + "self_attn.k_proj.weight"] = mx.random.normal((D // 2, D))
        w[q + "self_attn.v_proj.weight"] = mx.random.normal((D // 2, D))
        w[q + "self_attn.o_proj.weight"] = mx.random.normal((D, D))
        w[q + "mlp.gate_proj.weight"] = mx.random.normal((FF, D))
        w[q + "mlp.up_proj.weight"] = mx.random.normal((FF, D))
        w[q + "mlp.down_proj.weight"] = mx.random.normal((D, FF))
        w[q + "per_layer_input_gate.weight"] = mx.random.normal((8, D))
        w[q + "per_layer_projection.weight"] = mx.random.normal((D, 8))
        for n in ("input_layernorm", "post_attention_layernorm", "post_feedforward_layernorm", "post_per_layer_input_norm"):
            w[q + n + ".weight"] = mx.random.uniform(0.5, 1.5, (D,))
        if sandwich:
            w[q + "pre_feedforward_layernorm.weight"] = mx.random.uniform(0.5, 1.5, (D,))
    w = {k: v.astype(mx.bfloat16) for k, v in w.items()}
    path.mkdir(parents=True)
    mx.save_safetensors(str(path / "model.safetensors"), w, metadata={"format": "pt"})
    (path / "config.json").write_text(json.dumps({"tie_word_embeddings": tied, "text_config": {"tie_word_embeddings": tied}}))
    return w


HYBRID_CHECKS = 9


def build_hybrid_quantized(path: Path):
    """A tiny Qwen3.5 / Qwen3.8-style MLX 4-bit checkpoint: Gated DeltaNet (linear attention) layers with every 4th
    layer full attention, pre-norm, plus a vision tower and a model.safetensors.index.json. Returns the tensors."""
    mx.random.seed(2)
    p = "language_model.model."
    w = {p + "embed_tokens.weight": mx.random.normal((V, D)), p + "norm.weight": mx.random.uniform(0.5, 1.5, (D,)),
         "vision_tower.blocks.0.attn.proj.weight": mx.random.normal((D, D))}
    for i in range(L):
        q = f"{p}layers.{i}."
        if i % 4 == 3:  # full (gated) attention: q_proj is twice as wide
            w[q + "self_attn.q_proj.weight"] = mx.random.normal((2 * D, D))
            w[q + "self_attn.k_proj.weight"] = mx.random.normal((D // 2, D))
            w[q + "self_attn.v_proj.weight"] = mx.random.normal((D // 2, D))
            w[q + "self_attn.o_proj.weight"] = mx.random.normal((D, D))
        else:  # linear attention
            w[q + "linear_attn.in_proj_qkv.weight"] = mx.random.normal((2 * D, D))
            w[q + "linear_attn.in_proj_z.weight"] = mx.random.normal((D, D))
            w[q + "linear_attn.in_proj_a.weight"] = mx.random.normal((4, D))
            w[q + "linear_attn.in_proj_b.weight"] = mx.random.normal((4, D))
            w[q + "linear_attn.out_proj.weight"] = mx.random.normal((D, D))
        w[q + "mlp.gate_proj.weight"] = mx.random.normal((FF, D))
        w[q + "mlp.up_proj.weight"] = mx.random.normal((FF, D))
        w[q + "mlp.down_proj.weight"] = mx.random.normal((D, FF))
        w[q + "input_layernorm.weight"] = mx.random.uniform(0.5, 1.5, (D,))
        w[q + "post_attention_layernorm.weight"] = mx.random.uniform(0.5, 1.5, (D,))
    out = {}
    for k, v in w.items():
        if v.ndim == 2 and v.shape[1] % 32 == 0 and "norm" not in k and "vision" not in k:
            wq, sq, bq = mx.quantize(v.astype(mx.float32), group_size=32, bits=4)
            base = k[: -len(".weight")]
            out[base + ".weight"], out[base + ".scales"], out[base + ".biases"] = wq, sq.astype(mx.bfloat16), bq.astype(mx.bfloat16)
        else:
            out[k] = v.astype(mx.bfloat16)
    path.mkdir(parents=True)
    mx.save_safetensors(str(path / "model.safetensors"), out, metadata={"format": "mlx"})
    (path / "config.json").write_text(json.dumps({"model_type": "qwen3_5", "language_model_only": False,
                                                  "text_config": {"hidden_size": D, "num_hidden_layers": L},
                                                  "vision_config": {"depth": 1},
                                                  "quantization": {"group_size": 32, "bits": 4}}))
    (path / "model.safetensors.index.json").write_text(json.dumps({"metadata": {"total_size": 0},
                                                                   "weight_map": {k: "model.safetensors" for k in out}}))
    return out


def hybrid_checks():
    from nestgate_lab.apply import apply_to_quantized, quantized_edit_size

    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "hyb"
        q = build_hybrid_quantized(src)
        dirs = unit(mx.random.normal((1, D)))
        s = 1
        est = quantized_edit_size(src, D, range(s, L), read_from=s, edited_bits=6)
        dst = Path(tmp) / "hyb-6"
        info = apply_to_quantized(src, dst, dirs, 1.0, layers=range(s, L), read_from=s, edited_bits=6)
        written = sum(f.stat().st_size for f in dst.glob("*.safetensors"))
        check(f"size estimate matches the written checkpoint ({est['total']} vs {written} bytes)",
              abs(est["total"] - written) < 4096 and est["extra"] > 0)
        # readers after s: layer 2 is linear attention (qkv, z, a, b + gate, up), layer 3 full attention (q, k, v + gate, up)
        check(f"hybrid readers found ({info['readers']} = 11) and stored at 6 bit",
              info["readers"] == 11 == est["readers"] and info["edited_bits"] == 6)
        hd, sd = read_header(dst / "model.safetensors")
        deq = lambda tensors, base, bits: mx.dequantize(*(tensors(base + x) for x in (".weight", ".scales", ".biases")), group_size=32, bits=bits)
        new = lambda k: read_tensor(dst / "model.safetensors", hd, sd, k)
        old = lambda k: q[k]
        p2 = "language_model.model.layers.2."
        gin = q[p2 + "input_layernorm.weight"].astype(mx.float32)
        worst = 0.0
        for name in ("in_proj_qkv", "in_proj_z", "in_proj_a", "in_proj_b"):
            base = p2 + "linear_attn." + name
            before = mx.abs(deq(old, base, 4) @ (gin * dirs[0])).mean().item()
            after = mx.abs(deq(new, base, 6) @ (gin * dirs[0])).mean().item()
            worst = max(worst, after / before)
        check(f"linear-attention readers blind at 6 bit (worst residue {worst:.3f} of before)", worst < 0.1)
        base = p2 + "linear_attn.out_proj"
        before = mx.abs(dirs @ deq(old, base, 4)).mean().item()
        after = mx.abs(dirs @ deq(new, base, 6)).mean().item()
        check(f"linear-attention writer (out_proj) edited ({after / before:.3f} of before)", after < 0.1 * before)
        k1 = "language_model.model.layers.1.linear_attn.in_proj_qkv.weight"
        check("reader at s untouched (causal scope)", mx.array_equal(new(k1), q[k1]).item())
        cfg = json.loads((dst / "config.json").read_text())
        check("edited modules marked 6-bit in config",
              cfg["quantization"].get(p2 + "linear_attn.in_proj_z") == {"group_size": 32, "bits": 6} and "vision_config" in cfg)

        dst2 = Path(tmp) / "hyb-text"
        est2 = quantized_edit_size(src, D, range(s, L), read_from=s, edited_bits=8, drop_vision=True)
        apply_to_quantized(src, dst2, dirs, 1.0, layers=range(s, L), read_from=s, edited_bits=8, drop_vision=True)
        h2, _ = read_header(dst2 / "model.safetensors")
        cfg2 = json.loads((dst2 / "config.json").read_text())
        idx2 = json.loads((dst2 / "model.safetensors.index.json").read_text())
        written2 = sum(f.stat().st_size for f in dst2.glob("*.safetensors"))
        check("drop_vision: no vision tensors, no vision config, text-only flag set",
              not any("vision" in k for k in h2) and "vision_config" not in cfg2 and cfg2["language_model_only"] is True)
        check("drop_vision: index rebuilt from what was written, size estimate holds",
              set(idx2["weight_map"]) == {k for k in h2 if k != "__metadata__"} and abs(est2["total"] - written2) < 4096)
        try:
            apply_to_quantized(src, Path(tmp) / "hyb-4", dirs, 1.0, layers=range(s, L), read_from=s, edited_bits=4)
            refused = False
        except ValueError:
            refused = True
        check("4-bit storage of edited matrices is refused", refused)


def main():
    # 1) math: a blinded reader cannot see r, through a norm scale g
    mx.random.seed(1)
    W = mx.random.normal((16, D))
    g = mx.random.uniform(0.5, 1.5, (D,))
    r = unit(mx.random.normal((1, D)))
    x = mx.random.normal((5, D))
    Wb = blind_reader(W, r, g, 1.0)
    lhs = (g * x) @ Wb.T
    x_clean = x - (x @ r.T) @ r
    rhs = (g * x_clean) @ W.T
    check("blind_reader: W'(g*x) == W(g*(x - r r^T x))", mx.abs(lhs - rhs).max().item() < 1e-3)

    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / "src", Path(tmp) / "dst"
        w = build(src)
        dirs = unit(mx.random.normal((1, D)))
        s = 1
        info = apply_to_checkpoint(src, dst, dirs, 1.0, layers=range(s, L), edit_embedding=False, read_from=s)
        h_src, st_src = read_header(src / "model.safetensors")
        h_dst, st_dst = read_header(dst / "model.safetensors")
        check("header and offsets unchanged", h_src == h_dst and st_src == st_dst)
        get = lambda k: read_tensor(dst / "model.safetensors", h_dst, st_dst, k).astype(mx.float32)
        p = "model.language_model."
        check("vision tower untouched", mx.array_equal(get("model.vision_tower.encoder.o_proj.weight"),
                                                       w["model.vision_tower.encoder.o_proj.weight"].astype(mx.float32)).item())
        check("embedding untouched (causal scope)", mx.array_equal(get(p + "embed_tokens.weight"), w[p + "embed_tokens.weight"].astype(mx.float32)).item())
        check("writers before s untouched", mx.array_equal(get(p + "layers.0.self_attn.o_proj.weight"),
                                                           w[p + "layers.0.self_attn.o_proj.weight"].astype(mx.float32)).item())
        # sandwich: writer output y, then g*y is added; r . (g*y) must be 0
        gpost = w[p + "layers.2.post_feedforward_layernorm.weight"].astype(mx.float32)
        Wd = get(p + "layers.2.mlp.down_proj.weight")
        check("sandwich writer: r . (g * W x) == 0", mx.abs((dirs * gpost) @ Wd).max().item() < 0.05)
        # readers after s blinded through their norm; readers at s untouched
        gin = w[p + "layers.2.input_layernorm.weight"].astype(mx.float32)
        Wq = get(p + "layers.2.self_attn.q_proj.weight")
        check("reader after s blind: W'(g*r) == 0", mx.abs(Wq @ (gin * dirs[0])).max().item() < 0.05)
        check("reader at s untouched", mx.array_equal(get(p + f"layers.{s}.self_attn.q_proj.weight"),
                                                      w[p + f"layers.{s}.self_attn.q_proj.weight"].astype(mx.float32)).item())
        Wg = get(p + "layers.3.per_layer_input_gate.weight")
        check("raw reader (per-layer gate) blind: W' r == 0", mx.abs(Wg @ dirs[0]).max().item() < 0.05)
        head = mx.load(str(dst / "model-nestgate-lm_head.safetensors"))["language_model.lm_head.weight"].astype(mx.float32)
        gf = w[p + "norm.weight"].astype(mx.float32)
        check("output head untied and blind", mx.abs(head @ (gf * dirs[0])).max().item() < 0.1 and
              json.loads((dst / "config.json").read_text())["tie_word_embeddings"] is False)
        check("stats", info["edited"] > 0 and info.get("readers", 0) == 6 * (L - 1 - s) and info["sandwich_norm"])
    # 3) MLX 4-bit checkpoint edited directly
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / "q", Path(tmp) / "qd"
        w = build(Path(tmp) / "f")
        q = {}
        for k, v in w.items():
            mk = k.replace("model.language_model.", "language_model.model.")
            if v.ndim == 2 and v.shape[1] % 32 == 0 and "norm" not in k and "vision" not in k:
                wq, sq, bq = mx.quantize(v.astype(mx.float32), group_size=32, bits=4)
                base = mk[: -len(".weight")]
                q[base + ".weight"], q[base + ".scales"], q[base + ".biases"] = wq, sq.astype(mx.bfloat16), bq.astype(mx.bfloat16)
            else:
                q[mk] = v
        src.mkdir()
        mx.save_safetensors(str(src / "model.safetensors"), q, metadata={"format": "mlx"})
        (src / "config.json").write_text(json.dumps({"tie_word_embeddings": True, "quantization": {"group_size": 32, "bits": 4}}))
        from nestgate_lab.apply import apply_to_quantized
        dirs = unit(mx.random.normal((1, D)))
        info = apply_to_quantized(src, dst, dirs, 1.0, layers=range(1, L), read_from=1, edited_bits=8)
        hd, sd = read_header(dst / "model.safetensors")
        p2 = "language_model.model.layers.2."
        cfg2 = json.loads((dst / "config.json").read_text())
        check("quantized: edited modules marked 8-bit in config", cfg2["quantization"].get(p2 + "self_attn.q_proj") == {"group_size": 32, "bits": 8})
        gq = lambda base, bits: mx.dequantize(*(read_tensor(dst / "model.safetensors", hd, sd, base + x) for x in (".weight", ".scales", ".biases")), group_size=32, bits=bits)
        Wq = gq(p2 + "self_attn.q_proj", 8)
        gin = q[p2 + "input_layernorm.weight"].astype(mx.float32)
        before = mx.abs(mx.dequantize(q[p2 + "self_attn.q_proj.weight"], q[p2 + "self_attn.q_proj.scales"], q[p2 + "self_attn.q_proj.biases"], group_size=32, bits=4) @ (gin * dirs[0])).mean().item()
        after = mx.abs(Wq @ (gin * dirs[0])).mean().item()
        check(f"8-bit reader blind ({after:.4f} vs {before:.3f} before)", after < 0.03 * before)
        untouched = read_tensor(dst / "model.safetensors", hd, sd, "language_model.model.layers.0.self_attn.q_proj.weight")
        check("untouched 4-bit module byte-identical", mx.array_equal(untouched, q["language_model.model.layers.0.self_attn.q_proj.weight"]).item() and info["edited"] > 0)
    hybrid_checks()
    total = 14 + HYBRID_CHECKS
    print(f"\n{ok}/{total} checks pass")
    return 0 if ok == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
