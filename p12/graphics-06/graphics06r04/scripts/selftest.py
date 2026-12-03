#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：用合成数据跑通整条管线并断言关键产物。

用法：python -B scripts/selftest.py
退出码 0 表示通过；1 表示失败。不生成正式答案，不预写评测产物。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

GCD_CSV = (
    "Cycle,Branch,Voltage (V),Charge Specific Capacity(mAh/g),Discharge Specific Capacity(mAh/g)\n"
    "1,charge,2.60,0.0,\n"
    "1,charge,3.40,50.0,\n"
    "1,charge,4.20,150.0,\n"
    "1,discharge,4.18,,0.0\n"
    "1,discharge,3.50,,80.0\n"
    "1,discharge,2.60,,150.0\n"
    "2,charge,2.60,0.0,\n"
    "2,charge,3.40,49.0,\n"
    "2,charge,4.20,148.0,\n"
    "2,discharge,4.18,,0.0\n"
    "2,discharge,3.50,,78.0\n"
    "2,discharge,2.60,,148.0\n"
)

CYCLE_CSV = (
    "Sample,Cycle,Discharge Specific Capacity(mAh/g),Coulombic Efficiency(%)\n"
    "NMC-1,1,150.0,88.0\n"
    "NMC-1,2,147.0,98.0\n"
    "NMC-1,3,144.0,98.5\n"
    "NMC-1,4,141.0,99.0\n"
)


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def main():
    tmp = tempfile.mkdtemp(prefix="battery-skill-selftest-")
    failures = []

    def check(cond, msg):
        if not cond:
            failures.append(msg)

    # ---------- 案例 1：循环性能（双 Y） ----------
    inp = os.path.join(tmp, "cycle_in")
    out = os.path.join(tmp, "cycle_out")
    work = os.path.join(tmp, "cycle_work")
    os.makedirs(inp)
    with open(os.path.join(inp, "cycle.csv"), "w", encoding="utf-8") as fh:
        fh.write(CYCLE_CSV)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
        json.dump({
            "case_id": "selftest-cycle",
            "plot_type": "cycle_performance",
            "output_contract": {
                "case_id": "string", "status": "string", "plot_type": "string",
                "primary_outputs": "array",
            },
            "materials": ["cycle.csv"],
        }, fh, ensure_ascii=False)

    r = run([sys.executable, "-B", MAIN, "scaffold", "--input", inp, "--out", out, "--work", work])
    check(r.returncode == 0, "scaffold 退出码非 0: %s" % r.stderr)
    res_path = os.path.join(out, "result.json")
    check(os.path.exists(res_path), "scaffold 未生成 result.json")
    res = json.load(open(res_path, encoding="utf-8"))
    check(res.get("case_id") == "selftest-cycle", "case_id 回填错误")
    for k in ("case_id", "status", "plot_type", "primary_outputs"):
        check(k in res, "result.json 缺 output_contract 字段: %s" % k)
    check(res.get("status") == "partial", "骨架 status 应为 partial")

    r = run([sys.executable, "-B", MAIN, "extract", "--input", inp, "--out", out, "--work", work])
    check(r.returncode == 0, "extract 退出码非 0: %s" % r.stderr)
    spec_path = os.path.join(work, "figure_spec.json")
    ev_path = os.path.join(work, "evidence_map.json")
    check(os.path.exists(spec_path), "extract 未生成 figure_spec.json")
    check(os.path.exists(ev_path), "extract 未生成 evidence_map.json")
    spec_obj = json.load(open(spec_path, encoding="utf-8"))
    specs = spec_obj.get("specs", [])
    check(len(specs) == 1 and specs[0]["plot_type"] == "cycle_performance",
          "cycle.csv 应判定为 cycle_performance")
    s0 = specs[0]
    check(len(s0["series"]) >= 2, "cycle 图应有容量+CE 系列")
    ce_series = [s for s in s0["series"] if s["axis"] == "y2"]
    if ce_series:
        vals = [p[1] for p in ce_series[0]["points"]]
        check(max(vals) > 50, "CE 数值被错误换算（应保留 percent 原值）")

    r = run([sys.executable, "-B", MAIN, "render", "--spec", spec_path,
             "--svg", os.path.join(out, "figure.svg"), "--outdir", out])
    check(r.returncode == 0, "render 退出码非 0: %s" % r.stderr)
    svg_path = os.path.join(out, "figure.svg")
    check(os.path.exists(svg_path), "render 未生成 figure.svg")
    try:
        ET.parse(svg_path)
    except Exception as exc:
        check(False, "figure.svg 无法解析: %s" % exc)
    if os.path.exists(svg_path):
        svg_text = open(svg_path, encoding="utf-8").read()
        check("data-evidence-id" in svg_text, "SVG 缺少 evidence 溯源属性")
        check("series-" in svg_text, "SVG 缺少系列分组")

    r = run([sys.executable, "-B", MAIN, "export", "--svg", svg_path, "--out", out, "--work", work])
    check(r.returncode == 0, "export 退出码非 0: %s" % r.stderr)
    check(os.path.exists(os.path.join(work, "export_records.json")), "export 未写 export_records.json")

    r = run([sys.executable, "-B", MAIN, "merge", "--result", res_path,
             "--evidence", ev_path, "--spec", spec_path, "--work", work])
    check(r.returncode == 0, "merge 退出码非 0: %s" % r.stderr)
    r = run([sys.executable, "-B", MAIN, "validate", "--result", res_path, "--output-dir", out])
    check(r.returncode == 0, "validate 未通过: %s" % r.stdout)
    res = json.load(open(res_path, encoding="utf-8"))
    check(len(res.get("evidence_map", [])) >= 1, "evidence_map 为空")
    for ev in res.get("evidence_map", []):
        check(ev.get("locator") and ev.get("quote"), "证据缺 locator/quote")
    check(len(res.get("change_log", [])) >= 2, "change_log 应记录 scaffold+merge")

    # ---------- 案例 2：GCD（充放电曲线） ----------
    inp2 = os.path.join(tmp, "gcd_in")
    out2 = os.path.join(tmp, "gcd_out")
    work2 = os.path.join(tmp, "gcd_work")
    os.makedirs(inp2)
    with open(os.path.join(inp2, "gcd.csv"), "w", encoding="utf-8") as fh:
        fh.write(GCD_CSV)
    with open(os.path.join(inp2, "case.json"), "w", encoding="utf-8") as fh:
        json.dump({"case_id": "selftest-gcd", "plot_type": "gcd"}, fh, ensure_ascii=False)
    r = run([sys.executable, "-B", MAIN, "extract", "--input", inp2, "--out", out2, "--work", work2])
    check(r.returncode == 0, "gcd extract 退出码非 0: %s" % r.stderr)
    spec2 = json.load(open(os.path.join(work2, "figure_spec.json"), encoding="utf-8"))
    s2 = spec2["specs"][0]
    check(s2["plot_type"] == "gcd", "gcd.csv 应判定为 gcd")
    check(len(s2["series"]) == 4, "gcd 应有 2 圈 × 2 分支 = 4 个系列，实际 %d" % len(s2["series"]))
    # 每个系列的点数等于该分支数据行数
    for s in s2["series"]:
        check(len(s["points"]) == 3, "gcd 每分支应 3 点，实际 %d" % len(s["points"]))

    # ---------- 案例 3：空输入目录不崩溃 ----------
    empty_in = os.path.join(tmp, "empty")
    empty_out = os.path.join(tmp, "empty_out")
    empty_work = os.path.join(tmp, "empty_work")
    os.makedirs(empty_in)
    r = run([sys.executable, "-B", MAIN, "scaffold", "--input", empty_in,
             "--out", empty_out, "--work", empty_work])
    check(r.returncode == 0, "空输入目录应退出 0")
    eres = json.load(open(os.path.join(empty_out, "result.json"), encoding="utf-8"))
    check(eres.get("status") == "partial", "空输入应落 partial 骨架")

    shutil.rmtree(tmp, ignore_errors=True)
    if failures:
        print("SELFTEST FAILED")
        for f in failures:
            print("  - " + f)
        return 1
    print("SELFTEST OK: scaffold/extract/render/export/merge/validate 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
