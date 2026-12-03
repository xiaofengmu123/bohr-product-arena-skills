#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — relation-arrow-fixer 自检（退出码 0 = 通过）。

构造一个合成案例：图中边方向画反（B→A 激活），真值为 A→B 激活；
同时含一条箭头类型错误（应为抑制却画成激活）。运行完整管线并逐项断言：
  1) scaffold 先落盘 partial 骨架
  2) extract 解析出 2 条边、产生至少 2 条校正
  3) render 后 SVG 可解析，且校正后箭头方向/类型正确
  4) export 诚实记录（无渲染器时记 failed，不伪造）
  5) validate 不报硬错误（除环境缺渲染器导致的导出件缺失外）
  6) merge 后 result.json 契约字段齐全

只依赖标准库；运行：python -B scripts/selftest.py
"""
import json
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")
PY = sys.executable


def run(*args, **kw):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    return subprocess.run([PY, "-B", MAIN] + list(args),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding="utf-8", errors="replace",
                          env=env, **kw)


def fail(msg):
    print("FAIL:", msg)
    sys.exit(1)


def main():
    tmp = tempfile.mkdtemp(prefix="arrowfixer-selftest-")
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    os.makedirs(inp)

    # ---- 合成输入 ----
    case = {
        "case_id": "selftest-001",
        "output_contract": {
            "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
            "editable_source_files": [{"path": "figure.svg", "kind": "svg"}],
            "export_files": [{"path": "figure.png", "format": "png"}],
        },
        "relations": [
            {"source": "A", "target": "B", "type": "activation"},
            {"source": "B", "target": "C", "type": "inhibition"},
        ],
    }
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 箭头校正自检\n修正方向与箭头类型。\n")

    # 源 SVG：B->A 激活（方向反），B->C 激活（类型错，应为抑制）
    svg = """<svg xmlns="http://www.w3.org/2000/svg" width="800" height="400" viewBox="0 0 800 400">
<defs>
<marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="black"/></marker>
</defs>
<rect id="nA" x="80" y="160" width="80" height="40" fill="#eee"/>
<text x="120" y="184" text-anchor="middle">A</text>
<rect id="nB" x="280" y="160" width="80" height="40" fill="#eee"/>
<text x="320" y="184" text-anchor="middle">B</text>
<rect id="nC" x="480" y="160" width="80" height="40" fill="#eee"/>
<text x="520" y="184" text-anchor="middle">C</text>
<line id="e1" x1="320" y1="180" x2="120" y2="180" stroke="black" marker-end="url(#arrow)"/>
<line id="e2" x1="320" y1="180" x2="520" y2="180" stroke="black" marker-end="url(#arrow)"/>
</svg>"""
    with open(os.path.join(inp, "figure.svg"), "w", encoding="utf-8") as f:
        f.write(svg)

    # ---- 1. scaffold ----
    r = run("scaffold", "--input", inp, "--out", out, "--work", work)
    if r.returncode != 0:
        fail("scaffold 退出码 %d: %s" % (r.returncode, r.stderr))
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    if res.get("status") != "partial":
        fail("scaffold 未产出 partial 骨架")
    for k in ("case_id", "status", "primary_outputs", "sources",
              "uncertainty", "pending_human", "change_log"):
        if k not in res:
            fail("result.json 缺字段 %s" % k)
    if res.get("case_id") != "selftest-001":
        fail("case_id 错误: %s" % res.get("case_id"))

    # ---- 2. extract ----
    r = run("extract", "--input", inp, "--out", out, "--work", work)
    if r.returncode != 0:
        fail("extract 退出码 %d: %s" % (r.returncode, r.stderr))
    graph = json.load(open(os.path.join(work, "graph.json"), encoding="utf-8"))
    plan = json.load(open(os.path.join(work, "correction_plan.json"), encoding="utf-8"))
    if len(graph.get("edges", [])) != 2:
        fail("应解析出 2 条边，实际 %d" % len(graph.get("edges", [])))
    if len(plan.get("corrections", [])) < 2:
        fail("应产生至少 2 条校正，实际 %d" % len(plan.get("corrections", [])))

    # ---- 3. render ----
    r = run("render", "--spec", os.path.join(work, "graph.json"),
            "--svg", os.path.join(out, "figure.svg"))
    if r.returncode != 0:
        fail("render 退出码 %d: %s" % (r.returncode, r.stderr))
    tree = ET.parse(os.path.join(out, "figure.svg"))
    ns = {"s": "http://www.w3.org/2000/svg"}
    lines = tree.getroot().findall(".//s:line", ns)
    e1 = next((l for l in lines if l.get("id") == "e1"), None)
    e2 = next((l for l in lines if l.get("id") == "e2"), None)
    if e1 is None or e2 is None:
        fail("render 后未保留边 e1/e2")
    # e1 应为 A(120)->B(320)：x1<x2
    if float(e1.get("x1")) >= float(e1.get("x2")):
        fail("e1 方向未反转")
    if float(e2.get("x1")) >= float(e2.get("x2")):
        fail("e2 方向不应反转")
    # e2 箭头类型应为抑制（bar 标记），不是原激活 arrow
    me2 = e2.get("marker-end") or ""
    if "bar" not in me2 and "__bar" not in me2:
        fail("e2 箭头类型未校正为抑制，marker=%s" % me2)

    # ---- 4. export ----
    r = run("export", "--svg", os.path.join(out, "figure.svg"), "--out", out,
            "--work", work)
    if r.returncode != 0:
        fail("export 退出码 %d" % r.returncode)
    recs = json.load(open(os.path.join(work, "export_records.json"),
                          encoding="utf-8"))["records"]
    # 无渲染器时允许 failed，但必须诚实记录；伪造 PNG 才算失败
    for rec in recs:
        if rec.get("status") == "ok" and not os.path.exists(
                os.path.join(out, rec["path"])):
            fail("export 记录 ok 但文件不存在: %s" % rec["path"])

    # ---- 5. 回填 result.json 主产物与导出记录（模拟 Agent 增量） ----
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
    res["editable_source_files"] = [{"path": "figure.svg", "kind": "svg",
                                     "layers": True, "editable_text": True}]
    res["export_files"] = recs
    json.dump(res, open(os.path.join(out, "result.json"), "w", encoding="utf-8"),
              ensure_ascii=False)

    # ---- 6. merge ----
    r = run("merge", "--result", os.path.join(out, "result.json"),
            "--graph", os.path.join(work, "graph.json"),
            "--plan", os.path.join(work, "correction_plan.json"),
            "--work", work)
    if r.returncode != 0:
        fail("merge 退出码 %d" % r.returncode)
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    if not res.get("evidence_map"):
        fail("merge 后 evidence_map 为空")
    if not res.get("provenance"):
        fail("merge 后 provenance 为空")

    # ---- 7. validate（环境缺渲染器时导出件缺失不作为硬错误） ----
    r = run("validate", "--result", os.path.join(out, "result.json"),
            "--output-dir", out)
    errors = json.loads(r.stdout).get("errors", [])
    fatal = [e for e in errors if "导出件不存在" not in e and "PDF 头部" not in e
             and "PNG 头部" not in e]
    if fatal:
        fail("validate 硬错误: %s" % fatal)

    print("ok — 全部自检通过")
    print("  case_id:", res["case_id"])
    print("  corrections:", len(plan["corrections"]))
    print("  evidence:", len(res["evidence_map"]))
    print("  state:", json.load(open(os.path.join(work, "state.json"),
                                    encoding="utf-8"))["stages"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
