#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：用临时合成数据完整跑一遍管线，退出码 0 为通过。

覆盖三种数据形态（摘要表 / 原始宽表 / 长格式重复测量）、坏 JSON、空目录、
坏编码，验证 result.json 契约、SVG 可解析、证据 locator+quote 完整。
合成数据带显式 sample 标记，绝不冒充正式测试产物。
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


def run(args, cwd=None):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    r = subprocess.run([sys.executable, "-B", MAIN] + args,
                       cwd=cwd or HERE, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, text=True, encoding="utf-8",
                       errors="replace", env=env)
    return r.returncode, (r.stdout or ""), (r.stderr or "")


def check(name, cond, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + name +
          (("  -> " + detail) if detail and not cond else ""))
    return bool(cond)


def main():
    failures = 0
    root = tempfile.mkdtemp(prefix="skill-selftest-")
    try:
        inp = os.path.join(root, "input")
        out = os.path.join(root, "output")
        work = os.path.join(root, "work")
        os.makedirs(inp)
        os.makedirs(out)
        os.makedirs(work)

        # 案例输入：output_contract 故意带一个额外字段，验证原样回填
        case = {
            "case_id": "selftest-0001",
            "task": "生物实验样本计数与误差线（自检合成数据）",
            "output_contract": {
                "fields": ["case_id", "status", "primary_outputs",
                           "editable_source_files", "export_files",
                           "evidence_map", "sources", "uncertainty",
                           "change_log", "custom_field"],
            },
        }
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
            json.dump(case, fh, ensure_ascii=False)
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as fh:
            fh.write("# 生物实验样本计数与误差线（自检）\n\n合成数据，仅用于自检。\n")

        # 1) 摘要表
        summary_csv = os.path.join(inp, "summary.csv")
        with open(summary_csv, "w", encoding="utf-8") as fh:
            fh.write("Group,n,Mean,SEM\n")
            fh.write("Control,5,12.3,1.2\n")
            fh.write("Treatment A,5,18.6,1.8\n")
            fh.write("Treatment B,5,9.4,0.9\n")

        print("== 场景 1：摘要表（含 n/SEM） ==")
        rc, so, se = run(["autorun", "--input", inp, "--out", out, "--work", work])
        failures += 0 if check("autorun 退出码 0", rc == 0, so + se) else 1
        res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        failures += 0 if check("status=complete", res.get("status") == "complete") else 1
        failures += 0 if check("evidence_map 非空", len(res.get("evidence_map", [])) >= 4) else 1
        failures += 0 if check("自定义契约字段回填", "custom_field" in res) else 1
        svg = os.path.join(out, "figure.svg")
        failures += 0 if check("figure.svg 存在", os.path.exists(svg)) else 1
        if os.path.exists(svg):
            try:
                ET.parse(svg)
                failures += 0 if check("SVG 可解析", True) else 1
            except Exception as exc:
                failures += 1
                check("SVG 可解析", False, str(exc))
        em = res.get("evidence_map", [])
        failures += 0 if check("证据均有 locator+quote",
                               all(e.get("locator") and e.get("quote") for e in em)) else 1

        # 2) 原始宽表
        os.remove(os.path.join(out, "result.json"))
        os.remove(svg)
        raw_wide = os.path.join(inp, "raw_wide.csv")
        with open(raw_wide, "w", encoding="utf-8") as fh:
            fh.write("Group,rep1,rep2,rep3,rep4\n")
            fh.write("A,10,12,11,13\n")
            fh.write("B,20,22,19,21\n")
        print("== 场景 2：原始重复测量（宽表，计算 n/mean/SD/SEM/CI） ==")
        rc, so, se = run(["autorun", "--input", inp, "--out", out, "--work", work])
        failures += 0 if check("autorun 退出码 0", rc == 0, so + se) else 1
        res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        stats = [e for e in res.get("evidence_map", []) if e.get("status") == "computed"]
        failures += 0 if check("存在 computed 统计证据", len(stats) >= 2) else 1
        # 校验均值正确性
        spec = json.load(open(os.path.join(work, "figure_spec.json"), encoding="utf-8"))
        gA = spec["series"][0]["groups"][0]
        failures += 0 if check("A 组 mean=11.5", abs(float(gA["value"]) - 11.5) < 1e-9) else 1
        failures += 0 if check("A 组 n=4", int(gA["n"]) == 4) else 1

        # 3) 长格式 + 坏 JSON
        os.remove(os.path.join(out, "result.json"))
        os.remove(svg)
        long_csv = os.path.join(inp, "long.csv")
        with open(long_csv, "w", encoding="utf-8") as fh:
            fh.write("Group,Value\n")
            fh.write("X,5\nX,7\nX,6\n")
            fh.write("Y,9\nY,10\nY,11\n")
        with open(os.path.join(inp, "bad.json"), "w", encoding="utf-8") as fh:
            fh.write("{not valid json")
        print("== 场景 3：长格式 + 坏 JSON 容错 ==")
        rc, so, se = run(["autorun", "--input", inp, "--out", out, "--work", work])
        failures += 0 if check("autorun 退出码 0（坏 JSON 不崩溃）", rc == 0, so + se) else 1
        res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        failures += 0 if check("仍有 complete 结果", res.get("status") == "complete") else 1

        # 4) 空目录
        empty_in = os.path.join(root, "empty_in")
        empty_out = os.path.join(root, "empty_out")
        empty_work = os.path.join(root, "empty_work")
        os.makedirs(empty_in)
        os.makedirs(empty_out)
        os.makedirs(empty_work)
        print("== 场景 4：空输入目录 ==")
        rc, so, se = run(["scaffold", "--input", empty_in, "--out", empty_out,
                          "--work", empty_work])
        failures += 0 if check("scaffold 退出码 0", rc == 0, so + se) else 1
        res = json.load(open(os.path.join(empty_out, "result.json"), encoding="utf-8"))
        failures += 0 if check("空目录 status 诚实标注",
                               res.get("status") in ("partial", "insufficient_evidence")) else 1
        failures += 0 if check("空目录写 uncertainty",
                               any(u.get("item") == "case.json" for u in res.get("uncertainty", []))) else 1

        # 5) 坏编码文本（GBK 数据 + BOM）
        gbk = os.path.join(inp, "gbk.csv")
        raw = "组,均值,误差,样本数\n对照,10,1,5\n".encode("gbk")
        with open(gbk, "wb") as fh:
            fh.write(raw)
        print("== 场景 5：GBK 编码数据容错读取 ==")
        rc, so, se = run(["extract", "--input", inp, "--out", out, "--work", work])
        failures += 0 if check("extract 退出码 0", rc == 0, so + se) else 1

    finally:
        shutil.rmtree(root, ignore_errors=True)

    print("\nselftest: %s (%d failures)" % ("PASS" if failures == 0 else "FAIL", failures))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
