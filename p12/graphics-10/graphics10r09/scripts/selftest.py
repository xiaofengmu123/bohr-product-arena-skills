#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 打包自检：用临时夹具跑通 scaffold/render/merge/validate。

只测试纯标准库路径（不含外部渲染器），渲染器缺失不影响通过，export 单独
探测并如实记录。退出码 0 为通过；任何断言失败退出码 1。
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402

SPEC = {
    "width_px": 1200, "height_px": 700, "background": "#ffffff",
    "title": "selftest figure",
    "nodes": [
        {"id": "n1", "label": "Entity A", "kind": "entity", "x": 300, "y": 350,
         "evidence_id": "ev_001", "source_ref": "notes.txt"},
        {"id": "n2", "label": "Entity B", "kind": "entity", "x": 900, "y": 350,
         "evidence_id": "ev_002", "source_ref": "notes.txt"},
    ],
    "edges": [
        {"id": "e1", "from": "n1", "to": "n2", "kind": "activation",
         "label": "activates", "evidence_id": "ev_003", "source_ref": "notes.txt"},
    ],
    "annotations": [
        {"id": "a1", "text": "* p<0.05", "x": 300, "y": 650, "anchor": "start"},
    ],
}

EVIDENCE = {"evidence_map": [
    {"id": "ev_001", "claim_kind": "entity", "claim": "A 是实体",
     "source_ref": "notes.txt", "locator": {"anchor": "line 1"},
     "quote": "A 激活 B。", "status": "confirmed", "basis": "text",
     "maps_to": ["n1"], "notes": ""},
    {"id": "ev_002", "claim_kind": "entity", "claim": "B 是实体",
     "source_ref": "notes.txt", "locator": {"anchor": "line 1"},
     "quote": "A 激活 B。", "status": "confirmed", "basis": "text",
     "maps_to": ["n2"], "notes": ""},
    {"id": "ev_003", "claim_kind": "relation", "claim": "A 激活 B",
     "source_ref": "notes.txt", "locator": {"anchor": "line 1"},
     "quote": "A 激活 B。", "status": "confirmed", "basis": "text",
     "maps_to": ["e1"], "notes": ""},
], "sources": [
    {"ref": "notes.txt", "path": "notes.txt", "used_for": "实体与关系"},
]}


def main():
    tmp = tempfile.mkdtemp(prefix="sfl-selftest-")
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    os.makedirs(inp)
    os.makedirs(out)
    os.makedirs(work)

    try:
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            json.dump({"id": "demo-case",
                       "output_contract": {"required_outputs": ["figure.svg", "figure.png"]}}, f)
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write("# demo task\n\n材料：A 激活 B。\n")
        with open(os.path.join(inp, "notes.txt"), "w", encoding="utf-8") as f:
            f.write("A 激活 B。\n")

        summary = C.scan_cases_and_tasks(os.path.join(inp, "case.json"),
                                         os.path.join(inp, "task.md"))
        result_path = os.path.join(out, "result.json")
        C.save_json(result_path, C.make_skeleton(summary, C.now_iso()))

        C.render_svg(SPEC, os.path.join(out, "figure.svg"))
        inv = C.svg_inventory(os.path.join(out, "figure.svg"))

        C.save_json(os.path.join(work, "figure_spec.json"), SPEC)
        C.save_json(os.path.join(work, "evidence_map.json"), EVIDENCE)
        C.merge_result(result_path, os.path.join(work, "evidence_map.json"),
                       os.path.join(work, "figure_spec.json"), work)
        errors, _warnings = C.validate_result(result_path, out)

        fails = []
        if not inv.get("valid"):
            fails.append("SVG 不可解析: %s" % inv.get("error"))
        if not inv.get("editable_text"):
            fails.append("SVG 无可编辑文本")
        expected_layers = ["layer-annotations", "layer-background", "layer-edges",
                           "layer-legend", "layer-nodes"]
        if sorted(inv.get("layers", [])) != expected_layers:
            fails.append("SVG layers mismatch: %s" % inv.get("layers"))
        if errors:
            fails.append("validate 报错: %s" % errors)
        res = C.load_json(result_path, {})
        if res.get("case_id") != "demo-case":
            fails.append("case_id 错误: %r" % res.get("case_id"))
        if len(res.get("evidence_map", [])) != 3:
            fails.append("evidence_map 未正确合并")
        if len(res.get("provenance", [])) != 3:
            fails.append("provenance 未正确生成")

        renderers = C.detect_renderers()
        print("detected renderers:", [r["tool"] for r in renderers])

        if fails:
            print("SELFTEST FAIL")
            for f in fails:
                print("  -", f)
            return 1
        print("SELFTEST OK (scaffold/render/merge/validate)")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
