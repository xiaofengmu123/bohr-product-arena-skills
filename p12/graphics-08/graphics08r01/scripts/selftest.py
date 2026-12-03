#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 提交前自检：在临时目录跑完整管线并断言关键产物。

覆盖：正常出图、空输入目录、坏 JSON、CSV 原始重复计数、文本 mean±sd 兜底。
退出码 0 表示全部通过；不写任何正式测试产物到 outputs/。
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core_impl as C  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print("  [PASS] %s" % name)
    else:
        print("  [FAIL] %s  %s" % (name, detail))
        FAILURES.append(name)


def run_pipeline(input_dir, out_dir, work_dir):
    svg = os.path.join(out_dir, "figure.svg")
    C.save_json(os.path.join(work_dir, "figure_spec.json"), {})
    # 直接调用 core 函数，避免 subprocess 依赖
    res = C.make_skeleton(C.scan_cases_and_tasks(os.path.join(input_dir, "case.json"),
                                                 os.path.join(input_dir, "task.md")),
                          C.now_iso())
    summary, spec, ev, prov, src, unc, warn = C.run_extract(input_dir, work_dir)
    C.save_json(os.path.join(out_dir, "result.json"), res)
    if spec.get("series"):
        C.render_svg(spec, svg)
        C.export_figure(os.path.join(work_dir, "figure_spec.json"), svg, out_dir,
                        work_dir)
        C.save_json(os.path.join(work_dir, "figure_spec.json"), spec)
        C.save_json(os.path.join(work_dir, "evidence_map.json"),
                    {"evidence_map": ev, "provenance": prov, "sources": src,
                     "uncertainty": unc})
        res = C.merge_result(os.path.join(out_dir, "result.json"),
                             os.path.join(work_dir, "evidence_map.json"),
                             os.path.join(work_dir, "figure_spec.json"), work_dir)
    else:
        res["status"] = "insufficient_evidence"
        C.save_json(os.path.join(out_dir, "result.json"), res)
    return res


def write_case(input_dir, case_obj, task_text, extra_files=None):
    os.makedirs(input_dir, exist_ok=True)
    C.save_json(os.path.join(input_dir, "case.json"), case_obj)
    with open(os.path.join(input_dir, "task.md"), "w", encoding="utf-8") as f:
        f.write(task_text or "")
    for name, content in (extra_files or {}).items():
        p = os.path.join(input_dir, name)
        if isinstance(content, bytes):
            with open(p, "wb") as f:
                f.write(content)
        else:
            with open(p, "w", encoding="utf-8") as f:
                f.write(content)


def test_normal():
    print("== 正常案例：case.json 内嵌均值/误差/n ==")
    root = tempfile.mkdtemp(prefix="skilltest_")
    try:
        inp, out, work = (os.path.join(root, d) for d in ("in", "out", "work"))
        os.makedirs(out)
        os.makedirs(work)
        case = {
            "case_id": "demo-001",
            "title": "菌落计数与误差线",
            "x_label": "处理组", "y_label": "菌落数", "unit": "CFU",
            "output_contract": {"case_id": "", "editable_source_files": [],
                                "export_files": [], "provenance": [],
                                "status": "", "sources": [],
                                "uncertainty": [], "change_log": []},
            "data": {"group": ["对照", "处理A", "处理B"],
                     "mean": [12.3, 18.7, 24.1],
                     "sd": [2.1, 3.4, 4.2],
                     "n": [5, 5, 5]},
        }
        write_case(inp, case, "# 菌落计数与误差线\n")
        res = run_pipeline(inp, out, work)
        check("case_id", res.get("case_id") == "demo-001")
        check("series>=3", len(C.load_json(os.path.join(work, "figure_spec.json"))
                                .get("series", [])) >= 3)
        check("svg 存在且可解析",
              C.svg_inventory(os.path.join(out, "figure.svg")).get("parseable"))
        check("png 存在", os.path.exists(os.path.join(out, "figure.png")))
        with open(os.path.join(out, "figure.png"), "rb") as f:
            check("png 魔数", f.read(8) == b"\x89PNG\r\n\x1a\n")
        check("pdf 存在", os.path.exists(os.path.join(out, "figure.pdf")))
        with open(os.path.join(out, "figure.pdf"), "rb") as f:
            check("pdf 魔数", f.read(5) == b"%PDF-")
        check("result 完整字段", all(k in res for k in
              ("case_id", "status", "sources", "uncertainty", "change_log",
               "evidence_map", "provenance")))
        issues, _ = C.validate_result(os.path.join(out, "result.json"), out)
        check("validate 无错误", not issues, "; ".join(issues))
        check("evidence 有 locator+quote", len(res.get("evidence_map", [])) > 0
              and all(e.get("locator") and e.get("quote") is not None
                      for e in res.get("evidence_map", [])))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_raw_replicates():
    print("== 原始重复计数：CSV 自动算 mean±SD ==")
    root = tempfile.mkdtemp(prefix="skilltest_")
    try:
        inp, out, work = (os.path.join(root, d) for d in ("in", "out", "work"))
        os.makedirs(out)
        os.makedirs(work)
        csv = "group,rep1,rep2,rep3\nControl,10,11,12\nDrug,14,16,18\n"
        write_case(inp, {"case_id": "demo-csv", "x_label": "组别",
                         "y_label": "细胞数", "unit": "cells"},
                   "# raw replicates\n", {"data.csv": csv})
        res = run_pipeline(inp, out, work)
        spec = C.load_json(os.path.join(work, "figure_spec.json"))
        s0 = spec["series"][0] if spec.get("series") else {}
        check("mean 由原始重复计算", abs((s0.get("mean") or 0) - 11.0) < 1e-6)
        check("sd 为样本标准差", abs((s0.get("error") or 0) - 1.0) < 1e-6)
        check("n 自动推断", s0.get("n") == 3)
        check("状态非 failed", res.get("status") != "failed")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_text_fallback():
    print("== 文本兜底：mean ± sd 正则抽取 ==")
    root = tempfile.mkdtemp(prefix="skilltest_")
    try:
        inp, out, work = (os.path.join(root, d) for d in ("in", "out", "work"))
        os.makedirs(out)
        os.makedirs(work)
        task = ("# 计数\n\n对照 (n=5): 12.3 ± 2.1\n处理 (n=5): 18.7 ± 3.4\n")
        write_case(inp, {"case_id": "demo-text"}, task)
        res = run_pipeline(inp, out, work)
        spec = C.load_json(os.path.join(work, "figure_spec.json"))
        check("文本抽取 >=2 组", len(spec.get("series", [])) >= 2)
        check("结果有证据", len(res.get("evidence_map", [])) >= 2)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_empty_and_bad():
    print("== 空输入 / 坏 JSON 降级 ==")
    root = tempfile.mkdtemp(prefix="skilltest_")
    try:
        inp, out, work = (os.path.join(root, d) for d in ("in", "out", "work"))
        os.makedirs(inp)
        os.makedirs(out)
        os.makedirs(work)
        res = run_pipeline(inp, out, work)
        check("空输入不崩溃", isinstance(res, dict))
        check("空输入如实标注", res.get("status") in ("partial", "failed",
                                                       "insufficient_evidence"))
        # 坏 JSON
        inp2 = os.path.join(root, "in2")
        os.makedirs(inp2)
        with open(os.path.join(inp2, "case.json"), "w", encoding="utf-8") as f:
            f.write("{not valid json")
        summary = C.scan_cases_and_tasks(os.path.join(inp2, "case.json"),
                                         os.path.join(inp2, "task.md"))
        check("坏 JSON 不抛异常", summary["case_id"] == "unknown")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    print("selftest: sample-count-errorbar skill")
    test_normal()
    test_raw_replicates()
    test_text_fallback()
    test_empty_and_bad()
    if FAILURES:
        print("\n%d 项失败：%s" % (len(FAILURES), ", ".join(FAILURES)))
        return 1
    print("\n全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
