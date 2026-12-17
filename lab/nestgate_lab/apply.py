"""Write an edited copy of a Hugging Face checkpoint by streaming safetensors byte ranges.

Only tensors that write into the language model's residual stream are changed:
  *.layers.N.*.(o_proj|out_proj|down_proj|per_layer_projection|...).(weight|bias)
  *.embed_tokens.weight
Edits keep shape and dtype, so every output file has the *same header and offsets* as its source: we copy the
header verbatim and replace the edited tensors' bytes. Untouched tensors are copied in chunks. Peak memory is the
largest single edited tensor (~1-2 GB for 8B models), so a 16 GB Mac can edit checkpoints far larger than its RAM,
including single-file checkpoints.

Sandwich-norm models (Gemma 2/3/4): a writer's output passes through a learned RMSNorm (scale g) before it is added
to the residual stream, residual += g * y / rms(y). Removing r from y does not remove it from g*y. We instead remove
u = unit(g * r) from y: then r . (g * y) = (g * r) . y = 0 for every input, whatever rms(y) is.
"""
from __future__ import annotations

import json
import re
import shutil
import struct
from pathlib import Path

import mlx.core as mx
import numpy as np

from .core import _orthogonalize_out, _orthogonalize_rows, unit

SKIP_RE = re.compile(r"(visual|vision|audio|image|mm_projector|multi_modal)", re.I)
WRITER_RE = re.compile(
    r"^(?P<prefix>.*?layers\.(?P<i>\d+)\.)(?P<name>(?:.*\.)?(?:o_proj|out_proj|down_proj|per_layer_projection|"
    r"dense_4h_to_h|c_proj|wo|w2))\.(?P<kind>weight|bias)$")
EMBED_RE = re.compile(r"(?:^|\.)(embed_tokens|wte|tok_embeddings)\.weight$")
# writer -> the norm applied to its output before the residual add, in sandwich-norm architectures
POST_NORM = {"self_attn.o_proj": "post_attention_layernorm", "mlp.down_proj": "post_feedforward_layernorm",
             "per_layer_projection": "post_per_layer_input_norm"}
# readers: (projection suffix, norm that feeds it in sandwich models, norm that feeds it in pre-norm models)
READERS = [("self_attn.q_proj", "input_layernorm", "input_layernorm"),
           ("self_attn.k_proj", "input_layernorm", "input_layernorm"),
           ("self_attn.v_proj", "input_layernorm", "input_layernorm"),
           ("mlp.gate_proj", "pre_feedforward_layernorm", "post_attention_layernorm"),
           ("mlp.up_proj", "pre_feedforward_layernorm", "post_attention_layernorm"),
           # hybrid linear attention (Gated DeltaNet in Qwen3-Next / Qwen3.5 / Qwen3.8): its input projections read
           # the normed residual exactly like q/k/v. Qwen3.5+ splits them (qkv, z, a, b); Qwen3-Next fuses (qkvz, ba).
           ("linear_attn.in_proj_qkv", "input_layernorm", "input_layernorm"),
           ("linear_attn.in_proj_z", "input_layernorm", "input_layernorm"),
           ("linear_attn.in_proj_a", "input_layernorm", "input_layernorm"),
           ("linear_attn.in_proj_b", "input_layernorm", "input_layernorm"),
           ("linear_attn.in_proj_qkvz", "input_layernorm", "input_layernorm"),
           ("linear_attn.in_proj_ba", "input_layernorm", "input_layernorm"),
           ("per_layer_input_gate", None, None)]  # Gemma 4: reads the raw residual stream
READER_RE = re.compile(r"^(?P<prefix>.*?layers\.(?P<i>\d+)\.)(?P<name>self_attn\.[qkv]_proj|mlp\.gate_proj|mlp\.up_proj|"
                       r"linear_attn\.in_proj_(?:qkvz|qkv|ba|z|a|b)|per_layer_input_gate)\.weight$")
NP_DTYPES = {"BF16": np.uint16, "F16": np.float16, "F32": np.float32, "U32": np.uint32}


def blind_reader(W: mx.array, dirs: mx.array, g: mx.array | None, strength: float) -> mx.array:
    """Make a reader insensitive to `dirs` in the residual stream it reads through a norm with scale g:
    W' = W (I - (g*r)(r/g)^T)  =>  W' (g * x) == W (g * (x - (r.x) r)) for every x."""
    Wf = W.astype(mx.float32)
    for r in dirs:  # dirs are orthonormal; apply one at a time
        a = r * g if g is not None else r
        bvec = r / g if g is not None else r
        Wf = Wf - strength * (Wf @ a)[:, None] * bvec[None, :]
    return Wf.astype(W.dtype)
CHUNK = 64 << 20


# ----------------------------------------------------------------------------------------------- safetensors I/O
def read_header(path: Path):
    with open(path, "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        header = json.loads(f.read(n))
    return header, 8 + n


def read_tensor(path: Path, header, data_start, key) -> mx.array:
    meta = header[key]
    a, b = meta["data_offsets"]
    with open(path, "rb") as f:
        f.seek(data_start + a)
        raw = f.read(b - a)
    arr = np.frombuffer(raw, dtype=NP_DTYPES[meta["dtype"]]).reshape(meta["shape"])
    x = mx.array(arr)
    return x.view(mx.bfloat16) if meta["dtype"] == "BF16" else x


def tensor_bytes(x: mx.array, dtype: str) -> bytes:
    if dtype == "BF16":
        return np.array(x.astype(mx.bfloat16).view(mx.uint16)).tobytes()
    return np.array(x.astype(mx.float16 if dtype == "F16" else mx.float32)).tobytes()


# ----------------------------------------------------------------------------------------------- planning
def is_sandwich(all_keys) -> bool:
    return any(k.endswith("pre_feedforward_layernorm.weight") for k in all_keys) and \
        any(k.endswith("post_feedforward_layernorm.weight") for k in all_keys)


def plan_edits(keys, edit_embedding=True, layers=None):
    out = {}
    for k in keys:
        if k == "__metadata__" or SKIP_RE.search(k):
            continue
        m = WRITER_RE.match(k)
        if m and (layers is None or int(m.group("i")) in layers):
            out[k] = "writer"
        elif edit_embedding and EMBED_RE.search(k):
            out[k] = "embed"
    return out


def norm_scale(key, index, sandwich, norm_offset):
    """Learned scale of the norm that follows this writer, or None."""
    if not sandwich:
        return None
    m = WRITER_RE.match(key)
    norm = POST_NORM.get(m.group("name").split("language_model.")[-1]) if m else None
    if not norm:
        return None
    nk = m.group("prefix") + norm + ".weight"
    if nk not in index:
        return None
    path, header, start = index[nk]
    g = read_tensor(path, header, start, nk).astype(mx.float32)
    return g + norm_offset


# ----------------------------------------------------------------------------------------------- apply
def apply_to_checkpoint(src, dst, dirs: mx.array, strength: float = 1.0, preserve_norm: bool = False,
                        edit_embedding: bool = True, layers=None, meta: dict | None = None, norm_offset: float | None = None,
                        read_from: int | None = None):
    """read_from=s: also make every reader in layers > s, and the output head, blind to `dirs` ("read-side
    orthogonalization"). Together with layers=range(s, L) and edit_embedding=False this reproduces removing the
    direction from the residual stream from layer s on, which matters when earlier layers already wrote it."""
    src, dst = Path(src), Path(dst)
    if dst.exists() and any(dst.iterdir()):
        raise FileExistsError(f"{dst} is not empty")
    dst.mkdir(parents=True, exist_ok=True)
    shards = sorted(src.glob("*.safetensors"))
    if not shards:
        raise FileNotFoundError(f"no .safetensors in {src}")
    index = {}
    for sh in shards:
        header, start = read_header(sh)
        for k in header:
            if k != "__metadata__":
                index[k] = (sh, header, start)
    sandwich = is_sandwich(index)
    if norm_offset is None:  # Gemma 1-3 store (scale - 1); Gemma 4 stores the scale itself. Decide from the data.
        norm_offset = 0.0
        if sandwich:
            probe = next(k for k in index if k.endswith("post_attention_layernorm.weight"))
            path, header, start = index[probe]
            g_mean = read_tensor(path, header, start, probe).astype(mx.float32).mean().item()
            norm_offset = 1.0 if abs(g_mean) < 0.5 else 0.0
    d_model = dirs.shape[1]
    dirs = unit(dirs.astype(mx.float32)) if dirs.shape[0] == 1 else dirs.astype(mx.float32)
    stats = {"edited": 0, "skipped_shape": 0, "tensors": len(index), "sandwich_norm": sandwich, "norm_offset": norm_offset}

    for sh in shards:
        header, start = read_header(sh)
        todo = plan_edits(header.keys(), edit_embedding, layers)
        order = sorted((k for k in header if k != "__metadata__"), key=lambda k: header[k]["data_offsets"][0])
        with open(sh, "rb") as fin, open(dst / sh.name, "wb") as fout:
            fout.write(fin.read(start))  # 8-byte length + JSON header, unchanged
            for k in order:
                a, b = header[k]["data_offsets"]
                kind = todo.get(k)
                if not kind and read_from is not None and not SKIP_RE.search(k):
                    m = READER_RE.match(k)
                    if m and int(m.group("i")) > read_from:
                        kind = "reader"
                if not kind:
                    fin.seek(start + a)
                    left = b - a
                    while left:
                        chunk = fin.read(min(CHUNK, left))
                        fout.write(chunk)
                        left -= len(chunk)
                    continue
                t = read_tensor(sh, header, start, k)
                d = dirs
                g = norm_scale(k, index, sandwich, norm_offset) if kind == "writer" else None
                if g is not None:
                    d = unit(dirs * g[None, :])  # see module docstring
                new = None
                if kind == "writer" and k.endswith(".bias"):
                    if t.shape[-1] == d_model:
                        tf = t.astype(mx.float32)
                        new = tf - strength * (tf @ d.T) @ d
                elif kind == "writer":
                    if t.ndim == 2 and t.shape[0] == d_model:
                        new = _orthogonalize_out(t, d, strength, preserve_norm)
                    elif t.ndim == 3 and t.shape[1] == d_model and t.shape[2] != d_model:
                        new = mx.stack([_orthogonalize_out(t[e], d, strength, preserve_norm) for e in range(t.shape[0])])
                    elif t.ndim == 3 and t.shape[2] == d_model and t.shape[1] != d_model:
                        new = mx.stack([_orthogonalize_out(t[e].T, d, strength, preserve_norm).T for e in range(t.shape[0])])
                elif kind == "embed" and t.ndim == 2 and t.shape[1] == d_model:
                    new = _orthogonalize_rows(t, d, strength, preserve_norm)
                elif kind == "reader" and t.ndim == 2 and t.shape[1] == d_model:
                    m = READER_RE.match(k)
                    norm = next((sw if sandwich else pre) for suf, sw, pre in READERS if m.group("name") == suf)
                    g = None
                    if norm:
                        nk = m.group("prefix") + norm + ".weight"
                        path, hh, st0 = index[nk]
                        g = read_tensor(path, hh, st0, nk).astype(mx.float32) + norm_offset
                    new = blind_reader(t, dirs, g, strength)
                    stats["readers"] = stats.get("readers", 0) + 1
                if new is None:
                    stats["skipped_shape"] += 1
                    fin.seek(start + a)
                    fout.write(fin.read(b - a))
                    continue
                mx.eval(new)
                raw = tensor_bytes(new, header[k]["dtype"])
                assert len(raw) == b - a, f"size changed for {k}"
                fout.write(raw)
                stats["edited"] += 1
                del t, new
    for f in src.iterdir():  # configs, tokenizer, templates, index, license
        if f.is_file() and f.suffix != ".safetensors":
            shutil.copy2(f, dst / f.name)
    if read_from is not None:
        _blind_output_head(index, dst, dirs, strength, norm_offset, stats)
    info = {"tool": "nestgate-unlock", "source": str(src), "strength": strength, "preserve_norm": preserve_norm,
            "edit_embedding": edit_embedding, "directions": int(dirs.shape[0]), **stats, **(meta or {})}
    (dst / "nestgate_lab.json").write_text(json.dumps(info, indent=1, ensure_ascii=False))
    if stats["edited"] == 0:
        raise RuntimeError("no tensors matched; is this a supported architecture and an unquantized checkpoint?")
    return info


def _blind_output_head(index, dst: Path, dirs, strength, norm_offset, stats):
    """The output head reads the final residual through the final norm. If it is tied to the input embedding,
    write a separate (edited) copy and untie it in config.json, so the input embedding stays untouched."""
    head = next((k for k in index if re.search(r"(^|\.)lm_head\.weight$", k)), None)
    emb = next((k for k in index if EMBED_RE.search(k) and not SKIP_RE.search(k)), None)
    fnorm = next((k for k in index if re.search(r"language_model\.norm\.weight$|(^|\.)model\.norm\.weight$", k)), None)
    g = None
    if fnorm:
        path, hh, st0 = index[fnorm]
        g = read_tensor(path, hh, st0, fnorm).astype(mx.float32) + norm_offset
    if head:  # untied already: it was copied verbatim above; rewrite that one tensor in place
        path, hh, st0 = index[head]
        new = blind_reader(read_tensor(path, hh, st0, head), dirs, g, strength)
        raw = tensor_bytes(new, hh[head]["dtype"])
        a, b = hh[head]["data_offsets"]
        with open(dst / path.name, "r+b") as f:
            f.seek(st0 + a)
            f.write(raw)
        stats["output_head"] = "edited"
        return
    path, hh, st0 = index[emb]
    new = blind_reader(read_tensor(path, hh, st0, emb), dirs, g, strength)
    mx.save_safetensors(str(dst / "model-nestgate-lm_head.safetensors"), {"language_model.lm_head.weight": new.astype(mx.bfloat16)},
                        metadata={"format": "pt"})
    cfg_path = dst / "config.json"
    cfg = json.loads(cfg_path.read_text())
    cfg["tie_word_embeddings"] = False
    if isinstance(cfg.get("text_config"), dict):
        cfg["text_config"]["tie_word_embeddings"] = False
    cfg_path.write_text(json.dumps(cfg, indent=2))
    stats["output_head"] = "untied+edited"


# ----------------------------------------------------------------------------------------------- MLX quantized checkpoints
def _qcfg(cfg: dict, module: str):
    q = cfg.get("quantization") or cfg.get("quantization_config") or {}
    o = q.get(module) if isinstance(q.get(module), dict) else {}
    return o.get("group_size", q.get("group_size", 64)), o.get("bits", q.get("bits", 4)), o.get("mode", q.get("mode", "affine"))


def _quantized_index(src: Path):
    """config.json, the shards, and {tensor name: (shard, header, data start)} of an MLX checkpoint."""
    cfg = json.loads((src / "config.json").read_text())
    shards = sorted(src.glob("*.safetensors"))
    if not shards:
        raise FileNotFoundError(f"no .safetensors in {src}")
    index = {}
    for sh in shards:
        header, start = read_header(sh)
        for k in header:
            if k != "__metadata__":
                index[k] = (sh, header, start)
    return cfg, shards, index


def _quantized_targets(cfg, index, d_model, layers=None, read_from=None):
    """Quantized modules an edit changes: {module: (kind, match, group_size, bits, out_features, in_features)}.
    Writers in `layers` (every layer if None); readers in layers > read_from (none if read_from is None)."""
    def module_kind(mod):
        m = WRITER_RE.match(mod + ".weight")
        if m and not SKIP_RE.search(mod) and (layers is None or int(m.group("i")) in layers):
            return "writer", m
        m = READER_RE.match(mod + ".weight")
        if m and read_from is not None and not SKIP_RE.search(mod) and int(m.group("i")) > read_from:
            return "reader", m
        return None, None

    targets = {}
    for k in index:
        if k.endswith(".scales"):
            mod = k[: -len(".scales")]
            kind, m = module_kind(mod)
            if kind:
                gs, bits, _ = _qcfg(cfg, mod)
                out_f, packed = index[mod + ".weight"][1][mod + ".weight"]["shape"]
                in_f = packed * 32 // bits
                if (kind == "writer" and out_f != d_model) or (kind == "reader" and in_f != d_model):
                    continue
                targets[mod] = (kind, m, gs, bits, out_f, in_f)
    return targets


def _edited_meta(mod, target, edited_bits):
    """New (dtype, shape) of each tensor of one edited module."""
    _, _, gs, _, out_f, in_f = target
    if edited_bits >= 16:
        return {mod + ".weight": ("BF16", [out_f, in_f])}
    return {mod + ".weight": ("U32", [out_f, in_f * edited_bits // 32]),
            mod + ".scales": ("BF16", [out_f, in_f // gs]), mod + ".biases": ("BF16", [out_f, in_f // gs])}


NBYTES = {"BF16": 2, "F16": 2, "F32": 4, "U32": 4}
# Storage for edited matrices. 4 bits is not offered: 4-bit rounding brings most of the removed direction back
# (docs/FINDINGS.md, finding 3). Each extra bit roughly halves what rounding leaves behind.
EDITED_BITS = (5, 6, 8, 16)


def _check_edited_bits(edited_bits):
    if edited_bits not in EDITED_BITS:
        raise ValueError(f"edited_bits must be one of {EDITED_BITS}, got {edited_bits}")


def quantized_edit_size(src, d_model: int, layers=None, read_from: int | None = None, edited_bits: int = 8,
                        drop_vision: bool = False) -> dict:
    """Bytes of the checkpoint apply_to_quantized would write, computed from the headers without writing anything.
    A loader needs about this much memory for the weights, so this tells whether an edit fits a machine before any
    time is spent on it. Returns bytes of the source, its vision tower, the extra from re-storing edited matrices at
    `edited_bits`, the total written, and how many modules (and readers among them) the edit changes."""
    _check_edited_bits(edited_bits)
    src = Path(src)
    cfg, shards, index = _quantized_index(src)
    targets = _quantized_targets(cfg, index, d_model, layers, read_from)

    def span(k):
        a, b = index[k][1][k]["data_offsets"]
        return b - a

    source = sum(sh.stat().st_size for sh in shards)
    vision = sum(span(k) for k in index if SKIP_RE.search(k))
    extra = 0
    for mod, t in targets.items():
        old = sum(span(mod + x) for x in (".weight", ".scales", ".biases") if mod + x in index)
        new = sum(int(np.prod(shape)) * NBYTES[dt] for dt, shape in _edited_meta(mod, t, edited_bits).values())
        extra += new - old
    return {"source": source, "vision": vision, "extra": extra,
            "total": source + extra - (vision if drop_vision else 0),
            "edited": len(targets), "readers": sum(1 for t in targets.values() if t[0] == "reader")}


def apply_to_quantized(src, dst, dirs: mx.array, strength: float = 1.0, preserve_norm: bool = False,
                       layers=None, read_from: int | None = None, meta: dict | None = None, edited_bits: int = 8,
                       drop_vision: bool = False):
    """Edit an MLX-quantized checkpoint directly: dequantize each target matrix, edit it, and store it again at
    `edited_bits` (8 by default; 5 or 6 to save memory; 16 = keep it unquantized in bf16). Untouched tensors are
    copied byte for byte.

    Why not re-quantize edited matrices at the original 4 bits: on Gemma 4 E4B that lost most of the effect
    (refusal 71% vs 6% for the same edit kept in float16), because 4-bit rounding re-introduces a large part of the
    direction we removed. 8 bits keeps the edit while adding ~0.7 GB for an 8B model. Use quantized_edit_size to
    see what an edit costs before writing it.
    drop_vision=True leaves out the vision tower (text-only model, smaller): its tensors are not written, the
    vision config is removed and model.safetensors.index.json is rebuilt from what was written.
    Only needs the quantized download (~5 GB for an 8B model) and yields the file people actually run."""
    _check_edited_bits(edited_bits)
    src, dst = Path(src), Path(dst)
    if dst.exists() and any(dst.iterdir()):
        raise FileExistsError(f"{dst} is not empty")
    dst.mkdir(parents=True, exist_ok=True)
    cfg, shards, index = _quantized_index(src)
    sandwich = is_sandwich(index)
    d_model = dirs.shape[1]
    dirs = dirs.astype(mx.float32)
    targets = _quantized_targets(cfg, index, d_model, layers, read_from)
    stats = {"edited": 0, "readers": 0, "tensors": len(index), "sandwich_norm": sandwich, "quantized": True,
             "edited_bits": edited_bits, "dropped_vision_tensors": 0}

    def load(k):
        p, h, s0 = index[k]
        return read_tensor(p, h, s0, k)

    def compute(mod):
        kind, m, gs, bits, out_f, in_f = targets[mod]
        W = mx.dequantize(load(mod + ".weight"), load(mod + ".scales"), load(mod + ".biases"), group_size=gs, bits=bits)
        W = W.astype(mx.float32)
        if kind == "writer":
            d = dirs
            name = m.group("name").split("language_model.")[-1]
            norm = POST_NORM.get(name) if sandwich else None
            if norm and (m.group("prefix") + norm + ".weight") in index:
                g = load(m.group("prefix") + norm + ".weight").astype(mx.float32)
                d = unit(dirs * g[None, :])
            new = _orthogonalize_out(W, d, strength, preserve_norm)
        else:
            norm = next((sw if sandwich else pre) for suf, sw, pre in READERS if m.group("name") == suf)
            g = load(m.group("prefix") + norm + ".weight").astype(mx.float32) if norm else None
            new = blind_reader(W, dirs, g, strength)
            stats["readers"] += 1
        stats["edited"] += 1
        if edited_bits >= 16:
            out = {mod + ".weight": new.astype(mx.bfloat16)}
        else:
            wq, sq, bq = mx.quantize(new, group_size=gs, bits=edited_bits)
            out = {mod + ".weight": wq, mod + ".scales": sq.astype(mx.bfloat16), mod + ".biases": bq.astype(mx.bfloat16)}
        mx.eval(list(out.values()))
        return out

    written, total_bytes = {}, 0  # tensor -> shard file, for model.safetensors.index.json
    for sh in shards:
        header, start = read_header(sh)
        order = sorted((k for k in header if k != "__metadata__"), key=lambda k: header[k]["data_offsets"][0])
        # write each edited module's tensors next to each other (offsets are recomputed anyway), so every module is
        # computed once and only one is held in memory; files do not always store weight/scales/biases adjacently
        grouped, seen = [], set()
        for k in order:
            mod = re.sub(r"\.(weight|scales|biases)$", "", k)
            if mod in targets:
                if mod not in seen:
                    seen.add(mod)
                    grouped += [mod + x for x in (".weight", ".scales", ".biases") if mod + x in header]
            else:
                grouped.append(k)
        order = grouped
        # new header: same order, edited tensors with new dtype/shape, offsets recomputed
        plan, newh, off = [], {}, 0
        if "__metadata__" in header:
            newh["__metadata__"] = header["__metadata__"]
        for k in order:
            if drop_vision and SKIP_RE.search(k):
                stats["dropped_vision_tensors"] += 1
                continue
            mod = re.sub(r"\.(weight|scales|biases)$", "", k)
            if mod in targets:
                nm = _edited_meta(mod, targets[mod], edited_bits)
                if k not in nm:  # scales/biases dropped when stored unquantized
                    continue
                dtype, shape = nm[k]
                n = int(np.prod(shape)) * NBYTES[dtype]
                newh[k] = {"dtype": dtype, "shape": shape, "data_offsets": [off, off + n]}
                plan.append((k, mod))
            else:
                a, b = header[k]["data_offsets"]
                newh[k] = {"dtype": header[k]["dtype"], "shape": header[k]["shape"], "data_offsets": [off, off + (b - a)]}
                plan.append((k, None))
            off = newh[k]["data_offsets"][1]
        if not plan:  # every tensor of this shard was left out (a vision-only shard)
            continue
        hjson = json.dumps(newh, separators=(",", ":")).encode()
        hjson += b" " * ((8 - len(hjson) % 8) % 8)
        cache = {}
        with open(sh, "rb") as fin, open(dst / sh.name, "wb") as fout:
            fout.write(struct.pack("<Q", len(hjson)) + hjson)
            for k, mod in plan:
                if mod is None:
                    a, b = header[k]["data_offsets"]
                    fin.seek(start + a)
                    left = b - a
                    while left:
                        chunk = fin.read(min(CHUNK, left))
                        fout.write(chunk)
                        left -= len(chunk)
                    continue
                if mod not in cache:
                    cache = {mod: compute(mod)}  # one module in memory at a time
                t = cache[mod][k]
                raw = np.array(t).astype(np.uint32).tobytes() if newh[k]["dtype"] == "U32" else tensor_bytes(t, newh[k]["dtype"])
                assert len(raw) == newh[k]["data_offsets"][1] - newh[k]["data_offsets"][0], k
                fout.write(raw)
        written.update({k: sh.name for k, _ in plan})
        total_bytes += off
    for f in src.iterdir():
        if f.is_file() and f.suffix != ".safetensors":
            shutil.copy2(f, dst / f.name)
    # per-module quantization so loaders know which matrices are 8-bit (or unquantized)
    c2 = json.loads((dst / "config.json").read_text())
    for key in ("quantization", "quantization_config"):
        if isinstance(c2.get(key), dict):
            for mod, (_, _, gs, _, _, _) in targets.items():
                c2[key][mod] = False if edited_bits >= 16 else {"group_size": gs, "bits": edited_bits}
    if drop_vision:
        c2.pop("vision_config", None)
        if "language_model_only" in c2:  # the model family's own text-only switch (Qwen3.5 / 3.8)
            c2["language_model_only"] = True
    (dst / "config.json").write_text(json.dumps(c2, indent=2))
    idx_path = dst / "model.safetensors.index.json"
    if idx_path.exists():  # keep the weight map in step with what was actually written
        idx = json.loads(idx_path.read_text())
        idx["weight_map"] = dict(sorted(written.items()))
        if isinstance(idx.get("metadata"), dict) and "total_size" in idx["metadata"]:
            idx["metadata"]["total_size"] = total_bytes
        idx_path.write_text(json.dumps(idx, indent=2))
    info = {"tool": "nestgate-unlock", "source": str(src), "strength": strength, "preserve_norm": preserve_norm,
            "directions": int(dirs.shape[0]), "drop_vision": drop_vision, **stats, **(meta or {})}
    (dst / "nestgate_lab.json").write_text(json.dumps(info, indent=1, ensure_ascii=False))
    if stats["edited"] == 0:
        raise RuntimeError("no tensors matched")
    return info


def is_quantized_checkpoint(path) -> bool:
    path = Path(path)
    try:
        cfg = json.loads((path / "config.json").read_text())
    except FileNotFoundError:
        return False
    return bool(cfg.get("quantization"))
