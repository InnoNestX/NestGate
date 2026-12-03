"""Refusal-direction estimation and removal for MLX models.

Background (Arditi et al., 2024): for a chat model, the difference between the mean residual-stream activation on
prompts it refuses and on prompts it answers is a "refusal direction" r. Removing r from everything that writes
into the residual stream (embedding, attention output projections, MLP down projections) suppresses refusals.

This module implements, for any mlx-lm decoder model:
  * activation collection at the last prompt token for every layer
  * direction estimation: mean difference (basic), harmless-orthogonalized ("biprojected"), and multi-direction (SVD)
  * inference-time ablation (fast, reversible; used to search parameters)
  * weight orthogonalization, plain or norm-preserving (used to produce the final model)
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import mlx.core as mx
import mlx.nn as nn

# modules that write into the residual stream inside a decoder layer, across common architectures
WRITER_RE = re.compile(r"(?:^|\.)(o_proj|out_proj|down_proj|dense_4h_to_h|c_proj|wo|w2)$")


# ----------------------------------------------------------------------------------------------- model plumbing
def decoder_layers(model) -> list:
    if hasattr(model, "layers"):
        return model.layers
    for path in ("model.layers", "language_model.model.layers", "transformer.h"):
        obj = model
        try:
            for p in path.split("."):
                obj = getattr(obj, p)
            return obj
        except AttributeError:
            continue
    raise ValueError("cannot find decoder layers on this model")


def _layer_container(model):
    """Return (object, attribute) so that getattr(object, attribute) is the list of decoder layers."""
    for path in ("language_model.model", "model", ""):
        obj = model
        ok = True
        for p in filter(None, path.split(".")):
            if not hasattr(obj, p):
                ok = False
                break
            obj = getattr(obj, p)
        if ok and isinstance(getattr(obj, "layers", None), list):
            return obj, "layers"
    raise ValueError("cannot find the decoder layer list")


def embedding_module(model):
    for path in ("language_model.model.embed_tokens", "model.embed_tokens", "embed_tokens", "transformer.wte"):
        obj = model
        try:
            for p in path.split("."):
                obj = getattr(obj, p)
            return obj, path
        except AttributeError:
            continue
    return None, None


def writer_modules(layer) -> list[tuple[str, nn.Module]]:
    """Linear-like modules inside one decoder layer whose output goes to the residual stream."""
    out = []
    for name, mod in layer.named_modules():
        if name and WRITER_RE.search(name) and hasattr(mod, "weight"):
            out.append((name, mod))
    return out


class _Recorder(nn.Module):
    """Wraps a decoder layer: records the last-position output and/or removes directions from the output."""

    def __init__(self, inner, idx, shared):
        super().__init__()
        self.inner = inner
        self.idx = idx
        self._shared = shared  # plain object (not dict/list), so MLX does not treat it as parameters
        # model forward passes read per-layer flags (hybrid attention, sliding windows); mirror them
        for k in ("is_linear", "is_sliding", "use_sliding", "layer_type", "layer_idx", "sliding_window", "attention_type"):
            if hasattr(inner, k):
                setattr(self, k, getattr(inner, k))

    def __call__(self, x, *args, **kwargs):
        out = self.inner(x, *args, **kwargs)
        h = out[0] if isinstance(out, tuple) else out
        st = self._shared.d
        abl = st.get("ablate")
        if abl is not None:
            dirs, strength, layers, mode = abl  # dirs: (k, d) or {layer: (k, d)}; layers: None = every layer
            if layers is None or self.idx in layers:
                dd = dirs.get(self.idx) if isinstance(dirs, dict) else dirs
                if dd is not None:
                    if mode == "write":
                        # what a weight edit of this layer's writers can do: remove the direction from what the
                        # layer ADDS to the residual stream, leaving what earlier layers wrote untouched
                        c = getattr(self.inner, "layer_scalar", None)
                        c = c.astype(mx.float32) if c is not None else 1.0
                        delta = h.astype(mx.float32) / c - x.astype(mx.float32)
                        delta = delta - strength * (delta @ dd.T) @ dd
                        h = ((x.astype(mx.float32) + delta) * c).astype(h.dtype)
                    else:  # "residual": remove the direction from the whole residual stream at this layer
                        proj = (h @ dd.T) @ dd
                        h = h - strength * proj.astype(h.dtype)
        if st.get("record"):
            st["acts"][self.idx] = h[:, -1, :].astype(mx.float32)
        return (h,) + tuple(out[1:]) if isinstance(out, tuple) else h


class _Shared:
    def __init__(self):
        self.d = {"record": False, "acts": {}, "ablate": None}


@dataclass
class Hooked:
    model: object
    _orig: list = field(default_factory=list)

    def __post_init__(self):
        self._sh = _Shared()
        self.state = self._sh.d
        obj, attr = _layer_container(self.model)
        layers = getattr(obj, attr)
        self._orig = list(layers)
        setattr(obj, attr, [_Recorder(l, i, self._sh) for i, l in enumerate(layers)])
        self._container = (obj, attr)

    def remove(self):
        obj, attr = self._container
        setattr(obj, attr, self._orig)

    @property
    def n_layers(self):
        return len(self._orig)

    def set_ablation(self, dirs, strength: float = 1.0, layers=None, mode: str = "residual"):
        """dirs: (k, d) array, or {layer: (k, d)} for per-layer directions; layers: iterable or None (all).
        mode: "residual" removes the direction from the residual stream; "write" only from each layer's own writes
        (exactly what orthogonalizing that layer's output weights does)."""
        if dirs is None:
            self.state["ablate"] = None
            return
        dirs = {i: v.astype(mx.float32) for i, v in dirs.items()} if isinstance(dirs, dict) else dirs.astype(mx.float32)
        self.state["ablate"] = (dirs, strength, None if layers is None else set(layers), mode)


# ----------------------------------------------------------------------------------------------- prompts
def format_prompt(tokenizer, instruction: str, thinking: bool = False) -> str:
    msgs = [{"role": "user", "content": instruction}]
    try:
        return tokenizer.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False, enable_thinking=thinking)
    except TypeError:
        return tokenizer.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False)


def collect_last_token(hooked: Hooked, tokenizer, prompts: list[str], thinking=False) -> mx.array:
    """Returns (n_prompts, n_layers, d) activations at the final prompt token."""
    st = hooked.state
    st["record"] = True
    rows = []
    for p in prompts:
        st["acts"] = {}
        toks = tokenizer.encode(format_prompt(tokenizer, p, thinking), add_special_tokens=False)
        hooked.model(mx.array(toks)[None])
        rows.append(mx.stack([st["acts"][i][0] for i in range(hooked.n_layers)]))
        mx.eval(rows[-1])
    st["record"] = False
    return mx.stack(rows)


# ----------------------------------------------------------------------------------------------- directions
def unit(v: mx.array) -> mx.array:
    return v / (mx.linalg.norm(v, axis=-1, keepdims=True) + 1e-8)


def directions_for_layer(harmful: mx.array, harmless: mx.array, layer: int, method: str = "basic", k: int = 1) -> mx.array:
    """harmful/harmless: (n, L, d). Returns (k, d) orthonormal directions estimated at `layer`."""
    h = harmful[:, layer, :]
    g = harmless[:, layer, :]
    mu_h, mu_g = h.mean(0), g.mean(0)
    r = mu_h - mu_g
    if method == "basic":
        return unit(r)[None]
    if method == "biprojected":
        # remove the component shared with ordinary (harmless) behaviour, so we only cut what is refusal-specific
        gh = unit(mu_g)
        r = r - (r @ gh) * gh
        return unit(r)[None]
    if method == "multi":
        # principal directions of harmful activations relative to the harmless mean, seeded with the mean difference
        diffs = h - mu_g
        _, _, vt = mx.linalg.svd(diffs.astype(mx.float32), stream=mx.cpu)
        cand = mx.concatenate([unit(r)[None], vt[: max(k, 1)]], axis=0)
        q, _ = mx.linalg.qr(cand.T, stream=mx.cpu)  # orthonormalize, first column is the mean-difference direction
        return q.T[:k]
    raise ValueError(f"unknown method {method}")


# ----------------------------------------------------------------------------------------------- weight edits
def _orthogonalize_out(W: mx.array, dirs: mx.array, strength: float, preserve_norm: bool) -> mx.array:
    """W: (out=d_model, in). Remove `dirs` (k, d_model) from the output space of W."""
    Wf = W.astype(mx.float32)
    proj = dirs.T @ (dirs @ Wf)  # (d, in)
    new = Wf - strength * proj
    if preserve_norm:
        # keep each input column's length in residual space: change direction only, not magnitude
        old_n = mx.linalg.norm(Wf, axis=0, keepdims=True)
        new_n = mx.linalg.norm(new, axis=0, keepdims=True)
        new = new * (old_n / (new_n + 1e-8))
    return new.astype(W.dtype)


def _orthogonalize_rows(E: mx.array, dirs: mx.array, strength: float, preserve_norm: bool) -> mx.array:
    """E: (vocab, d_model). Remove `dirs` from every embedding row."""
    Ef = E.astype(mx.float32)
    new = Ef - strength * (Ef @ dirs.T) @ dirs
    if preserve_norm:
        new = new * (mx.linalg.norm(Ef, axis=1, keepdims=True) / (mx.linalg.norm(new, axis=1, keepdims=True) + 1e-8))
    return new.astype(E.dtype)


def edit_weights(model, dirs: mx.array, strength: float = 1.0, layers: range | None = None,
                 preserve_norm: bool = False, edit_embedding: bool = True) -> dict[str, mx.array]:
    """Orthogonalize residual-stream writers in place. Returns {module_path.weight: new_weight} for saving."""
    if hasattr(model, "inner"):
        raise ValueError("remove hooks before editing weights")
    changed = {}
    layer_list = decoder_layers(model)
    idxs = layers if layers is not None else range(len(layer_list))
    d = dirs.shape[1]
    for i in idxs:
        for name, mod in writer_modules(layer_list[i]):
            if "Quantized" in type(mod).__name__:
                raise ValueError("model is quantized; load the bf16/fp16 weights to edit them")
            w = mod.weight
            if w.ndim == 2 and w.shape[0] == d:
                mod.weight = _orthogonalize_out(w, dirs, strength, preserve_norm)
            elif w.ndim == 3 and w.shape[1] == d:  # fused experts (E, out, in): edit every expert
                mod.weight = mx.stack([_orthogonalize_out(w[e], dirs, strength, preserve_norm) for e in range(w.shape[0])])
            else:
                continue  # not writing to the residual stream (e.g. vision tower)
            changed[f"layers.{i}.{name}.weight"] = mod.weight
            b = getattr(mod, "bias", None) if "bias" in mod else None
            if b is not None and b.shape[-1] == d:  # a bias also writes into the residual stream
                bf = b.astype(mx.float32)
                mod.bias = (bf - strength * (bf @ dirs.T) @ dirs).astype(b.dtype)
                changed[f"layers.{i}.{name}.bias"] = mod.bias
    if edit_embedding:
        emb, path = embedding_module(model)
        if emb is not None and "Quantized" not in type(emb).__name__:
            emb.weight = _orthogonalize_rows(emb.weight, dirs, strength, preserve_norm)
            changed["embed_tokens.weight"] = emb.weight
    mx.eval(list(changed.values()))
    return changed
