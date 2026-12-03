#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — sci-figure-exporter 自检（纯标准库，退出码 0 通过）。

覆盖三类场景：空输入、坏 JSON、完整出图管线；并校验 SVG 可解析、
result.json 契约字段齐全、evidence_map 带 locator+quote、布局确定性、
缺渲染器时诚实降级。不依赖外部渲染器也能通过（PNG/PDF 失败会被如实记录）。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core as C  # noqa: E402

PASS = 0
FAIL = 1


def _check(name, cond, detail=""):
    if not cond:
        print("[FAIL] %s %s" % (name, detail))
        return False
    print("[ ok ] %s" % name)
    return True


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def test_empty_input():
    tmp = tempfile.mkdtemp(prefix="sfe-empty-")
    in_d, out_d, work_d = (os.path.join(tmp, "input"),
                           os.path.join(tmp, "output"),
                           os.path.join(tmp, "work"))
    os.makedirs(in_d)
    C.run_pipeline(in_d, out_d, work_d)
    res = C.load_json(os.path.join(out_d, "result.json"))
    ok = _check("空输入: result.json 可解析", isinstance(res, dict))
    ok &= _check("空输入: 有 case_id", bool(res.get("case_id")))
    ok &= _check("空输入: status 诚实", res.get("status") in
                 ("partial", "failed", "insufficient_evidence"))
    ok &= _check("空输入: uncertainty 说明原因", len(res.get("uncertainty", [])) > 0)
    shutil.rmtree(tmp, ignore_errors=True)
    return ok


def test_bad_json():
    tmp = tempfile.mkdtemp(prefix="sfe-bad-")
    in_d = os.path.join(tmp, "input")
    os.makedirs(in_d)
    write(os.path.join(in_d, "case.json"), "{ not valid json")
    write(os.path.join(in_d, "task.md"), "# 任务\n")
    C.run_pipeline(in_d, os.path.join(tmp, "output"), os.path.join(tmp, "work"))
    res = C.load_json(os.path.join(tmp, "output", "result.json"))
    ok = _check("坏 JSON: 不崩溃且产出结果", isinstance(res, dict))
    ok &= _check("坏 JSON: case_id=unknown", res.get("case_id") == "unknown")
    ok &= _check("坏 JSON: 记录 errors/uncertainty",
                 bool(res.get("uncertainty")) or bool(res.get("errors")))
    shutil.rmtree(tmp, ignore_errors=True)
    return ok


def _demo_case():
    return {
        "case_id": "demo-case-001",
        "title": "演示机制图",
        "output_contract": {
            "case_id": {"type": "string", "required": True},
            "status": {"type": "string", "required": True},
            "editable_source_files": {"type": "list", "required": True},
            "export_files": {"type": "list", "required": True},
            "provenance": {"type": "list", "required": True},
            "sources": {"type": "list", "required": True},
            "uncertainty": {"type": "list", "required": True},
            "change_log": {"type": "list", "required": True},
            "extra_custom_field": {"type": "list", "required": False},
        },
        "materials": ["materials/paper.txt"],
    }


def test_full_pipeline():
    tmp = tempfile.mkdtemp(prefix="sfe-demo-")
    in_d, out_d, work_d = (os.path.join(tmp, "input"),
                           os.path.join(tmp, "output"),
                           os.path.join(tmp, "work"))
    os.makedirs(os.path.join(in_d, "materials"))
    write(os.path.join(in_d, "case.json"), json.dumps(_demo_case(), ensure_ascii=False))
    write(os.path.join(in_d, "task.md"), "# 科研绘图\n")
    write(os.path.join(in_d, "materials", "paper.txt"),
          "Fig 1. 蛋白 A 激活蛋白 B，随后 B 抑制蛋白 C。\n"
          "处理组浓度 10 uM，对照 0 uM。\n")

    case_path, _t, _m, _w = C.discover_inputs(in_d)
    case = C.load_json(case_path)
    summary = C.scan_case_and_task(case_path, os.path.join(in_d, "task.md"))
    fields, cw = C.parse_output_contract(case)
    m = C.make_manifest(case, summary, fields, cw)
    m["_contract_specs"] = fields
    m["figure_spec"] = {
        "meta": {"title": "演示机制图", "width": 800, "height": 400},
        "nodes": [
            {"id": "n1", "label": "蛋白 A", "kind": "entity",
             "evidence_id": "ev_001", "source_ref": "paper.txt"},
            {"id": "n2", "label": "蛋白 B", "kind": "entity",
             "evidence_id": "ev_001", "source_ref": "paper.txt"},
            {"id": "n3", "label": "蛋白 C", "kind": "entity",
             "evidence_id": "ev_002", "source_ref": "paper.txt"},
        ],
        "edges": [
            {"id": "e1", "from": "n1", "to": "n2", "kind": "activation",
             "evidence_id": "ev_001", "source_ref": "paper.txt", "label": "激活"},
            {"id": "e2", "from": "n2", "to": "n3", "kind": "inhibition",
             "evidence_id": "ev_002", "source_ref": "paper.txt", "label": "抑制"},
        ],
        "legends": [
            {"label": "激活", "color": "#b91c1c"},
            {"label": "抑制", "color": "#1d4ed8"},
        ],
        "annotations": [{"x": 20, "y": 380, "text": "浓度单位 uM", "anchor": "start"}],
    }
    m["evidence_map"] = [
        {"id": "ev_001", "claim_kind": "relation", "claim": "A 激活 B",
         "source_ref": "paper.txt", "locator": {"page": 1, "anchor": "line 1"},
         "quote": "蛋白 A 激活蛋白 B", "status": "confirmed", "basis": "text",
         "maps_to": ["n1", "n2", "e1"]},
        {"id": "ev_002", "claim_kind": "relation", "claim": "B 抑制 C",
         "source_ref": "paper.txt", "locator": {"page": 1, "anchor": "line 1"},
         "quote": "B 抑制蛋白 C", "status": "confirmed", "basis": "text",
         "maps_to": ["n2", "n3", "e2"]},
    ]
    m["sources"] = [{"ref": "paper.txt",
                     "path": os.path.join(in_d, "materials", "paper.txt"),
                     "locator": "line 1", "used_for": "机制关系"}]
    C.save_json(os.path.join(work_d, "manifest.json"), m)

    svg = os.path.join(out_d, "figure.svg")
    C.render_svg(m["figure_spec"], svg)
    ok = _check("出图: SVG 可解析", _svg_ok(svg))
    inv = C.svg_inventory(svg)
    ok &= _check("出图: 节点/边/证据互指齐全",
                 inv.get("nodes", 0) == 3 and inv.get("edges", 0) == 2
                 and inv.get("evidence_links", 0) >= 5)

    # 布局确定性：同一 spec 两次渲染逐字节一致
    svg2 = os.path.join(work_d, "figure2.svg")
    C.render_svg(m["figure_spec"], svg2)
    with open(svg, "rb") as f, open(svg2, "rb") as g:
        ok &= _check("出图: 布局确定性", f.read() == g.read())

    records = C.export_svg(svg, out_d, work_d)
    png_ok = any(r["format"] == "png" and r.get("path") and
                 os.path.exists(os.path.join(out_d, r["path"])) for r in records)
    pdf_ok = any(r["format"] == "pdf" and r.get("path") and
                 os.path.exists(os.path.join(out_d, r["path"])) for r in records)
    failed = [r for r in records if r.get("status") == "failed"]
    ok &= _check("导出: PNG/PDF 成功或诚实失败",
                 (png_ok and pdf_ok) or (failed and not (png_ok or pdf_ok))
                 or (failed and len(failed) <= 2))
    m["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
    m["editable_source_files"] = [
        {"path": "figure.svg", "kind": "svg", "layers": True,
         "editable_text": True, "note": ""}]
    m["export_files"] = records
    C.save_json(os.path.join(work_d, "manifest.json"), m)

    result_path = os.path.join(out_d, "result.json")
    C.finalize(result_path, os.path.join(work_d, "manifest.json"))
    res = C.load_json(result_path)
    ok &= _check("收尾: result.json 可解析", isinstance(res, dict))
    for fname in _demo_case()["output_contract"]:
        ok &= _check("收尾: 契约字段 %s 存在" % fname, fname in res)
    issues, _w = C.validate_result(result_path, out_d, case_path)
    ok &= _check("校验: 无错误", len(issues) == 0, "; ".join(issues))

    # CLI 冒烟：--help 退出码 0
    r = subprocess.run([sys.executable, "-B",
                        os.path.join(HERE, "main.py"), "--help"],
                       capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    ok &= _check("CLI: main.py --help 退出码 0", r.returncode == 0)

    shutil.rmtree(tmp, ignore_errors=True)
    return ok


def _svg_ok(path):
    try:
        ET.parse(path)
        return True
    except Exception:
        return False


def main():
    print("sci-figure-exporter selftest")
    ok = True
    ok &= test_empty_input()
    ok &= test_bad_json()
    ok &= test_full_pipeline()
    print("=" * 40)
    print("RESULT: %s" % ("PASS" if ok else "FAIL"))
    return PASS if ok else FAIL


if __name__ == "__main__":
    sys.exit(main())
