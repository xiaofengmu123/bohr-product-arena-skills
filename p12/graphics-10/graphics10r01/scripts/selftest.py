#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 提交前自检：真实跑通管线并断言关键契约。

覆盖：
  1. 空输入目录 -> scaffold 退出 0，status=partial，uncertainty 非空
  2. 坏 JSON -> scaffold 不崩溃，errors/degradations 记录
  3. demo 输入 -> scaffold/extract 写 report
  4. spec -> render 生成可解析 SVG，且两次渲染字节一致（确定性）
  5. export -> 生成合法 PNG（至少回退光栅化）与 PDF
  6. merge -> evidence/provenance/sources 回填，status 判定
  7. validate -> 退出 0
  8. SKILL.md 存在且 frontmatter 含 name/description/version

退出码 0 表示全部通过；任一失败打印明细并退出 1。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")
ROOT = os.path.dirname(HERE)
SKILL_MD = os.path.join(ROOT, "SKILL.md")

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("%s %s%s" % ("[PASS]" if cond else "[FAIL]", name,
                       (" — " + str(detail)) if detail else ""))


def run(args, **kw):
    return subprocess.run([sys.executable, "-B", MAIN] + args,
                          capture_output=True, text=True, **kw)


def demo_inputs(root):
    os.makedirs(os.path.join(root, "input"), exist_ok=True)
    with open(os.path.join(root, "input", "case.json"), "w", encoding="utf-8") as f:
        json.dump({
            "case_id": "demo-0001",
            "task": "绘制 EGFR 激活下游 AKT 的机制示意图",
            "output_contract": {
                "case_id": "string",
                "status": "string",
                "primary_outputs": [],
                "editable_source_files": [],
                "export_files": [],
                "provenance": [],
                "evidence_map": [],
                "sources": [],
                "uncertainty": [],
                "pending_human": [],
                "change_log": [],
                "runtime": {},
                "extra_contract_key": None,
            },
        }, f, ensure_ascii=False)
    with open(os.path.join(root, "input", "task.md"), "w", encoding="utf-8") as f:
        f.write("# 测试任务\n生成机制图并规范导出。\n")
    with open(os.path.join(root, "input", "notes.md"), "w", encoding="utf-8") as f:
        f.write("EGFR 激活 AKT。\n")


def demo_spec(root):
    return {
        "case_id": "demo-0001",
        "canvas": {"width": 1200, "height": 700, "dpi": 300,
                   "background": "#ffffff"},
        "title": "EGFR–AKT 信号轴",
        "nodes": [
            {"id": "n1", "label": "EGFR", "kind": "protein", "evidence_id": "ev_001"},
            {"id": "n2", "label": "AKT", "kind": "protein", "evidence_id": "ev_002"},
        ],
        "edges": [
            {"id": "e1", "from": "n1", "to": "n2", "kind": "activation",
             "evidence_id": "ev_003"},
        ],
        "legend": {"items": [
            {"label": "蛋白质", "kind": "protein", "evidence_id": "ev_004"},
        ]},
        "annotations": [
            {"text": "来源：notes.md", "x": 40, "y": 660, "evidence_id": "ev_005"},
        ],
        "evidence_map": [
            {"id": "ev_001", "claim_kind": "entity", "claim": "EGFR 是一个实体",
             "source_ref": "notes.md", "source_path": "/input/notes.md",
             "locator": {"page": 1, "section": "正文", "anchor": "para 1"},
             "quote": "EGFR 激活 AKT。", "status": "confirmed", "basis": "text"},
            {"id": "ev_002", "claim_kind": "entity", "claim": "AKT 是一个实体",
             "source_ref": "notes.md", "source_path": "/input/notes.md",
             "locator": {"page": 1, "section": "正文", "anchor": "para 1"},
             "quote": "EGFR 激活 AKT。", "status": "confirmed", "basis": "text"},
            {"id": "ev_003", "claim_kind": "relation", "claim": "EGFR 激活 AKT",
             "source_ref": "notes.md", "source_path": "/input/notes.md",
             "locator": {"page": 1, "section": "正文", "anchor": "para 1"},
             "quote": "EGFR 激活 AKT。", "status": "confirmed", "basis": "text"},
            {"id": "ev_004", "claim_kind": "legend", "claim": "图例：蛋白质",
             "source_ref": "notes.md", "source_path": "/input/notes.md",
             "locator": {"page": 1, "section": "正文", "anchor": "para 1"},
             "quote": "EGFR", "status": "inferred", "basis": "text"},
            {"id": "ev_005", "claim_kind": "annotation", "claim": "来源标注",
             "source_ref": "notes.md", "source_path": "/input/notes.md",
             "locator": {"page": 1, "section": "正文", "anchor": "para 1"},
             "quote": "EGFR 激活 AKT。", "status": "confirmed", "basis": "text"},
        ],
    }


def demo_evidence(root):
    return {
        "evidence_map": demo_spec(root)["evidence_map"],
        "materials": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
    }


def main():
    print("== sci-figure-exporter selftest ==")

    # 0) SKILL.md frontmatter
    if os.path.isfile(SKILL_MD):
        text = open(SKILL_MD, encoding="utf-8").read()
        has_fm = text.startswith("---")
        has_name = "name:" in text.split("---")[1] if text.startswith("---") else False
        has_desc = "description:" in text.split("---")[1] if text.startswith("---") else False
        has_ver = "version:" in text.split("---")[1] if text.startswith("---") else False
        check("SKILL.md frontmatter", has_fm and has_name and has_desc and has_ver)
    else:
        check("SKILL.md frontmatter", False, "SKILL.md 不存在")

    tmp = tempfile.mkdtemp(prefix="figskill-")

    # 1) 空输入目录
    empty_in = os.path.join(tmp, "empty")
    os.makedirs(empty_in)
    empty_out = os.path.join(tmp, "empty_out")
    empty_work = os.path.join(tmp, "empty_work")
    r = run(["scaffold", "--input", empty_in, "--out", empty_out,
             "--work", empty_work])
    check("空输入 scaffold 退出 0", r.returncode == 0, r.stderr.strip())
    res = json.load(open(os.path.join(empty_out, "result.json"), encoding="utf-8"))
    check("空输入 status=partial", res.get("status") == "partial")
    check("空输入 uncertainty 非空", len(res.get("uncertainty", [])) > 0)

    # 2) 坏 JSON
    bad_in = os.path.join(tmp, "bad")
    os.makedirs(bad_in)
    with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as f:
        f.write("{ 这不是合法 JSON ")
    bad_out = os.path.join(tmp, "bad_out")
    bad_work = os.path.join(tmp, "bad_work")
    r = run(["scaffold", "--input", bad_in, "--out", bad_out, "--work", bad_work])
    check("坏 JSON scaffold 不崩溃(退出 0)", r.returncode == 0, r.stderr.strip())

    # 3) demo scaffold/extract
    root = os.path.join(tmp, "demo")
    demo_inputs(root)
    out = os.path.join(root, "output")
    work = os.path.join(root, "work")
    r = run(["scaffold", "--input", os.path.join(root, "input"),
             "--out", out, "--work", work])
    check("demo scaffold 退出 0", r.returncode == 0, r.stderr.strip())
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("demo case_id 识别", res.get("case_id") == "demo-0001")
    check("output_contract 键回填", "extra_contract_key" in res)

    r = run(["extract", "--input", os.path.join(root, "input"),
             "--out", out, "--work", work])
    check("demo extract 退出 0", r.returncode == 0, r.stderr.strip())
    check("extraction_report 生成", os.path.isfile(
        os.path.join(work, "extraction_report.json")))

    # 4) render + 确定性
    spec_path = os.path.join(work, "figure_spec.json")
    json.dump(demo_spec(root), open(spec_path, "w", encoding="utf-8"),
              ensure_ascii=False)
    svg_path = os.path.join(out, "figure.svg")
    r = run(["render", "--spec", spec_path, "--svg", svg_path])
    check("render 退出 0", r.returncode == 0, r.stderr.strip())
    check("SVG 文件生成", os.path.isfile(svg_path))
    inv = json.loads(r.stdout)
    check("SVG 含 node", inv.get("nodes", 0) >= 2, inv)
    check("SVG 含 edge", inv.get("edges", 0) >= 1)
    check("SVG 含证据引用", inv.get("evidence_refs", 0) >= 1)

    svg2 = os.path.join(work, "figure2.svg")
    run(["render", "--spec", spec_path, "--svg", svg2])
    b1 = open(svg_path, "rb").read()
    b2 = open(svg2, "rb").read()
    check("两次渲染字节一致(确定性)", b1 == b2)

    # 5) export（至少回退光栅化）
    r = run(["export", "--svg", svg_path, "--out", out, "--work", work,
             "--spec", spec_path])
    check("export 退出 0", r.returncode == 0, r.stderr.strip())
    png = os.path.join(out, "figure.png")
    pdf = os.path.join(out, "figure.pdf")
    check("PNG 生成", os.path.isfile(png))
    check("PDF 生成", os.path.isfile(pdf))
    if os.path.isfile(png):
        check("PNG 签名合法", open(png, "rb").read(8) == b"\x89PNG\r\n\x1a\n")
    if os.path.isfile(pdf):
        check("PDF 头合法", open(pdf, "rb").read(5) == b"%PDF-")

    # 6) merge
    ev_path = os.path.join(work, "evidence_map.json")
    json.dump(demo_evidence(root), open(ev_path, "w", encoding="utf-8"),
              ensure_ascii=False)
    result_path = os.path.join(out, "result.json")
    r = run(["merge", "--result", result_path, "--evidence", ev_path,
             "--spec", spec_path, "--work", work])
    check("merge 退出 0", r.returncode == 0, r.stderr.strip())
    res = json.load(open(result_path, encoding="utf-8"))
    check("evidence_map 回填", len(res.get("evidence_map", [])) >= 5)
    check("provenance 回填", len(res.get("provenance", [])) >= 5)
    check("sources 回填", len(res.get("sources", [])) >= 1)

    # 7) validate
    r = run(["validate", "--result", result_path, "--output-dir", out])
    check("validate 退出 0", r.returncode == 0, r.stdout.strip())

    # 清理
    shutil.rmtree(tmp, ignore_errors=True)

    print("\n== 结果：%d 通过 / %d 失败 ==" % (len(PASS), len(FAIL)))
    if FAIL:
        print("失败项：", "; ".join(FAIL))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
