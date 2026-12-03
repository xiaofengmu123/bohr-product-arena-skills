#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：空输入 / 坏 JSON / 全链路 / 重复运行确定性。

用法（在 Skill 根目录，退出码 0 为通过）：
    python -B scripts/selftest.py

只依赖标准库；测试写入系统临时目录，不触碰 /app/output 正式产物。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")


def run(args, cwd=None):
    return subprocess.run([sys.executable, "-B", MAIN] + args,
                          cwd=cwd, capture_output=True, text=True)


def _demo_case():
    return {
        "case_id": "selftest-case",
        "output_contract": {
            "figures": [], "style_config": {}, "asset_mapping": {},
            "notes": None,
        },
        "materials": ["fig1.png"],
    }


def _demo_spec():
    return {
        "schema": "figure-spec/v1",
        "figures": [{
            "figure_id": "fig1",
            "source_ref": "/input/fig1.png",
            "orientation": "lr",
            "title": "演示图",
            "nodes": [
                {"id": "n1", "class": "protein", "label": "A", "evidence_id": "ev_1"},
                {"id": "n2", "class": "protein", "label": "B", "evidence_id": "ev_2"},
            ],
            "edges": [{"from": "n1", "to": "n2", "label": "激活", "directed": True}],
            "preserve": ["orientation=lr", "n1 label A", "n2 label B"],
            "counts": {"n1": 1, "n2": 1},
        }],
    }


def _demo_style():
    st = {
        "schema": "style-config/v1",
        "palette": {"background": "#ffffff", "text": "#1a1a1a", "edge": "#555555",
                    "primary": "#2c6fbb"},
        "font": {"family": "Arial, sans-serif", "size_title": 16,
                 "size_node": 12, "size_label": 11},
        "stroke": {"node_width": 1.5, "edge_width": 1.2},
        "arrow": {"head": "triangle", "size": 9},
        "object_classes": {"protein": {"shape": "rounded-rect", "fill": "primary",
                                       "stroke": "primary", "w": 84, "h": 36}},
    }
    return st


def _demo_evidence():
    return [
        {"id": "ev_1", "claim_kind": "object", "claim": "节点 A",
         "source_ref": "/input/fig1.png", "locator": {"page": 1, "anchor": "node n1"},
         "quote": "A", "status": "confirmed", "basis": "vision", "maps_to": ["n1"]},
        {"id": "ev_2", "claim_kind": "object", "claim": "节点 B",
         "source_ref": "/input/fig1.png", "locator": {"page": 1, "anchor": "node n2"},
         "quote": "B", "status": "confirmed", "basis": "vision", "maps_to": ["n2"]},
    ]


def _write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def check(name, cond, detail=""):
    if not cond:
        print("FAIL %s %s" % (name, detail))
        sys.exit(1)
    print("PASS %s %s" % (name, detail))


def test_help():
    p = run(["--help"])
    check("help", p.returncode == 0, "main.py --help 退出码 0")


def test_empty_input():
    root = tempfile.mkdtemp(prefix="skill-empty-")
    try:
        inp = os.path.join(root, "input")
        out = os.path.join(root, "output")
        work = os.path.join(root, "work")
        os.makedirs(inp)
        p = run(["scaffold", "--input", inp, "--out", out, "--work", work])
        check("empty-scaffold", p.returncode == 0, "空输入 scaffold 退出码 0")
        res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        check("empty-result", res.get("case_id") == "unknown" and "status" in res,
              "空输入写合法骨架")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_bad_json():
    root = tempfile.mkdtemp(prefix="skill-bad-")
    try:
        inp = os.path.join(root, "input")
        out = os.path.join(root, "output")
        work = os.path.join(root, "work")
        os.makedirs(inp)
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ bad json ,, ")
        p = run(["scaffold", "--input", inp, "--out", out, "--work", work])
        check("bad-scaffold", p.returncode == 0, "坏 JSON scaffold 退出码 0")
        res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        check("bad-errors", any("bad_json" in e for e in res.get("errors", [])),
              "坏 JSON 记录到 errors")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_full_pipeline():
    root = tempfile.mkdtemp(prefix="skill-full-")
    try:
        inp = os.path.join(root, "input")
        out = os.path.join(root, "output")
        work = os.path.join(root, "work")
        os.makedirs(inp)
        _write(os.path.join(inp, "case.json"), _demo_case())
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write("# 演示任务\n")
        # 材料占位文件（仅用于发现与分类）
        with open(os.path.join(inp, "fig1.png"), "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n")

        # 骨架
        p = run(["scaffold", "--input", inp, "--out", out, "--work", work])
        check("pipe-scaffold", p.returncode == 0, "scaffold")
        # 发现
        p = run(["inspect", "--input", inp, "--out", out, "--work", work])
        check("pipe-inspect", p.returncode == 0, "inspect")
        # 模板
        p = run(["init", "--work", work])
        check("pipe-init", p.returncode == 0, "init")
        # 写真实 spec/style/evidence
        _write(os.path.join(work, "figure_spec.json"), _demo_spec())
        _write(os.path.join(work, "style_config.json"), _demo_style())
        _write(os.path.join(work, "evidence_map.json"), _demo_evidence())
        _write(os.path.join(work, "asset_mapping.json"),
               {"schema": "asset-mapping/v1", "assets": [], "stage_mapping": []})
        # 渲染 SVG
        p = run(["render", "--spec", os.path.join(work, "figure_spec.json"),
                 "--style", os.path.join(work, "style_config.json"),
                 "--out", out])
        check("pipe-render", p.returncode == 0, "render")
        svg = os.path.join(out, "fig1.svg")
        check("svg-exists", os.path.isfile(svg), "SVG 已产出")
        ET.parse(svg)
        # 合并
        p = run(["finalize", "--result", os.path.join(out, "result.json"),
                 "--evidence", os.path.join(work, "evidence_map.json"),
                 "--assets", os.path.join(work, "asset_mapping.json"),
                 "--style", os.path.join(work, "style_config.json"),
                 "--spec", os.path.join(work, "figure_spec.json"),
                 "--out", out])
        check("pipe-finalize", p.returncode == 0, "finalize")
        # 校验
        p = run(["validate", "--input", inp, "--result", os.path.join(out, "result.json"),
                 "--output-dir", out])
        check("pipe-validate", p.returncode == 0, "validate 退出码 0")
        res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        check("result-case-id", res.get("case_id") == "selftest-case", "case_id 正确")
        check("result-contract", "figures" in res and "notes" in res,
              "output_contract 字段已回填")
        check("result-status", res.get("status") == "complete",
              "status=complete，got %s" % res.get("status"))
        # 确定性：同输入重跑 finalize 结果一致
        p2 = run(["finalize", "--result", os.path.join(out, "result.json"),
                  "--evidence", os.path.join(work, "evidence_map.json"),
                  "--assets", os.path.join(work, "asset_mapping.json"),
                  "--style", os.path.join(work, "style_config.json"),
                  "--spec", os.path.join(work, "figure_spec.json"),
                  "--out", out])
        res2 = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        check("deterministic", p2.returncode == 0 and res2.get("status") == res.get("status"),
              "重复运行结果一致")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    print("selftest start")
    test_help()
    test_empty_input()
    test_bad_json()
    test_full_pipeline()
    print("selftest ALL PASS")


if __name__ == "__main__":
    main()
