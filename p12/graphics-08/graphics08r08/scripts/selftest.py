#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：三种场景各跑一次。

场景 1：完整管线（demo 数据 + case.json + task.md）→ 期望 result.json 合法、
        figure.svg 可解析、evidence 每条带 locator 与 quote。
场景 2：空输入目录 → 期望退出码 0，写入 partial/insufficient 结果，不抛异常。
场景 3：坏 JSON / 坏编码材料 → 期望继续处理其余材料，不崩溃。

退出码 0 表示通过；任何断言失败输出错误并返回非 0。
只依赖 Python 标准库。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MAIN = os.path.join(HERE, "main.py")


def run_pipeline(input_dir, out_dir, work_dir):
    return subprocess.run(
        [sys.executable, "-B", MAIN, "run",
         "--input", input_dir, "--out", out_dir, "--work", work_dir],
        capture_output=True, text=True, timeout=300)


def check(result_json, out_dir, expect_groups):
    r = json.load(open(result_json, encoding="utf-8"))
    assert r.get("case_id"), "case_id 缺失"
    assert r.get("status") in ("complete", "partial", "failed"), "status 非法"
    svg = os.path.join(out_dir, "figure.svg")
    assert os.path.isfile(svg), "figure.svg 缺失"
    ET.parse(svg)
    ev = r.get("evidence_map", [])
    assert ev, "evidence_map 为空"
    for e in ev:
        assert e.get("locator"), "evidence 缺 locator: %s" % e.get("id")
        assert e.get("quote"), "evidence 缺 quote: %s" % e.get("id")
    if expect_groups:
        stats = r.get("statistics", [])
        assert len(stats) == expect_groups, \
            "组数不符: %d != %d" % (len(stats), expect_groups)
        for s in stats:
            assert s.get("n") and s.get("n") >= 1, "n 缺失: %s" % s.get("label")
    return r


def main():
    tmp = tempfile.mkdtemp(prefix="selftest_")
    failures = []

    # 场景 1：完整数据
    d = os.path.join(tmp, "s1")
    os.makedirs(os.path.join(d, "input"))
    with open(os.path.join(d, "input", "case.json"), "w", encoding="utf-8") as f:
        json.dump({
            "case_id": "demo-case-001",
            "task": "绘制各组样本计数与误差线",
            "output_contract": {
                "case_id": "str", "status": "str", "primary_outputs": "list",
                "editable_source_files": "list", "export_files": "list",
                "sources": "list", "uncertainty": "list", "change_log": "list"
            },
            "hints": {"error_type": "SEM", "chart_type": "bar",
                      "y_label": "细胞数", "y_unit": "cells/mL"}
        }, f, ensure_ascii=False)
    with open(os.path.join(d, "input", "task.md"), "w", encoding="utf-8") as f:
        f.write("# 生物实验样本计数与误差线\n")
    with open(os.path.join(d, "input", "data.csv"), "w", encoding="utf-8") as f:
        f.write("group,value\nControl,12.3\nControl,11.8\nControl,13.1\n"
                "Control,12.7\nTreatment,20.4\nTreatment,19.2\n"
                "Treatment,21.5\nTreatment,22.1\n")
    os.makedirs(os.path.join(d, "out"))
    os.makedirs(os.path.join(d, "work"))
    p = run_pipeline(os.path.join(d, "input"), os.path.join(d, "out"),
                     os.path.join(d, "work"))
    if p.returncode != 0:
        failures.append("s1 exit=%d\n%s\n%s" % (p.returncode, p.stdout, p.stderr))
    else:
        try:
            r = check(os.path.join(d, "out", "result.json"), os.path.join(d, "out"),
                      expect_groups=2)
            if r["statistics"][0]["n"] != 4:
                failures.append("s1 Control n!=4: %s" % r["statistics"][0])
            if r["statistics"][0]["mean"] is None:
                failures.append("s1 mean 未计算")
        except Exception as e:
            failures.append("s1 check 失败: %s" % e)

    # 场景 2：空输入
    d2 = os.path.join(tmp, "s2")
    os.makedirs(os.path.join(d2, "input"))
    os.makedirs(os.path.join(d2, "out"))
    os.makedirs(os.path.join(d2, "work"))
    p2 = run_pipeline(os.path.join(d2, "input"), os.path.join(d2, "out"),
                      os.path.join(d2, "work"))
    if p2.returncode != 0:
        failures.append("s2 exit=%d\n%s" % (p2.returncode, p2.stderr))
    else:
        r2 = json.load(open(os.path.join(d2, "out", "result.json"), encoding="utf-8"))
        if not r2.get("case_id"):
            failures.append("s2 case_id 缺失")

    # 场景 3：坏编码材料 + 一个好 CSV，应继续处理 CSV
    d3 = os.path.join(tmp, "s3")
    os.makedirs(os.path.join(d3, "input"))
    with open(os.path.join(d3, "input", "case.json"), "w", encoding="utf-8") as f:
        json.dump({"case_id": "demo-case-003"}, f)
    with open(os.path.join(d3, "input", "good.csv"), "w", encoding="utf-8") as f:
        f.write("group,value\nA,1\nA,2\nB,3\nB,4\n")
    with open(os.path.join(d3, "input", "bad.csv"), "wb") as f:
        f.write(b"\xff\xfe\x00\x01broken\xff")
    os.makedirs(os.path.join(d3, "out"))
    os.makedirs(os.path.join(d3, "work"))
    p3 = run_pipeline(os.path.join(d3, "input"), os.path.join(d3, "out"),
                      os.path.join(d3, "work"))
    if p3.returncode != 0:
        failures.append("s3 exit=%d\n%s" % (p3.returncode, p3.stderr))
    else:
        try:
            check(os.path.join(d3, "out", "result.json"), os.path.join(d3, "out"),
                  expect_groups=2)
        except Exception as e:
            failures.append("s3 check 失败: %s" % e)

    shutil.rmtree(tmp, ignore_errors=True)
    if failures:
        print("SELFTEST FAILED")
        for f in failures:
            print("---\n" + f)
        return 1
    print("SELFTEST PASSED (3 scenarios)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
