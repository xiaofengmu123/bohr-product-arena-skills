#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检，退出码 0 为通过。

覆盖三种情况：
  1) 正常演示案例：完整流水线，断言 result.json 契约字段、SVG 可解析、
     证据带 locator + 逐字 quote；
  2) 空输入目录：合法返回 insufficient_evidence，不抛异常；
  3) 坏 JSON 材料：记录错误但不崩溃。

只依赖 Python 标准库，可跨平台（Windows / Linux）运行。
"""
import json
import os
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core_impl as C  # noqa: E402


def make_demo_case(root):
    data_dir = os.path.join(root, "input")
    os.makedirs(data_dir, exist_ok=True)
    with open(os.path.join(data_dir, "case.json"), "w", encoding="utf-8") as fh:
        json.dump({
            "case_id": "demo-bio-count",
            "task": "生物实验样本计数与误差线：绘制各组菌落计数柱状图（SEM 误差线，标注 n）",
            "output_contract": ["case_id", "primary_outputs", "editable_source_files",
                                "export_files", "provenance", "status", "sources",
                                "uncertainty", "pending_human", "change_log"],
            "materials": ["counts.csv"],
        }, fh, ensure_ascii=False)
    with open(os.path.join(data_dir, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# 科研绘图｜S04｜生物实验样本计数与误差线\n\n绘制柱状图并标注误差线与 n。\n")
    with open(os.path.join(data_dir, "counts.csv"), "w", encoding="utf-8") as fh:
        fh.write("group,count,sem,n\n")
        fh.write("对照组,120,8,6\n")
        fh.write("处理A,85,6,6\n")
        fh.write("处理B,150,11,6\n")
    return data_dir


def check(cond, msg, fails):
    if not cond:
        fails.append(msg)
        print("  [FAIL] %s" % msg)
    else:
        print("  [ ok ] %s" % msg)


def test_normal():
    print("== 用例1：正常演示案例 ==")
    fails = []
    with tempfile.TemporaryDirectory() as td:
        data_dir = make_demo_case(td)
        out = os.path.join(td, "output")
        work = os.path.join(td, "work")
        res = C.run_pipeline(data_dir, out, work)
        result_path = os.path.join(out, "result.json")
        result = C.load_json(result_path)
        check(result is not None, "result.json 可解析", fails)
        if result is None:
            return fails
        for f in ("case_id", "status", "primary_outputs", "editable_source_files",
                  "export_files", "provenance", "evidence_map", "sources",
                  "uncertainty", "pending_human", "change_log"):
            check(f in result, "result.json 含字段 %s" % f, fails)
        check(result.get("case_id") == "demo-bio-count", "case_id 正确", fails)
        svg = os.path.join(out, "figure.svg")
        check(os.path.exists(svg), "figure.svg 已生成", fails)
        if os.path.exists(svg):
            try:
                ET.parse(svg)
                check(True, "figure.svg 可解析", fails)
            except Exception as exc:  # noqa: BLE001
                check(False, "figure.svg 解析失败: %s" % exc, fails)
        inv = C.svg_inventory(svg) if os.path.exists(svg) else {}
        check(inv.get("bars", 0) >= 3, "图中至少 3 根柱", fails)
        check(inv.get("errorbars", 0) >= 3, "图中至少 3 条误差线", fails)
        check(inv.get("n_labels", 0) >= 3, "图中至少 3 处 n 标注", fails)
        check(len(result.get("evidence_map", [])) >= 3, "证据条目 >= 3", fails)
        for ev in result.get("evidence_map", []):
            if not (ev.get("locator") and ev.get("quote")):
                check(False, "证据 %s 缺 locator/quote" % ev.get("id"), fails)
                break
        else:
            check(True, "每条证据都带 locator + 逐字 quote", fails)
        for p in os.listdir(work):
            if p in ("plan.json", "figure_model.json", "evidence_map.json"):
                check(True, "中间表示已产出 %s" % p, fails)
        issues, warnings = C.validate_result(result_path, out)
        check(not issues, "validate 无错误（warnings=%d）" % len(warnings), fails)
    return fails


def test_empty():
    print("== 用例2：空输入目录 ==")
    fails = []
    with tempfile.TemporaryDirectory() as td:
        data_dir = os.path.join(td, "input")
        os.makedirs(data_dir, exist_ok=True)
        out = os.path.join(td, "output")
        work = os.path.join(td, "work")
        res = C.run_pipeline(data_dir, out, work)
        check(res.get("status") in ("insufficient_evidence", "partial", "failed"),
              "空输入返回诚实状态: %s" % res.get("status"), fails)
        result_path = os.path.join(out, "result.json")
        check(os.path.exists(result_path), "空输入仍落盘 result.json", fails)
        if os.path.exists(result_path):
            r = C.load_json(result_path)
            check("uncertainty" in r and r["uncertainty"], "空输入写明 uncertainty", fails)
    return fails


def test_bad_json():
    print("== 用例3：坏 JSON 材料 ==")
    fails = []
    with tempfile.TemporaryDirectory() as td:
        data_dir = os.path.join(td, "input")
        os.makedirs(data_dir, exist_ok=True)
        with open(os.path.join(data_dir, "case.json"), "w", encoding="utf-8") as fh:
            fh.write('{"case_id": "bad", "materials": ["broken.json"]}')
        with open(os.path.join(data_dir, "broken.json"), "w", encoding="utf-8") as fh:
            fh.write("{ this is not valid json")
        out = os.path.join(td, "output")
        work = os.path.join(td, "work")
        try:
            res = C.run_pipeline(data_dir, out, work)
            check(True, "坏 JSON 不崩溃", fails)
        except Exception as exc:  # noqa: BLE001
            check(False, "坏 JSON 引发异常: %s" % exc, fails)
            return fails
        check(os.path.exists(os.path.join(out, "result.json")),
              "坏 JSON 仍落盘 result.json", fails)
    return fails


def main():
    all_fails = []
    for fn in (test_normal, test_empty, test_bad_json):
        try:
            all_fails.extend(fn())
        except Exception as exc:  # noqa: BLE001
            all_fails.append("%s 异常: %s" % (fn.__name__, exc))
            print("  [FAIL] %s 异常: %s" % (fn.__name__, exc))
    print("\n%s" % ("全部通过" if not all_fails else "存在 %d 个失败项" % len(all_fails)))
    return 0 if not all_fails else 1


if __name__ == "__main__":
    sys.exit(main())
