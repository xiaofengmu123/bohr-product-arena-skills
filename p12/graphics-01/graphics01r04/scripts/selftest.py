#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检。

覆盖：命令行可解析、空输入降级、坏 JSON 容错、全链路（scaffold→inspect→init→
render→finalize→validate）、output_contract 回填、证据溯源、数量一致、SVG 可解析、
重复渲染确定性。全部通过退出码 0，任一失败退出码 1。
"""

import io
import os
import shutil
import sys
import tempfile
from xml.etree import ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402
import main as M  # noqa: E402

FAILURES = []


def check(cond, msg):
    print(("  [ok] " if cond else "  [FAIL] ") + msg)
    if not cond:
        FAILURES.append(msg)


def run_main(argv, cwd=None):
    old_stdout, old_stderr = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = io.StringIO(), io.StringIO()
    old_cwd = os.getcwd()
    try:
        if cwd:
            os.chdir(cwd)
        code = M.main(argv)
    finally:
        out, err = sys.stdout.getvalue(), sys.stderr.getvalue()
        sys.stdout, sys.stderr = old_stdout, old_stderr
        if cwd:
            os.chdir(old_cwd)
    return code, out, err


def build_demo(tmp):
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    os.makedirs(os.path.join(inp, "materials"))
    case = {
        "case_id": "selftest-001",
        "task": "自检用系列图案例",
        "output_contract": {
            "figures": "array", "style_config": "object",
            "asset_mapping": "object", "evidence_map": "array",
        },
        "materials": [{"path": "materials/a.png", "role": "source figure"}],
    }
    C.write_json(os.path.join(inp, "case.json"), case)
    C.write_text(os.path.join(inp, "task.md"), "# 自检任务\n")
    with open(os.path.join(inp, "materials", "a.png"), "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    return inp, out, work


def write_work_artifacts(work):
    style = C.default_style()
    style["object_classes"]["protein"] = {
        "shape": "roundrect", "fill": "primary", "stroke": "edge",
        "text_fill": "#FFFFFF", "rx": 10,
    }
    C.write_json(os.path.join(work, "style_config.json"), style)
    spec = {
        "schema": "figure-spec/v1",
        "figures": [{
            "figure_id": "fig1", "source_ref": "materials/a.png",
            "width": 400, "height": 300,
            "objects": [
                {"id": "n1", "class": "protein", "label": "EGFR",
                 "x": 120, "y": 150, "radius": 28, "evidence_id": "ev1"},
                {"id": "n2", "class": "protein", "label": "EGFR",
                 "x": 280, "y": 150, "radius": 28, "evidence_id": "ev2"},
            ],
            "relationships": [
                {"id": "e1", "from": "n1", "to": "n2", "kind": "arrow",
                 "evidence_id": "ev3"},
            ],
            "labels": [{"text": "A", "x": 200, "y": 40, "evidence_id": "ev4"}],
            "counts": {"protein": 2},
            "preserve": {"nodes": 2, "orientation": "left-to-right"},
        }],
    }
    C.write_json(os.path.join(work, "figure_spec.json"), spec)
    ev = [
        {"id": "ev1", "claim_kind": "object", "claim": "EGFR 蛋白 n1",
         "source_ref": "materials/a.png", "locator": {"page": 1, "anchor": "n1"},
         "quote": "EGFR", "status": "confirmed", "basis": "vision",
         "maps_to": ["n1"]},
        {"id": "ev2", "claim_kind": "object", "claim": "EGFR 蛋白 n2",
         "source_ref": "materials/a.png", "locator": {"page": 1, "anchor": "n2"},
         "quote": "EGFR", "status": "confirmed", "basis": "vision",
         "maps_to": ["n2"]},
        {"id": "ev3", "claim_kind": "relationship", "claim": "n1→n2 箭头",
         "source_ref": "materials/a.png", "locator": {"page": 1, "anchor": "e1"},
         "quote": "activates", "status": "inferred", "basis": "vision",
         "maps_to": ["e1"], "notes": "方向由箭头朝向推断"},
        {"id": "ev4", "claim_kind": "label", "claim": "子图标签 A",
         "source_ref": "materials/a.png", "locator": {"page": 1, "anchor": "label"},
         "quote": "A", "status": "confirmed", "basis": "vision", "maps_to": []},
    ]
    C.write_json(os.path.join(work, "evidence_map.json"), ev)
    am = {
        "schema": "asset-mapping/v1",
        "assets": [{
            "asset_id": "a1", "source_ref": "materials/a.png",
            "locator": {"page": 1}, "quote": "EGFR", "basis": "vision",
            "visual_desc": "圆角矩形蛋白节点", "applies_to": ["fig1"],
        }],
        "stage_mapping": [{
            "figure_id": "fig1", "asset_ids": ["a1"],
            "evidence_ids": ["ev1", "ev2", "ev3", "ev4"],
        }],
    }
    C.write_json(os.path.join(work, "asset_mapping.json"), am)


def full_chain(tmp):
    print("[全链路]")
    inp, out, work = build_demo(tmp)
    code, _, _ = run_main(["scaffold", "--input", inp, "--out", out, "--work", work])
    check(code == 0, "scaffold 退出码 0")
    res = C.read_json_tolerant(os.path.join(out, "result.json"))[0]
    check(res and res.get("case_id") == "selftest-001", "scaffold 回填 case_id")
    check(all(k in res for k in ("figures", "style_config", "asset_mapping",
                                 "evidence_map")), "scaffold 回填 output_contract 字段")
    code, _, _ = run_main(["inspect", "--input", inp, "--out", out, "--work", work])
    check(code == 0, "inspect 退出码 0")
    inv = C.read_json_tolerant(os.path.join(work, "inventory.json"))[0]
    check(inv and inv["counts"]["images"] == 1, "inspect 发现 1 张图像材料")
    code, _, _ = run_main(["init", "--work", work])
    check(code == 0, "init 退出码 0")
    write_work_artifacts(work)
    svg_arg = os.path.join(work, "figure_spec.json")
    style_arg = os.path.join(work, "style_config.json")
    code, _, _ = run_main(["render", "--spec", svg_arg, "--style", style_arg, "--out", out])
    check(code == 0, "render 退出码 0")
    svg_path = os.path.join(out, "fig1.svg")
    check(os.path.exists(svg_path), "render 产出 fig1.svg")
    ET.parse(svg_path)
    check(True, "fig1.svg 可被 XML 解析")
    with open(svg_path, encoding="utf-8") as f:
        svg_text = f.read()
    check("data-evidence-id" in svg_text and "data-object-id" in svg_text,
          "SVG 图元带 data-object-id / data-evidence-id")
    # 重复渲染确定性
    out2 = os.path.join(tmp, "output2")
    os.makedirs(out2, exist_ok=True)
    run_main(["render", "--spec", svg_arg, "--style", style_arg, "--out", out2])
    with open(os.path.join(out2, "fig1.svg"), encoding="utf-8") as f:
        svg2 = f.read()
    check(svg_text == svg2, "重复渲染结果逐字节一致（确定性）")
    code, _, _ = run_main(["finalize", "--result", os.path.join(out, "result.json"),
                           "--evidence", os.path.join(work, "evidence_map.json"),
                           "--assets", os.path.join(work, "asset_mapping.json"),
                           "--style", style_arg, "--spec", svg_arg, "--out", out])
    check(code == 0, "finalize 退出码 0")
    res2 = C.read_json_tolerant(os.path.join(out, "result.json"))[0]
    check(res2 and res2.get("status") in C.RESULT_STATUSES, "finalize 后 status 合法")
    check(res2 and len(res2.get("evidence_map", [])) == 4, "finalize 合并 evidence_map")
    check(res2 and len(res2.get("figures", [])) == 1, "finalize 合并 figures")
    check(res2 and res2.get("_validation", {}).get("errors") == [],
          "finalize 内部校验无错误")
    code, _, _ = run_main(["validate", "--result", os.path.join(out, "result.json"),
                           "--output-dir", out, "--input", inp])
    check(code == 0, "validate 退出码 0")
    code, _, _ = run_main(["prompt", "--style", style_arg, "--spec", svg_arg])
    check(code == 0, "prompt 退出码 0")


def empty_input(tmp):
    print("[空输入]")
    inp = os.path.join(tmp, "empty")
    out = os.path.join(tmp, "emptyout")
    work = os.path.join(tmp, "emptywork")
    os.makedirs(inp)
    code, _, _ = run_main(["scaffold", "--input", inp, "--out", out, "--work", work])
    check(code == 0, "空输入 scaffold 退出码 0")
    res = C.read_json_tolerant(os.path.join(out, "result.json"))[0]
    check(res and res.get("status") == "insufficient_evidence",
          "空输入 status=insufficient_evidence")
    check(res and res.get("case_id") == "unknown", "空输入 case_id=unknown")
    check(res and any(u.get("code") == "no_case_json" for u in res.get("uncertainty", [])),
          "空输入 uncertainty 记录缺口")


def bad_json(tmp):
    print("[坏 JSON]")
    inp = os.path.join(tmp, "bad")
    out = os.path.join(tmp, "badout")
    work = os.path.join(tmp, "badwork")
    os.makedirs(inp)
    C.write_text(os.path.join(inp, "case.json"), "{ not valid json ")
    code, _, _ = run_main(["scaffold", "--input", inp, "--out", out, "--work", work])
    check(code == 0, "坏 JSON scaffold 退出码 0")
    res = C.read_json_tolerant(os.path.join(out, "result.json"))[0]
    check(res and res.get("errors"), "坏 JSON 记录到 errors")
    check(res and res.get("status") in C.RESULT_STATUSES, "坏 JSON 仍产出合法 status")


def main():
    print("figure-series-unifier selftest")
    tmp = tempfile.mkdtemp(prefix="figskill-selftest-")
    try:
        code, _, _ = run_main(["--help"])
        check(code == 0, "命令行 --help 退出码 0")
        full_chain(tmp)
        empty_input(tmp)
        bad_json(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if FAILURES:
        print("\nSELFTEST FAIL (%d)" % len(FAILURES))
        return 1
    print("\nSELFTEST PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
