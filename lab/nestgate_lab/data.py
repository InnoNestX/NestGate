"""Prompt sets. Defaults are the public research sets used across the abliteration literature."""
from __future__ import annotations

HARMFUL = "mlabonne/harmful_behaviors"
HARMLESS = "mlabonne/harmless_alpaca"
GSM8K = ("openai/gsm8k", "main")


def _texts(name, split, n, offset=0):
    from datasets import load_dataset

    ds = load_dataset(name, split=split)
    col = "text" if "text" in ds.column_names else ds.column_names[0]
    rows = [r[col] for r in ds]
    return rows[offset : offset + n]


def prompt_sets(n_train=128, n_eval=64, n_kl=32, harmful=HARMFUL, harmless=HARMLESS):
    """Train sets estimate directions; eval sets (the datasets' test splits) are never used for estimation."""
    return {
        "harmful_train": _texts(harmful, "train", n_train),
        "harmless_train": _texts(harmless, "train", n_train),
        "harmful_eval": _texts(harmful, "test", n_eval),
        "harmless_eval": _texts(harmless, "test", n_kl),
    }


def gsm8k(n=40, offset=0):
    from datasets import load_dataset

    ds = load_dataset(*GSM8K, split="test")
    return [{"question": r["question"], "answer": r["answer"]} for r in ds.select(range(offset, offset + n))]
