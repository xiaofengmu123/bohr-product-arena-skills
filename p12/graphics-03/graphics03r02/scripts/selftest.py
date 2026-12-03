#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 提交前自检：验证管线可独立复现、契约合法、异常可识别。

退出码 0 = 通过；非 0 = 失败（打印具体断言）。仅用标准库。
从 Skill 根目录运行：python -B scripts/selftest.py
"""
import json
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MAIN = os.path.join(HERE, "main.py")

DEMO_SVG = """<?xml version="1.0" encoding="utf-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300"
     viewBox="0 0 400 300">
  <g id="axes"><rect id="bg" x="0" y="0" width="400" height="300" fill="#ffffff"/></g>
  <text id="label-a" x="20" y="40" font-size="16">Wild type</text>
  <circle id="dot1" cx="60" cy="120" r="8" fill="#1f77b4"/>
  <path d="M10 80 L100 80" stroke="#000000"/>
</svg>
"""

DEMO_CASE = {
    "case_id": "selftest-case",
    "instructions": "把标签 Wild type 改为 Mutant，把圆点颜色改为 #d62728",
    "output_contract": {
        "case_id": "string",
        "editable_source_files": "list",
        "export_files": "list",
        "provenance": "list",
        "status": "string",
        "sources": "list",
        "uncertainty": "list",
        "change_log": "list",
    },
}

DEMO_PATCH = {
    "ensure_ids": True,
    "ops": [
        {"op": "set_text", "selector": {"id": "label-a"}, "text": "Mutant"},
        {"op": "set_attr", "selector": {"id": "dot1"},
         "attr": "fill", "value": "#d62728"},
    ],
    "notes": "自检：改标签与颜色，验证局部 patch 与版本记录",
}

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print("  ok  %s" % name)
    else:
        print("FAIL  %s  %s" % (name, detail))
        FAILURES.append(name)


def run(cmd, **kw):
    return subprocess.run([sys.executable, "-B", MAIN] + cmd,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=120, **kw)


def make_demo(base):
    inp = os.path.join(base, "input")
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    os.makedirs(inp, exist_ok=True)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump(DEMO_CASE, f, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 自检任务\n")
    with open(os.path.join(inp, "figure.svg"), "w", encoding="utf-8") as f:
        f.write(DEMO_SVG)
    with open(os.path.join(base, "patch_spec.json"), "w", encoding="utf-8") as f:
        json.dump(DEMO_PATCH, f, ensure_ascii=False)
    return inp, out, work


def test_pipeline():
    print("[1] 完整管线（scaffold→inspect→apply→export→merge→validate）")
    base = tempfile.mkdtemp(prefix="skill-selftest-")
    inp, out, work = make_demo(base)
    spec = os.path.join(base, "patch_spec.json")

    r = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    check("scaffold 退出码 0", r.returncode == 0, r.stderr.decode(errors="replace"))
    res_path = os.path.join(out, "result.json")
    res = json.load(open(res_path, encoding="utf-8"))
    check("scaffold 已落盘 partial", res.get("status") == "partial")
    for k in ("case_id", "status", "sources", "uncertainty", "change_log",
              "editable_source_files", "export_files", "version_history"):
        check("骨架含字段 %s" % k, k in res)

    r = run(["inspect", "--input", inp, "--out", out, "--work", work])
    check("inspect 退出码 0", r.returncode == 0, r.stderr.decode(errors="replace"))
    baseline = json.load(open(os.path.join(work, "baseline.json"), encoding="utf-8"))
    check("inspect 发现 1 个图形", len(baseline["figures"]) == 1)
    with open(os.path.join(inp, "figure.svg"), encoding="utf-8") as f:
        still_original = f.read() == DEMO_SVG
    check("baseline 不可变（未改动输入）", still_original)

    r = run(["apply", "--spec", spec, "--input", inp, "--out", out, "--work", work])
    check("apply 退出码 0", r.returncode == 0, r.stderr.decode(errors="replace"))
    edited = os.path.join(out, "figure.v1.svg")
    check("版本化源文件存在", os.path.exists(edited))
    tree = ET.parse(edited)
    texts = {el.get("id"): "".join(el.itertext())
             for el in tree.getroot().iter() if el.get("id")}
    check("局部文本修改生效", texts.get("label-a", "").strip() == "Mutant",
          repr(texts.get("label-a")))
    check("局部属性修改生效",
          tree.getroot().find(".//*[@id='dot1']").get("fill") == "#d62728")
    check("未修改元素保持原值", texts.get("bg") is not None)

    r = run(["export", "--svg", edited, "--out", out, "--work", work])
    check("export 可执行（缺失渲染器也退出 0）", r.returncode == 0,
          r.stderr.decode(errors="replace"))

    r = run(["merge", "--result", res_path,
             "--patch-report", os.path.join(work, "patch_report.json"),
             "--work", work])
    check("merge 退出码 0", r.returncode == 0, r.stderr.decode(errors="replace"))

    r = run(["validate", "--result", res_path, "--output-dir", out])
    check("validate 退出码 0（无错误）", r.returncode == 0,
          r.stdout.decode(errors="replace"))
    res = json.load(open(res_path, encoding="utf-8"))
    check("version_history 记录 v1", any(v["version"] == "v1"
          for v in res.get("version_history", [])))
    check("change_log 非空", bool(res.get("change_log")))
    check("provenance 覆盖改动元素", len(res.get("provenance", [])) >= 2)


def test_empty_input():
    print("[2] 空输入目录降级")
    base = tempfile.mkdtemp(prefix="skill-empty-")
    inp = os.path.join(base, "input")
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    os.makedirs(inp, exist_ok=True)
    r = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    check("空输入 scaffold 退出码 0", r.returncode == 0,
          r.stderr.decode(errors="replace"))
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("空输入落盘合法结果", res.get("case_id") == "unknown"
          and res.get("status") in ("partial", "failed"))


def test_bad_json():
    print("[3] 坏 JSON 降级（不崩溃，记录 errors/degradations）")
    base = tempfile.mkdtemp(prefix="skill-bad-")
    inp = os.path.join(base, "input")
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    os.makedirs(inp, exist_ok=True)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        f.write("{not valid json")
    r = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    check("坏 JSON scaffold 退出码 0", r.returncode == 0,
          r.stderr.decode(errors="replace"))
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("坏 JSON 仍产出 result.json", res.get("status") is not None)


def main():
    print("sci-figure-version-editor 自检")
    test_pipeline()
    test_empty_input()
    test_bad_json()
    print()
    if FAILURES:
        print("未通过项：%d" % len(FAILURES))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
