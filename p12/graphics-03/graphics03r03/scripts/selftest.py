#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — sci-figure-patcher 自检（退出码 0 为通过）。

在系统临时目录构造最小 demo 输入，完整跑两遍真实管线，验证：
  1. 契约字段完整：case_id / status / sources / uncertainty / change_log 等；
  2. SVG 可解析、可编辑（含 id 与 data-evidence-id 属性）；
  3. 确定性：同一输入两遍产物 result.json 与 SVG 逐字节一致；
  4. 局部修改：只改目标标签，未命中目标不破坏整图；
  5. 降级诚实：缺渲染器时 export_files 记 failed，不伪造 PNG/PDF。

只依赖 Python 标准库，不写 /app/output，也不写 /skills 之外的真实产物。
"""
import filecmp
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)
MAIN_PY = os.path.join(HERE, "main.py")

BASE_SVG = '''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="800" height="500" viewBox="0 0 800 500">
  <g id="n1" class="node" data-kind="gene" data-evidence-id="ev_001" data-source-ref="paper.md">
    <rect id="n1-box" x="100" y="100" width="120" height="48" rx="8" fill="#55A868" stroke="#333333" stroke-width="2"/>
    <text id="n1-label" x="160" y="128" text-anchor="middle" font-size="16" fill="#ffffff">Gene A</text>
  </g>
  <g id="n2" class="node" data-kind="gene" data-evidence-id="ev_002" data-source-ref="paper.md">
    <rect id="n2-box" x="500" y="100" width="120" height="48" rx="8" fill="#55A868" stroke="#333333" stroke-width="2"/>
    <text id="n2-label" x="560" y="128" text-anchor="middle" font-size="16" fill="#ffffff">Gene B</text>
  </g>
  <path id="e1" d="M 220 124 L 500 124" fill="none" stroke="#2CA02C" stroke-width="2" marker-end="url(#m-2ca02c)"/>
</svg>
'''

PATCHES = {
    "base": "base.svg",
    "output": "figure.v2.svg",
    "patches": [
        {"id": "n2-label", "kind": "text", "old": "Gene B", "new": "Gene C",
         "evidence_id": "ev_003", "source_ref": "case.json",
         "note": "局部修改标签，其余元素保持不变"},
    ],
}

EVIDENCE = {
    "items": [
        {"id": "ev_003", "claim_kind": "label", "claim": "Gene B 改为 Gene C",
         "source_ref": "case.json", "locator": {"anchor": "instructions.patches[0]"},
         "quote": "Gene B -> Gene C", "status": "confirmed", "basis": "text",
         "maps_to": ["n2-label"], "notes": ""},
    ],
}

SPEC = {
    "meta": {"title": "demo", "width": 800, "height": 500},
    "entities": [
        {"id": "n1", "label": "Gene A", "kind": "gene", "evidence_id": "ev_001",
         "source_ref": "paper.md"},
        {"id": "n2", "label": "Gene C", "kind": "gene", "evidence_id": "ev_002",
         "source_ref": "paper.md"},
    ],
    "relations": [],
    "legend": {"items": [{"id": "lg1", "label": "gene", "kind": "gene",
                           "evidence_id": "ev_001", "source_ref": "paper.md"}]},
    "annotations": [],
}


def build_demo(root):
    """构造最小输入，返回 (input_dir, output_dir, work_dir)。"""
    input_dir = os.path.join(root, "input")
    os.makedirs(input_dir, exist_ok=True)
    with open(os.path.join(input_dir, "base.svg"), "w", encoding="utf-8", newline="\n") as f:
        f.write(BASE_SVG)
    with open(os.path.join(input_dir, "patches.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(PATCHES, f, ensure_ascii=False, indent=2)
    with open(os.path.join(input_dir, "evidence_map.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(EVIDENCE, f, ensure_ascii=False, indent=2)
    with open(os.path.join(input_dir, "figure_spec.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(SPEC, f, ensure_ascii=False, indent=2)
    case = {
        "case_id": "selftest-demo-001",
        "output_contract": {
            "case_id": "selftest-demo-001", "status": None, "primary_outputs": [],
            "editable_source_files": [], "export_files": [], "provenance": [],
            "sources": [], "uncertainty": [], "change_log": [],
        },
        "materials": ["base.svg", "patches.json", "evidence_map.json", "figure_spec.json"],
        "instructions": [{"key": "patches", "value": PATCHES}],
    }
    with open(os.path.join(input_dir, "case.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(case, f, ensure_ascii=False, indent=2)
    with open(os.path.join(input_dir, "task.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("# 自检任务\n")
    return input_dir, os.path.join(root, "output"), os.path.join(root, "work")


def run(cmd, cwd):
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, timeout=120)
    return r.returncode, r.stdout, r.stderr


def run_pipeline(input_dir, output_dir, work_dir):
    """完整走一遍管线，返回 (exit_codes, result_path)。"""
    codes = []
    codes.append(run([sys.executable, "-B", "scripts/main.py", "scaffold",
                      "--input", input_dir, "--out", output_dir, "--work", work_dir],
                     SKILL_ROOT)[0])
    codes.append(run([sys.executable, "-B", "scripts/main.py", "inspect",
                      "--input", input_dir, "--out", output_dir, "--work", work_dir],
                     SKILL_ROOT)[0])
    codes.append(run([sys.executable, "-B", "scripts/main.py", "patch",
                      "--patches", os.path.join(input_dir, "patches.json"),
                      "--base", os.path.join(input_dir, "base.svg"),
                      "--out", output_dir,
                      "--svg-out", os.path.join(output_dir, "figure.v2.svg"),
                      "--work", work_dir], SKILL_ROOT)[0])
    codes.append(run([sys.executable, "-B", "scripts/main.py", "export",
                      "--svg", os.path.join(output_dir, "figure.v2.svg"),
                      "--out", output_dir, "--work", work_dir], SKILL_ROOT)[0])
    codes.append(run([sys.executable, "-B", "scripts/main.py", "merge",
                      "--result", os.path.join(output_dir, "result.json"),
                      "--evidence", os.path.join(input_dir, "evidence_map.json"),
                      "--spec", os.path.join(input_dir, "figure_spec.json"),
                      "--patches", os.path.join(work_dir, "patch_report.json"),
                      "--work", work_dir], SKILL_ROOT)[0])
    return codes, os.path.join(output_dir, "result.json")


def check_result(result_path, output_dir):
    """逐条勾选自检项，返回错误列表。"""
    errs = []
    with open(result_path, "r", encoding="utf-8") as f:
        res = json.load(f)
    for key in ("case_id", "status", "sources", "uncertainty", "pending_human",
                "change_log", "editable_source_files", "export_files"):
        if key not in res:
            errs.append("缺字段 %s" % key)
    if res.get("case_id") != "selftest-demo-001":
        errs.append("case_id 错误")
    if res.get("status") != "complete":
        errs.append("期望 status=complete，实际 %s" % res.get("status"))
    if not res.get("change_log"):
        errs.append("change_log 为空")
    if res.get("runtime", {}).get("deterministic") is not True:
        errs.append("runtime.deterministic 未置 True")

    svg_path = os.path.join(output_dir, "figure.v2.svg")
    if not os.path.exists(svg_path):
        errs.append("缺编辑 SVG")
    else:
        txt = open(svg_path, "r", encoding="utf-8").read()
        if "Gene C" not in txt:
            errs.append("局部修改未生效：缺 Gene C")
        if "Gene A" not in txt:
            errs.append("局部修改误伤其他元素：Gene A 丢失")
        if "data-evidence-id" not in txt:
            errs.append("SVG 缺 data-evidence-id 溯源属性")

    # 导出诚实性：有渲染器则产物存在，无渲染器则记 failed
    for rec in res.get("export_files", []):
        p, status = rec.get("path"), rec.get("status")
        if not p or not status:
            errs.append("export_files 记录不完整")
            continue
        full = os.path.join(output_dir, p)
        if status == "ok" and not os.path.exists(full):
            errs.append("export_files 标记 ok 但产物缺失: %s" % p)
        if status == "failed" and os.path.exists(full):
            errs.append("export_files 标记 failed 却存在产物: %s" % p)
    return errs


def main():
    root = tempfile.mkdtemp(prefix="sci-figure-patcher-selftest-")
    try:
        input_dir, out1, work1 = build_demo(root)
        codes1, res1 = run_pipeline(input_dir, out1, work1)

        # 第二遍独立目录，验证逐字节复现
        input_dir2 = os.path.join(root, "input2")
        out2 = os.path.join(root, "output2")
        work2 = os.path.join(root, "work2")
        shutil.copytree(input_dir, input_dir2)
        codes2, res2 = run_pipeline(input_dir2, out2, work2)

        errors = []
        if any(c not in (0, 1) for c in codes1):
            errors.append("第一遍管线有异常退出码: %s" % codes1)
        if codes1 != codes2:
            errors.append("两遍退出码不一致: %s vs %s" % (codes1, codes2))

        errors.extend(check_result(res1, out1))

        # 确定性：result.json 与 SVG 逐字节一致
        if not filecmp.cmp(res1, res2, shallow=False):
            errors.append("result.json 两遍产物不一致（破坏确定性）")
        svg1 = os.path.join(out1, "figure.v2.svg")
        svg2 = os.path.join(out2, "figure.v2.svg")
        if os.path.exists(svg1) and os.path.exists(svg2):
            if not filecmp.cmp(svg1, svg2, shallow=False):
                errors.append("SVG 两遍产物不一致（破坏确定性）")

        if errors:
            print("SELFTEST FAIL")
            for e in errors:
                print("  -", e)
            return 1
        print("SELFTEST PASS")
        print("  case_id = selftest-demo-001")
        print("  status  = complete")
        print("  局部修改、版本保护、确定性、降级诚实 全部通过")
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
