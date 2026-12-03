#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 提交前自检：不依赖预置数据，运行时合成最小案例跑通全流程。

覆盖：正常电池数据出图、空输入目录降级、坏 JSON 降级、结果契约字段、SVG 可解析。
退出码 0 为通过；任一断言失败打印原因并退出 1。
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
PY = sys.executable or "python3"


def run_cmd(args):
    rc = subprocess.run([PY, "-B", MAIN] + args, capture_output=True, text=True)
    return rc


def make_case(root):
    """合成一个典型「循环性能」案例：case.json + task.md + cycle.csv。"""
    case = os.path.join(root, "case.json")
    with open(case, "w", encoding="utf-8") as f:
        json.dump({
            "case_id": "self-test-battery",
            "task": "绘制电池循环性能图（容量 + 库仑效率对循环圈数）",
            "output_contract": {
                "case_id": "string",
                "status": "string",
                "primary_outputs": "list",
                "editable_source_files": "list",
                "export_files": "list",
                "provenance": "list",
                "evidence_map": "list",
                "sources": "list",
                "uncertainty": "list",
                "change_log": "list",
            },
        }, f, ensure_ascii=False)
    with open(os.path.join(root, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 电池循环性能作图\n\n绘制循环圈数-比容量与库仑效率曲线。\n")
    rows = ["Cycle,DischargeCapacity(mAh/g),CoulombicEfficiency(%)"]
    for i in range(1, 101):
        cap = 180.0 * (1.0 - 0.0008 * i)
        ce = 99.5 - 0.003 * i
        rows.append("%d,%.3f,%.3f" % (i, cap, ce))
    with open(os.path.join(root, "cycle.csv"), "w", encoding="utf-8") as f:
        f.write("\n".join(rows) + "\n")
    return case


def check_result(path, expect_contract=True):
    with open(path, "r", encoding="utf-8") as f:
        res = json.load(f)
    assert res.get("case_id"), "缺少 case_id"
    assert res.get("status") in ("complete", "partial", "failed",
                                 "insufficient_evidence", "input_error"), \
        "status 非法: %r" % res.get("status")
    for field in ("sources", "uncertainty", "pending_human", "change_log"):
        assert isinstance(res.get(field), list), "字段 %s 非列表" % field
    if expect_contract:
        for key in ("case_id", "status", "primary_outputs",
                    "editable_source_files", "export_files", "provenance",
                    "evidence_map", "sources", "uncertainty", "change_log"):
            assert key in res, "output_contract 要求字段 %s 缺失" % key
    return res


def main():
    tmp = tempfile.mkdtemp(prefix="sci-battery-selftest-")
    failures = []
    try:
        # 1) 正常案例全流程
        root = os.path.join(tmp, "case")
        os.makedirs(root)
        make_case(root)
        out, work = os.path.join(tmp, "out"), os.path.join(tmp, "work")
        rc = run_cmd(["run", "--input", root, "--out", out, "--work", work])
        if rc.returncode != 0:
            failures.append("run 退出码 %d: %s" % (rc.returncode, rc.stderr))
        else:
            res = check_result(os.path.join(out, "result.json"))
            assert res.get("evidence_map"), "evidence_map 为空"
            assert res.get("primary_outputs"), "primary_outputs 为空"
            svg = [o for o in res["primary_outputs"]
                   if o.get("kind") == "svg"]
            assert svg, "无 SVG 主产物"
            svg_path = os.path.join(out, svg[0]["path"])
            assert os.path.exists(svg_path), "SVG 不存在"
            ET.parse(svg_path)  # 解析失败会抛异常
            for ev in res["evidence_map"]:
                assert ev.get("locator") and ev.get("quote"), \
                    "证据缺 locator/quote"
            # validate 自检
            rc2 = run_cmd(["validate", "--input", root, "--out", out,
                           "--work", work,
                           "--result", os.path.join(out, "result.json"),
                           "--output-dir", out])
            if rc2.returncode != 0:
                failures.append("validate 未通过: %s" % rc2.stdout)

        # 2) 空输入目录降级
        empty = os.path.join(tmp, "empty")
        os.makedirs(empty)
        eout, ework = os.path.join(tmp, "eout"), os.path.join(tmp, "ework")
        rc = run_cmd(["run", "--input", empty, "--out", eout, "--work", ework])
        if rc.returncode != 0:
            failures.append("空目录 run 退出码 %d" % rc.returncode)
        else:
            res = check_result(os.path.join(eout, "result.json"),
                               expect_contract=False)
            assert res.get("status") == "insufficient_evidence", \
                "空目录应 insufficient_evidence，实际 %s" % res.get("status")

        # 3) 坏 JSON 降级
        bad = os.path.join(tmp, "bad")
        os.makedirs(bad)
        with open(os.path.join(bad, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ not valid json")
        bout, bwork = os.path.join(tmp, "bout"), os.path.join(tmp, "bwork")
        rc = run_cmd(["run", "--input", bad, "--out", bout, "--work", bwork])
        if rc.returncode != 0:
            failures.append("坏 JSON run 退出码 %d" % rc.returncode)
        else:
            res = check_result(os.path.join(bout, "result.json"),
                               expect_contract=False)
            # 坏 JSON 允许 status 为 partial 并记录 error，但不能崩溃
            assert res.get("status") in ("partial", "input_error"), \
                "坏 JSON 状态异常: %s" % res.get("status")
    except Exception as e:
        failures.append("异常: %r" % e)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if failures:
        for f in failures:
            print("FAIL: %s" % f)
        return 1
    print("selftest OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
