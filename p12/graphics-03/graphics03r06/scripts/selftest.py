#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 在临时目录跑通 scaffold→model→plan→apply→validate→merge 全链路。

只用标准库，不写正式答案，不产生对外交付物。退出码 0 为通过。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

DEMO_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300" viewBox="0 0 400 300">
  <rect id="box1" x="10" y="10" width="80" height="40" fill="#4C72B0"/>
  <text id="t1" x="50" y="35" font-size="12" fill="#000000">Control</text>
  <text id="t2" x="50" y="80" font-size="12" fill="#000000">Treatment</text>
</svg>
"""


def run(args, cwd=None):
    return subprocess.run([sys.executable, "-B", MAIN] + args,
                          cwd=cwd or HERE, capture_output=True, text=True)


def main():
    base = tempfile.mkdtemp(prefix="patcher_selftest_")
    inp = os.path.join(base, "input")
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    os.makedirs(inp)
    svg_path = os.path.join(inp, "figure.svg")
    with open(svg_path, "w", encoding="utf-8") as f:
        f.write(DEMO_SVG)
    case = {
        "case_id": "case-demo-001",
        "instruction": "把 Control 标签改为 Vehicle，并把主色 #4C72B0 改为 #DD8452",
        "output_contract": {"figure": {"type": "file"}, "tags": {"type": "array"}},
    }
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 科研绘图局部修改自检案例\ncase_id: case-demo-001\n")

    fails = []

    def check(cond, msg):
        if not cond:
            fails.append(msg)
            print("FAIL:", msg)

    r = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    check(r.returncode == 0, "scaffold 退出码非 0: %s" % r.stdout + r.stderr)
    res_path = os.path.join(out, "result.json")
    check(os.path.exists(res_path), "result.json 骨架未落盘")
    res = json.load(open(res_path, encoding="utf-8"))
    check(res.get("case_id") == "case-demo-001", "case_id 未回填")
    check("figure" in res and "tags" in res, "output_contract 字段未回填")

    r = run(["model", "--source", svg_path, "--work", work])
    check(r.returncode == 0, "model 退出码非 0: %s" % r.stderr)
    model_path = os.path.join(work, "figure_model.json")
    model = json.load(open(model_path, encoding="utf-8"))
    check(model.get("kind") == "svg", "model kind 非 svg")
    check(len(model.get("index", [])) >= 4, "model 图元索引数量异常")

    plan_path = os.path.join(work, "plan.json")
    r = run(["plan", "--model", model_path, "--work", work, "--plan-out", plan_path,
             "--intent", "改标签与主色"])
    check(r.returncode == 0, "plan 退出码非 0: %s" % r.stderr)
    plan = json.load(open(plan_path, encoding="utf-8"))
    plan["operations"] = [
        {"id": "op1", "target": "t1", "field": "text", "before": "Control",
         "after": "Vehicle", "rationale": "标签替换", "evidence_id": "ev1"},
        {"id": "op2", "target": "box1", "field": "attr.fill", "before": "#4C72B0",
         "after": "#DD8452", "rationale": "主色替换", "evidence_id": "ev2"},
    ]
    with open(plan_path, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=2)

    r = run(["apply", "--source", svg_path, "--plan", plan_path, "--model", model_path,
             "--out-figure", os.path.join(out, "figure.svg"),
             "--versions-dir", os.path.join(out, "versions"), "--work", work])
    check(r.returncode == 0, "apply 退出码非 0: %s" % r.stdout + r.stderr)
    new_svg = open(os.path.join(out, "figure.svg"), encoding="utf-8").read()
    check("Vehicle" in new_svg and "Control" not in new_svg, "文本修改未生效或误删")
    check("#DD8452" in new_svg and "#4C72B0" not in new_svg, "颜色修改未生效或误删")
    check("Treatment" in new_svg, "未请求的标签发生漂移")
    check('id="t2"' in new_svg, "未请求图元发生漂移")
    manifest = json.load(open(os.path.join(out, "versions", "manifest.json"),
                              encoding="utf-8"))
    check(len(manifest.get("items", [])) == 2, "版本清单应为 2 项")
    check(manifest.get("current") == "v2", "当前版本应为 v2")

    ev_path = os.path.join(work, "evidence_map.json")
    with open(ev_path, "w", encoding="utf-8") as f:
        json.dump([
            {"id": "ev1", "claim_kind": "text", "claim": "标签为 Control",
             "source_ref": "figure.svg", "locator": {"page": 1, "anchor": "t1"},
             "quote": "Control", "status": "confirmed", "basis": "text", "maps_to": ["t1"]},
            {"id": "ev2", "claim_kind": "style", "claim": "主色 #4C72B0",
             "source_ref": "figure.svg", "locator": {"page": 1, "anchor": "box1"},
             "quote": "#4C72B0", "status": "confirmed", "basis": "text", "maps_to": ["box1"]},
        ], f, ensure_ascii=False, indent=2)

    r = run(["merge", "--result", res_path, "--evidence", ev_path, "--model", model_path,
             "--plan", plan_path, "--work", work, "--input", inp, "--out", out])
    check(r.returncode == 0, "merge 退出码非 0: %s" % r.stderr)
    res = json.load(open(res_path, encoding="utf-8"))
    check(len(res.get("evidence_map", [])) == 2, "evidence_map 未合并")
    check(res["edit_plan"]["operation_count"] == 2, "edit_plan 操作数错误")
    check(res["versions"]["count"] == 2, "versions 未合并")

    r = run(["validate", "--result", res_path, "--output-dir", out])
    check(r.returncode == 0, "validate 未通过: %s" % r.stdout + r.stderr)

    shutil.rmtree(base, ignore_errors=True)
    if fails:
        print("selftest FAILED: %d 项" % len(fails))
        return 1
    print("selftest OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
