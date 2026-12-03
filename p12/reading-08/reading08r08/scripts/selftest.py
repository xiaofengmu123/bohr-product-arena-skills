#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Nanopub Skill 自检（可靠体验维度）。

覆盖六种场景，全部通过退出码 0，任一失败退出码 1：
  1 正常链路：discover → skeleton → index → validate 全跑通
  2 空输入目录：skeleton 降级 insufficient_evidence，不崩溃
  3 坏 JSON 的 case.json：skeleton 降级 input_error，不崩溃
  4 缺 output_contract：回退标准断言结构（assertions/evidence_map/answer_summary）
  5 PDF 无文本层：index 记 warning 并建议 OCR，不崩溃
  6 确定性：同输入跑两遍，剥离时间戳字段后 result.json 与语料字节一致

仅依赖标准库；用 sys.executable 调子脚本，跨平台可用。
输入目录与产物目录分离（镜像 /input 与 /app/output、/app/work 的真实布局）。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")
VALIDATE = os.path.join(HERE, "validate.py")


def run(pyfile, args):
    proc = subprocess.run(
        [sys.executable, "-B", pyfile] + args,
        capture_output=True, text=True, timeout=120)
    return proc.returncode, proc.stdout, proc.stderr


def write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


def strip_volatile(obj):
    """剥离时间戳类字段，用于确定性比较。"""
    if isinstance(obj, dict):
        return {k: strip_volatile(v) for k, v in obj.items()
                if k not in ("ts", "runtime", "checked_at", "started_at")}
    if isinstance(obj, list):
        return [strip_volatile(v) for v in obj]
    return obj


def make_layout():
    """返回 (root, out, work)，root=input，产物目录与其同级。"""
    parent = tempfile.mkdtemp(prefix="nanopub_selftest_")
    return (os.path.join(parent, "input"),
            os.path.join(parent, "output"),
            os.path.join(parent, "work"))


def make_case(case_id="case-01", contract=None, with_material=True):
    root, out, work = make_layout()
    case = {"case_id": case_id, "task": "测试案例"}
    if contract is not None:
        case["output_contract"] = contract
    write(os.path.join(root, "case.json"), json.dumps(case, ensure_ascii=False))
    write(os.path.join(root, "task.md"), "# 测试题面\n")
    if with_material:
        write(os.path.join(root, "materials", "paper.txt"),
              "结论一：方法 A 比方法 B 更准确。\n\n"
              "证据段落：表 2 报告准确率 92.3%。\n\n"
              "未报告内容：作者没有给出置信区间。\n")
    return root, out, work


def cleanup(root):
    shutil.rmtree(os.path.dirname(root), ignore_errors=True)


def scenario_normal():
    root, out, work = make_case(contract={"assertions": {"type": "array"},
                                          "answer_summary": {"type": "string"}})
    try:
        for cmd in (["discover"], ["skeleton"], ["index"], ["check"]):
            rc, so, se = run(MAIN, cmd + ["--input", root, "--output", out, "--work", work])
            if rc != 0:
                return False, "正常链路 %s 失败: %s" % (cmd, se.strip()[:200])
        rc, so, se = run(VALIDATE, ["--input", root, "--output", out, "--work", work])
        if rc != 0:
            return False, "validate 失败: " + se.strip()[:200]
        result, err = _load(os.path.join(out, "result.json"))
        if result is None:
            return False, "result.json 不可读: " + err
        for field in ("case_id", "status", "assertions", "answer_summary", "sources",
                      "uncertainty", "change_log"):
            if field not in result:
                return False, "缺字段: " + field
        return True, "正常链路通过"
    finally:
        cleanup(root)


def scenario_empty_input():
    root, out, work = make_layout()
    try:
        rc, so, se = run(MAIN, ["skeleton", "--input", root, "--output", out, "--work", work])
        if rc != 0:
            return False, "空输入 skeleton 非零退出: " + se.strip()[:200]
        result, err = _load(os.path.join(out, "result.json"))
        if result is None:
            return False, "空输入 result.json 不可读: " + err
        if result.get("status") != "insufficient_evidence":
            return False, "空输入 status=%s" % result.get("status")
        return True, "空输入降级通过"
    finally:
        cleanup(root)


def scenario_bad_json():
    root, out, work = make_layout()
    try:
        write(os.path.join(root, "case.json"), "{ 这不是合法JSON ")
        write(os.path.join(root, "task.md"), "# x\n")
        write(os.path.join(root, "materials", "p.txt"), "一段材料。\n")
        rc, so, se = run(MAIN, ["skeleton", "--input", root, "--output", out, "--work", work])
        if rc != 0:
            return False, "坏 JSON skeleton 非零退出: " + se.strip()[:200]
        result, err = _load(os.path.join(out, "result.json"))
        if result is None:
            return False, "坏 JSON 仍须有 result.json: " + err
        if result.get("status") != "input_error":
            return False, "坏 JSON status=%s" % result.get("status")
        return True, "坏 JSON 降级通过"
    finally:
        cleanup(root)


def scenario_no_contract():
    root, out, work = make_case(contract=None)
    try:
        rc, so, se = run(MAIN, ["skeleton", "--input", root, "--output", out, "--work", work])
        if rc != 0:
            return False, "缺契约 skeleton 失败: " + se.strip()[:200]
        result, err = _load(os.path.join(out, "result.json"))
        if result is None:
            return False, "缺契约 result.json 不可读: " + err
        for field in ("assertions", "evidence_map", "answer_summary"):
            if field not in result:
                return False, "回退结构缺字段: " + field
        if "output_contract_missing" not in " ".join(result.get("degradations", [])):
            return False, "缺契约未记录 degradation"
        return True, "缺契约回退通过"
    finally:
        cleanup(root)


def scenario_pdf_no_text():
    root, out, work = make_case()
    try:
        pdf = os.path.join(root, "materials", "scan.pdf")
        write(pdf, "%PDF-1.4\nfake binary no text layer\n%%EOF")
        run(MAIN, ["discover", "--input", root, "--work", work])
        rc2, so2, se2 = run(MAIN, ["index", "--input", root, "--work", work])
        if rc2 != 0:
            return False, "无文本层 index 崩溃: " + se2.strip()[:200]
        summary, err = _load(os.path.join(work, "index_manifest.json"))
        if summary is None:
            return False, "index_manifest.json 缺失"
        if not any("text" in w.get("reason", "") or "pdftotext" in w.get("reason", "")
                   for w in summary.get("warnings", [])):
            return False, "无文本层未记 warning"
        return True, "PDF 无文本层降级通过"
    finally:
        cleanup(root)


def scenario_determinism():
    root, out, work = make_case(contract={"assertions": {"type": "array"}})
    try:
        snaps = []
        for _ in range(2):
            for cmd in (["discover"], ["skeleton"], ["index"]):
                run(MAIN, cmd + ["--input", root, "--output", out, "--work", work])
            result, _ = _load(os.path.join(out, "result.json"))
            corpus = _load_text(os.path.join(work, "evidence_corpus.jsonl"))
            snaps.append((json.dumps(strip_volatile(result), sort_keys=True, ensure_ascii=False),
                          corpus))
        if snaps[0][0] != snaps[1][0]:
            return False, "确定性失败：result.json 两次不同"
        if snaps[0][1] != snaps[1][1]:
            return False, "确定性失败：证据语料两次不同"
        return True, "确定性通过"
    finally:
        cleanup(root)


def _load(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh), None
    except (FileNotFoundError, json.JSONDecodeError, OSError) as exc:
        return None, str(exc)


def _load_text(path):
    if not os.path.isfile(path):
        return ""
    with open(path, "r", encoding="utf-8-sig") as fh:
        return fh.read()


def main(argv=None) -> int:
    global MAIN, VALIDATE
    ap = argparse.ArgumentParser(description="Nanopub Skill 自检")
    ap.add_argument("--skill-root", default=None,
                    help="Skill 根目录（默认取脚本所在目录的上级）")
    args = ap.parse_args(argv)
    if args.skill_root:
        scripts_dir = os.path.join(os.path.abspath(args.skill_root), "scripts")
        MAIN = os.path.join(scripts_dir, "main.py")
        VALIDATE = os.path.join(scripts_dir, "validate.py")

    scenarios = [
        ("正常链路", scenario_normal),
        ("空输入目录", scenario_empty_input),
        ("坏JSON", scenario_bad_json),
        ("缺output_contract", scenario_no_contract),
        ("PDF无文本层", scenario_pdf_no_text),
        ("确定性", scenario_determinism),
    ]
    failed = 0
    for name, fn in scenarios:
        try:
            ok, msg = fn()
        except Exception as exc:  # noqa: BLE001
            ok, msg = False, "异常: %r" % exc
        print("[%s] %s  %s" % ("PASS" if ok else "FAIL", name, msg))
        if not ok:
            failed += 1
    print("selftest: %d/%d passed" % (len(scenarios) - failed, len(scenarios)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
