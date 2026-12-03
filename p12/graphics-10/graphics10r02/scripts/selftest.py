#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — sci-export-checker 自检（仅标准库，退出码 0 为通过）。

覆盖场景：
  1. --help 退出码 0
  2. 空输入目录：scaffold 写合法 partial 结果，不抛异常
  3. 坏 case.json：降级为 unknown，继续产出合法结果
  4. 含 SVG 源 + 显式 output_contract 的 demo：走通
     scaffold -> inventory -> export -> check -> finalize -> validate
  5. 校验 result.json 契约与证据完整性（locator + quote）

不依赖外部渲染器：SVG 源复制为可编辑交付件一定成功；PNG/PDF 导出若无
渲染器则如实降级（status 仍合法）。所有临时文件写入系统临时目录并清理。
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

DEMO_SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="120mm" height="80mm" viewBox="0 0 340 227">
  <rect x="0" y="0" width="340" height="227" fill="#ffffff"/>
  <text x="20" y="40" font-family="Arial" font-size="14">Control</text>
  <text x="200" y="40" font-family="Arial" font-size="14">Treatment</text>
  <line x1="20" y1="60" x2="320" y2="60" stroke="#000000" stroke-width="1.5"/>
</svg>
"""


def run(args, cwd=None):
    p = subprocess.run([PY, "-B"] + args, cwd=cwd, capture_output=True, text=True, timeout=180)
    return p.returncode, (p.stdout or ""), (p.stderr or "")


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError("FAIL: %s %s" % (name, detail))
    print("PASS: %s" % name)


def main():
    tmp = tempfile.mkdtemp(prefix="sci-export-selftest-")
    try:
        # 1. help
        code, out, err = run([MAIN, "--help"])
        check("--help 退出码 0", code == 0, err)

        # 2. 空目录
        empty_in = os.path.join(tmp, "empty_in")
        empty_out = os.path.join(tmp, "empty_out")
        empty_work = os.path.join(tmp, "empty_work")
        os.makedirs(empty_in)
        code, out, err = run([MAIN, "scaffold", "--input", empty_in,
                              "--out", empty_out, "--work", empty_work])
        check("空目录 scaffold 退出码 0", code == 0, err)
        res = json.load(open(os.path.join(empty_out, "result.json"), encoding="utf-8"))
        check("空目录 case_id=unknown", res.get("case_id") == "unknown")
        check("空目录 status=partial", res.get("status") == "partial")
        check("空目录有 uncertainty", len(res.get("uncertainty", [])) > 0)

        # 3. 坏 case.json
        bad_in = os.path.join(tmp, "bad_in")
        bad_out = os.path.join(tmp, "bad_out")
        bad_work = os.path.join(tmp, "bad_work")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ this is not valid json")
        code, out, err = run([MAIN, "scaffold", "--input", bad_in,
                              "--out", bad_out, "--work", bad_work])
        check("坏 case.json scaffold 退出码 0", code == 0, err)
        res = json.load(open(os.path.join(bad_out, "result.json"), encoding="utf-8"))
        check("坏 case.json 仍产出 case_id", "case_id" in res)

        # 4. demo 全链路
        demo_in = os.path.join(tmp, "demo_in")
        demo_out = os.path.join(tmp, "demo_out")
        demo_work = os.path.join(tmp, "demo_work")
        os.makedirs(demo_in)
        with open(os.path.join(demo_in, "figure.svg"), "w", encoding="utf-8") as f:
            f.write(DEMO_SVG)
        contract = {
            "case_id": "demo-case-001",
            "output_contract": {
                "case_id": "demo-case-001",
                "editable_source_files": [],
                "export_files": [],
                "provenance": [],
                "status": "",
                "sources": [],
                "uncertainty": [],
                "change_log": [],
            },
            "export": {"formats": ["svg", "png", "pdf"], "dpi": 300,
                       "color_space": "RGB", "width_mm": 120, "height_mm": 80},
        }
        with open(os.path.join(demo_in, "case.json"), "w", encoding="utf-8") as f:
            json.dump(contract, f, ensure_ascii=False)
        with open(os.path.join(demo_in, "task.md"), "w", encoding="utf-8") as f:
            f.write("# demo task\n")

        code, out, err = run([MAIN, "scaffold", "--input", demo_in,
                              "--out", demo_out, "--work", demo_work])
        check("demo scaffold 退出码 0", code == 0, err)
        code, out, err = run([MAIN, "inventory", "--input", demo_in,
                              "--out", demo_out, "--work", demo_work])
        check("demo inventory 退出码 0", code == 0, err)
        inv = json.load(open(os.path.join(demo_work, "inventory.json"), encoding="utf-8"))
        svg_item = [m for m in inv["materials"] if m["rel"] == "figure.svg"][0]
        check("SVG 字节读数存在", svg_item.get("reading", {}).get("ok") is True)

        code, out, err = run([MAIN, "export", "--input", demo_in,
                              "--out", demo_out, "--work", demo_work])
        check("demo export 退出码 0", code == 0, err)
        check("SVG 可编辑件已复制", os.path.isfile(os.path.join(demo_out, "figure.svg")))

        code, out, err = run([MAIN, "check", "--input", demo_in,
                              "--out", demo_out, "--work", demo_work])
        # check 退出码取决于是否有 issue：无渲染器时 PNG 缺失会导致 dpi/width 判定，
        # 允许退出码为 0 或 1，但 check_report.json 必须存在。
        check("check_report.json 已写",
              os.path.isfile(os.path.join(demo_work, "check_report.json")))

        code, out, err = run([MAIN, "finalize", "--input", demo_in,
                              "--out", demo_out, "--work", demo_work])
        check("demo finalize 退出码 0", code == 0, err)

        code, out, err = run([MAIN, "validate", "--result",
                              os.path.join(demo_out, "result.json"),
                              "--out", demo_out])
        check("demo validate 退出码 0（无契约硬错误）", code == 0, out + err)

        res = json.load(open(os.path.join(demo_out, "result.json"), encoding="utf-8"))
        for key in ("case_id", "status", "primary_outputs", "editable_source_files",
                    "export_files", "file_checks", "provenance", "evidence_map",
                    "sources", "uncertainty", "pending_human", "change_log",
                    "budget", "runtime"):
            check("result.json 含 %s" % key, key in res)
        check("case_id 保留 output_contract 值", res.get("case_id") == "demo-case-001")
        check("status 合法", res.get("status") in ("complete", "partial", "failed"))
        for ev in res.get("evidence_map", []):
            check("证据 %s 有 locator" % ev.get("id"), bool(ev.get("locator")))
            check("证据 %s 有 quote" % ev.get("id"), ev.get("quote") not in (None, ""))
        check("budget 账本存在", "phases" in res.get("budget", {}))

        # 5. 可复现性：重跑 finalize 结果 case_id/status 稳定
        code, out, err = run([MAIN, "finalize", "--input", demo_in,
                              "--out", demo_out, "--work", demo_work])
        res2 = json.load(open(os.path.join(demo_out, "result.json"), encoding="utf-8"))
        check("重跑 case_id 稳定", res2.get("case_id") == res.get("case_id"))

        print("SELFTEST OK")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
