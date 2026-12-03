#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：在临时目录合成案例，走通完整管线并验证产物。

退出码 0 表示通过；非 0 表示失败。仅依赖标准库。
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")


def run(cmd, **kw):
    return subprocess.run([sys.executable, "-B", MAIN] + cmd,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)


def check(cond, msg):
    if not cond:
        print("FAIL:", msg)
        sys.exit(1)
    print("  ok:", msg)


def png_ok(p):
    with open(p, "rb") as f:
        head = f.read(26)
    return head[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", head[16:24])[0] > 0


def pdf_ok(p):
    with open(p, "rb") as f:
        return f.read(5) == b"%PDF-"


def main():
    base = tempfile.mkdtemp(prefix="sk-selftest-")
    inp = os.path.join(base, "input")
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    os.makedirs(inp)

    # ---- 案例 1：正常数据（宽表 + 内联 output_contract）
    case = {
        "case_id": "demo-001",
        "task": "绘制各组样本计数与误差线，误差线表示 SD",
        "output_contract": {
            "case_id": "string", "editable_source_files": "list",
            "export_files": "list", "provenance": "list",
            "status": "string", "sources": "list",
            "uncertainty": "list", "change_log": "list",
        },
    }
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 样本计数与误差线\n横轴=分组\n纵轴=计数\n")
    with open(os.path.join(inp, "data.csv"), "w", encoding="utf-8") as f:
        f.write("group,rep1,rep2,rep3,rep4\nControl,12,14,11,13\nTreatA,20,18,22,19\nTreatB,9,10,8,12\n")

    print("== 案例 1：正常管线 ==")
    r = run(["run", "--input", inp, "--out", out, "--work", work])
    if r.returncode != 0:
        print(r.stdout.decode("utf-8", "replace"))
        print(r.stderr.decode("utf-8", "replace"))
        check(False, "run 退出码 0")
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check(res.get("case_id") == "demo-001", "case_id 正确")
    check(res.get("status") == "complete", "status=complete")
    for k in ("case_id", "editable_source_files", "export_files", "provenance",
              "status", "sources", "uncertainty", "change_log"):
        check(k in res, "契约字段存在: %s" % k)
    svg = os.path.join(out, "figure.svg")
    check(os.path.isfile(svg) and ET.parse(svg), "SVG 可解析")
    spec = json.load(open(os.path.join(work, "figure_spec.json"), encoding="utf-8"))
    check(len(spec["series"]) == 3, "抽取 3 组样本")
    check(spec["series"][0]["n"] == 4, "n=4 计算正确")
    ev = json.load(open(os.path.join(work, "evidence_map.json"), encoding="utf-8"))
    check(all(e.get("locator") and e.get("quote") for e in ev["evidence_map"]),
          "证据含 locator + quote")
    png = os.path.join(out, "figure.png")
    pdf = os.path.join(out, "figure.pdf")
    check(os.path.isfile(png) and png_ok(png), "PNG 有效")
    check(os.path.isfile(pdf) and pdf_ok(pdf), "PDF 有效")

    # ---- 案例 2：空输入目录 ----
    print("== 案例 2：空输入 ==")
    inp2 = os.path.join(base, "empty")
    out2 = os.path.join(base, "out2")
    work2 = os.path.join(base, "work2")
    os.makedirs(inp2)
    r = run(["scaffold", "--input", inp2, "--out", out2, "--work", work2])
    check(r.returncode == 0, "空输入 scaffold 退出码 0")
    res2 = json.load(open(os.path.join(out2, "result.json"), encoding="utf-8"))
    check(res2.get("status") in ("partial", "failed"), "空输入 status 合法")
    check(len(res2.get("uncertainty", [])) > 0, "空输入记录 uncertainty")

    # ---- 案例 3：坏 JSON ----
    print("== 案例 3：坏 JSON 容错 ==")
    inp3 = os.path.join(base, "bad")
    out3 = os.path.join(base, "out3")
    work3 = os.path.join(base, "work3")
    os.makedirs(inp3)
    with open(os.path.join(inp3, "case.json"), "w", encoding="utf-8") as f:
        f.write("{bad json")
    with open(os.path.join(inp3, "data.csv"), "w", encoding="utf-8") as f:
        f.write("group,value\nA,1\nA,2\nB,3\nB,4\n")
    r = run(["run", "--input", inp3, "--out", out3, "--work", work3])
    check(r.returncode in (0, 1), "坏 JSON 不崩溃")
    if os.path.isfile(os.path.join(out3, "result.json")):
        res3 = json.load(open(os.path.join(out3, "result.json"), encoding="utf-8"))
        check("case_id" in res3, "坏 JSON 仍产出结果骨架")

    # ---- 案例 4：汇总统计表（mean ± SEM）----
    print("== 案例 4：汇总统计表 ==")
    inp4 = os.path.join(base, "summary")
    out4 = os.path.join(base, "out4")
    work4 = os.path.join(base, "work4")
    os.makedirs(inp4)
    with open(os.path.join(inp4, "case.json"), "w", encoding="utf-8") as f:
        json.dump({"case_id": "demo-004", "task": "误差线=SEM"}, f, ensure_ascii=False)
    with open(os.path.join(inp4, "stats.tsv"), "w", encoding="utf-8") as f:
        f.write("group\tn\tmean\tsem\nCtrl\t3\t10.0\t0.5\nTreat\t3\t14.2\t0.7\n")
    r = run(["run", "--input", inp4, "--out", out4, "--work", work4])
    check(r.returncode == 0, "汇总表 run 退出码 0")
    spec4 = json.load(open(os.path.join(work4, "figure_spec.json"), encoding="utf-8"))
    check(spec4["error_bars"] == "sem", "识别 SEM 误差类型")
    check(spec4["series"][0]["mean"] == 10.0, "均值读取正确")

    shutil.rmtree(base, ignore_errors=True)
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
