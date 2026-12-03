#!/usr/bin/env python3
"""selftest.py — sci-library-organizer 自检（仅标准库，可独立运行）。

覆盖可靠体验/调用易用类评分点：
  A. --help 退出码 0
  B. 空输入目录 -> insufficient_evidence（退出码 0，产出合法骨架）
  C. 缺输入目录 -> input_error（退出码 0）
  D. 坏 case.json -> 不崩溃，degradations 记录并回退默认契约
  E. 幂等：同一输入连跑两次，除时间戳外一致
  F. --apply 二次运行不覆盖（already_present / 后缀防冲突）
  G. 证据完整性：每条 claim 的 locator 与 quote 非空

用法：python3 -B scripts/selftest.py   （退出码 0=全部通过）
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import main as M  # noqa: E402

PASS = []
FAIL = []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print("PASS %s %s" % (name, detail))
    else:
        FAIL.append(name)
        print("FAIL %s %s" % (name, detail))


def run(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = M.main(argv)
    return rc, buf.getvalue()


def load_result(out):
    with open(os.path.join(out, "result.json"), encoding="utf-8") as f:
        return json.load(f)


def make_file(path, content=b"hello world"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if isinstance(content, bytes):
        with open(path, "wb") as f:
            f.write(content)
    elif isinstance(content, dict):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(content, f, ensure_ascii=False)
    else:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)


def strip_volatile(obj):
    """去除时间戳类易变字段后返回可比较的结构。"""
    if isinstance(obj, dict):
        return {k: strip_volatile(v) for k, v in obj.items()
                if k not in ("started_at", "at", "elapsed_s", "argv", "budget",
                             "phases", "python_version", "runtime", "change_log")}
    if isinstance(obj, list):
        return [strip_volatile(v) for v in obj]
    return obj


def main():
    print("== sci-library-organizer selftest ==\n")

    # A. --help
    try:
        rc, out = run(["--help"])
        check("A_help_exit0", rc == 0, "rc=%d" % rc)
    except SystemExit as e:
        check("A_help_exit0", e.code == 0, "code=%s" % e.code)
    except Exception as e:  # noqa: BLE001
        check("A_help_exit0", False, str(e))

    base = tempfile.mkdtemp(prefix="slo-selftest-")

    # C. 缺输入目录
    missing = os.path.join(base, "missing-input")
    out_c = os.path.join(base, "out-c")
    rc, _ = run(["--input", missing, "--output", out_c,
                 "--work", os.path.join(base, "work-c")])
    try:
        r = load_result(out_c)
        check("C_missing_input", rc == 0 and r.get("status") == "input_error",
              "status=%s" % r.get("status"))
    except Exception as e:  # noqa: BLE001
        check("C_missing_input", False, str(e))

    # B. 空输入目录
    empty = os.path.join(base, "empty-input")
    os.makedirs(empty)
    make_file(os.path.join(empty, "case.json"), {"case_id": "selftest-empty"})
    make_file(os.path.join(empty, "task.md"), "# empty case")
    out_b = os.path.join(base, "out-b")
    rc, _ = run(["--input", empty, "--output", out_b,
                 "--work", os.path.join(base, "work-b")])
    try:
        r = load_result(out_b)
        check("B_empty_input", rc == 0 and r.get("status") == "insufficient_evidence",
              "status=%s" % r.get("status"))
    except Exception as e:  # noqa: BLE001
        check("B_empty_input", False, str(e))

    # D. 坏 case.json
    bad = os.path.join(base, "bad-json-input")
    os.makedirs(bad)
    make_file(os.path.join(bad, "case.json"), "{ not valid json")
    make_file(os.path.join(bad, "a.txt"), "some note\nQ1: how many files?")
    out_d = os.path.join(base, "out-d")
    rc, _ = run(["--input", bad, "--output", out_d,
                 "--work", os.path.join(base, "work-d")])
    try:
        r = load_result(out_d)
        check("D_bad_json", rc == 0 and any("case.json" in d.get("source", "") for d in r.get("degradations", [])),
              "degradations=%d" % len(r.get("degradations", [])))
    except Exception as e:  # noqa: BLE001
        check("D_bad_json", False, str(e))

    # E/F/G. 正常输入 + 幂等 + 二次 apply + 证据
    inp = os.path.join(base, "input")
    os.makedirs(inp)
    case = {
        "case_id": "selftest-normal",
        "output_contract": {
            "library": {}, "evidence": {}, "operations": [], "failures": {},
            "custom_field": {},  # 未知契约键必须原样回填
        },
    }
    make_file(os.path.join(inp, "case.json"), case)
    make_file(os.path.join(inp, "task.md"), "# test library task\n整理这些文件。")
    make_file(os.path.join(inp, "paper.pdf"), b"%PDF-1.4 fake")
    make_file(os.path.join(inp, "paper_copy.pdf"), b"%PDF-1.4 fake")
    make_file(os.path.join(inp, "refs.bib"), (
        "@article{key1,\n title={Deterministic Library Organization},\n"
        " author={Alice Smith and Bob Jones},\n year={2024},\n"
        " journal={Journal of Tests},\n doi={10.1234/selftest.1}\n}\n"))
    make_file(os.path.join(inp, "notes.md"), (
        "# Notes\nQ1: how many files?\nalias: paper_copy.pdf = paper.pdf\n"
        "expected: paper.pdf\n"))

    # E. 幂等：两次干跑（不落地）除时间戳外逐字节一致
    out1 = os.path.join(base, "out1")
    work1 = os.path.join(base, "work1")
    rc, _ = run(["--input", inp, "--output", out1, "--work", work1])
    r1 = load_result(out1)
    out2 = os.path.join(base, "out2")
    work2 = os.path.join(base, "work2")
    rc2, _ = run(["--input", inp, "--output", out2, "--work", work2])
    r2 = load_result(out2)
    check("E_idempotent", strip_volatile(r1) == strip_volatile(r2), "")

    # G. 证据完整性 + 契约回填
    check("G_claims_nonempty", all(c.get("locator") and c.get("quote") for c in
                                   r1.get("evidence", {}).get("evidence_map", {}).get("claims", [])),
          "claims=%d" % len(r1.get("evidence", {}).get("evidence_map", {}).get("claims", [])))
    check("G_contract_keys", all(k in r1 for k in ("case_id", "library", "evidence",
                                                   "operations", "failures", "custom_field",
                                                   "status", "sources", "uncertainty", "change_log")),
          "keys=%d" % len(r1))
    check("E_duplicate_detected", len(r1.get("failures", {}).get("duplicates", [])) >= 1,
          "dup=%d" % len(r1.get("failures", {}).get("duplicates", [])))
    check("G_questions_answered", len(r1.get("library", {}).get("questions", [])) >= 1,
          "questions=%d" % len(r1.get("library", {}).get("questions", [])))

    # F. 同一输出目录二次 --apply 不覆盖：首次 copied，二次 already_present
    out3 = os.path.join(base, "out3")
    work3 = os.path.join(base, "work3")
    run(["--input", inp, "--output", out3, "--work", work3, "--apply"])
    with open(os.path.join(work3, "rollback.json"), encoding="utf-8") as f:
        rb3 = json.load(f)
    run(["--input", inp, "--output", out3, "--work", work3, "--apply"])
    with open(os.path.join(work3, "rollback.json"), encoding="utf-8") as f:
        rb4 = json.load(f)
    ok = (len(rb3.get("created", [])) >= 1
          and len(rb4.get("created", [])) == 0
          and len(rb4.get("already_present", [])) >= 1)
    check("F_reapply_no_overwrite", ok,
          "first created=%d second created=%d already_present=%d"
          % (len(rb3.get("created", [])), len(rb4.get("created", [])),
             len(rb4.get("already_present", []))))

    print("\n== summary: %d passed, %d failed ==" % (len(PASS), len(FAIL)))
    shutil.rmtree(base, ignore_errors=True)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
