#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：demo 端到端 + 空输入 + 坏 JSON，全过退出码 0。

只用 Python 标准库；在任意临时目录构造最小 demo 输入（不预写正式测试产物），
通过 subprocess 调用 scripts/main.py，模拟官方 Harness 的调用方式。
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
PY = sys.executable


def run(args, cwd=HERE):
    return subprocess.run([PY, "-B", MAIN] + args, cwd=cwd,
                          capture_output=True, text=True, timeout=120)


def make_demo_png(path, w=240, h=160):
    import core_impl as C  # 复用包内标准库 PNG 编码器
    rows = []
    for y in range(h):
        row = bytearray(w * 4)
        for x in range(w):
            row[x * 4] = int(255 * x / w)
            row[x * 4 + 1] = int(60 + 120 * y / h)
            row[x * 4 + 2] = 40
            row[x * 4 + 3] = 255
        rows.append(bytes(row))
    raw = b"".join(b"\x00" + r for r in rows)
    C._write_png(path, w, h, raw)


def check(cond, msg, fails):
    if cond:
        print("  [PASS] %s" % msg)
    else:
        print("  [FAIL] %s" % msg)
        fails.append(msg)


def main():
    fails = []
    tmp = tempfile.mkdtemp(prefix="skill-selftest-")
    demo_in = os.path.join(tmp, "input")
    demo_out = os.path.join(tmp, "output")
    demo_work = os.path.join(tmp, "work")
    os.makedirs(demo_in)
    try:
        # ---- 1) 正常 demo：带像素尺寸与通道，应走通端到端 ----
        case = {
            "case_id": "demo-case-001",
            "title": "HeLa 细胞 DAPI/GFP 荧光显微组图",
            "pixel_size_um": 0.107,
            "magnification": 60,
            "channels": ["DAPI", "GFP", "Merge"],
            "output_contract": {"editable_source_files": [], "export_files": [], "provenance": []},
        }
        with open(os.path.join(demo_in, "case.json"), "w", encoding="utf-8") as fh:
            json.dump(case, fh, ensure_ascii=False)
        with open(os.path.join(demo_in, "task.md"), "w", encoding="utf-8") as fh:
            fh.write("# 荧光显微组图与比例尺\n\n固定题面\n")
        make_demo_png(os.path.join(demo_in, "sample_1.png"))
        make_demo_png(os.path.join(demo_in, "sample_2.png"))

        r = run(["run", "--input", demo_in, "--out", demo_out, "--work", demo_work])
        check(r.returncode == 0, "demo 端到端 run 退出码 0（实际 %d）" % r.returncode, fails)

        result = json.load(open(os.path.join(demo_out, "result.json"), encoding="utf-8"))
        for k in ("case_id", "status", "sources", "uncertainty", "pending_human", "change_log",
                  "evidence_map", "provenance", "editable_source_files", "export_files"):
            check(k in result, "result.json 含字段 %s" % k, fails)
        check(result.get("case_id") == "demo-case-001", "case_id 正确", fails)
        check(result.get("status") in ("complete", "partial"), "status 合法（%s）" % result.get("status"), fails)

        svg = os.path.join(demo_out, "figure.svg")
        pdf = os.path.join(demo_out, "figure.pdf")
        png = os.path.join(demo_out, "figure.png")
        check(os.path.exists(svg), "figure.svg 存在", fails)
        if os.path.exists(svg):
            try:
                ET.parse(svg)
                check(True, "figure.svg 可被 XML 解析", fails)
            except Exception as exc:
                check(False, "figure.svg 解析失败 %s" % exc, fails)
        check(os.path.exists(pdf), "figure.pdf 存在", fails)
        if os.path.exists(pdf):
            with open(pdf, "rb") as fh:
                check(fh.read(5) == b"%PDF-", "figure.pdf 魔数正确", fails)
        check(os.path.exists(png), "figure.png 存在", fails)
        if os.path.exists(png):
            with open(png, "rb") as fh:
                check(fh.read(8) == b"\x89PNG\r\n\x1a\n", "figure.png 魔数正确", fails)

        model = json.load(open(os.path.join(demo_work, "figure_model.json"), encoding="utf-8"))
        check(model["stats"]["pixel_size_known"] is True, "像素尺寸被识别", fails)
        check(model["stats"]["n_scalebars_computed"] == model["stats"]["n_panels"],
              "每个面板都计算了比例尺", fails)
        evs = model.get("evidence_map", [])
        check(all(e.get("locator") and e.get("quote") for e in evs), "evidence_map 均含 locator+quote", fails)

        # 2) 空输入目录：scaffold 退出 0，写合法结果
        empty_in = os.path.join(tmp, "empty_in")
        os.makedirs(empty_in)
        r2 = run(["scaffold", "--input", empty_in, "--out", os.path.join(tmp, "eo"), "--work", os.path.join(tmp, "ew")])
        check(r2.returncode == 0, "空输入 scaffold 退出码 0", fails)
        r2j = json.load(open(os.path.join(tmp, "eo", "result.json"), encoding="utf-8"))
        check(r2j.get("case_id") == "unknown" and r2j.get("status") in ("partial", "failed"),
              "空输入诚实标注 unknown/partial", fails)

        # 3) 坏 JSON：不崩溃，退出码为 0 或 2，但不抛未捕获异常
        bad_in = os.path.join(tmp, "bad_in")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{ this is not json ")
        r3 = run(["run", "--input", bad_in, "--out", os.path.join(tmp, "bo"), "--work", os.path.join(tmp, "bw")])
        check(r3.returncode in (0, 1, 2), "坏 JSON 不崩溃（退出码 %d）" % r3.returncode, fails)
        check(os.path.exists(os.path.join(tmp, "bo", "result.json")), "坏 JSON 仍落盘 result.json", fails)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n" + ("ALL PASS" if not fails else "FAILED: %d 项" % len(fails)))
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
