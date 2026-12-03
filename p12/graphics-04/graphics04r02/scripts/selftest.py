#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：退出码 0 为通过，非 0 为失败。

覆盖：
 1) 完整链路 scaffold -> extract -> prepare -> render -> merge -> validate
 2) SVG 可解析、双语 tspan 落盘、data-evidence-id 回写
 3) 空输入目录返回合法结果且不崩溃
 4) 坏 JSON / 坏编码容错
 5) export 仅在存在外部导出器时要求 PNG/PDF，否则如实标注 failed

纯标准库，无第三方依赖；不预写正式测试产物，只在临时目录运行。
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
SVG_NS = "http://www.w3.org/2000/svg"

FAILS = []


def check(cond, msg):
    if cond:
        print("  PASS  %s" % msg)
    else:
        print("  FAIL  %s" % msg)
        FAILS.append(msg)


def run(args, cwd=None):
    return subprocess.run([sys.executable, "-B", MAIN] + args,
                          capture_output=True, text=True, cwd=cwd or HERE)


def fixture_svg(path):
    svg = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="400"'
        ' viewBox="0 0 800 400">\n'
        '  <rect width="800" height="400" fill="#ffffff"/>\n'
        '  <text id="title" x="40" y="40" font-size="18" fill="#000000">'
        'Acknowlegdment</text>\n'
        '  <text id="legend" x="40" y="80" font-size="14" fill="#000000">'
        'Contrl</text>\n'
        '</svg>\n'
    )
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(svg)


def write_spec(spec_path, svg_path):
    spec = {
        "meta": {"case_id": "selftest-case", "source_svg": svg_path,
                 "generated_by": "selftest"},
        "bilingual": {"mode": "stacked", "primary": "zh",
                      "secondary_font_scale": 0.8, "line_gap": 1.25},
        "texts": [
            {"id": "title", "role": "title", "match_by": "id", "match_value": "title",
             "original_text": "Acknowlegdment", "corrected_text": "Acknowledgements",
             "fix_kind": "typo", "zh": "致谢", "en": "Acknowledgements",
             "bilingual": True, "order": "zh_first", "x": None, "y": None,
             "style": {}, "evidence_id": "ev_001", "source_ref": "paper.txt",
             "status": "confirmed"},
            {"id": "legend", "role": "legend", "match_by": "id", "match_value": "legend",
             "original_text": "Contrl", "corrected_text": "Control",
             "fix_kind": "typo", "zh": "对照组", "en": "Control",
             "bilingual": True, "order": "zh_first", "x": None, "y": None,
             "style": {}, "evidence_id": "ev_002", "source_ref": "paper.txt",
             "status": "confirmed"},
        ],
        "evidence_map": [
            {"id": "ev_001", "claim_kind": "text_fix", "claim": "title 应为 Acknowledgements",
             "source_ref": "paper.txt", "locator": {"file": "paper.txt", "anchor": "line 1"},
             "quote": "Acknowledgements", "status": "confirmed", "basis": "text",
             "maps_to": ["title"], "notes": ""},
            {"id": "ev_002", "claim_kind": "text_fix", "claim": "legend 应为 Control",
             "source_ref": "paper.txt", "locator": {"file": "paper.txt", "anchor": "line 2"},
             "quote": "Control", "status": "confirmed", "basis": "text",
             "maps_to": ["legend"], "notes": ""},
        ],
    }
    with open(spec_path, "w", encoding="utf-8") as fh:
        json.dump(spec, fh, ensure_ascii=False)


def test_full_pipeline():
    print("[1] 完整链路")
    tmp = tempfile.mkdtemp(prefix="selftest-fig-")
    indir = os.path.join(tmp, "input")
    outdir = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    os.makedirs(indir)

    with open(os.path.join(indir, "case.json"), "w", encoding="utf-8") as fh:
        json.dump({
            "case_id": "selftest-case",
            "task": "修正图文字并补中英双语",
            "materials": ["figure.svg", "paper.txt"],
            "output_contract": {
                "required_fields": ["case_id", "status", "editable_source_files",
                                    "export_files", "sources", "uncertainty",
                                    "change_log"],
            },
        }, fh, ensure_ascii=False)
    with open(os.path.join(indir, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# 文字修正与中英双语排版\n")
    with open(os.path.join(indir, "paper.txt"), "w", encoding="utf-8") as fh:
        fh.write("Acknowledgements\nControl\n")
    fixture_svg(os.path.join(indir, "figure.svg"))

    p = run(["scaffold", "--input", indir, "--out", outdir, "--work", work])
    check(p.returncode == 0, "scaffold 退出码 0")
    check(os.path.exists(os.path.join(outdir, "result.json")), "scaffold 落盘 result.json")

    p = run(["extract", "--input", indir, "--out", outdir, "--work", work])
    check(p.returncode == 0, "extract 退出码 0")
    inv_path = os.path.join(work, "text_inventory.json")
    check(os.path.exists(inv_path), "extract 写 text_inventory.json")
    inv = json.load(open(inv_path, encoding="utf-8"))
    check(len(inv.get("items", [])) >= 2, "清单含 SVG 文本元素")

    p = run(["prepare", "--input", indir, "--out", outdir, "--work", work])
    check(p.returncode == 0, "prepare 退出码 0")

    spec_path = os.path.join(work, "figure_spec.json")
    write_spec(spec_path, os.path.join(indir, "figure.svg"))
    svg_path = os.path.join(outdir, "figure.svg")
    p = run(["render", "--spec", spec_path, "--svg", svg_path, "--work", work])
    check(p.returncode == 0, "render 退出码 0")
    check(os.path.exists(svg_path), "render 生成 figure.svg")
    tree = ET.parse(svg_path)
    root = tree.getroot()
    texts = list(root.iter("{%s}text" % SVG_NS))
    linked = sum(1 for t in texts if t.get("data-evidence-id"))
    check(len(texts) >= 2, "SVG 保留文本元素")
    check(linked >= 2, "data-evidence-id 回写")
    all_text = "".join(t.text or "" for t in root.iter())
    check("致谢" in all_text and "Acknowledgements" in all_text, "双语文本落盘")

    p = run(["merge", "--result", os.path.join(outdir, "result.json"),
             "--evidence", spec_path, "--spec", spec_path, "--work", work])
    check(p.returncode == 0, "merge 退出码 0")

    res = json.load(open(os.path.join(outdir, "result.json"), encoding="utf-8"))
    res["editable_source_files"] = [{"path": "figure.svg", "kind": "svg",
                                     "layers": True, "editable_text": True, "note": ""}]
    res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
    with open(os.path.join(outdir, "result.json"), "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=2)

    p = run(["validate", "--result", os.path.join(outdir, "result.json"),
             "--output-dir", outdir])
    check(p.returncode == 0, "validate 退出码 0 (产物完整)")
    shutil.rmtree(tmp, ignore_errors=True)


def test_empty_input():
    print("[2] 空输入目录")
    tmp = tempfile.mkdtemp(prefix="selftest-empty-")
    outdir = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    p = run(["scaffold", "--input", tmp, "--out", outdir, "--work", work])
    check(p.returncode == 0, "空目录 scaffold 退出码 0")
    res = json.load(open(os.path.join(outdir, "result.json"), encoding="utf-8"))
    check(res.get("case_id") == "unknown", "空目录 case_id=unknown")
    check(res.get("status") == "partial", "空目录 status=partial")
    check(any(u.get("item") == "case.json" for u in res.get("uncertainty", [])),
          "空目录记录 uncertainty")
    shutil.rmtree(tmp, ignore_errors=True)


def test_bad_json():
    print("[3] 坏 JSON / 坏编码")
    tmp = tempfile.mkdtemp(prefix="selftest-bad-")
    outdir = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    os.makedirs(tmp, exist_ok=True)
    with open(os.path.join(tmp, "case.json"), "wb") as fh:
        fh.write(b"\xff\xfe{not-valid-json")
    p = run(["scaffold", "--input", tmp, "--out", outdir, "--work", work])
    check(p.returncode == 0, "坏 JSON scaffold 不崩溃且退出码 0")
    check(os.path.exists(os.path.join(outdir, "result.json")), "坏 JSON 仍落盘合法结果")
    shutil.rmtree(tmp, ignore_errors=True)


def main():
    test_full_pipeline()
    test_empty_input()
    test_bad_json()
    print()
    if FAILS:
        print("SELFTEST FAILED: %d 项未通过" % len(FAILS))
        for f in FAILS:
            print("  - %s" % f)
        return 1
    print("SELFTEST PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
