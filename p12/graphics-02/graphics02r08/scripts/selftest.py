#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：在临时目录里跑三种场景，全部通过退出码 0。

场景：
  1. 正常案例：DOT 图（含反向/类型错误）+ 文字说明 → 完整管线 → 校验产物
  2. 空输入目录：不崩溃，产出 insufficient 语义的合法 result.json
  3. 坏 JSON：不崩溃，产出 input_error/partial 语义的合法 result.json

只依赖标准库；不写任何正式测试产物（临时目录结束后自动删除）。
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

FAILED = []


def run_main(args, cwd=HERE):
    return subprocess.run([sys.executable, "-B", MAIN] + args,
                          capture_output=True, text=True, cwd=cwd, timeout=300)


def check(name, cond, detail=""):
    mark = "PASS" if cond else "FAIL"
    print("[%s] %s %s" % (mark, name, detail))
    if not cond:
        FAILED.append(name)


def make_demo(tmp):
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    os.makedirs(inp)
    os.makedirs(out)
    os.makedirs(work)
    case = {
        "case_id": "demo-G02-001",
        "task": "关系图的箭头校正与版面重排",
        "output_contract": {
            "case_id": "string",
            "status": "string",
            "primary_outputs": "list",
            "editable_source_files": "list",
            "export_files": "list",
            "provenance": "list",
            "sources": "list",
            "uncertainty": "list",
            "change_log": "list",
        },
        "materials": ["graph.dot", "notes.md"],
    }
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 关系图的箭头校正与版面重排\n")
    # B -> A 是反向错误；C -> B 应是抑制却画成激活
    dot = """digraph demo {
  rankdir=TB;
  A [label="Akt"];
  B [label="mTOR"];
  C [label="PTEN"];
  B -> A [arrowhead=normal];
  C -> B [arrowhead=normal];
}"""
    with open(os.path.join(inp, "graph.dot"), "w", encoding="utf-8") as f:
        f.write(dot)
    notes = "Akt 激活 mTOR；PTEN 抑制 mTOR。"
    with open(os.path.join(inp, "notes.md"), "w", encoding="utf-8") as f:
        f.write(notes)
    return inp, out, work


def scenario_normal():
    tmp = tempfile.mkdtemp(prefix="sfig-selftest-normal-")
    try:
        inp, out, work = make_demo(tmp)
        r = run_main(["run", "--input", inp, "--out", out, "--work", work])
        check("正常案例管线退出码 0", r.returncode == 0,
              "rc=%d stderr=%s" % (r.returncode, r.stderr.strip()[:200]))
        rp = os.path.join(out, "result.json")
        check("result.json 存在", os.path.exists(rp))
        res = json.load(open(rp, encoding="utf-8")) if os.path.exists(rp) else {}
        check("status 字段", res.get("status") in ("complete", "partial"),
              "status=%s" % res.get("status"))
        check("output_contract 全字段回填",
              all(k in res for k in ("case_id", "primary_outputs",
                                     "editable_source_files", "export_files",
                                     "provenance", "sources", "uncertainty",
                                     "change_log")),
              "keys=%s" % sorted(res.keys()))
        svg = os.path.join(out, "figure.svg")
        check("figure.svg 存在", os.path.exists(svg))
        if os.path.exists(svg):
            try:
                ET.parse(svg)
                valid = True
            except Exception:
                valid = False
            check("figure.svg 是合法 XML", valid)
            txt = open(svg, encoding="utf-8").read()
            check("SVG 含图层与边/节点", "layer-edges" in txt
                  and "data-node-id=" in txt and "data-edge-id=" in txt)
        png = os.path.join(out, "figure.png")
        pdf = os.path.join(out, "figure.pdf")
        check("figure.png 存在且头合法",
              os.path.exists(png) and open(png, "rb").read(4) == b"\x89PNG")
        check("figure.pdf 存在且头合法",
              os.path.exists(pdf) and open(pdf, "rb").read(5) == b"%PDF-")
        check("evidence_map 非空", len(res.get("evidence_map", [])) > 0,
              "count=%d" % len(res.get("evidence_map", [])))
        corrected = [x for x in res.get("arrow_audit", [])
                     if x.get("status") == "corrected"]
        check("箭头审计有修正项", len(corrected) >= 1,
              "corrected=%d" % len(corrected))
        check("版面审计存在", bool(res.get("layout_audit", {}).get("method")))
        print("    arrow_audit 样本: %s" % json.dumps(
            res.get("arrow_audit", [])[:2], ensure_ascii=False))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def scenario_empty():
    tmp = tempfile.mkdtemp(prefix="sfig-selftest-empty-")
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(inp)
        r = run_main(["run", "--input", inp, "--out", out, "--work", work])
        check("空输入不崩溃(rc in 0,1)", r.returncode in (0, 1),
              "rc=%d" % r.returncode)
        rp = os.path.join(out, "result.json")
        res = json.load(open(rp, encoding="utf-8")) if os.path.exists(rp) else {}
        check("空输入 result.json 合法且非 complete",
              res.get("status") in ("partial", "failed") and
              "uncertainty" in res, "status=%s" % res.get("status"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def scenario_bad_json():
    tmp = tempfile.mkdtemp(prefix="sfig-selftest-bad-")
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(inp)
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            f.write("{not valid json")
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write("# 任务\n")
        r = run_main(["scaffold", "--input", inp, "--out", out, "--work", work])
        check("坏 JSON scaffold 退出码 0", r.returncode == 0,
              "rc=%d" % r.returncode)
        rp = os.path.join(out, "result.json")
        res = json.load(open(rp, encoding="utf-8")) if os.path.exists(rp) else {}
        check("坏 JSON 留下合法骨架", res.get("status") in
              ("partial", "failed") and "case_id" in res)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    print("== 关系图 Skill 自检 ==")
    check("main.py 存在", os.path.exists(MAIN))
    r = run_main([])
    check("main.py --help 退出码 0", r.returncode == 0)
    scenario_normal()
    scenario_empty()
    scenario_bad_json()
    print("==" * 20)
    if FAILED:
        print("未通过: %s" % ", ".join(FAILED))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
