#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 本地冒烟自检（退出码 0 = 通过）。

覆盖四类场景：
  1. 完整主路径 init -> show -> check -> build -> selfcheck
  2. 空输入目录（insufficient/input_error 骨架，不崩溃）
  3. 坏 JSON case.json（降级 input_error，不崩溃）
  4. 两次运行产物一致（确定性）

不预写正式案例答案；所有输入为合成示意材料。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")


def run(args, cwd=None):
    return subprocess.run([sys.executable, "-B", MAIN] + args,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", cwd=cwd or HERE)


def make_case(base, case_id="case-selftest-01", with_contract=True):
    inp = os.path.join(base, "input")
    work = os.path.join(base, "work")
    out = os.path.join(base, "output")
    os.makedirs(inp, exist_ok=True)
    os.makedirs(work, exist_ok=True)
    os.makedirs(out, exist_ok=True)
    case = {
        "case_id": case_id,
        "output_contract": {
            "case_id": "string", "status": "string",
            "editable_source": "object", "export_artifact": "object",
            "content_map": "array", "compliance_checks": "array",
            "exceptions": "array",
        },
        "materials": ["source.svg", "notes.md"],
        "task": "修正图内文字并做中英双语排版",
        "corrections": [
            {"id": "t1", "original": "Recetor", "corrected": "Receptor",
             "issue_kind": "typo", "locator": "source.svg#t1", "quote": "Recetor"}
        ],
    }
    if not with_contract:
        case.pop("output_contract")
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 文字修正与中英双语排版\n\n修正图内文字并做中英双语排版。\n")
    svg = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<svg xmlns="http://www.w3.org/2000/svg" width="600" height="400">\n'
           '<text id="t1" x="10" y="30">Recetor</text>\n'
           '<text id="t2" x="10" y="60">Cell</text>\n'
           '</svg>\n')
    with open(os.path.join(inp, "source.svg"), "w", encoding="utf-8") as f:
        f.write(svg)
    with open(os.path.join(inp, "notes.md"), "w", encoding="utf-8") as f:
        f.write("标签 t1 应为 Receptor（受体）。\n")
    return inp, work, out


def write_draft(work):
    draft = {
        "title": "受体信号示意图（修正 + 双语）",
        "mode": "auto",
        "locale": {"primary": "zh", "secondary": "en"},
        "source_figure": {"path": "", "format": "svg"},
        "text_elements": [
            {"id": "t1", "label": "Recetor", "role": "annotation",
             "source": {"source_id": "S1", "locator": "source.svg#t1", "quote": "Recetor"}},
            {"id": "t2", "label": "Cell", "role": "annotation",
             "source": {"source_id": "S1", "locator": "source.svg#t2", "quote": "Cell"}},
        ],
        "corrections": [
            {"id": "corr_001", "target": "t1", "original": "Recetor",
             "corrected": "受体", "issue_kind": "typo", "reason": "拼写错误修正并中文化",
             "source": {"source_id": "S1", "locator": "source.svg#t1", "quote": "Recetor"}},
        ],
        "translations": [
            {"id": "tr_001", "target": "t1", "source_text": "受体",
             "translation": "Receptor", "term_kind": "standard_term", "protected": False,
             "source": {"source_id": "S1", "locator": "source.svg#t1", "quote": "Recetor"}},
            {"id": "tr_002", "target": "t2", "source_text": "细胞",
             "translation": "Cell", "term_kind": "standard_term", "protected": False,
             "source": {"source_id": "S1", "locator": "source.svg#t2", "quote": "Cell"}},
        ],
    }
    with open(os.path.join(work, "draft.json"), "w", encoding="utf-8") as f:
        json.dump(draft, f, ensure_ascii=False)


def check_artifacts(out):
    ok = True
    result_path = os.path.join(out, "result.json")
    if not os.path.exists(result_path):
        print("FAIL: result.json 不存在"); return False
    with open(result_path, encoding="utf-8") as f:
        res = json.load(f)
    for k in ("case_id", "status", "editable_source", "export_artifact",
              "content_map", "compliance_checks", "exceptions"):
        if k not in res:
            print("FAIL: result.json 缺根键 %s" % k); ok = False
    svg_path = os.path.join(out, "figure.svg")
    png_path = os.path.join(out, "figure.png")
    pdf_path = os.path.join(out, "figure.pdf")
    for p, name in ((svg_path, "svg"), (png_path, "png"), (pdf_path, "pdf")):
        if not os.path.exists(p) or os.path.getsize(p) == 0:
            print("FAIL: %s 缺失或为空" % name); ok = False
    # 魔数
    if os.path.exists(png_path):
        with open(png_path, "rb") as f:
            if f.read(8) != b"\x89PNG\r\n\x1a\n":
                print("FAIL: PNG 魔数错误"); ok = False
    if os.path.exists(pdf_path):
        with open(pdf_path, "rb") as f:
            if not f.read(5).startswith(b"%PDF-"):
                print("FAIL: PDF 头错误"); ok = False
    if os.path.exists(svg_path):
        with open(svg_path, encoding="utf-8") as f:
            content = f.read()
        if "<text" not in content:
            print("FAIL: SVG 无可编辑 <text>"); ok = False
    return ok


def main():
    failures = []
    base = tempfile.mkdtemp(prefix="sci-text-fix-selftest-")

    # 场景 1：完整主路径
    inp, work, out = make_case(base)
    for args, tag in ((["init", "--input", inp, "--out", out, "--work", work], "init"),
                      (["show", "--input", inp, "--out", out, "--work", work], "show")):
        r = run(args)
        if r.returncode != 0:
            failures.append("%s 退出码 %d" % (tag, r.returncode))
    write_draft(work)
    r = run(["check", "--input", inp, "--out", out, "--work", work])
    if r.returncode != 0 or '"ok": false' in (r.stdout or ""):
        failures.append("check 未通过: " + (r.stdout or "")[:200])
    r = run(["build", "--input", inp, "--out", out, "--work", work])
    if r.returncode != 0:
        failures.append("build 退出码 %d" % r.returncode)
    if not check_artifacts(out):
        failures.append("产物校验失败")
    # 确定性：再 build 一次，SVG 逐字节一致
    svg1 = open(os.path.join(out, "figure.svg"), "rb").read()
    run(["build", "--input", inp, "--out", out, "--work", work])
    svg2 = open(os.path.join(out, "figure.svg"), "rb").read()
    if svg1 != svg2:
        failures.append("两次 build 的 SVG 不一致")
    r = run(["selfcheck", "--input", inp, "--out", out, "--work", work])
    if r.returncode != 0:
        failures.append("selfcheck 未通过: " + (r.stdout or "")[:200])

    # 场景 2：空输入目录
    base2 = tempfile.mkdtemp(prefix="sci-text-fix-empty-")
    empty_in = os.path.join(base2, "input")
    os.makedirs(empty_in, exist_ok=True)
    r = run(["init", "--input", empty_in, "--out", os.path.join(base2, "output"),
             "--work", os.path.join(base2, "work")])
    if r.returncode != 0:
        failures.append("空目录 init 退出码 %d" % r.returncode)
    res_path = os.path.join(base2, "output", "result.json")
    if not os.path.exists(res_path):
        failures.append("空目录未产出 result.json")

    # 场景 3：坏 JSON
    base3 = tempfile.mkdtemp(prefix="sci-text-fix-badjson-")
    bad_in = os.path.join(base3, "input")
    os.makedirs(bad_in, exist_ok=True)
    with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as f:
        f.write("{ not valid json ")
    r = run(["init", "--input", bad_in, "--out", os.path.join(base3, "output"),
             "--work", os.path.join(base3, "work")])
    if r.returncode != 0:
        failures.append("坏 JSON init 退出码 %d" % r.returncode)
    res_path3 = os.path.join(base3, "output", "result.json")
    if not os.path.exists(res_path3):
        failures.append("坏 JSON 未产出 result.json")
    else:
        with open(res_path3, encoding="utf-8") as f:
            r3 = json.load(f)
        if r3.get("status") != "input_error" and r3.get("status") != "partial":
            failures.append("坏 JSON status 未降级: %s" % r3.get("status"))

    # 清理
    for b in (base, base2, base3):
        shutil.rmtree(b, ignore_errors=True)

    if failures:
        print("SELFTEST FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("SELFTEST PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
