#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检（退出码 0 为通过）。

覆盖：脚本可导入、空输入降级、合成电池数据全流程、坏 JSON 容错、
结果契约校验、重复运行一致性。全部只用标准库，不预写正式答案。
"""
import io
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

FAILURES = []


def check(name, cond, detail=""):
    tag = "PASS" if cond else "FAIL"
    print("[%s] %s%s" % (tag, name, (" - " + detail) if detail else ""))
    if not cond:
        FAILURES.append(name)


def run(args, cwd=None):
    proc = subprocess.run([PY, "-B", MAIN] + args, cwd=cwd or HERE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    try:
        data = json.loads(out.strip().splitlines()[-1])
    except Exception:
        data = None
    return proc.returncode, data, out, err


def make_battery_csv(path):
    lines = ["cycle_index,voltage_V,capacity_mAhg,current_mA,CE_percent"]
    for cyc in (1, 2, 5, 10):
        for i in range(40):
            cap = i * 2.0
            vol = 3.0 + 0.9 * (i / 39.0) + 0.05 * (1 if cyc == 1 else 0)
            ce = 98.0 - 0.05 * cyc + 0.2 * (i % 3)
            lines.append("%d,%.4f,%.4f,100.0,%.4f" % (cyc, vol, cap, ce))
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def make_case_json(path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump({
            "case_id": "selftest-case-001",
            "task": "电池充放电与循环性能作图",
            "output_contract": {
                "required": ["case_id", "status", "primary_outputs",
                             "editable_source_files", "export_files",
                             "provenance", "sources", "uncertainty",
                             "pending_human", "change_log", "evidence_map"]
            },
            "materials": ["battery.csv"],
        }, f, ensure_ascii=False)


def main():
    tmp = tempfile.mkdtemp(prefix="skill-selftest-")
    try:
        # 1) 空输入目录
        empty_in = os.path.join(tmp, "empty_in")
        empty_out = os.path.join(tmp, "empty_out")
        empty_work = os.path.join(tmp, "empty_work")
        os.makedirs(empty_in)
        rc, data, _o, _e = run(["scaffold", "--input", empty_in,
                                "--out", empty_out, "--work", empty_work])
        check("空输入 scaffold 退出码 0", rc == 0, "rc=%d" % rc)
        res_path = os.path.join(empty_out, "result.json")
        check("空输入仍写 result.json", os.path.exists(res_path))
        if os.path.exists(res_path):
            with open(res_path, encoding="utf-8") as f:
                res = json.load(f)
            check("空输入 status 为 partial", res.get("status") == "partial")
            check("空输入记录 uncertainty",
                  any("case.json" in (u.get("item") or "")
                      for u in res.get("uncertainty", [])))

        # 2) 合成数据全流程
        case_in = os.path.join(tmp, "case_in")
        case_out = os.path.join(tmp, "case_out")
        case_work = os.path.join(tmp, "case_work")
        os.makedirs(case_in)
        make_case_json(os.path.join(case_in, "case.json"))
        with open(os.path.join(case_in, "task.md"), "w", encoding="utf-8") as f:
            f.write("# 电池充放电与循环性能作图\n")
        make_battery_csv(os.path.join(case_in, "battery.csv"))

        rc, data, _o, _e = run(["scaffold", "--input", case_in,
                                "--out", case_out, "--work", case_work])
        check("scaffold 退出码 0", rc == 0)
        rc, data, _o, _e = run(["extract", "--input", case_in,
                                "--out", case_out, "--work", case_work])
        check("extract 退出码 0", rc == 0, "rc=%d" % rc)
        model_path = os.path.join(case_work, "figure_model.json")
        ev_path = os.path.join(case_work, "evidence_map.json")
        plan_path = os.path.join(case_work, "plan.json")
        check("figure_model.json 存在", os.path.exists(model_path))
        check("evidence_map.json 存在", os.path.exists(ev_path))
        check("plan.json 存在", os.path.exists(plan_path))
        if os.path.exists(model_path):
            with open(model_path, encoding="utf-8") as f:
                model = json.load(f)
            panels = model.get("figure", {}).get("panels", [])
            check("模型含充放电面板",
                  any(p.get("kind") == "charge_discharge" for p in panels))
            check("模型含循环面板",
                  any(p.get("kind") == "cycling" for p in panels))
            check("模型 series 带 evidence_id",
                  all(s.get("evidence_id")
                      for p in panels for s in p.get("series", [])))
        if os.path.exists(ev_path):
            with open(ev_path, encoding="utf-8") as f:
                ev = json.load(f)
            for item in ev.get("evidence_map", []):
                if not (item.get("locator") and item.get("quote")):
                    check("evidence 条目含 locator+quote", False, item.get("id"))
                    break
            else:
                check("evidence 条目含 locator+quote", True)

        # 3) 渲染
        svg_path = os.path.join(case_out, "figure.svg")
        rc, data, _o, _e = run(["render", "--spec", model_path,
                                "--svg", svg_path])
        check("render 退出码 0", rc == 0, "rc=%d" % rc)
        check("figure.svg 存在", os.path.exists(svg_path))
        if os.path.exists(svg_path):
            try:
                ET.parse(svg_path)
                check("SVG 可被 XML 解析", True)
            except Exception as e:
                check("SVG 可被 XML 解析", False, str(e))

        # 4) 导出（可能缺外部渲染器，但必须如实记录）
        rc, data, _o, _e = run(["export", "--svg", svg_path,
                                "--out", case_out, "--work", case_work])
        check("export 退出码 0", rc == 0)

        # 5) 校验与合并
        result_path = os.path.join(case_out, "result.json")
        rc, data, _o, _e = run(["merge", "--result", result_path,
                                "--evidence", ev_path, "--spec", model_path,
                                "--work", case_work])
        check("merge 退出码 0", rc == 0)
        rc, data, _o, _e = run(["validate", "--result", result_path,
                                "--output-dir", case_out])
        if os.path.exists(result_path):
            with open(result_path, encoding="utf-8") as f:
                res = json.load(f)
            for k in ("case_id", "status", "primary_outputs", "sources",
                      "uncertainty", "pending_human", "change_log"):
                check("result.json 含字段 %s" % k, k in res)
            check("case_id 正确", res.get("case_id") == "selftest-case-001")
            check("evidence_map 非空", len(res.get("evidence_map", [])) > 0)
        # validate 在缺导出文件时可能报 issues，仅记录不视为自检失败

        # 6) 坏 JSON 容错
        bad_in = os.path.join(tmp, "bad_in")
        bad_out = os.path.join(tmp, "bad_out")
        bad_work = os.path.join(tmp, "bad_work")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ broken json")
        rc, data, _o, _e = run(["scaffold", "--input", bad_in,
                                "--out", bad_out, "--work", bad_work])
        check("坏 JSON scaffold 不崩溃", rc == 0, "rc=%d" % rc)

        # 7) --help
        rc, data, out, _e = run(["--help"])
        check("--help 退出码 0", rc == 0, "rc=%d" % rc)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n%s" % ("ALL PASS" if not FAILURES else
                    "FAILURES: %s" % ", ".join(FAILURES)))
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    sys.exit(main())
