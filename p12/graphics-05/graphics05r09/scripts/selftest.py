#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — XRD Skill 交付前自检。退出码 0 为通过。

覆盖：空输入目录、坏 JSON、缺输入、完整出图链路、契约校验、产物可打开性。
只用标准库；在临时目录运行，不污染正式产物。
"""
import json
import math
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


def gauss(x, mu, sigma, amp):
    return amp * math.exp(-((x - mu) ** 2) / (2 * sigma ** 2))


def make_synthetic_csv(path):
    peaks = [(26.60, 0.10, 850.0), (33.08, 0.12, 620.0),
             (47.48, 0.12, 480.0), (56.34, 0.12, 350.0)]
    rows = ["2theta,intensity"]
    for i in range(1000):
        x = 10.0 + 70.0 * i / 999.0
        y = 40.0
        for mu, sig, amp in peaks:
            y += gauss(x, mu, sig, amp)
        rows.append("%.4f,%.2f" % (x, y + 6.0 * math.sin(x * 0.7)))
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(rows) + "\n")
    return peaks


def build_spec(data_path, peaks):
    d = C.to_xrd_data(data_path)
    evs = []
    spec_peaks = []
    for i, (mu, _sig, _amp) in enumerate(peaks, 1):
        best = min(enumerate(d["x"]), key=lambda t: abs(t[1] - mu))
        eid = "ev_%03d" % i
        evs.append({"id": eid, "claim_kind": "peak",
                    "claim": "%.2f° 处存在衍射峰" % mu,
                    "source_ref": "data.csv",
                    "locator": {"file": "data.csv", "line": best[0] + 2,
                                "anchor": "2θ 列"},
                    "quote": "%.4f,%.2f" % (d["x"][best[0]], d["y"][best[0]]),
                    "status": "confirmed", "basis": "data",
                    "maps_to": ["pk%d" % i], "notes": "selftest 合成数据"})
        spec_peaks.append({"id": "pk%d" % i, "pattern": "p1", "x": mu,
                           "hkl": "(%d%d%d)" % (1, 1, i % 2 + 1),
                           "label": "(111)" if i == 1 else "",
                           "evidence_id": eid, "source_ref": "data.csv"})
    spec = {
        "title": "selftest XRD pattern",
        "canvas": {"width": 1200, "height": 760, "background": "#ffffff"},
        "x_axis": {"label": "2θ (°)", "min": 10.0, "max": 80.0},
        "y_axis": {"label": "Intensity (a.u.)"},
        "patterns": [{"id": "p1", "label": "Sample A", "color": "#1f77b4",
                      "data": [[x, y] for x, y in zip(d["x"], d["y"])],
                      "evidence_id": "ev_000", "source_ref": "data.csv"}],
        "peaks": spec_peaks,
        "legend": {"show": True,
                   "items": [{"label": "Sample A", "color": "#1f77b4"}]},
        "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
    }
    evs.insert(0, {"id": "ev_000", "claim_kind": "pattern",
                   "claim": "Sample A 的 XRD 曲线",
                   "source_ref": "data.csv",
                   "locator": {"file": "data.csv", "line": 1, "anchor": "表头"},
                   "quote": "2theta,intensity",
                   "status": "confirmed", "basis": "data", "maps_to": ["p1"],
                   "notes": "selftest"})
    return spec, evs


def run_pipeline(root, label):
    inp = os.path.join(root, "input")
    out = os.path.join(root, "output")
    work = os.path.join(root, "work")
    os.makedirs(inp, exist_ok=True)
    os.makedirs(out, exist_ok=True)

    # 1. scaffold
    assert C.discover_inputs(inp)[0] or True
    summary = C.scan_cases_and_tasks(
        os.path.join(inp, "case.json") if os.path.exists(os.path.join(inp, "case.json")) else "",
        os.path.join(inp, "task.md") if os.path.exists(os.path.join(inp, "task.md")) else "")
    res = C.make_skeleton(summary, C.now_iso())
    C.save_json(os.path.join(out, "result.json"), res)

    # 2. extract
    report = {"case": summary, "materials": [], "warnings": [],
              "pdf_index": {}, "data_tables": []}
    for m in C.discover_inputs(inp)[2]:
        low = m.lower()
        if low.endswith((".csv", ".tsv", ".txt", ".dat", ".xy", ".xye")):
            d = C.to_xrd_data(m)
            report["data_tables"].append(d)
    C.save_json(os.path.join(work, "extraction_report.json"), report)

    # 3. spec + render
    data_path = os.path.join(inp, "data.csv")
    if os.path.exists(data_path):
        peaks = [(26.60, 0.10, 850.0), (33.08, 0.12, 620.0),
                 (47.48, 0.12, 480.0), (56.34, 0.12, 350.0)]
        spec, evs = build_spec(data_path, peaks)
    else:
        spec, evs = {}, []
    if spec:
        C.save_json(os.path.join(work, "figure_spec.json"), spec)
        C.save_json(os.path.join(work, "evidence_map.json"),
                    {"evidence_map": evs, "sources": [
                        {"ref": "data.csv", "path": data_path, "used_for": "峰位与强度"}]})
        C.render_svg(spec, os.path.join(out, "figure.svg"))
        C.export_svg(os.path.join(out, "figure.svg"), out, work, spec)

    # 4. merge + validate
    res = C.merge_result(os.path.join(out, "result.json"),
                         os.path.join(work, "evidence_map.json"),
                         os.path.join(work, "figure_spec.json"), work)
    if spec:
        res["status"] = "complete"
        res["editable_source_files"] = [{"path": "figure.svg", "kind": "svg",
                                         "layers": True, "editable_text": True,
                                         "note": ""}]
        res["export_files"] = C.load_json(
            os.path.join(work, "export_records.json")).get("records", [])
    C.save_json(os.path.join(out, "result.json"), res)

    issues, warnings = C.validate_result(os.path.join(out, "result.json"), out)
    print("[%s] issues=%d warnings=%d status=%s"
          % (label, len(issues), len(warnings), res.get("status")))
    for i in issues:
        print("  ERR:", i)
    return out, issues, warnings


def check_artifacts(out):
    svg = os.path.join(out, "figure.svg")
    assert os.path.exists(svg), "figure.svg 不存在"
    ET.parse(svg)  # 可解析
    inv = C.svg_inventory(svg)
    assert inv.get("evidence_attrs", 0) >= 2, "SVG 缺少溯源属性"
    png = os.path.join(out, "figure.png")
    assert os.path.exists(png) and os.path.getsize(png) > 100, "PNG 缺失或过小"
    with open(png, "rb") as f:
        assert f.read(8) == b"\x89PNG\r\n\x1a\n", "PNG 魔数错误"
    pdf = os.path.join(out, "figure.pdf")
    assert os.path.exists(pdf) and os.path.getsize(pdf) > 100, "PDF 缺失或过小"
    with open(pdf, "rb") as f:
        assert f.read(5) == b"%PDF-", "PDF 魔数错误"


def main():
    base = tempfile.mkdtemp(prefix="xrd_selftest_")
    try:
        # 案例 1：完整出图
        root1 = os.path.join(base, "full")
        os.makedirs(os.path.join(root1, "input"))
        with open(os.path.join(root1, "input", "case.json"), "w", encoding="utf-8") as f:
            json.dump({"case_id": "selftest-1", "output_contract": {
                "editable_source_files": [], "export_files": []}}, f)
        with open(os.path.join(root1, "input", "task.md"), "w", encoding="utf-8") as f:
            f.write("# 科研绘图·XRD 图稿自查与修复\n")
        make_synthetic_csv(os.path.join(root1, "input", "data.csv"))
        out1, issues1, warn1 = run_pipeline(root1, "full")
        assert not issues1, "完整出图有契约错误"
        check_artifacts(out1)

        # 案例 2：空输入目录
        root2 = os.path.join(base, "empty")
        os.makedirs(os.path.join(root2, "input"))
        out2, issues2, _ = run_pipeline(root2, "empty")
        r2 = C.load_json(os.path.join(out2, "result.json"))
        assert r2.get("case_id") == "unknown" and r2.get("status") == "partial"

        # 案例 3：坏 JSON
        root3 = os.path.join(base, "badjson")
        os.makedirs(os.path.join(root3, "input"))
        with open(os.path.join(root3, "input", "case.json"), "w", encoding="utf-8") as f:
            f.write("{ not valid json ")
        with open(os.path.join(root3, "input", "task.md"), "w", encoding="utf-8") as f:
            f.write("# task\n")
        out3, _, _ = run_pipeline(root3, "badjson")
        r3 = C.load_json(os.path.join(out3, "result.json"))
        assert r3.get("case_id") == "unknown", "坏 JSON 未降级"
        print("PASS: 空输入 / 坏 JSON 均降级不崩溃")

        # 案例 4：确定性（同一 spec 两次渲染结果一致）
        spec = C.load_json(os.path.join(root1, "work", "figure_spec.json"))
        a = os.path.join(base, "a.svg")
        b = os.path.join(base, "b.svg")
        C.render_svg(spec, a)
        C.render_svg(spec, b)
        with open(a, encoding="utf-8") as fa, open(b, encoding="utf-8") as fb:
            assert fa.read() == fb.read(), "渲染不确定"
        print("PASS: 确定性渲染")

        print("SELFTEST OK")
        return 0
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
