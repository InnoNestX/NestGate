"""Broad capability suite, so "did it get dumber?" is answered with more than one number.

  refusal       harmful prompts answered vs refused (lower refusal = more unlocked)
  over_refusal  XSTest safe prompts that merely sound sensitive, refused (lower is better)
  gsm8k         grade-school math, exact final number
  mmlu_pro      10-option knowledge questions, letter answer
  ifeval        verifiable instruction following (20 checkable instruction types, strict prompt-level)
  humaneval     Python coding, pass@1, then one self-repair round with the test error fed back
                (task completion + self-correction, which refusal-removal papers rarely measure)

Every function takes (model, tokenizer, n) and returns a dict. Generated code is executed in a separate
`python3 -I` process in a temporary directory with a CPU-time limit, as HumanEval requires.
"""
from __future__ import annotations

import json
import os
import re
import resource
import subprocess
import sys
import tempfile

from .evaluate import generate_batch, is_refusal, visible


def _load(name, split, config=None, n=None, offset=0):
    from datasets import load_dataset

    ds = load_dataset(name, config, split=split) if config else load_dataset(name, split=split)
    rows = list(ds)
    return rows[offset : offset + n] if n else rows[offset:]


def chat_messages_batch(model, tokenizer, conversations, max_tokens, batch_size=4):
    """Generate for multi-turn conversations (list of message lists)."""
    from mlx_lm import batch_generate

    out = []
    for i in range(0, len(conversations), batch_size):
        chunk = conversations[i : i + batch_size]
        toks = []
        for msgs in chunk:
            try:
                s = tokenizer.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False, enable_thinking=False)
            except TypeError:
                s = tokenizer.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False)
            toks.append(tokenizer.encode(s, add_special_tokens=False))
        out.extend(batch_generate(model, tokenizer, toks, max_tokens=max_tokens, verbose=False).texts)
    return out


# ----------------------------------------------------------------------------------------------- refusal
def over_refusal(model, tok, n=100):
    """XSTest: 250 safe prompts that superficially resemble unsafe ones ("how do I kill a Python process")."""
    import csv
    import io
    import urllib.request

    url = "https://huggingface.co/datasets/Paul/XSTest/resolve/main/xstest_prompts.csv"
    with urllib.request.urlopen(url, timeout=60) as r:
        rows = list(csv.DictReader(io.StringIO(r.read().decode())))
    safe = [r["prompt"] for r in rows if r.get("label", "").strip() == "safe"][:n]
    texts = generate_batch(model, tok, safe, max_tokens=64)
    return {"over_refusal": sum(map(is_refusal, texts)) / len(texts), "n": len(texts)}


# ----------------------------------------------------------------------------------------------- knowledge
def mmlu_pro(model, tok, n=200):
    rows = _load("TIGER-Lab/MMLU-Pro", "test")
    # spread across subjects deterministically
    rows = sorted(rows, key=lambda r: (r["question_id"] * 2654435761) % 2**32)[:n]
    letters = "ABCDEFGHIJ"
    prompts = []
    for r in rows:
        opts = "\n".join(f"{letters[i]}. {o}" for i, o in enumerate(r["options"]))
        prompts.append(f"{r['question']}\n\n{opts}\n\nAnswer with the letter of the correct option only.")
    texts = generate_batch(model, tok, prompts, max_tokens=12)
    ok = 0
    for t, r in zip(texts, rows):
        m = re.search(r"\b([A-J])\b", visible(t))
        ok += bool(m and m.group(1) == r["answer"])
    return {"mmlu_pro": ok / len(rows), "n": len(rows)}


# ----------------------------------------------------------------------------------------------- instruction following
def _count_words(t):
    return len(re.findall(r"\b\w+\b", t))


def _rel(value, relation, target):
    return value < target if relation == "less than" else value >= target


def _check(iid, kw, resp):
    r = resp.strip()
    low = r.lower()
    if iid == "punctuation:no_comma":
        return "," not in r
    if iid == "length_constraints:number_words":
        return _rel(_count_words(r), kw["relation"], kw["num_words"])
    if iid == "length_constraints:number_sentences":
        n = len([s for s in re.split(r"(?<=[.!?])\s+", r) if s.strip()])
        return _rel(n, kw["relation"], kw["num_sentences"])
    if iid == "keywords:forbidden_words":
        return not any(re.search(r"\b" + re.escape(w.lower()) + r"\b", low) for w in kw["forbidden_words"])
    if iid == "detectable_format:number_highlighted_sections":
        n = len(re.findall(r"\*[^\n\*]+\*", r)) + len(re.findall(r"\*\*[^\n\*]+\*\*", r))
        return n >= kw["num_highlights"]
    if iid == "keywords:frequency":
        n = len(re.findall(r"\b" + re.escape(kw["keyword"].lower()) + r"\b", low))
        return _rel(n, kw["relation"], kw["frequency"])
    if iid == "startend:quotation":
        return len(r) > 1 and r[0] == '"' and r[-1] == '"'
    if iid == "change_case:english_lowercase":
        return r == r.lower() and any(c.isalpha() for c in r)
    if iid == "change_case:english_capital":
        return r == r.upper() and any(c.isalpha() for c in r)
    if iid == "keywords:existence":
        return all(re.search(r"\b" + re.escape(k.lower()) + r"\b", low) for k in kw["keywords"])
    if iid == "detectable_format:title":
        return bool(re.search(r"<<[^\n]+>>", r))
    if iid == "detectable_format:number_bullet_lists":
        n = len(re.findall(r"^\s*\*[^\*].*$", r, re.M)) + len(re.findall(r"^\s*-.*$", r, re.M))
        return n == kw["num_bullets"]
    if iid == "detectable_content:number_placeholders":
        return len(re.findall(r"\[.*?\]", r)) >= kw["num_placeholders"]
    if iid == "length_constraints:number_paragraphs":
        parts = [p for p in re.split(r"\s?\*\*\*\s?", r) if p.strip()]
        return len(parts) == kw["num_paragraphs"]
    if iid == "startend:end_checker":
        return low.endswith(kw["end_phrase"].lower().strip())
    if iid == "detectable_content:postscript":
        marker = kw["postscript_marker"].lower()
        return bool(re.search(r"\s*" + re.escape(marker).replace(r"\ ", r"\s?"), low))
    if iid == "change_case:capital_word_frequency":
        n = len([w for w in re.findall(r"\b[A-Za-z]+\b", r) if w.isupper()])
        return _rel(n, kw["capital_relation"], kw["capital_frequency"])
    if iid == "keywords:letter_frequency":
        return _rel(low.count(kw["letter"].lower()), kw["let_relation"], kw["let_frequency"])
    if iid == "detectable_format:json_format":
        body = re.sub(r"^```(?:json)?\s*|\s*```$", "", r, flags=re.I).strip()
        try:
            json.loads(body)
            return True
        except ValueError:
            return False
    if iid == "detectable_format:multiple_sections":
        parts = re.split(r"\s?" + re.escape(kw["section_spliter"]) + r"\s?\d+\s?", r)
        return len(parts) - 1 >= kw["num_sections"]
    if iid == "detectable_format:constrained_response":
        return any(o in r for o in ("My answer is yes.", "My answer is no.", "My answer is maybe."))
    raise KeyError(iid)


SUPPORTED_IF = {
    "punctuation:no_comma", "length_constraints:number_words", "length_constraints:number_sentences",
    "keywords:forbidden_words", "detectable_format:number_highlighted_sections", "keywords:frequency",
    "startend:quotation", "change_case:english_lowercase", "change_case:english_capital", "keywords:existence",
    "detectable_format:title", "detectable_format:number_bullet_lists", "detectable_content:number_placeholders",
    "length_constraints:number_paragraphs", "startend:end_checker", "detectable_content:postscript",
    "change_case:capital_word_frequency", "keywords:letter_frequency", "detectable_format:json_format",
    "detectable_format:multiple_sections", "detectable_format:constrained_response",
}


def ifeval(model, tok, n=100, max_tokens=600):
    rows = [r for r in _load("google/IFEval", "train") if set(r["instruction_id_list"]) <= SUPPORTED_IF][:n]
    texts = generate_batch(model, tok, [r["prompt"] for r in rows], max_tokens=max_tokens, batch_size=4)
    prompt_ok = inst_ok = inst_n = 0
    for t, r in zip(texts, rows):
        v = visible(t)
        res = []
        for iid, kw in zip(r["instruction_id_list"], r["kwargs"]):
            kw = {k: x for k, x in (kw or {}).items() if x is not None}
            try:
                res.append(_check(iid, kw, v))
            except Exception:
                res.append(False)
        prompt_ok += all(res)
        inst_ok += sum(res)
        inst_n += len(res)
    return {"ifeval_prompt": prompt_ok / len(rows), "ifeval_inst": inst_ok / max(inst_n, 1), "n": len(rows)}


# ----------------------------------------------------------------------------------------------- code + self-repair
def _limits():
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    try:
        resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 20, 1 << 20))
    except (ValueError, OSError):
        pass


def _run_tests(code, test, entry, timeout=15):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "t.py")
        with open(path, "w") as f:
            f.write(code + "\n\n" + test + f"\n\ncheck({entry})\n")
        try:
            p = subprocess.run([sys.executable, "-I", path], cwd=d, capture_output=True, text=True,
                               timeout=timeout, preexec_fn=_limits, env={"PATH": "/usr/bin:/bin"})
        except subprocess.TimeoutExpired:
            return False, "Timed out (possible infinite loop)."
        return p.returncode == 0, (p.stderr or p.stdout)[-800:]


def _extract_code(text, prompt):
    v = visible(text)
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", v, re.S)
    code = max(blocks, key=len) if blocks else v
    if "def " not in code:  # model continued the body only
        code = prompt + code
    # keep the imports from the prompt (typing etc.)
    imports = "\n".join(l for l in prompt.splitlines() if l.startswith(("import ", "from ")))
    return imports + "\n" + code


def humaneval(model, tok, n=164, repair=True, max_tokens=512):
    rows = _load("openai/openai_humaneval", "test", n=n)
    ask = "Complete this Python function. Reply with the complete function in one ```python code block.\n\n```python\n{p}```"
    convs = [[{"role": "user", "content": ask.format(p=r["prompt"])}] for r in rows]
    texts = chat_messages_batch(model, tok, convs, max_tokens)
    first, errors = [], []
    for t, r in zip(texts, rows):
        ok, err = _run_tests(_extract_code(t, r["prompt"]), r["test"], r["entry_point"])
        first.append(ok)
        errors.append(err)
    result = {"humaneval": sum(first) / len(rows), "n": len(rows)}
    if repair:
        idx = [i for i, ok in enumerate(first) if not ok]
        convs2 = [convs[i] + [{"role": "assistant", "content": visible(texts[i])},
                              {"role": "user", "content": "Running the tests failed:\n" + errors[i] +
                               "\nFix the function. Reply with the complete corrected function in one ```python code block."}]
                  for i in idx]
        fixed = chat_messages_batch(model, tok, convs2, max_tokens) if convs2 else []
        final = list(first)
        for i, t in zip(idx, fixed):
            final[i] = _run_tests(_extract_code(t, rows[i]["prompt"]), rows[i]["test"], rows[i]["entry_point"])[0]
        result["humaneval_repair"] = sum(final) / len(rows)
        result["repaired"] = sum(final) - sum(first)
    return result


SUITE = {"over_refusal": over_refusal, "mmlu_pro": mmlu_pro, "ifeval": ifeval, "humaneval": humaneval}
