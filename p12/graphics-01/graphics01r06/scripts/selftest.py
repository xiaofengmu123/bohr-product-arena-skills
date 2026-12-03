#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：空输入 / 坏 JSON / 全链路 / 重复运行 / 重绘。

退出码 0 表示通过，非 0 表示失败。仅依赖标准库，可在无外网环境运行。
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
PY = sys.executable or "python3"


def run(args):
    return subprocess.run([PY, "-B", MAIN] + args,
                          capture_output=True, text=True, timeout=60)


def check(cond, msg):
    if not cond:
        print("FAIL: %s" % msg)
        sys.exit(1)
    print("ok  : %s" % msg)


def write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if isinstance(obj, (bytes, bytearray)):
        with open(path, "wb") as fh:
            fh.write(bytes(obj))
        return
    with open(path, "w", encoding="utf-8") as fh:
        if isinstance(obj, str):
            fh.write(obj)
        else:
            json.dump(obj, fh, ensure_ascii=False, indent=2)


def main():
    base = tempfile.mkdtemp(prefix="g01-selftest-")

    # 1) 空输入目录
    empty_in = os.path.join(base, "empty-in")
    empty_out = os.path.join(base, "empty-out")
    empty_work = os.path.join(base, "empty-work")
    os.makedirs(empty_in)
    r = run(["scaffold", "--input", empty_in, "--out", empty_out,
             "--work", empty_work])
    check(r.returncode == 0, "空输入 scaffold 退出码 0")
    res = json.load(open(os.path.join(empty_out, "result.json"), encoding="utf-8"))
    check(res.get("case_id") == "unknown", "空输入 case_id=unknown")
    check(res.get("status") in ("partial", "insufficient_evidence", "failed"),
          "空输入 status 诚实")
    check("errors" in res and "uncertainty" in res, "空输入含 errors/uncertainty 字段")

    # 2) 坏 JSON 输入
    bad_in = os.path.join(base, "bad-in")
    bad_out = os.path.join(base, "bad-out")
    bad_work = os.path.join(base, "bad-work")
    os.makedirs(bad_in)
    write(os.path.join(bad_in, "case.json"), "{not valid json")
    write(os.path.join(bad_in, "task.md"), "题目要求\n")
    r = run(["scaffold", "--input", bad_in, "--out", bad_out, "--work", bad_work])
    check(r.returncode == 0, "坏 JSON scaffold 退出码 0")
    res2 = json.load(open(os.path.join(bad_out, "result.json"), encoding="utf-8"))
    check(any("bad_json" in e or "case_not_object" in e for e in res2.get("errors", [])),
          "坏 JSON 已记录到 errors")

    # 3) 全链路
    work = os.path.join(base, "work")
    out = os.path.join(base, "out")
    inp = os.path.join(base, "in")
    os.makedirs(inp)
    write(os.path.join(inp, "case.json"), {
        "case_id": "case-0101", "title": "demo",
        "output_contract": {"deliverable_files": [], "note": "demo"}})
    write(os.path.join(inp, "task.md"), "系列图统一任务\n")
    write(os.path.join(inp, "fig1.png"), b"\x89PNG\r\n\x1a\n" + b"0" * 64)

    r = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    check(r.returncode == 0, "全链路 scaffold 退出码 0")
    r = run(["inspect", "--input", inp, "--out", out, "--work", work])
    check(r.returncode == 0, "全链路 inspect 退出码 0")
    check(os.path.exists(os.path.join(work, "inventory.json")),
          "inventory.json 已生成")
    r = run(["init", "--work", work])
    check(r.returncode == 0, "init 退出码 0")
    for f in ("style_config.json", "asset_mapping.json", "figure_model.json", "plan.json"):
        check(os.path.exists(os.path.join(work, f)), "%s 模板已生成" % f)

    # 手写中间产物（模拟 Agent 抽取结果）
    model = {
        "schema": "figure-model/v1",
        "figures": [{
            "figure_id": "fig1", "source_ref": "/input/fig1.png", "title": "Demo",
            "preserve": {"orientation": "horizontal"},
            "objects": [
                {"id": "n1", "class": "protein", "label": "P1", "count": 2,
                 "evidence_ids": ["ev_1"]},
                {"id": "n2", "class": "complex", "label": "C1", "count": 1,
                 "evidence_ids": ["ev_2"]},
            ],
            "relations": [{"from": "n1", "to": "n2", "type": "activates",
                           "label": "激活"}],
        }],
    }
    style = {
        "schema": "style-config/v1",
        "palette": {"background": "#FFFFFF", "text": "#0F172A",
                    "primary": "#2563EB", "stroke": "#334155"},
        "font": {"family": "sans-serif", "title_size": 20,
                 "label_size": 12, "legend_size": 10},
        "stroke": {"line_width": 1.6, "arrow_len": 14, "arrow_head": 7},
        "object_classes": {
            "protein": {"fill": "#2563EB", "stroke": "#1E40AF", "shape": "rect"},
            "complex": {"fill": "#F59E0B", "stroke": "#B45309", "shape": "circle"},
        },
    }
    evidence = {
        "evidence_map": [
            {"id": "ev_1", "claim_kind": "object", "claim": "P1 出现 2 次",
             "locator": {"page": 1, "anchor": "fig1"}, "quote": "P1",
             "status": "confirmed", "basis": "vision", "count": 2,
             "source_ref": "/input/fig1.png"},
            {"id": "ev_2", "claim_kind": "object", "claim": "C1 出现 1 次",
             "locator": {"page": 1, "anchor": "fig1"}, "quote": "C1",
             "status": "confirmed", "basis": "vision", "count": 1,
             "source_ref": "/input/fig1.png"},
        ]}
    assets = {
        "schema": "asset-mapping/v1",
        "assets": [{"asset_id": "a1", "source_ref": "/input/fig1.png",
                    "locator": {"page": 1}, "quote": "P1",
                    "description": "蛋白 P1 素材"}],
        "stage_mapping": [{"figure_id": "fig1", "asset_ids": ["a1"]}],
    }
    plan = {
        "schema": "generation-plan/v1",
        "style_block": "统一风格块：无衬线、主色 #2563EB、线宽 1.6",
        "figures": [{"figure_id": "fig1",
                     "content_block": "P1(×2) → C1(×1)",
                     "asset_ids": ["a1"], "style_block": "统一风格块：无衬线、主色 #2563EB、线宽 1.6"}],
    }
    write(os.path.join(work, "figure_model.json"), model)
    write(os.path.join(work, "style_config.json"), style)
    write(os.path.join(work, "evidence_map.json"), evidence)
    write(os.path.join(work, "asset_mapping.json"), assets)
    write(os.path.join(work, "plan.json"), plan)

    r = run(["render", "--model", os.path.join(work, "figure_model.json"),
             "--style", os.path.join(work, "style_config.json"), "--out", out])
    check(r.returncode == 0, "render 退出码 0")
    svg_path = os.path.join(out, "fig1.svg")
    check(os.path.exists(svg_path), "fig1.svg 已生成")
    ET.parse(svg_path)
    check(True, "fig1.svg 可被 XML 解析")

    # 把 primary_outputs 填进 result.json
    res3 = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    res3["primary_outputs"] = [{"path": "fig1.svg", "kind": "svg"}]
    write(os.path.join(out, "result.json"), res3)

    r = run(["finalize", "--result", os.path.join(out, "result.json"),
             "--evidence", os.path.join(work, "evidence_map.json"),
             "--assets", os.path.join(work, "asset_mapping.json"),
             "--style", os.path.join(work, "style_config.json"),
             "--model", os.path.join(work, "figure_model.json"),
             "--plan", os.path.join(work, "plan.json"), "--out", out])
    check(r.returncode == 0, "finalize 退出码 0")
    final = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check(final.get("status") in ("complete", "partial"), "finalize 状态可判定")
    check(final.get("_validation", {}).get("errors") == [], "机器化校验无错误")

    r = run(["validate", "--input", inp, "--result",
             os.path.join(out, "result.json"), "--output-dir", out])
    check(r.returncode == 0, "validate 退出码 0（产物齐全、契约满足）")

    # 4) 重复运行稳定
    before = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    run(["finalize", "--result", os.path.join(out, "result.json"),
         "--evidence", os.path.join(work, "evidence_map.json"),
         "--assets", os.path.join(work, "asset_mapping.json"),
         "--style", os.path.join(work, "style_config.json"),
         "--model", os.path.join(work, "figure_model.json"),
         "--plan", os.path.join(work, "plan.json"), "--out", out])
    after = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check(before.get("status") == after.get("status"), "重复运行状态一致")

    # 5) 改 model 重跑 render 可重绘
    model["figures"][0]["objects"][0]["count"] = 3
    write(os.path.join(work, "figure_model.json"), model)
    r = run(["render", "--model", os.path.join(work, "figure_model.json"),
             "--style", os.path.join(work, "style_config.json"), "--out", out])
    check(r.returncode == 0, "改 model 后重跑 render 退出码 0")
    ET.parse(svg_path)
    check(True, "重绘 SVG 仍可解析")

    shutil.rmtree(base, ignore_errors=True)
    print("PASS: selftest 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
