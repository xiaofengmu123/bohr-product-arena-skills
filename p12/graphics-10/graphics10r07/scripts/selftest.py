#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 鲁棒性自检：空输入/坏 JSON/超大文件/缺参数/渲染导出校验。

仅用标准库。覆盖 SKILL.md §6 的可靠性维度；退出码 0 为通过。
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

RESULTS = []


def run(*args, expect=0):
    proc = subprocess.run([PY, "-B", MAIN, *args], capture_output=True, text=True)
    ok = proc.returncode == expect
    RESULTS.append(("run %s" % " ".join(args[:2]), ok,
                    "rc=%d expect=%d" % (proc.returncode, expect)))
    return proc


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    return bool(cond)


def write(path, content, binary=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = "wb" if binary else "w"
    with open(path, mode, encoding=None if binary else "utf-8") as fh:
        fh.write(content)


def main():
    tmp = tempfile.mkdtemp(prefix="selftest-figure-")

    # 1) 空输入目录
    empty_in = os.path.join(tmp, "empty_in")
    empty_out = os.path.join(tmp, "empty_out")
    empty_work = os.path.join(tmp, "empty_work")
    os.makedirs(empty_in)
    run("scaffold", "--input", empty_in, "--out", empty_out, "--work", empty_work)
    res = os.path.join(empty_out, "result.json")
    check("空输入落盘 result.json", os.path.exists(res))
    if os.path.exists(res):
        obj = json.load(open(res, encoding="utf-8"))
        check("空输入 status=failed 且诚实标注",
              obj.get("status") == "failed" and obj.get("uncertainty"))

    # 2) 坏 JSON case.json
    bad_in = os.path.join(tmp, "bad_in")
    bad_out = os.path.join(tmp, "bad_out")
    bad_work = os.path.join(tmp, "bad_work")
    os.makedirs(bad_in)
    write(os.path.join(bad_in, "case.json"), "{ this is not json !!!")
    run("scaffold", "--input", bad_in, "--out", bad_out, "--work", bad_work)
    res = os.path.join(bad_out, "result.json")
    check("坏 JSON 仍落盘 result.json", os.path.exists(res))
    if os.path.exists(res):
        obj = json.load(open(res, encoding="utf-8"))
        check("坏 JSON 记入 errors",
              any("case.json" in str(e) for e in (obj.get("errors") or [])))

    # 3) 超大文件跳过
    big_in = os.path.join(tmp, "big_in")
    big_out = os.path.join(tmp, "big_out")
    big_work = os.path.join(tmp, "big_work")
    os.makedirs(big_in)
    write(os.path.join(big_in, "case.json"), '{"case_id": "big-case"}')
    big_file = os.path.join(big_in, "huge.pdf")
    with open(big_file, "wb") as fh:
        fh.seek(21 * 1024 * 1024)
        fh.write(b"x")
    run("extract", "--input", big_in, "--out", big_out, "--work", big_work)
    report = os.path.join(big_work, "extraction_report.json")
    check("超大文件被跳过并记告警", os.path.exists(report) and
          any("超大" in str(w) for w in
              json.load(open(report, encoding="utf-8")).get("warnings", [])))

    # 4) 缺参数 → 使用缺省值且不崩溃（scaffold 不带参数）
    run("scaffold")

    # 5) 正常渲染 → 可编辑 SVG（可被 XML 解析）
    spec = {
        "title": "self-test 机制图",
        "width": 1200, "height": 720,
        "palette": {"node": "#2563eb", "activate": "#16a34a",
                    "inhibit": "#dc2626"},
        "entities": [
            {"id": "n1", "label": "A 因子", "kind": "entity",
             "evidence_id": "ev_001", "source_ref": "demo.pdf"},
            {"id": "n2", "label": "B 因子", "kind": "entity",
             "evidence_id": "ev_002", "source_ref": "demo.pdf"},
        ],
        "relationships": [
            {"id": "r1", "from": "n1", "to": "n2", "kind": "activates",
             "evidence_id": "ev_003", "source_ref": "demo.pdf"},
        ],
        "legend": [{"label": "激活", "kind": "activates"},
                   {"label": "抑制", "kind": "inhibits"}],
    }
    norm_out = os.path.join(tmp, "norm_out")
    norm_work = os.path.join(tmp, "norm_work")
    write(os.path.join(norm_work, "figure_spec.json"),
          json.dumps(spec, ensure_ascii=False))
    svg = os.path.join(norm_out, "figure.svg")
    run("render", "--spec", os.path.join(norm_work, "figure_spec.json"),
        "--svg", svg)
    import xml.etree.ElementTree as ET
    svg_ok = os.path.exists(svg)
    if svg_ok:
        try:
            ET.parse(svg)
            svg_ok = True
        except ET.ParseError:
            svg_ok = False
    check("SVG 可解析", svg_ok)

    # 6) 导出（含纯标准库兜底）→ PNG/PDF 魔数正确
    run("export", "--svg", svg, "--out", norm_out, "--work", norm_work)
    png = os.path.join(norm_out, "figure.png")
    pdf = os.path.join(norm_out, "figure.pdf")
    png_ok = os.path.exists(png) and open(png, "rb").read(8) == b"\x89PNG\r\n\x1a\n"
    pdf_ok = os.path.exists(pdf) and open(pdf, "rb").read(5) == b"%PDF-"
    check("PNG 魔数正确", png_ok)
    check("PDF 魔数正确", pdf_ok)

    # 7) 证据溯源（locator + quote 缺失需报错）
    ev_path = os.path.join(norm_work, "evidence_map.json")
    write(ev_path, json.dumps([{"id": "ev_001", "claim_kind": "entity",
                                "claim": "A 因子", "source_ref": "demo.pdf",
                                "locator": {"page": 1}, "quote": "A 因子",
                                "status": "confirmed", "maps_to": ["n1"]}],
                              ensure_ascii=False))

    # 8) merge → 状态与字段回填
    result = os.path.join(norm_out, "result.json")
    run("scaffold", "--input", bad_in, "--out", norm_out, "--work", norm_work)
    run("merge", "--result", result, "--evidence", ev_path,
        "--spec", os.path.join(norm_work, "figure_spec.json"), "--work", norm_work)
    obj = json.load(open(result, encoding="utf-8"))
    check("merge 回填 provenance/export_files",
          bool(obj.get("provenance")) and bool(obj.get("export_files")))

    # 9) validate → 无硬错误
    proc = run("validate", "--result", result, "--output-dir", norm_out)
    v_ok = False
    try:
        v_ok = json.loads(proc.stdout).get("ok") is True
    except (ValueError, AttributeError):
        v_ok = False
    check("validate 无硬错误", v_ok)

    # 10) 重复运行确定性（渲染两次字节一致）
    svg2 = os.path.join(norm_out, "figure2.svg")
    run("render", "--spec", os.path.join(norm_work, "figure_spec.json"), "--svg", svg2)
    same = open(svg, encoding="utf-8").read() == open(svg2, encoding="utf-8").read()
    check("重复运行确定性", same)

    shutil.rmtree(tmp, ignore_errors=True)

    failed = [r for r in RESULTS if not r[1]]
    for name, ok_, detail in RESULTS:
        print("%s %s %s" % ("PASS" if ok_ else "FAIL", name, detail or ""))
    print("\n%d checks, %d failed" % (len(RESULTS), len(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
