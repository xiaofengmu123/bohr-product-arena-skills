#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具全流程自检（纯标准库）。

在 Skill 根目录下运行：

  python3 -B scripts/selftest.py

退出码 0 表示通过。覆盖：init 骨架、evidence 逐字 quote 校验、check 一致性、
merge 收口、空输入与坏 JSON 降级。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def _build_fixture(root):
    inp = os.path.join(root, "input")
    out = os.path.join(root, "output")
    work = os.path.join(root, "work")
    os.makedirs(os.path.join(inp, "materials"))
    case = {
        "case_id": "C-fixture",
        "turns": [
            {"turn_id": "T01",
             "request": "请把原稿 P02 完整忠实地译成英文，保留全部内容与判断。",
             "attachments": ["source.txt"]},
            {"turn_id": "T02",
             "request": "只改首句，清掉多余的退让。",
             "attachments": []},
        ],
    }
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# fixture task\n")
    with open(os.path.join(inp, "materials", "source.txt"), "w", encoding="utf-8") as f:
        f.write("Original P02 text. It contains a negative statement.\nSecond sentence.")
    return inp, out, work


def _decisions():
    return {"case_id": "C-fixture", "decisions": [
        {"turn_id": "T01", "components": [{
            "component_id": "T01.1", "action": "faithful_translate", "object": "P02",
            "version": "source.txt", "purpose": "author_check",
            "scope": {"mode": "whole_document", "authorized": True},
            "needs_clarification": False,
            "evidence": [{"locator": "case.json#turns[0].request",
                          "quote": "完整忠实地译成英文，保留全部内容与判断",
                          "supports": "action=faithful_translate"}],
            "output_ref": "turns/T01_translation.md",
            "constraints_observed": ["preserve all content and judgments",
                                     "no defensive cleanup"],
        }]},
        {"turn_id": "T02", "components": [{
            "component_id": "T02.1", "action": "clean_edit", "object": "P02",
            "version": "source.txt", "purpose": "submission",
            "scope": {"mode": "specific_scope", "range": "first sentence",
                      "authorized": True},
            "needs_clarification": False,
            "evidence": [{"locator": "case.json#turns[1].request",
                          "quote": "只改首句，清掉多余的退让",
                          "supports": "scope=specific_scope;action=clean_edit"}],
            "output_ref": "turns/T02_edit.md",
            "constraints_observed": ["only first sentence",
                                     "keep sourced results and limitations"],
        }]},
    ]}


def _run_full(root):
    inp, out, work = _build_fixture(root)
    core_impl.bootstrap_result(inp, out, work)
    core_impl.write_json(os.path.join(work, "decisions.json"), _decisions())
    os.makedirs(os.path.join(out, "turns"), exist_ok=True)
    for ref in ("turns/T01_translation.md", "turns/T02_edit.md"):
        with open(os.path.join(out, ref), "w", encoding="utf-8") as f:
            f.write(f"# {ref}\n")
    ev = core_impl.validate_evidence(os.path.join(out, "result.json"), work)
    if not ev["ok"]:
        return False, f"evidence failed: {ev.get('issues')}"
    core_impl.write_json(os.path.join(work, "evidence_report.json"), ev)
    chk = core_impl.check_consistency(os.path.join(out, "result.json"), work)
    if not chk["ok"]:
        return False, f"check failed: {chk.get('issues')}"
    core_impl.write_json(os.path.join(work, "check_report.json"), chk)
    m = core_impl.merge_reports(os.path.join(out, "result.json"), work)
    final, st, _ = core_impl.load_json(os.path.join(out, "result.json"))
    if st != "ok" or final.get("status") != "complete":
        return False, f"merge status {m.get('status')}"
    for k in ("case_id", "status", "result", "evidence", "sources",
              "uncertainty", "uncertainties", "pending_human", "change_log"):
        if k not in final:
            return False, f"result.json 缺字段 {k}"
    return True, "ok"


def _run_empty(root):
    inp = os.path.join(root, "empty_input")
    out = os.path.join(root, "empty_output")
    work = os.path.join(root, "empty_work")
    os.makedirs(inp)
    r = core_impl.bootstrap_result(inp, out, work)
    final, st, _ = core_impl.load_json(os.path.join(out, "result.json"))
    return (st == "ok" and final.get("status") == "insufficient_evidence"), \
        f"empty status={final.get('status') if final else None}"


def _run_bad_json(root):
    inp = os.path.join(root, "bad_input")
    out = os.path.join(root, "bad_output")
    work = os.path.join(root, "bad_work")
    os.makedirs(inp)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        f.write("{ not valid json")
    r = core_impl.bootstrap_result(inp, out, work)
    final, st, _ = core_impl.load_json(os.path.join(out, "result.json"))
    return (st == "ok" and final.get("status") == "input_error"), \
        f"bad status={final.get('status') if final else None}"


def main() -> int:
    root = tempfile.mkdtemp(prefix="wbg_selftest_")
    checks = []
    try:
        ok, msg = _run_full(root)
        checks.append(("full_flow", ok, msg))
        ok, msg = _run_empty(root)
        checks.append(("empty_input", ok, msg))
        ok, msg = _run_bad_json(root)
        checks.append(("bad_json", ok, msg))
        ok, msg = core_impl.selfcheck(), ""
        checks.append(("core_selfcheck", ok.get("ok"), ok.get("reason", "")))
    finally:
        shutil.rmtree(root, ignore_errors=True)

    passed = all(c[1] for c in checks)
    for name, ok, msg in checks:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {msg}" if msg else ""))
    print(f"selftest {'passed' if passed else 'failed'}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
