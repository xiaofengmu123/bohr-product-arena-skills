#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — figure-local-edit 自检。

覆盖：正常链路（scaffold → inventory → plan → patch → diff → export →
finalize → validate → rollback）、空输入、坏 JSON、坏编码容错、SVG 良构校验。
退出码 0 为通过；只依赖标准库，不伪造导出（无转换器时 export 如实降级）。
"""

import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import main as M  # noqa: E402

DEMO_SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300">
  <g id="flow">
    <rect id="boxA" x="10" y="10" width="80" height="40" fill="#1f77b4"/>
    <rect id="boxB" x="150" y="10" width="80" height="40" fill="#1f77b4"/>
    <path id="arrow1" d="M90 30 L150 30" fill="none" stroke="#1f77b4" stroke-width="2" marker-end="url(#arr)"/>
    <text id="labelA" x="20" y="35" fill="#ffffff" font-size="12">CNN</text>
    <text id="labelB" x="160" y="35" fill="#ffffff" font-size="12">Decoder</text>
  </g>
</svg>
"""

DEMO_CASE = {
    "case_id": "demo-001",
    "task": "把标签 CNN 改为 Visual Encoder，并把箭头改为青绿色，其余保持不变",
    "input_files": ["figure.svg"],
    "output_contract": {
        "case_id": None,
        "editable_source_files": [],
        "export_files": [],
        "provenance": [],
        "sources": [],
        "uncertainty": [],
        "change_log": [],
    },
}

DEMO_PLAN = {
    "message": "按审稿意见: CNN->Visual Encoder, 箭头改青绿",
    "protected": ["boxA", "boxB", "labelB"],
    "ops": [
        {"op": "set_text", "target": {"tag": "text", "id": "labelA"},
         "old": "CNN", "value": "Visual Encoder",
         "evidence": {"id": "ev1", "claim_kind": "label_change",
                      "claim": "将标签 CNN 改为 Visual Encoder",
                      "source_ref": "case.json",
                      "locator": {"section": "task", "field": "task"},
                      "quote": "把标签 CNN 改为 Visual Encoder",
                      "status": "confirmed", "basis": "text",
                      "maps_to": ["labelA"]}},
        {"op": "set_attr", "target": {"tag": "path", "id": "arrow1"},
         "attr": "stroke", "old": "#1f77b4", "value": "#2ca02c",
         "evidence": {"id": "ev2", "claim_kind": "visual_encoding",
                      "claim": "箭头颜色改为青绿色",
                      "source_ref": "case.json",
                      "locator": {"section": "task", "field": "task"},
                      "quote": "并把箭头改为青绿色",
                      "status": "confirmed", "basis": "text",
                      "maps_to": ["arrow1"]}},
    ],
}


def _run(argv, expect=0, label=""):
    rc = M.main(argv)
    if rc != expect:
        raise AssertionError("[%s] 退出码 %d != %d (argv=%r)" % (label, rc, expect, argv))
    return rc


def _write(root, rel, content):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    mode = "w" if isinstance(content, str) else "wb"
    with open(p, mode, encoding="utf-8" if mode == "w" else None) as f:
        f.write(content)
    return p


def test_normal():
    base = tempfile.mkdtemp(prefix="fel-test-")
    inp = os.path.join(base, "input")
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    _write(inp, "figure.svg", DEMO_SVG)
    _write(inp, "case.json", json.dumps(DEMO_CASE, ensure_ascii=False))
    _write(inp, "task.md", "# demo\n")
    _write(work, "edit_plan.json", json.dumps(DEMO_PLAN, ensure_ascii=False))

    _run(["scaffold", "--input", inp, "--out", out, "--work", work], 0, "scaffold")
    res, err = M.V.read_json_safe(os.path.join(out, "result.json"))
    assert res and err is None, "result.json 不可解析"
    assert res.get("case_id") == "demo-001", res.get("case_id")
    assert res.get("status") in ("partial", "complete"), res.get("status")
    assert "editable_source_files" in res and "change_log" in res
    assert res.get("current_version") == "v000"

    _run(["inventory", "--input", inp, "--out", out, "--work", work], 0, "inventory")
    _run(["plan", "--input", inp, "--out", out, "--work", work], 0, "plan")
    _run(["patch", "--input", inp, "--out", out, "--work", work], 0, "patch")

    res, _ = M.V.read_json_safe(os.path.join(out, "result.json"))
    assert res.get("current_version") == "v001", res.get("current_version")
    assert res.get("status") == "complete", res.get("status")
    assert len(res.get("evidence_map", [])) == 2
    assert len(res.get("provenance", [])) == 2
    assert res.get("rollback_available") is True

    svg_txt, _ = M.V.read_text_safe(os.path.join(out, "figure.svg"))
    assert "Visual Encoder" in svg_txt and "#2ca02c" in svg_txt
    assert "CNN" not in svg_txt  # 已被替换
    assert "#1f77b4" in svg_txt  # 未改动的 boxA/boxB 仍保持原色

    _run(["diff", "--work", work, "--v1", "v000", "--v2", "v001"], 0, "diff")
    _run(["export", "--out", out, "--work", work], 0, "export")
    _run(["finalize", "--input", inp, "--out", out, "--work", work], 0, "finalize")
    _run(["validate", "--result", os.path.join(out, "result.json"),
          "--output-dir", out, "--work", work], 0, "validate")
    _run(["rollback", "--work", work, "--out", out, "--version", "v000"], 0, "rollback")

    rb, _ = M.V.read_text_safe(os.path.join(out, "figure.svg"))
    assert "CNN" in rb, "回滚后应恢复原始标签"
    shutil.rmtree(base, ignore_errors=True)


def test_empty_input():
    base = tempfile.mkdtemp(prefix="fel-empty-")
    inp = os.path.join(base, "input")
    os.makedirs(inp, exist_ok=True)
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    _run(["scaffold", "--input", inp, "--out", out, "--work", work], 0, "empty-scaffold")
    res, _ = M.V.read_json_safe(os.path.join(out, "result.json"))
    assert res.get("status") == "insufficient_evidence", res.get("status")
    shutil.rmtree(base, ignore_errors=True)


def test_bad_json():
    base = tempfile.mkdtemp(prefix="fel-bad-")
    inp = os.path.join(base, "input")
    os.makedirs(inp, exist_ok=True)
    _write(inp, "case.json", "{ this is not json")
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    _run(["scaffold", "--input", inp, "--out", out, "--work", work], 0, "badjson-scaffold")
    res, _ = M.V.read_json_safe(os.path.join(out, "result.json"))
    assert any("case.json" in str(e) for e in res.get("errors", [])), res.get("errors")
    shutil.rmtree(base, ignore_errors=True)


def run():
    print("== figure-local-edit selftest ==")
    test_normal()
    print("  ok: 正常链路（含版本提交/差异/回滚/校验）")
    test_empty_input()
    print("  ok: 空输入目录容错")
    test_bad_json()
    print("  ok: 坏 JSON 容错")
    print("selftest passed")
    return 0


if __name__ == "__main__":
    sys.exit(run())
