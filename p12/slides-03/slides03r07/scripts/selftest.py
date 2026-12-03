#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — academic-slides-robust 自检脚本（纯标准库）。

覆盖四类鲁棒性场景，全部在临时目录运行，不产生正式测试产物：
  A. 空输入目录   → 退出码 0，落合法 result.json（insufficient_evidence），不崩溃
  B. 坏 JSON      → 记录 errors/degradations，继续落合法骨架
  C. 合成最小案例 → init + evidence 全流程，quote 精确定位，evidence_map 正确
  D. 重复运行幂等 → 两次 init 结果一致，change_log 去重，started_at 保留

退出码语义：0=全部通过；1=至少一项失败（打印失败项详情）。
直接 import 同目录 main/core_impl，避免子进程与管道限制。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import main  # noqa: E402
import core_impl as core  # noqa: E402


def _args(input_dir, output_dir, work_dir, **kw):
    base = {"input": input_dir, "output": output_dir, "work": work_dir,
            "claims": None, "pptx": None, "pdf": None, "png": []}
    base.update(kw)
    return types.SimpleNamespace(**base)


def _load(path):
    obj, _ = core.read_json_robust(path)
    return obj


def scenario_empty() -> tuple:
    tmp = tempfile.mkdtemp(prefix="sst_empty_")
    in_dir = os.path.join(tmp, "input")
    os.makedirs(in_dir)  # 空目录
    out_dir = os.path.join(tmp, "output")
    work_dir = os.path.join(tmp, "work")
    rc = main.phase_init(_args(in_dir, out_dir, work_dir))
    r = _load(os.path.join(out_dir, "result.json"))
    ok = (rc == 0 and isinstance(r, dict) and r.get("status") == "insufficient_evidence"
          and r.get("case_id") and r.get("sources") is not None and r.get("change_log"))
    shutil.rmtree(tmp, ignore_errors=True)
    return ("A.空输入", ok, {"status": r.get("status") if r else None})


def scenario_bad_json() -> tuple:
    tmp = tempfile.mkdtemp(prefix="sst_badjson_")
    in_dir = os.path.join(tmp, "input")
    os.makedirs(in_dir)
    with open(os.path.join(in_dir, "case.json"), "w", encoding="utf-8") as fh:
        fh.write('{"armiId": "ARMI:test", "output_contract": {"x": 1},')  # 坏 JSON
    with open(os.path.join(in_dir, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# t\nchallenge_id: `bad-1`\n")
    out_dir = os.path.join(tmp, "output")
    work_dir = os.path.join(tmp, "work")
    rc = main.phase_init(_args(in_dir, out_dir, work_dir))
    r = _load(os.path.join(out_dir, "result.json"))
    deg_codes = [e.get("code") for e in (r or {}).get("degradations", [])]
    ok = (rc == 0 and isinstance(r, dict) and "json_repaired" in deg_codes
          and r.get("case_id") == "ARMI:test" and "x" in r)  # 抢救出 armiId + 保留未知契约键
    shutil.rmtree(tmp, ignore_errors=True)
    return ("B.坏JSON", ok, {"deg": deg_codes, "case_id": r.get("case_id") if r else None})


def scenario_minimal() -> tuple:
    tmp = tempfile.mkdtemp(prefix="sst_minimal_")
    in_dir = os.path.join(tmp, "input")
    os.makedirs(in_dir)
    with open(os.path.join(in_dir, "case.json"), "w", encoding="utf-8") as fh:
        json.dump({"armiId": "ARMI:min1", "output_contract": {
            "presentation": {}, "evidence_map": {}, "render_record": {}}}, fh, ensure_ascii=False)
    with open(os.path.join(in_dir, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# t\nchallenge_id: `ppt-min1`\n")
    paper = os.path.join(in_dir, "paper.txt")
    with open(paper, "w", encoding="utf-8") as fh:
        fh.write("Title\n\nWe report an accuracy of 92.1% on the benchmark.\n"
                 "Figure 2 shows the comparison.\n")
    out_dir = os.path.join(tmp, "output")
    work_dir = os.path.join(tmp, "work")
    main.phase_init(_args(in_dir, out_dir, work_dir))
    os.makedirs(os.path.join(work_dir, "extracted"), exist_ok=True)
    with open(os.path.join(work_dir, "extracted", "paper.txt"), "w", encoding="utf-8") as fh:
        fh.write("Title\n\nWe report an accuracy of 92.1% on the benchmark.\n")
    claims_path = os.path.join(work_dir, "claims.json")
    claims = {"pages": [{"page_index": 1, "page_title": "Result", "claims": [
        {"claim_id": "p1c1", "claim": "Accuracy 92.1%", "type": "result", "status": "verified",
         "quote": "We report an accuracy of 92.1% on the benchmark.", "source_hint": "paper"}]}]}
    with open(claims_path, "w", encoding="utf-8") as fh:
        json.dump(claims, fh, ensure_ascii=False)
    rc = main.phase_evidence(_args(in_dir, out_dir, work_dir, claims=claims_path))
    r = _load(os.path.join(out_dir, "result.json"))
    emap = (r or {}).get("evidence_map", {})
    pages = emap.get("pages", [])
    ev = pages[0]["claims"][0]["evidence"][0] if pages and pages[0].get("claims") else {}
    ok = (rc == 0 and emap.get("schema") == "evidence-map/v2"
          and ev.get("verbatim") is True and ev.get("matcher") == "exact"
          and ev.get("locator", {}).get("line_start") == 3)
    shutil.rmtree(tmp, ignore_errors=True)
    return ("C.合成案例", ok, {"matcher": ev.get("matcher"), "line_start": ev.get("locator", {}).get("line_start")})


def scenario_idempotent() -> tuple:
    tmp = tempfile.mkdtemp(prefix="sst_idem_")
    in_dir = os.path.join(tmp, "input")
    os.makedirs(in_dir)
    with open(os.path.join(in_dir, "case.json"), "w", encoding="utf-8") as fh:
        json.dump({"armiId": "ARMI:idem1"}, fh)
    with open(os.path.join(in_dir, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# t\nchallenge_id: `ppt-idem1`\n")
    out_dir = os.path.join(tmp, "output")
    work_dir = os.path.join(tmp, "work")
    main.phase_init(_args(in_dir, out_dir, work_dir))
    first = _load(os.path.join(out_dir, "result.json"))
    started = first["runtime"]["started_at"]
    main.phase_init(_args(in_dir, out_dir, work_dir))
    second = _load(os.path.join(out_dir, "result.json"))
    init_entries = [c for c in second.get("change_log", []) if c.get("phase") == "init"]
    ok = (second["case_id"] == first["case_id"] and second["runtime"]["started_at"] == started
          and len(init_entries) == 1)
    shutil.rmtree(tmp, ignore_errors=True)
    return ("D.幂等", ok, {"init_entries": len(init_entries), "started_preserved": second["runtime"]["started_at"] == started})


def main_run() -> int:
    scenarios = [scenario_empty, scenario_bad_json, scenario_minimal, scenario_idempotent]
    failures = 0
    print("academic-slides-robust selftest")
    for fn in scenarios:
        try:
            name, ok, detail = fn()
        except Exception as exc:  # noqa: BLE001
            name, ok, detail = fn.__name__, False, repr(exc)
        print("  [%s] %s  %s" % ("OK" if ok else "FAIL", name, detail))
        if not ok:
            failures += 1
    print("selftest result: %s" % ("PASS" if failures == 0 else "FAIL (%d)" % failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main_run())
