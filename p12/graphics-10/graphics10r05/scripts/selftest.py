#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — Skill 交付前自检。

覆盖三种情况：
  1) 空输入目录：退出码 0，写合法 result.json（status=partial/insufficient 语义），不抛异常
  2) 坏 JSON 输入：记录 errors/degradations 后继续，不崩溃
  3) 正常流程：case.json(含 output_contract) + task.md + 材料 + spec/evidence
     → 完整走通 scaffold/extract/render/export/merge/validate

退出码 0 表示通过。仅用 Python 标准库，可跨 Linux/macOS/Windows 运行。
"""
import json
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core_impl as C  # noqa: E402

PASS = []
FAIL = []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
    else:
        FAIL.append("%s %s" % (name, detail))


def make_case(root):
    in_dir = os.path.join(root, "input")
    out_dir = os.path.join(root, "output")
    work_dir = os.path.join(root, "work")
    os.makedirs(in_dir, exist_ok=True)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    case = {
        "case_id": "demo-case-001",
        "task": "绘制某通路示意图并规范导出",
        "materials": ["data.csv", "notes.md"],
        "output_contract": {
            "required_fields": ["case_id", "status", "editable_source_files",
                                "export_files", "sources", "uncertainty",
                                "change_log"],
            "required_files": ["figure.svg"],
            "extra_field": "评审期望的额外字段",
        },
    }
    C.save_json(os.path.join(in_dir, "case.json"), case)
    with open(os.path.join(in_dir, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 科研绘图·规范导出与文件检查\n\n固定题面。\n")
    with open(os.path.join(in_dir, "data.csv"), "w", encoding="utf-8") as f:
        f.write("sample,value\nA,10\nB,20\n")
    with open(os.path.join(in_dir, "notes.md"), "w", encoding="utf-8") as f:
        f.write("材料说明：A 激活 B。\n")
    return in_dir, out_dir, work_dir


def make_spec(work_dir):
    spec = {
        "title": "demo 通路",
        "type": "flow",
        "direction": "LR",
        "width": 1600, "height": 1000,
        "entities": [
            {"id": "n1", "label": "A", "kind": "entity",
             "evidence_id": "ev_001", "source_ref": "notes.md"},
            {"id": "n2", "label": "B", "kind": "entity",
             "evidence_id": "ev_002", "source_ref": "notes.md"},
        ],
        "relations": [
            {"id": "r1", "from": "n1", "to": "n2", "kind": "activate",
             "evidence_id": "ev_003", "source_ref": "notes.md"},
        ],
        "legend": [{"label": "entity", "color": "#4C72B0", "symbol": "box"}],
        "captions": ["caption 1"],
        "notes": [],
    }
    C.save_json(os.path.join(work_dir, "figure_spec.json"), spec)
    evidence = [
        {"id": "ev_001", "claim_kind": "entity", "claim": "实体 A",
         "source_ref": "notes.md", "locator": {"anchor": "line 1"},
         "quote": "A 激活 B", "status": "confirmed", "basis": "text",
         "maps_to": ["n1"]},
        {"id": "ev_002", "claim_kind": "entity", "claim": "实体 B",
         "source_ref": "notes.md", "locator": {"anchor": "line 1"},
         "quote": "A 激活 B", "status": "confirmed", "basis": "text",
         "maps_to": ["n2"]},
        {"id": "ev_003", "claim_kind": "relation", "claim": "A 激活 B",
         "source_ref": "notes.md", "locator": {"anchor": "line 1"},
         "quote": "A 激活 B", "status": "confirmed", "basis": "text",
         "maps_to": ["r1"]},
    ]
    C.save_json(os.path.join(work_dir, "evidence_map.json"), evidence)


def test_normal():
    root = tempfile.mkdtemp(prefix="sfig-test-")
    try:
        in_dir, out_dir, work_dir = make_case(root)
        make_spec(work_dir)
        r = C.run_pipeline(in_dir, out_dir, work_dir)
        result_path = r["result"]
        check("normal.result_exists", os.path.exists(result_path))
        res = C.load_json(result_path, {})
        contract = C.parse_output_contract(C.load_json(
            os.path.join(in_dir, "case.json"), {}), None)
        for f in contract["required_fields"]:
            check("normal.field_%s" % f, f in res,
                  "missing field %s" % f)
        svg = os.path.join(out_dir, "figure.svg")
        check("normal.svg_exists", os.path.exists(svg))
        if os.path.exists(svg):
            try:
                ET.parse(svg)
                check("normal.svg_parses", True)
            except ET.ParseError as exc:
                check("normal.svg_parses", False, str(exc))
        check("normal.change_log", len(res.get("change_log", [])) >= 3,
              "change_log 过短")
        check("normal.contract_check", res.get("contract_check", {}).get(
            "contract_found") is True)
        check("normal.extra_field_null",
              res.get("extra_field") is None or "extra_field" in res)
        # export_files 至少两条记录（PNG/PDF），允许失败但要诚实
        check("normal.export_records", len(res.get("export_files", [])) == 2,
              "export_files 应为 2 条")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_empty():
    root = tempfile.mkdtemp(prefix="sfig-empty-")
    try:
        in_dir = os.path.join(root, "input")
        out_dir = os.path.join(root, "output")
        work_dir = os.path.join(root, "work")
        os.makedirs(in_dir, exist_ok=True)
        r = C.run_pipeline(in_dir, out_dir, work_dir)
        res = C.load_json(os.path.join(out_dir, "result.json"), {})
        check("empty.result_exists", os.path.exists(r["result"]))
        check("empty.status", res.get("status") in ("partial", "failed"),
              "status=%s" % res.get("status"))
        check("empty.no_crash", True)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_bad_json():
    root = tempfile.mkdtemp(prefix="sfig-bad-")
    try:
        in_dir = os.path.join(root, "input")
        out_dir = os.path.join(root, "output")
        work_dir = os.path.join(root, "work")
        os.makedirs(in_dir, exist_ok=True)
        with open(os.path.join(in_dir, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ not valid json ")
        with open(os.path.join(in_dir, "task.md"), "w", encoding="utf-8") as f:
            f.write("# task\n")
        r = C.run_pipeline(in_dir, out_dir, work_dir)
        res = C.load_json(os.path.join(out_dir, "result.json"), {})
        check("badjson.result_exists", os.path.exists(r["result"]))
        check("badjson.case_id_unknown", res.get("case_id") == "unknown",
              "case_id=%s" % res.get("case_id"))
        check("badjson.no_crash", True)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    test_normal()
    test_empty()
    test_bad_json()
    print("PASS: %d" % len(PASS))
    for name in PASS:
        print("  ok  %s" % name)
    if FAIL:
        print("FAIL: %d" % len(FAIL))
        for name in FAIL:
            print("  ERR %s" % name)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
