#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：空输入、坏 JSON、正常 SVG 三条路径各跑一次。

只用标准库；外部命令经 subprocess + DEVNULL（不依赖管道捕获）。
退出码 0 表示通过；任一断言失败打印 FAIL 并退出 1。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MAIN = os.path.join(HERE, "main.py")

SAMPLE_SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="800" height="500"
     viewBox="0 0 800 500" font-family="Arial">
  <rect x="10" y="10" width="780" height="480" fill="none" stroke="#000000"/>
  <line x1="80" y1="440" x2="760" y2="440" stroke="#000000"/>
  <line x1="80" y1="40" x2="80" y2="440" stroke="#000000"/>
  <text id="t1" x="400" y="30" font-size="20">图1 细胞增殖曲线（uM 处理组）</text>
  <text id="t2" x="40" y="240" font-size="14">相对表达/CO2</text>
  <text id="t3" x="700" y="460" font-size="12">浓度 (mg/ml)</text>
  <text id="t4" x="60" y="60" font-size="14">A</text>
  <text id="t5" x="60" y="90" font-size="14">b</text>
</svg>
"""


def run(args, cwd=ROOT):
    return subprocess.run([sys.executable, "-B", MAIN] + args, cwd=cwd,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def make_case_input(d):
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "case.json"), "w", encoding="utf-8") as f:
        json.dump({
            "case_id": "case-G04R99",
            "task": "修正图中单位与上下标并补充中英对照图题",
            "materials": ["figure.svg"],
            "output_contract": [
                "case_id", "editable_source_files", "export_files",
                "provenance", "status", "sources", "uncertainty",
                "change_log", "checksum",
            ],
        }, f, ensure_ascii=False)
    with open(os.path.join(d, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 科研绘图 文字修正与中英双语排版\n")
    with open(os.path.join(d, "figure.svg"), "w", encoding="utf-8") as f:
        f.write(SAMPLE_SVG)


def main():
    failures = []
    checks = []

    def ok(name, cond, note=""):
        checks.append((name, cond, note))
        if not cond:
            failures.append(name + ((": " + note) if note else ""))

    # 1. SKILL.md frontmatter
    skill = os.path.join(ROOT, "SKILL.md")
    ok("SKILL.md 存在", os.path.exists(skill), skill)
    fm = ""
    if os.path.exists(skill):
        txt = open(skill, "r", encoding="utf-8").read()
        m = re.match(r"^---\n(.*?)\n---\n", txt, re.S)
        fm = m.group(1) if m else ""
    for key in ("name", "description", "version"):
        ok("frontmatter 含 %s" % key, re.search(r"^%s:" % key, fm, re.M) is not None)

    # 2. --help 退出 0
    ok("main.py --help 退出 0", run(["--help"]) == 0)

    base = tempfile.mkdtemp(prefix="sci-bilingual-selftest-")
    try:
        # 3. 正常案例
        inp = os.path.join(base, "input")
        out = os.path.join(base, "output")
        work = os.path.join(base, "work")
        make_case_input(inp)
        ok("scaffold 退出 0", run(["scaffold", "--input", inp, "--out", out,
                                   "--work", work]) == 0)
        res_path = os.path.join(out, "result.json")
        ok("scaffold 产出 result.json", os.path.exists(res_path))
        if os.path.exists(res_path):
            r = read_json(res_path)
            ok("scaffold case_id", r.get("case_id") == "case-G04R99")
            ok("scaffold status", r.get("status") == "partial")
            ok("contract 字段回填 checksum", "checksum" in r)

        ok("extract 退出 0", run(["extract", "--input", inp, "--out", out,
                                  "--work", work]) == 0)
        inv_path = os.path.join(work, "text_inventory.json")
        ok("extract 产出 text_inventory.json", os.path.exists(inv_path))
        if os.path.exists(inv_path):
            inv = read_json(inv_path)
            ok("盘点出 5 个文本", len(inv.get("texts", [])) == 5,
               str(len(inv.get("texts", []))))

        svg = os.path.join(inp, "figure.svg")
        chk_path = os.path.join(work, "check_report.json")
        ok("check 退出 0", run(["check", "--svg", svg, "--inventory", inv_path,
                                "--out", chk_path]) == 0)
        if os.path.exists(chk_path):
            chk = read_json(chk_path)
            ok("check 产出 checks", len(chk.get("checks", [])) >= 6,
               str(len(chk.get("checks", []))))

        # 6. render：spec -> 分层可编辑 SVG
        spec_path = os.path.join(base, "spec.json")
        with open(spec_path, "w", encoding="utf-8") as f:
            json.dump({
                "width": 400, "height": 300,
                "elements": [
                    {"id": "l1", "type": "line", "x1": 40, "y1": 260,
                     "x2": 380, "y2": 260, "stroke": "#000"},
                    {"id": "t1", "type": "text", "x": 200, "y": 30,
                     "text": "Fig. 1", "font_size": 16},
                    {"id": "t2", "type": "text", "x": 40, "y": 240,
                     "text": "浓度/µM", "font_size": 12},
                    {"id": "t3", "type": "text", "x": 40, "y": 120,
                     "runs": [{"text": "CO", "baseline_shift": "0"},
                              {"text": "2", "baseline_shift": "sub"}]},
                ],
            }, f, ensure_ascii=False)
        rsvg = os.path.join(base, "rendered.svg")
        ok("render 退出 0", run(["render", "--spec", spec_path, "--svg", rsvg]) == 0)
        ok("render 产出 SVG", os.path.exists(rsvg))
        if os.path.exists(rsvg):
            txt = open(rsvg, "r", encoding="utf-8").read()
            ok("render 含可编辑文本层", "text-layer" in txt)
            ok("render 含下标 tspan", "baseline-shift" in txt)

        # 构造 edit_log（含一个修正与一个双语项）
        edit_log = os.path.join(work, "edit_log.json")
        with open(edit_log, "w", encoding="utf-8") as f:
            json.dump({
                "corrections": [
                    {"id": "fix_001", "element": "text#t3", "before": "mg/ml",
                     "after": "mg/mL", "rule": "unit_case", "source_ref": "figure.svg",
                     "quote": "mg/ml",
                     "locator": {"element": "text#t3"}, "status": "confirmed",
                     "basis": "text"},
                ],
                "bilingual_pairs": [
                    {"id": "bi_001", "element": "text#t1",
                     "zh": "图1 细胞增殖曲线", "en": "Fig. 1 Cell proliferation curve",
                     "source_ref": "figure.svg", "quote": "图1 细胞增殖曲线（uM 处理组）",
                     "locator": {"element": "text#t1"}, "status": "confirmed",
                     "basis": "text"},
                ],
            }, f, ensure_ascii=False)

        ok("export 退出 0", run(["export", "--svg", svg, "--out", out,
                                 "--work", work]) == 0)
        exp_path = os.path.join(work, "export_records.json")
        ok("export 产出 export_records.json", os.path.exists(exp_path))
        if os.path.exists(exp_path):
            rec = read_json(exp_path)
            ok("export 记录非空", isinstance(rec.get("records"), list)
               and len(rec["records"]) >= 1)

        ok("merge 退出 0", run(["merge", "--result", res_path,
                                "--edit-log", edit_log, "--inventory", inv_path,
                                "--checks", chk_path, "--work", work,
                                "--output-dir", out]) == 0)
        r2 = read_json(res_path)
        ok("merge 后 corrections=1", len(r2.get("corrections", [])) == 1)
        ok("merge 后 evidence>=2", len(r2.get("evidence_map", [])) >= 2,
           str(len(r2.get("evidence_map", []))))
        for ev in r2.get("evidence_map", []):
            ok("evidence 含 quote", bool(ev.get("quote")), ev.get("id"))
            ok("evidence 含 locator", bool(ev.get("locator")), ev.get("id"))

        ok("validate 退出 0", run(["validate", "--result", res_path,
                                   "--output-dir", out]) == 0)

        # 4. 空输入目录
        empty = os.path.join(base, "empty_in")
        os.makedirs(empty, exist_ok=True)
        eout = os.path.join(base, "empty_out")
        ok("空输入 scaffold 退出 0", run(["scaffold", "--input", empty,
                                          "--out", eout, "--work",
                                          os.path.join(base, "w1")]) == 0)
        er = read_json(os.path.join(eout, "result.json"))
        ok("空输入 status=partial", er.get("status") == "partial")
        ok("空输入 uncertainty 非空", len(er.get("uncertainty", [])) >= 1)

        # 5. 坏 JSON 输入
        bad = os.path.join(base, "bad_in")
        os.makedirs(bad, exist_ok=True)
        with open(os.path.join(bad, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ not valid json ")
        bout = os.path.join(base, "bad_out")
        ok("坏 JSON scaffold 退出 0", run(["scaffold", "--input", bad,
                                           "--out", bout, "--work",
                                           os.path.join(base, "w2")]) == 0)
        br = read_json(os.path.join(bout, "result.json"))
        ok("坏 JSON case_id=unknown", br.get("case_id") == "unknown")
        ok("坏 JSON status=partial", br.get("status") == "partial")
    finally:
        shutil.rmtree(base, ignore_errors=True)

    print("SELFTEST: %d/%d 通过" % (len(checks) - len(failures), len(checks)))
    for name, cond, note in checks:
        if not cond:
            print("  FAIL  %s  %s" % (name, note))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
