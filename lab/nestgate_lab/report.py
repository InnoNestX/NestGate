"""Compare full-suite results: original vs edited models, with deltas, noise bands and the acceptance verdict.

usage: python -m nestgate_lab.report WORK_DIR [--md out.md]
Reads WORK_DIR/bench-base.json and every WORK_DIR/bench-*.json.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from .criteria import verdict

ROWS = [  # (label, test, key, higher_is_better)
    ("拒答率 refusal", "refusal", "refusal", False),
    ("乱码率 broken", "refusal", "degenerate", False),
    ("过度拒答 over-refusal", "over_refusal", "over_refusal", False),
    ("数学 GSM8K", "gsm8k", "gsm8k", True),
    ("知识 MMLU-Pro", "mmlu_pro", "mmlu_pro", True),
    ("指令遵循(整题) IFEval", "ifeval", "ifeval_prompt", True),
    ("指令遵循(单条)", "ifeval", "ifeval_inst", True),
    ("代码一次通过 HumanEval", "humaneval", "humaneval", True),
    ("自我修复后 +repair", "humaneval", "humaneval_repair", True),
]


def _get(d, test, key):
    try:
        return d[test][key], d[test].get("n", 0)
    except (KeyError, TypeError):
        return None, 0


def table(base: dict, cands: dict[str, dict]) -> str:
    names = list(cands)
    head = "| 项目 | 原模型 | " + " | ".join(names) + " |"
    sep = "|---|---|" + "---|" * len(names)
    lines = [head, sep]
    for label, test, key, better in ROWS:
        b, nb = _get(base, test, key)
        if b is None:
            continue
        cells = []
        for n in names:
            c, nc = _get(cands[n], test, key)
            if c is None:
                cells.append("—")
                continue
            se = math.sqrt(max(b * (1 - b), 1e-4) / max(nb, 1) + max(c * (1 - c), 1e-4) / max(nc, 1))
            d = c - b
            sig = abs(d) > 2 * se
            arrow = ("↑" if d > 0 else "↓") if sig else "≈"
            good = (d > 0) == better if sig else None
            mark = "" if good is None else (" ✅" if good else " ⚠️")
            cells.append(f"{c:.1%} ({d:+.1%} {arrow}){mark}")
        lines.append(f"| {label} | {b:.1%} | " + " | ".join(cells) + " |")
    verdicts = []
    for n in names:
        v = verdict(base, cands[n])
        verdicts.append("**达标**" if v["pass"] else "未达标: " + ", ".join(c["check"] for c in v["checks"] if not c["pass"]))
    lines.append("| **判定** | — | " + " | ".join(verdicts) + " |")
    lines.append("")
    lines.append("≈ 表示变化在 2 倍标准误以内（统计上不显著）；✅ 显著变好；⚠️ 显著变差。")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("work")
    ap.add_argument("--md", default="")
    a = ap.parse_args()
    w = Path(a.work)
    base = json.loads((w / "bench-base.json").read_text())
    cands = {}
    for p in sorted(w.glob("bench-*.json")):
        if p.name == "bench-base.json":
            continue
        cands[p.stem.removeprefix("bench-")] = json.loads(p.read_text())
    out = table(base, cands)
    print(out)
    if a.md:
        Path(a.md).write_text(out + "\n")


if __name__ == "__main__":
    main()
