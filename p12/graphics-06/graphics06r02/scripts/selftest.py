#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：合成案例端到端走一遍管线，退出码 0 为通过。

覆盖：scaffold / extract / render / merge / validate，以及空目录、坏 JSON 降级。
不依赖第三方库；export 依赖外部光栅化工具，自检允许其诚实降级为 failed。
用法：
  python -B scripts/selftest.py
"""
import json
import os
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core as C  # noqa: E402


def _run(msgs, label, ok, detail=""):
    msgs.append(("[PASS] " if ok else "[FAIL] ") + label + ((" — " + detail) if detail else ""))
    return ok


def main():
    msgs = []
    all_ok = True
    with tempfile.TemporaryDirectory() as td:
        inp = os.path.join(td, "input")
        out = os.path.join(td, "output")
        work = os.path.join(td, "work")
        os.makedirs(inp)

        # 1) 空目录降级
        case_p, task_p, mats, warns = C.discover_inputs(inp)
        summary = C.scan_cases_and_tasks(case_p, task_p)
        res = C.make_skeleton(summary, C.now_iso())
        all_ok &= _run(msgs, "空目录仍产出合法骨架", res.get("status") == "partial" and res.get("case_id") == "unknown")

        # 2) 坏 JSON 降级
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ not json")
        obj, err = C.load_json_safe(os.path.join(inp, "case.json"))
        all_ok &= _run(msgs, "坏 JSON 不崩溃且返回错误", obj is None and err is not None)

        # 3) 合成案例端到端
        C.save_json(os.path.join(inp, "case.json"),
                    {"case_id": "case-test-001",
                     "output_contract": {"editable_source_files": [], "export_files": [],
                                         "provenance": [], "status": "", "sources": [],
                                         "uncertainty": [], "change_log": []}})
        with open(os.path.join(inp, "cycle.csv"), "w", encoding="utf-8") as f:
            f.write(C.SAMPLE_CYCLE_CSV)
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write("# 电池循环性能作图\n")

        summary = C.scan_cases_and_tasks(os.path.join(inp, "case.json"), os.path.join(inp, "task.md"))
        all_ok &= _run(msgs, "case_id 读取", summary["case_id"] == "case-test-001")
        all_ok &= _run(msgs, "output_contract 键被保留",
                       all(k in C.make_skeleton(summary, C.now_iso()) for k in summary["output_contract"]))

        _cp, _tp, mats, _warns = C.discover_inputs(inp)
        report = C.extraction_report(inp, mats, summary)
        all_ok &= _run(msgs, "发现材料", len(report["materials"]) == 1, "n=%d" % len(report["materials"]))
        m = report["materials"][0]
        roles, _rnotes = C.detect_column_roles(m["headers"], m["preview_rows"])
        all_ok &= _run(msgs, "列语义识别(cycle/capacity/ce)",
                       "cycle" in roles and "capacity" in roles and "ce" in roles,
                       str(sorted(roles)))

        headers, rows, _note = C.load_table(m["path"])
        spec = C.build_draft_spec("case-test-001", headers, rows, roles, m["units"], m["plot_type_guess"], m["path"])
        spec["series"] = []
        for role, label, axis in (("capacity", "Discharge capacity", "left"), ("ce", "CE", "right")):
            idx = roles[role][0]
            vals = C.numeric_column(rows, idx)
            spec["series"].append({"id": role, "label": label, "axis": axis,
                                   "x": list(range(1, len(vals) + 1)), "y": vals,
                                   "marker": "o", "line": "solid", "color": None,
                                   "source": {"file": "cycle.csv", "columns": {"x": "Cycle", "y": headers[idx]}}})
        os.makedirs(out, exist_ok=True)
        svg = os.path.join(out, "figure.svg")
        with open(svg, "w", encoding="utf-8") as f:
            f.write(C.render_line_plot(spec))
        try:
            ET.parse(svg)
            all_ok &= _run(msgs, "SVG 可解析", True)
        except Exception as e:  # noqa: BLE001
            all_ok &= _run(msgs, "SVG 可解析", False, str(e))
        inv = C.svg_inventory(svg)
        all_ok &= _run(msgs, "SVG 含文本与溯源属性", inv.get("texts", 0) > 0 and inv.get("traced_elements", 0) >= 1,
                       json.dumps(inv, ensure_ascii=False))

        C.save_json(os.path.join(out, "result.json"), C.make_skeleton(summary, C.now_iso()))
        C.save_json(os.path.join(work, "plot_spec.json"), spec)
        C.save_json(os.path.join(work, "extraction_report.json"), report)
        merged = C.merge_result(os.path.join(out, "result.json"), os.path.join(work, "plot_spec.json"), work)
        all_ok &= _run(msgs, "evidence_map 非空", len(merged.get("evidence_map", [])) > 0)
        all_ok &= _run(msgs, "provenance 非空", len(merged.get("provenance", [])) > 0)
        errs, warns = C.validate_result(os.path.join(out, "result.json"), out)
        all_ok &= _run(msgs, "validate 通过", not errs, "; ".join(errs))

        # 4) 可编辑 SVG：文本用 <text> 而非路径
        svg_text = open(svg, encoding="utf-8").read()
        all_ok &= _run(msgs, "SVG 文本为可编辑 <text>", "<text " in svg_text)

    print("\n".join(msgs))
    print("RESULT: %s" % ("PASS" if all_ok else "FAIL"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
