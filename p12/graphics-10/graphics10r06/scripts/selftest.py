#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检。退出码 0 = 通过，1 = 存在失败。

覆盖三类场景：
1. 常规流程：case.json + task.md + 材料 → scaffold/extract/render/export/merge/validate 全链路；
2. 空输入目录：应退出 0 并产出合法 insufficient/partial 结果，不抛异常；
3. 坏 JSON：应捕获并降级，不崩溃。

只依赖 Python 标准库。运行时在临时目录里构造输入，避免污染工作区。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")
PY = sys.executable


def run(args, cwd=None):
    return subprocess.run(
        [PY, "-B", MAIN] + args, cwd=cwd,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
    )


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def make_case(root, bad_json=False):
    inp = os.path.join(root, "input")
    os.makedirs(inp, exist_ok=True)
    case = {
        "case_id": "demo-case-001",
        "title": "示例信号通路示意图",
        "output_contract": {
            "case_id": None,
            "editable_source_files": [],
            "export_files": [],
            "provenance": [],
            "required_outputs": ["figure.svg", "figure.png", "figure.pdf"],
        },
    }
    write(os.path.join(inp, "case.json"),
          "{bad" if bad_json else json.dumps(case, ensure_ascii=False))
    write(os.path.join(inp, "task.md"),
          "# 科研绘图·规范导出与文件检查\n\n机制图：A 激活 B，B 抑制 C。\n"
          "要求导出可编辑 SVG 与 300dpi PNG、矢量 PDF。\n")
    if not bad_json:
        write(os.path.join(inp, "material.txt"), "A -> B（激活）；B -| C（抑制）。\n")
    return inp


def run_pipeline(root):
    inp = make_case(root)
    out = os.path.join(root, "output")
    work = os.path.join(root, "work")
    steps = []
    steps.append(run(["scaffold", "--input", inp, "--out", out, "--work", work]))
    steps.append(run(["extract", "--input", inp, "--out", out, "--work", work]))
    # 回填模型：加入两个节点与一条边（模拟 Agent 阶段1 的抽取结果）
    model_path = os.path.join(work, "figure_model.json")
    with open(model_path, encoding="utf-8") as f:
        model = json.load(f)
    model["elements"] = [
        {"id": "n1", "kind": "node", "layer": "nodes", "x": 120, "y": 200, "w": 180, "h": 60,
         "label": "A", "evidence_id": "ev_1", "source_ref": "material.txt"},
        {"id": "n2", "kind": "node", "layer": "nodes", "x": 560, "y": 200, "w": 180, "h": 60,
         "label": "B", "evidence_id": "ev_2", "source_ref": "material.txt"},
        {"id": "e1", "kind": "edge", "layer": "edges", "from": "n1", "to": "n2",
         "label": "激活", "evidence_id": "ev_3", "source_ref": "material.txt"},
    ]
    model["evidence_map"] = [
        {"id": "ev_1", "claim_kind": "entity", "claim": "实体 A", "source_ref": "material.txt",
         "locator": {"page": 1, "anchor": "line 1"}, "quote": "A -> B（激活）",
         "status": "confirmed", "basis": "text", "maps_to": ["n1"]},
        {"id": "ev_2", "claim_kind": "entity", "claim": "实体 B", "source_ref": "material.txt",
         "locator": {"page": 1, "anchor": "line 1"}, "quote": "A -> B（激活）",
         "status": "confirmed", "basis": "text", "maps_to": ["n2"]},
        {"id": "ev_3", "claim_kind": "relation", "claim": "A 激活 B", "source_ref": "material.txt",
         "locator": {"page": 1, "anchor": "line 1"}, "quote": "A -> B（激活）",
         "status": "confirmed", "basis": "text", "maps_to": ["e1"]},
    ]
    model["legend"]["items"] = [
        {"label": "激活", "symbol": "line", "color": "#b3452c", "evidence_id": "ev_3"},
    ]
    model["revision"] = 2
    with open(model_path, "w", encoding="utf-8") as f:
        json.dump(model, f, ensure_ascii=False, indent=2)

    svg = os.path.join(out, "figure.svg")
    steps.append(run(["render", "--model", model_path, "--svg", svg]))
    steps.append(run(["export", "--svg", svg, "--model", model_path,
                      "--plan", os.path.join(work, "plan.json"), "--out", out, "--work", work]))
    steps.append(run(["merge", "--result", os.path.join(out, "result.json"),
                      "--plan", os.path.join(work, "plan.json"), "--model", model_path, "--work", work]))
    result = os.path.join(out, "result.json")
    steps.append(run(["validate", "--result", result, "--output-dir", out, "--work", work]))
    return steps, out, result


def check_artifacts(out, result_path):
    errors = []
    res = json.load(open(result_path, encoding="utf-8"))
    if not res.get("case_id"):
        errors.append("case_id 缺失")
    if res.get("status") not in ("complete", "partial", "failed", "insufficient_evidence"):
        errors.append("status 非法: %r" % res.get("status"))
    for key in ("editable_source_files", "export_files", "provenance", "sources",
                "uncertainty", "pending_human", "change_log"):
        if key not in res:
            errors.append("缺契约字段 %s" % key)
    svg = os.path.join(out, "figure.svg")
    if not os.path.exists(svg):
        errors.append("figure.svg 缺失")
    else:
        data = open(svg, encoding="utf-8").read()
        if "<svg" not in data or "</svg>" not in data:
            errors.append("figure.svg 不合法")
    png = os.path.join(out, "figure.png")
    if os.path.exists(png):
        with open(png, "rb") as f:
            if f.read(8) != b"\x89PNG\r\n\x1a\n":
                errors.append("figure.png 签名错误")
    pdf = os.path.join(out, "figure.pdf")
    if os.path.exists(pdf):
        with open(pdf, "rb") as f:
            if f.read(5) != b"%PDF-":
                errors.append("figure.pdf 签名错误")
    return errors


def main():
    root = tempfile.mkdtemp(prefix="sciplot_selftest_")
    failures = []
    try:
        # 场景1：常规全链路
        steps, out, result = run_pipeline(root)
        for i, s in enumerate(steps):
            if s.returncode not in (0,):
                failures.append("step %d 退出码 %d\nstderr: %s" % (i, s.returncode, s.stderr.decode("utf-8", "replace")[:500]))
        failures += check_artifacts(out, result)

        # 场景2：空输入目录
        empty = os.path.join(root, "empty", "input")
        os.makedirs(empty, exist_ok=True)
        s = run(["scaffold", "--input", empty, "--out", os.path.join(root, "empty", "output"),
                 "--work", os.path.join(root, "empty", "work")])
        if s.returncode != 0:
            failures.append("空目录 scaffold 退出码 %d" % s.returncode)
        else:
            r = json.load(open(os.path.join(root, "empty", "output", "result.json"), encoding="utf-8"))
            if r.get("status") not in ("partial", "failed", "insufficient_evidence"):
                failures.append("空目录 status 非法: %r" % r.get("status"))

        # 场景3：坏 JSON
        bad = make_case(os.path.join(root, "bad"), bad_json=True)
        s = run(["scaffold", "--input", bad, "--out", os.path.join(root, "bad", "output"),
                 "--work", os.path.join(root, "bad", "work")])
        if s.returncode != 0:
            failures.append("坏 JSON scaffold 退出码 %d" % s.returncode)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    if failures:
        print("SELFTEST FAIL (%d)" % len(failures))
        for f in failures:
            print(" - " + f)
        return 1
    print("SELFTEST OK: 全链路 / 空目录 / 坏 JSON 均通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
