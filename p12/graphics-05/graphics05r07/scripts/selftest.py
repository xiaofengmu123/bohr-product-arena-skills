#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — XRD 图稿自查与修复 Skill 自检。

覆盖健壮性清单：空输入、坏 JSON、缺参数、超大文件、坏编码、确定性重跑、
SVG 可解析、契约校验。全部使用标准库 + 临时目录，不写正式产物。

用法：python scripts/selftest.py   （退出码 0 = 全部通过，1 = 有失败项）
"""
import json
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core_impl as C  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    tag = "PASS" if cond else "FAIL"
    print("[%s] %s %s" % (tag, name, detail))
    if not cond:
        FAILS.append(name)


def make_synthetic_data(path, n=120):
    import math
    lines = ["# synthetic ZnO-like XRD data (self-test only)"]
    for i in range(n):
        t = 10 + i * 0.4
        y = 800 * math.exp(-((t - 31.77) ** 2) / 0.25) + \
            500 * math.exp(-((t - 34.42) ** 2) / 0.25) + \
            300 * math.exp(-((t - 36.25) ** 2) / 0.25) + 40
        lines.append("%.3f  %.1f" % (t, y))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def main():
    root = tempfile.mkdtemp(prefix="xrd-selftest-")
    try:
        # 1. 空输入目录：不崩溃，产出 partial 骨架
        empty_in = os.path.join(root, "empty_in")
        empty_out = os.path.join(root, "empty_out")
        empty_work = os.path.join(root, "empty_work")
        os.makedirs(empty_in)
        case_path, task_path, materials, warnings = C.discover_inputs(empty_in)
        summary = C.scan_cases_and_tasks(case_path, task_path)
        res = C.make_skeleton(summary, C.now_iso())
        C.save_json(os.path.join(empty_out, "result.json"), res)
        ok_empty = (res["case_id"] == "unknown" and res["status"] == "partial" and
                    isinstance(res["uncertainty"], list) and
                    os.path.exists(os.path.join(empty_out, "result.json")))
        check("空输入优雅降级", ok_empty, res["case_id"])

        # 2. 坏 JSON：load_json 返回错误，不抛异常
        bad_dir = os.path.join(root, "badjson")
        os.makedirs(bad_dir)
        with open(os.path.join(bad_dir, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{ this is not valid json !!")
        data, err = C.load_json(os.path.join(bad_dir, "case.json"))
        check("坏 JSON 不崩溃", data is None and err is not None, str(err)[:60])
        cp, tp, mats, warns = C.discover_inputs(bad_dir)
        s2 = C.scan_cases_and_tasks(cp, tp)
        check("坏 JSON 进入 errors", isinstance(s2.get("errors"), list) and
              len(s2["errors"]) >= 1, str(s2.get("errors"))[:60])

        # 3. 超大文件：跳过并记录
        big_dir = os.path.join(root, "bigfile")
        os.makedirs(big_dir)
        big_path = os.path.join(big_dir, "huge.dat")
        with open(big_path, "wb") as fh:
            fh.write(b"0" * (C.MAX_MATERIAL_BYTES + 1))
        _, _, mats3, warns3 = C.discover_inputs(big_dir)
        check("超大文件跳过", any("超大" in w or "过大" in w for w in warns3),
              "; ".join(warns3)[:80])

        # 4. 坏编码降级读取（统一为 gb18030 的非 UTF-8 文件，真实场景）
        enc_dir = os.path.join(root, "badenc")
        os.makedirs(enc_dir)
        enc_path = os.path.join(enc_dir, "task.md")
        with open(enc_path, "wb") as fh:
            fh.write("中文说明：XRD 样品 ZnO\n".encode("gb18030"))
        text, terr = C.safe_read_text(enc_path)
        check("坏编码降级读取", text is not None and "中文说明" in text,
              "err=%s" % terr)

        # 5. 合成 XRD 数据解析：正确识别 2θ 与强度列
        data_dir = os.path.join(root, "data")
        os.makedirs(data_dir)
        data_path = os.path.join(data_dir, "sample.txt")
        make_synthetic_data(data_path)
        series, headers, serr = C.parse_xy_series(data_path)
        ok_parse = (series is not None and serr is None and
                    10.0 <= series["xmin"] <= 11.0 and series["n_points"] >= 100)
        check("XRD 数据解析", ok_parse,
              "n=%s xmin=%.2f err=%s" % (series["n_points"] if series else 0,
                                         series["xmin"] if series else -1, serr))

        # 6. 峰检测与自查
        if series is not None:
            peaks = C.find_peaks(series["points"])
            check("峰位检测", len(peaks) >= 1,
                  "peaks=%s" % [p["2theta"] for p in peaks[:5]])
            meta = {"x_axis_label": "2θ (°)", "y_axis_label": "Intensity (a.u.)",
                    "reference_cards": [{"name": "ZnO", "pdf_no": "PDF#36-1451",
                                         "color": "#b30000",
                                         "peaks": [{"2theta": 31.77, "hkl": "(100)"},
                                                   {"2theta": 34.42, "hkl": "(002)"}]}]}
            report, issues = C.build_check_report({}, [series], meta, None)
            check("自查报告生成", isinstance(report.get("summary"), dict) and
                  report["summary"]["total"] >= 5,
                  str(report["summary"]))

        # 7. 渲染 + SVG 可解析 + 确定性重跑
        if series is not None:
            spec = C.build_figure_spec({}, [series], {
                "x_axis_label": "2θ (°)", "y_axis_label": "Intensity (a.u.)",
                "reference_cards": [{"name": "ZnO", "pdf_no": "PDF#36-1451",
                                     "color": "#b30000",
                                     "peaks": [{"2theta": 31.77, "hkl": "(100)"}]}]})
            svg1 = os.path.join(root, "out", "figure.svg")
            os.makedirs(os.path.dirname(svg1), exist_ok=True)
            C.render_svg(spec, svg1)
            ET.parse(svg1)
            svg2 = os.path.join(root, "out", "figure2.svg")
            C.render_svg(spec, svg2)
            same = open(svg1, encoding="utf-8").read() == \
                open(svg2, encoding="utf-8").read()
            check("SVG 可解析且确定性重跑", os.path.exists(svg1) and same,
                  C.svg_inventory(svg1).__str__()[:80])

        # 8. 契约校验：能识别缺失字段与产物缺失
        val_dir = os.path.join(root, "val")
        os.makedirs(val_dir, exist_ok=True)
        bad_res = {"case_id": "t", "status": "complete"}
        C.save_json(os.path.join(val_dir, "result.json"), bad_res)
        issues, warns = C.validate_result(os.path.join(val_dir, "result.json"), val_dir)
        check("契约校验识别缺失字段", len(issues) >= 4, "; ".join(issues)[:120])

        # 9. merge 全链路（用完整结果）
        if series is not None:
            res_full = C.make_skeleton({}, C.now_iso())
            C.save_json(os.path.join(val_dir, "result.json"), res_full)
            C.save_json(os.path.join(root, "check_report.json"),
                        C.build_check_report({}, [series], {
                            "x_axis_label": "2θ (°)", "y_axis_label": "Intensity (a.u.)",
                            "reference_cards": []}, None)[0])
            C.save_json(os.path.join(root, "figure_spec.json"), spec)
            merged = C.merge_result(os.path.join(val_dir, "result.json"),
                                    os.path.join(root, "check_report.json"),
                                    os.path.join(root, "figure_spec.json"), root)
            check("merge 状态更新", merged.get("status") in ("complete", "failed"),
                  merged.get("status"))

        print("\n总计 %d 项，失败 %d 项" % (8 + (1 if series else 0) +
              (1 if series else 0), len(FAILS)))
        return 1 if FAILS else 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
