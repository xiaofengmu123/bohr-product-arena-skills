#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检（退出码 0 为通过，1 为失败）。

覆盖：CLI --help、空输入目录、坏 JSON 降级、含 CSV 数据的完整出图管线、
      SVG 可解析性、result.json 契约校验。全部只用标准库，不依赖外部渲染器。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from xml.etree import ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")
PY = sys.executable


def run(*args, **kw):
    return subprocess.run([PY, "-B", MAIN] + list(args),
                          capture_output=True, text=True, timeout=120, **kw)


def check(name, cond, detail=""):
    if not cond:
        print("[FAIL] %s %s" % (name, detail))
        sys.exit(1)
    print("[ ok ] %s" % name)


def main():
    tmp = tempfile.mkdtemp(prefix="xrd_selftest_")

    # 1) --help 退出码 0
    r = run("--help")
    check("main.py --help 退出码 0", r.returncode == 0)

    # 2) 空输入目录：scaffold 仍写合法结果
    empty = os.path.join(tmp, "empty")
    os.makedirs(empty)
    out0 = os.path.join(tmp, "out0")
    work0 = os.path.join(tmp, "work0")
    r = run("scaffold", "--input", empty, "--out", out0, "--work", work0)
    check("空目录 scaffold 退出码 0", r.returncode == 0, r.stdout + r.stderr)
    with open(os.path.join(out0, "result.json"), encoding="utf-8") as f:
        res0 = json.load(f)
    check("空目录 result.json 有 case_id", bool(res0.get("case_id")))
    check("空目录 status 诚实", res0.get("status") in ("partial", "insufficient_evidence", "failed"))

    # 3) 坏 JSON：case.json 损坏也不崩溃
    bad = os.path.join(tmp, "bad")
    os.makedirs(bad)
    with open(os.path.join(bad, "case.json"), "w", encoding="utf-8") as f:
        f.write('{"case_id": "broken", "output_contract": {')
    with open(os.path.join(bad, "task.md"), "w", encoding="utf-8") as f:
        f.write("# bad case\n")
    outb = os.path.join(tmp, "outb")
    r = run("scaffold", "--input", bad, "--out", outb, "--work", os.path.join(tmp, "workb"))
    check("坏 JSON scaffold 不崩溃", r.returncode == 0, r.stdout + r.stderr)
    with open(os.path.join(outb, "result.json"), encoding="utf-8") as f:
        resb = json.load(f)
    check("坏 JSON result.json 可解析", isinstance(resb, dict))

    # 4) 含 CSV 数据的完整管线
    demo = os.path.join(tmp, "demo")
    os.makedirs(demo)
    case = {
        "case_id": "xrd-demo-001",
        "title": "自检样例（非正式测试产物）",
        "task": "绘制并自查一张 XRD 图",
        "output_contract": {
            "case_id": "string",
            "status": "string",
            "primary_outputs": "list",
            "editable_source_files": "list",
            "export_files": "list",
            "sources": "list",
            "uncertainty": "list",
            "change_log": "list",
        },
        "radiation": {"source": "Cu Kα", "wavelength": 1.5406},
    }
    with open(os.path.join(demo, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    with open(os.path.join(demo, "task.md"), "w", encoding="utf-8") as f:
        f.write("# XRD demo\n")
    # 一个简单高斯峰合成数据
    import math
    rows = ["2theta intensity"]
    for i in range(1801):
        x = 20 + i * 0.05
        y = (math.exp(-((x - 28.4) ** 2) / 0.5) * 1000
             + math.exp(-((x - 47.3) ** 2) / 0.7) * 700
             + math.exp(-((x - 56.1) ** 2) / 0.9) * 500 + 5 * i % 7)
        rows.append("%.3f %.3f" % (x, y))
    with open(os.path.join(demo, "data.csv"), "w", encoding="utf-8") as f:
        f.write("\n".join(rows))
    outd = os.path.join(tmp, "outd")
    workd = os.path.join(tmp, "workd")
    r = run("run", "--input", demo, "--out", outd, "--work", workd)
    check("完整管线 run 退出码 0", r.returncode == 0, r.stdout + r.stderr)
    with open(os.path.join(outd, "result.json"), encoding="utf-8") as f:
        resd = json.load(f)
    check("status 为 complete/partial", resd.get("status") in ("complete", "partial"))
    check("evidence_map 非空", len(resd.get("evidence_map", [])) > 0)
    for ev in resd.get("evidence_map", []):
        check("evidence 含 locator", bool(ev.get("locator")), ev.get("id"))
        check("evidence 含 quote", "quote" in ev, ev.get("id"))
    svg_path = os.path.join(outd, "figure.svg")
    check("figure.svg 存在", os.path.exists(svg_path))
    ET.parse(svg_path)
    check("figure.svg 可解析", True)
    r = run("validate", "--result", os.path.join(outd, "result.json"),
            "--output-dir", outd)
    check("validate 退出码 0", r.returncode == 0, r.stdout + r.stderr)

    # 5) PNG 至少有一条导出记录（工具或纯标准库降级）
    recs = resd.get("export_files", [])
    png_recs = [x for x in recs if x.get("format") == "png"]
    check("存在 PNG 导出记录", len(png_recs) > 0)

    shutil.rmtree(tmp, ignore_errors=True)
    print("SELFTEST PASS")


if __name__ == "__main__":
    main()
