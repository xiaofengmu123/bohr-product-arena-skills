#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检（仅 Python 标准库）。

覆盖：骨架落盘、契约回显、防御扫描、提纲状态识别、清洁正文校验、
字数范围、溯源校验、报告合并、空输入与坏 JSON 降级、selfcheck。
退出码 0 表示通过。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="discussion_skill_selftest_")
    failures = []

    def check(cond, msg):
        if not cond:
            failures.append(msg)

    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(inp)
        os.makedirs(out)
        os.makedirs(work)

        case = {
            "case_id": "case-selftest-001",
            "output_contract": {
                "deliverable": {"path": "discussion.md", "format": "markdown"},
                "fact_source_map": {"path": "claim_map.json", "format": "json"},
                "version_limits": {"diff": [], "pending_human": [], "gaps": [], "anomalies": []},
            },
            "requirements": {"word_range": [50, 400], "style": "学术讨论"},
        }
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            json.dump(case, f, ensure_ascii=False)
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write("# 任务\n文体为学术讨论，字数 50-400 字。\n")
        with open(os.path.join(inp, "records.md"), "w", encoding="utf-8") as f:
            f.write("记录：样本量 n=30；组间差异 p=0.02；本研究仅分析成人队列。\n")
        with open(os.path.join(inp, "outline.md"), "w", encoding="utf-8") as f:
            f.write("提纲：结果观察到组间差异（已有证据）；会不会还有别的因素（待核实）；"
                    "下一步建议扩大样本（未来工作）。\n")

        # 1) bootstrap：骨架落盘 + 契约回显
        rep = C.bootstrap_result(inp, out, work)
        check(rep.get("status") == "partial",
              "bootstrap status should be partial, got %s" % rep.get("status"))
        check(os.path.exists(os.path.join(out, "result.json")), "result.json missing")
        r, _ = C.read_json(os.path.join(out, "result.json"), None)
        check(isinstance(r, dict) and r.get("case_id") == "case-selftest-001",
              "case_id mismatch")
        for k in ("status", "sources", "uncertainty", "pending_human", "change_log"):
            check(k in r, "fixed field missing: %s" % k)
        for k in case["output_contract"]:
            check(k in r, "contract key not echoed: %s" % k)

        # 2) scan：防御候选 + 提纲来源状态
        srep = C.run_scan(inp, work)
        check(isinstance(srep.get("defensive_candidates"), list), "scan defensive list missing")
        statuses = [i.get("status") for i in srep.get("outline_items", [])]
        check(any(isinstance(s, list) and "unverified" in s for s in statuses),
              "outline scan should detect 待核实")
        check(any(isinstance(s, list) and "future" in s for s in statuses),
              "outline scan should detect 未来工作")

        # 3) check：清洁正文 / 内联标记 / 防御性表达 / 字数
        draft = os.path.join(out, "discussion.md")
        body = ("# 讨论\n\n研究观察到组间差异（p=0.02），本研究仅分析成人队列。\n\n"
                "本文并不声称适用于所有人群，会不会还有别的因素尚待核实 [S:C1]。\n\n"
                + "研究观察到" * 20 + "\n")
        with open(draft, "w", encoding="utf-8") as f:
            f.write(body)
        claim_map = {
            "case_id": "case-selftest-001",
            "claims": [
                {"claim_id": "C1", "kind": "fact", "locator": {"file": "records.md", "span": "L1"},
                 "quote": "p=0.02", "strength": "observed", "disposition": "keep"},
                {"claim_id": "C2", "kind": "fact", "locator": {"file": "records.md", "span": "L1"},
                 "quote": "仅分析成人队列", "strength": "observed", "disposition": "keep"},
                {"claim_id": "C3", "kind": "unverified", "locator": {"file": "outline.md"},
                 "quote": "会不会还有别的因素", "disposition": "mark_unverified"},
            ],
            "gaps": [],
        }
        C.write_json(os.path.join(work, "claim_map.json"), claim_map)
        crep = C.run_check(draft, os.path.join(work, "claim_map.json"),
                           os.path.join(out, "result.json"), work)
        check(crep.get("exists") is True, "draft should exist")
        check(any(i.get("code") == "inline_marker" for i in crep.get("issues", [])),
              "inline [S:] marker should be flagged")
        check(any(i.get("code") == "unverified_in_body" for i in crep.get("warnings", [])),
              "unverified outline question leakage should be flagged")
        check(len(crep.get("defensive_candidates", [])) >= 1,
              "defensive disclaimer should be flagged")
        check(crep.get("word_count") is not None, "word_count missing")

        # 4) merge：回填契约字段、sources、提升/保持 status
        C.run_merge(os.path.join(out, "result.json"), work)
        r2, _ = C.read_json(os.path.join(out, "result.json"), None)
        check(isinstance(r2, dict) and r2.get("status") in ("partial", "complete"),
              "merge status invalid")
        check(r2.get("deliverable", {}).get("path") == "discussion.md",
              "deliverable path not filled")
        check(isinstance(r2.get("sources"), list) and len(r2["sources"]) >= 2,
              "sources not back-filled from claim_map")

        # 5) 空材料 → insufficient_evidence
        empty_inp = os.path.join(tmp, "empty_input")
        os.makedirs(empty_inp)
        with open(os.path.join(empty_inp, "case.json"), "w", encoding="utf-8") as f:
            json.dump({"id": "case-empty"}, f)
        rep2 = C.bootstrap_result(empty_inp, os.path.join(tmp, "out2"), os.path.join(tmp, "work2"))
        check(rep2.get("status") == "insufficient_evidence",
              "empty input should be insufficient_evidence, got %s" % rep2.get("status"))

        # 6) 坏 JSON → input_error（不崩溃，写合法 result.json）
        bad_inp = os.path.join(tmp, "bad_input")
        os.makedirs(bad_inp)
        with open(os.path.join(bad_inp, "case.json"), "w", encoding="utf-8") as f:
            f.write("{not valid json")
        rep3 = C.bootstrap_result(bad_inp, os.path.join(tmp, "out3"), os.path.join(tmp, "work3"))
        check(rep3.get("status") == "input_error",
              "bad json should degrade to input_error, got %s" % rep3.get("status"))
        r3, _ = C.read_json(os.path.join(tmp, "out3", "result.json"), None)
        check(isinstance(r3, dict) and "status" in r3, "bad json result.json invalid")

        # 7) selfcheck
        sc = C.selfcheck()
        check(sc.get("ok") is True, "selfcheck should pass: %s" % sc.get("problems"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if failures:
        print("SELFTEST FAILED")
        for f in failures:
            print("  -", f)
        return 1
    print("SELFTEST PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
