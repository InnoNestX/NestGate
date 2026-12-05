"""Paired comparison of two runs on the same questions (McNemar's exact test).

usage: python -m nestgate_lab.paired A.json B.json [--test mmlu_pro]
Uses per-question results ("items") saved by httpbench; only questions answered in both runs are compared.
"""
import argparse
import json
from math import comb


def mcnemar(b, c):
    """two-sided exact p-value for b vs c discordant pairs"""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--test", default="mmlu_pro")
    ap.add_argument("--key", default="items", help="per-question field: items (default) or items_repair")
    x = ap.parse_args()
    A = json.load(open(x.a))[x.test][x.key]
    B = json.load(open(x.b))[x.test][x.key]
    common = sorted(set(A) & set(B))
    a_only = sum(1 for q in common if A[q] and not B[q])
    b_only = sum(1 for q in common if B[q] and not A[q])
    acc_a = sum(A[q] for q in common) / len(common)
    acc_b = sum(B[q] for q in common) / len(common)
    p = mcnemar(a_only, b_only)
    print(json.dumps({"test": x.test, "questions": len(common), "A": round(acc_a, 4), "B": round(acc_b, 4), "B_minus_A": round(acc_b - acc_a, 4),
                      "only_A_right": a_only, "only_B_right": b_only, "p_value": round(p, 4),
                      "significant": p < 0.05}, ensure_ascii=False))


if __name__ == "__main__":
    main()
