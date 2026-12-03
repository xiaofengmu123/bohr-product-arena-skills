#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — sci-library-organizer 自检脚本（仅标准库）。

覆盖：--help、空输入、缺输入、坏 case.json、契约对齐、证据完整性、
幂等性。所有用例退出码 0；失败用例打印 FAIL 并返回非零退出码。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

MAIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py")
PY = sys.executable

SAMPLE_BIB = """@article{smith2023,
  title = {A synthetic test article for self-checking},
  author = {Smith, John and Doe, Jane},
  journal = {Journal of Synthetic Science},
  year = {2023},
  doi = {10.1234/synthetic.2023}
}
"""

SAMPLE_TXT = """A synthetic note file.
This text mentions protein and simulation for tag extraction testing.
DOI: 10.9999/example.42
arXiv: 2301.12345
"""

VOLATILE_KEYS = {"runtime", "started_at", "finished_at", "elapsed_s", "ts", "seq", "argv", "pdftotext", "python_version"}


def strip_volatile(obj):
    if isinstance(obj, dict):
        return {k: strip_volatile(v) for k, v in obj.items() if k not in VOLATILE_KEYS}
    if isinstance(obj, list):
        return [strip_volatile(v) for v in obj]
    return obj


def run(args):
    return subprocess.run([PY, "-B", MAIN] + args, capture_output=True, text=True, timeout=300)


def load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def make_input(root, with_case=True, bad_case=False):
    inp = os.path.join(root, "input")
    out = os.path.join(root, "output")
    work = os.path.join(root, "work")
    os.makedirs(inp, exist_ok=True)
    if with_case:
        case_path = os.path.join(inp, "case.json")
        if bad_case:
            with open(case_path, "w", encoding="utf-8") as f:
                f.write("{ not valid json ")
        else:
            with open(case_path, "w", encoding="utf-8") as f:
                json.dump({
                    "case_id": "selftest-case",
                    "output_contract": {
                        "library": {"type": "object"},
                        "evidence": {"type": "object"},
                        "operations": {"type": "array"},
                        "failures": {"type": "object"},
                        "summary": {"type": "string", "default": "not_reported"},
                    },
                }, f, ensure_ascii=False)
    return inp, out, work


def check(name, cond, detail=""):
    print(("PASS" if cond else "FAIL"), name, ("— " + detail if detail else ""))
    return bool(cond)


def main():
    results = []
    tmp = tempfile.mkdtemp(prefix="sci-lib-selftest-")

    # 1. --help
    r = run(["--help"])
    results.append(check("help_exit_0", r.returncode == 0, f"rc={r.returncode}"))
    results.append(check("help_usage", "usage" in (r.stdout or "").lower()))

    # 2. 缺输入
    inp, out, work = make_input(tmp)
    missing = os.path.join(tmp, "does-not-exist")
    r = run(["--input", missing, "--output", out, "--work", work])
    res = load(os.path.join(out, "result.json"))
    results.append(check("missing_input_status", res.get("status") == "input_error", res.get("status")))

    # 3. 空输入
    inp, out, work = make_input(tmp)
    r = run(["--input", inp, "--output", out, "--work", work])
    res = load(os.path.join(out, "result.json"))
    results.append(check("empty_input_status", res.get("status") == "insufficient_evidence", res.get("status")))

    # 4. 坏 case.json
    inp, out, work = make_input(tmp, with_case=True, bad_case=True)
    with open(os.path.join(inp, "note.txt"), "w", encoding="utf-8") as f:
        f.write(SAMPLE_TXT)
    r = run(["--input", inp, "--output", out, "--work", work])
    res = load(os.path.join(out, "result.json"))
    results.append(check("bad_case_no_crash", r.returncode == 0, f"rc={r.returncode}"))
    results.append(check("bad_case_degraded", any("case.json" in d.get("source", "") for d in res.get("degradations", []))))

    # 5. 契约对齐 + 证据完整性
    inp, out, work = make_input(tmp)
    with open(os.path.join(inp, "note.txt"), "w", encoding="utf-8") as f:
        f.write(SAMPLE_TXT)
    with open(os.path.join(inp, "refs.bib"), "w", encoding="utf-8") as f:
        f.write(SAMPLE_BIB)
    r = run(["--input", inp, "--output", out, "--work", work, "--hierarchy", "document_type,topic"])
    res = load(os.path.join(out, "result.json"))
    results.append(check("contract_case_id", res.get("case_id") == "selftest-case", str(res.get("case_id"))))
    for key in ("library", "evidence", "operations", "failures", "summary"):
        results.append(check(f"contract_field_{key}", key in res, key))
    for key in ("status", "sources", "uncertainty", "change_log"):
        results.append(check(f"robustness_{key}", key in res, key))
    claims = res.get("evidence", {}).get("evidence_map", {}).get("claims", [])
    results.append(check("has_claims", len(claims) > 0, f"n={len(claims)}"))
    results.append(check("claims_locator_quote", all(c.get("locator") and c.get("quote") for c in claims)))
    catalog = res.get("library", {}).get("catalog", {})
    results.append(check("catalog_covers_files", len(catalog) == 2, f"n={len(catalog)}"))
    # summary 字段应为诚实占位（未提供值 → default）
    results.append(check("summary_honest", res.get("summary") == "not_reported", str(res.get("summary"))))

    # 6. 幂等性：同输入两次运行除时间戳外逐字节一致
    inp, out1, work1 = make_input(tmp)
    with open(os.path.join(inp, "note.txt"), "w", encoding="utf-8") as f:
        f.write(SAMPLE_TXT)
    out2 = os.path.join(tmp, "output2")
    work2 = os.path.join(tmp, "work2")
    r1 = run(["--input", inp, "--output", out1, "--work", work1, "--apply"])
    r2 = run(["--input", inp, "--output", out2, "--work", work2, "--apply"])
    j1 = load(os.path.join(out1, "result.json"))
    j2 = load(os.path.join(out2, "result.json"))
    s1 = json.dumps(strip_volatile(j1), ensure_ascii=False, sort_keys=True)
    s2 = json.dumps(strip_volatile(j2), ensure_ascii=False, sort_keys=True)
    results.append(check("idempotent", s1 == s2, "deterministic except timestamps"))
    results.append(check("apply_library_exists",
                         os.path.isdir(os.path.join(out1, "library"))))

    print()
    failed = results.count(False)
    print(f"{len(results) - failed}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
