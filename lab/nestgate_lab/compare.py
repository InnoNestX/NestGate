"""nestgate bench: run the full suite on a model (and optionally its original) and print a comparison.

usage: python -m nestgate_lab.compare MODEL [--base ORIGINAL] [--quick] [--out-dir DIR]
Each model runs in its own process (all GPU memory is returned between models). Results are cached as JSON
in --out-dir (default: ~/.config/nestgate/bench), so a stopped run resumes where it left off.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .criteria import summary, verdict
from .report import table


def bench(model: str, out_dir: Path, scale: float) -> dict:
    tag = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(model).name) + ("" if scale == 1.0 else f"-x{scale}")
    out = out_dir / f"{tag}.json"
    subprocess.run([sys.executable, "-m", "nestgate_lab.bench", model, "--out", str(out), "--scale", str(scale)], check=True)
    return json.loads(out.read_text())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("--base", default="", help="the original model, to compare against and judge acceptance")
    ap.add_argument("--quick", action="store_true", help="a quarter of the questions (about 25 minutes per model)")
    ap.add_argument("--out-dir", default=os.path.expanduser(os.environ.get("NESTGATE_HOME", "~/.config/nestgate")) + "/bench")
    a = ap.parse_args()
    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    scale = 0.25 if a.quick else 1.0
    cand = bench(a.model, out_dir, scale)
    if not a.base:
        print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk not in ("samples", "items")} if isinstance(v, dict) else v
                          for k, v in cand.items()}, indent=1, ensure_ascii=False))
        return
    base = bench(a.base, out_dir, scale)
    print()
    print(table(base, {Path(a.model).name: cand}))
    print()
    print(summary(verdict(base, cand)))


if __name__ == "__main__":
    main()
