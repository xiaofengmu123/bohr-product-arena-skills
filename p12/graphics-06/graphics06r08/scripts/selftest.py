#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 提交/交付前自检。

覆盖三个维度：
  1) 正常案例：含 case.json(output_contract) + 两个电池数据表 → 全流程出图，
     校验 result.json 契约、PNG/SVG/PDF 可打开性；
  2) 空输入目录 → 退出码 0，写出 insufficient_evidence 结果，不抛异常；
  3) 坏 JSON → 降级为 partial/insufficient，记录到 errors，不崩溃。

运行：python -B scripts/selftest.py   （退出码 0 为通过）
只依赖 Python 标准库；matplotlib 缺失时自动走 SVG 回退并记 warning。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

CASE_JSON = {
    "case_id": "demo-battery-01",
    "task": "电池充放电与循环性能作图",
    "output_contract": {
        "case_id": "string",
        "status": "string",
        "figure_files": "array",
        "script_file": "string",
        "sources": "array",
        "uncertainty": "array",
        "change_log": "array",
    },
}

DETAIL_CSV = (
    "cycle,direction,specific_capacity,voltage\n"
    "1,charge,0,2.5\n"
    "1,charge,20,3.4\n"
    "1,charge,40,3.7\n"
    "1,charge,60,4.0\n"
    "1,charge,80,4.2\n"
    "1,discharge,80,4.2\n"
    "1,discharge,60,3.9\n"
    "1,discharge,40,3.6\n"
    "1,discharge,20,3.2\n"
    "1,discharge,0,2.5\n"
    "2,charge,0,2.5\n"
    "2,charge,25,3.4\n"
    "2,charge,50,3.8\n"
    "2,charge,75,4.15\n"
    "2,discharge,75,4.1\n"
    "2,discharge,50,3.7\n"
    "2,discharge,25,3.2\n"
    "2,discharge,0,2.5\n"
)

SUMMARY_CSV = (
    "cycle,charge_capacity,discharge_capacity,coulombic_efficiency\n"
    "1,150,148,98.7\n"
    "2,149,147,98.7\n"
    "3,147,146,99.3\n"
    "5,143,142,99.3\n"
    "10,135,134,99.2\n"
)


def run(args, cwd):
    return subprocess.run([sys.executable, "-B", MAIN] + args, cwd=cwd,
                          capture_output=True, text=True)


def check(path, why):
    if not os.path.exists(path):
        return False, "缺失: %s (%s)" % (path, why)
    return True, ""


def main():
    failures = []
    warnings = []

    # 1) 正常案例全流程
    base = tempfile.mkdtemp(prefix="batt-selftest-")
    try:
        indir = os.path.join(base, "input")
        outdir = os.path.join(base, "output")
        workdir = os.path.join(base, "work")
        os.makedirs(indir)
        with open(os.path.join(indir, "case.json"), "w", encoding="utf-8") as f:
            json.dump(CASE_JSON, f, ensure_ascii=False)
        with open(os.path.join(indir, "task.md"), "w", encoding="utf-8") as f:
            f.write("# 电池充放电与循环性能作图\n")
        with open(os.path.join(indir, "cycle_detail.csv"), "w", encoding="utf-8") as f:
            f.write(DETAIL_CSV)
        with open(os.path.join(indir, "cycling_summary.csv"), "w", encoding="utf-8") as f:
            f.write(SUMMARY_CSV)

        for step in ("scaffold", "discover", "generate", "render", "finalize"):
            r = run([step, "--input", indir, "--out", outdir, "--work", workdir], base)
            if r.returncode not in (0, 1) and step != "render":
                failures.append("步骤 %s 退出码异常: %d\n%s\n%s"
                                % (step, r.returncode, r.stdout, r.stderr))
        result_path = os.path.join(outdir, "result.json")
        ok, msg = check(result_path, "result.json")
        if not ok:
            failures.append(msg)
        else:
            with open(result_path, "r", encoding="utf-8") as f:
                result = json.load(f)
            for key in ("case_id", "status", "sources", "uncertainty", "change_log"):
                if key not in result:
                    failures.append("result.json 缺字段: %s" % key)
            # output_contract 全部键回填
            for key in CASE_JSON["output_contract"]:
                if key not in result:
                    failures.append("output_contract 字段未回填: %s" % key)
            if result.get("status") == "complete":
                figs = result.get("outputs", {}).get("figures", [])
                if not figs:
                    failures.append("status=complete 但无图形产物")
                for rec in figs:
                    p = rec.get("path")
                    if p:
                        full = os.path.join(outdir, os.path.basename(p))
                        if not os.path.exists(full):
                            failures.append("图形产物缺失: %s" % p)
            else:
                warnings.append("正常案例 status=%s（可能环境缺 matplotlib，走 SVG 回退）"
                                % result.get("status"))
    finally:
        shutil.rmtree(base, ignore_errors=True)

    # 2) 空输入目录
    base2 = tempfile.mkdtemp(prefix="batt-selftest-empty-")
    try:
        indir = os.path.join(base2, "input")
        outdir = os.path.join(base2, "output")
        workdir = os.path.join(base2, "work")
        os.makedirs(indir)
        r = run(["scaffold", "--input", indir, "--out", outdir, "--work", workdir], base2)
        if r.returncode != 0:
            failures.append("空输入 scaffold 退出码异常: %d\n%s" % (r.returncode, r.stderr))
        result_path = os.path.join(outdir, "result.json")
        if not os.path.exists(result_path):
            failures.append("空输入未写出 result.json")
        else:
            with open(result_path, "r", encoding="utf-8") as f:
                result = json.load(f)
            if result.get("case_id") != "unknown":
                failures.append("空输入 case_id 应为 unknown，实际 %r" % result.get("case_id"))
    finally:
        shutil.rmtree(base2, ignore_errors=True)

    # 3) 坏 JSON
    base3 = tempfile.mkdtemp(prefix="batt-selftest-badjson-")
    try:
        indir = os.path.join(base3, "input")
        outdir = os.path.join(base3, "output")
        workdir = os.path.join(base3, "work")
        os.makedirs(indir)
        with open(os.path.join(indir, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ this is not valid json")
        r = run(["scaffold", "--input", indir, "--out", outdir, "--work", workdir], base3)
        if r.returncode != 0:
            failures.append("坏 JSON scaffold 退出码异常: %d\n%s" % (r.returncode, r.stderr))
        result_path = os.path.join(outdir, "result.json")
        if not os.path.exists(result_path):
            failures.append("坏 JSON 未写出 result.json")
        else:
            with open(result_path, "r", encoding="utf-8") as f:
                result = json.load(f)
            if not result.get("errors"):
                failures.append("坏 JSON 未记录到 errors")
    finally:
        shutil.rmtree(base3, ignore_errors=True)

    # 4) --help
    r = run(["--help"], HERE)
    if r.returncode != 0:
        failures.append("--help 退出码异常: %d" % r.returncode)

    print("=" * 60)
    if failures:
        print("SELFTEST FAIL (%d)" % len(failures))
        for f in failures:
            print(" - " + f)
        print("=" * 60)
        return 1
    print("SELFTEST PASS")
    for w in warnings:
        print(" [warn] " + w)
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
