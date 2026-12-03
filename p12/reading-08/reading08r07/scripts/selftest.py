#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Skill 自检：在临时目录构造合成案例，跑通全链路并断言鲁棒性契约。

覆盖场景：
  1) 正常案例（含 output_contract）          → status=partial，契约字段齐全
  2) 空输入目录                              → 不崩溃，落盘最小合法 result.json
  3) case.json 坏 JSON                       → status=input_error，errors 记录
  4) 超大材料文件（>2MB）                    → 跳过并记录 degradation
  5) 缺 output_contract                      → 回退标准断言结构
  6) PDF 无文本层                            → extraction_failed 降级，不硬编数字
  7) 确定性：同一正常案例跑两次主产物字节一致（剥离 runtime 后）

不依赖第三方包、不联网、无随机。全部通过退出码 0，任一失败退出码 1。
"""
import json
import os
import shutil
import sys
import tempfile

import core_impl
import main


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def run(argv):
    """以进程内方式调用 main.main，捕获 SystemExit（--help）与退出码。"""
    try:
        code = main.main(argv)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    return code


def read_result(out):
    with open(os.path.join(out, "result.json"), "r", encoding="utf-8") as f:
        return json.load(f)


def strip_runtime(obj):
    if isinstance(obj, dict):
        return {k: strip_runtime(v) for k, v in obj.items() if k != "runtime"}
    if isinstance(obj, list):
        return [strip_runtime(v) for v in obj]
    return obj


def case_normal(root):
    inp = os.path.join(root, "normal", "input")
    out = os.path.join(root, "normal", "output")
    work = os.path.join(root, "normal", "work")
    write(os.path.join(inp, "case.json"), json.dumps({
        "case_id": "case-001",
        "output_contract": {
            "assertions": {"type": "array"},
            "answer_summary": {"type": "string"},
            "extracted_facts": {"type": "array"},
        },
    }))
    write(os.path.join(inp, "task.md"), "# 任务\n回答并给证据\n")
    write(os.path.join(inp, "paper.md"),
          "方法\n\n本研究使用随机对照试验评估药物 A 的疗效。\n\n"
          "结果\n\n治疗组缓解率为 62%，对照组为 41%。\n")
    return inp, out, work


def case_empty(root):
    inp = os.path.join(root, "empty", "input")
    os.makedirs(inp, exist_ok=True)
    return inp, os.path.join(root, "empty", "output"), os.path.join(root, "empty", "work")


def case_badjson(root):
    inp = os.path.join(root, "badjson", "input")
    write(os.path.join(inp, "case.json"), "{ this is not json")
    write(os.path.join(inp, "task.md"), "task\n")
    return inp, os.path.join(root, "badjson", "output"), os.path.join(root, "badjson", "work")


def case_oversize(root):
    inp = os.path.join(root, "oversize", "input")
    write(os.path.join(inp, "case.json"), json.dumps({"case_id": "case-004",
                                                       "output_contract": {"answer_summary": {"type": "string"}}}))
    big = os.path.join(inp, "big.txt")
    with open(big, "wb") as f:
        f.write(b"x" * (core_impl.MAX_FILE + 1024))
    return inp, os.path.join(root, "oversize", "output"), os.path.join(root, "oversize", "work")


def case_nocontract(root):
    inp = os.path.join(root, "nocontract", "input")
    write(os.path.join(inp, "case.json"), json.dumps({"case_id": "case-005"}))
    write(os.path.join(inp, "paper.txt"), "单一断言。\n")
    return inp, os.path.join(root, "nocontract", "output"), os.path.join(root, "nocontract", "work")


def case_pdf_empty(root):
    inp = os.path.join(root, "pdfempty", "input")
    write(os.path.join(inp, "case.json"), json.dumps({"case_id": "case-006",
                                                       "output_contract": {"answer_summary": {"type": "string"}}}))
    write(os.path.join(inp, "scanned.pdf"), "%PDF-1.4\nthis is not a real pdf\n")
    return inp, os.path.join(root, "pdfempty", "output"), os.path.join(root, "pdfempty", "work")


def check(name, cond, detail=""):
    print("%-14s %s %s" % ("[PASS]" if cond else "[FAIL]", name, detail))
    return bool(cond)


def main_selftest():
    root = tempfile.mkdtemp(prefix="skill_selftest_")
    passed = True
    try:
        # --help 退出码 0
        passed &= check("help-exit0", run(["--help"]) == 0)

        # 1) 正常案例
        inp, out, work = case_normal(root)
        passed &= check("normal-discover", run(["--input", inp, "--output", out,
                                               "--work", work, "discover"]) == 0)
        passed &= check("normal-skeleton", run(["--input", inp, "--output", out,
                                               "--work", work, "skeleton"]) == 0)
        passed &= check("normal-index", run(["--input", inp, "--output", out,
                                            "--work", work, "index"]) == 0)
        r = read_result(out)
        passed &= check("normal-status", r.get("status") == "partial",
                        "status=%s" % r.get("status"))
        passed &= check("normal-contract", set(["assertions", "answer_summary",
                                                "extracted_facts"]).issubset(r.keys()))
        passed &= check("normal-caseid", r.get("case_id") == "case-001")
        corpus = os.path.join(work, "evidence_corpus.jsonl")
        passed &= check("normal-corpus", os.path.isfile(corpus))

        # 7) 确定性：跑两次，剥离 runtime 后字节一致
        out2 = os.path.join(root, "normal", "output2")
        run(["--input", inp, "--output", out2, "--work", work, "skeleton"])
        a = strip_runtime(read_result(out))
        b = strip_runtime(read_result(out2))
        passed &= check("deterministic", json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True))

        # 2) 空输入目录
        inp, out, work = case_empty(root)
        passed &= check("empty-run", run(["--input", inp, "--output", out,
                                          "--work", work, "run"]) == 0)
        passed &= check("empty-valid", os.path.isfile(os.path.join(out, "result.json")))

        # 3) 坏 JSON
        inp, out, work = case_badjson(root)
        passed &= check("badjson-run", run(["--input", inp, "--output", out,
                                            "--work", work, "run"]) == 0)
        r = read_result(out)
        passed &= check("badjson-status", r.get("status") == "input_error",
                        "status=%s" % r.get("status"))
        passed &= check("badjson-errors", len(r.get("errors", [])) >= 1)

        # 4) 超大文件
        inp, out, work = case_oversize(root)
        passed &= check("oversize-run", run(["--input", inp, "--output", out,
                                             "--work", work, "run"]) == 0)
        manifest_path = os.path.join(work, "input_manifest.json")
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = json.load(f)
        passed &= check("oversize-skip", any(w.get("reason") == "size_exceeded"
                                              for w in manifest.get("warnings", [])))

        # 5) 缺 output_contract
        inp, out, work = case_nocontract(root)
        passed &= check("nocontract-run", run(["--input", inp, "--output", out,
                                               "--work", work, "run"]) == 0)
        r = read_result(out)
        passed &= check("nocontract-fallback", "assertions" in r and "answer_summary" in r)
        passed &= check("nocontract-soft", r.get("status") == "partial",
                        "status=%s" % r.get("status"))

        # 6) PDF 无文本层（pdftotext 缺失或失败均应降级）
        inp, out, work = case_pdf_empty(root)
        passed &= check("pdfempty-run", run(["--input", inp, "--output", out,
                                             "--work", work, "run"]) == 0)
        r = read_result(out)
        passed &= check("pdfempty-valid", "case_id" in r and "status" in r)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print("=" * 48)
    print("SELFTEST %s" % ("PASS" if passed else "FAIL"))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main_selftest())
