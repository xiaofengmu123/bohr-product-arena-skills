#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — curve-digitizer 交付前自检（仅标准库，退出码 0 为通过）。

覆盖：CLI 可加载、空输入降级、坏 JSON 降级、图像元数据解析、模型校验、
SVG 确定性渲染、导出缺渲染器降级、合并收尾、契约校验。
所有检查在临时目录内完成，不污染 /input 或 /app/output。
"""

import base64
import json
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402
import main as M  # noqa: E402

# 1x1 透明 PNG（合法字节串，仅用于图像元数据解析自检）
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")

_failures = []


def check(name, condition, detail=""):
    if condition:
        print("PASS  %s%s" % (name, (" - " + detail) if detail else ""))
    else:
        _failures.append(name)
        print("FAIL  %s%s" % (name, (" - " + detail) if detail else ""))


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def main():
    tmp = tempfile.mkdtemp(prefix="cd-selftest-")
    try:
        # 1) CLI 无子命令应打印帮助并返回 0
        check("cli-loads", M.main([]) == 0, "no-subcommand prints help")

        # 2) 空输入目录
        empty_in = os.path.join(tmp, "empty-in")
        empty_out = os.path.join(tmp, "empty-out")
        os.makedirs(empty_in)
        rc = M.main(["scaffold", "--input", empty_in, "--out", empty_out, "--work", os.path.join(tmp, "empty-work")])
        r = json.load(open(os.path.join(empty_out, "result.json"), encoding="utf-8"))
        check("empty-input-exit0", rc == 0, "exit code 0")
        check("empty-input-status", r["status"] == "insufficient_evidence", r["status"])

        # 3) 坏 JSON
        bad_in = os.path.join(tmp, "bad-in")
        bad_out = os.path.join(tmp, "bad-out")
        os.makedirs(bad_in)
        write(os.path.join(bad_in, "case.json"), "{ this is not json")
        rc = M.main(["scaffold", "--input", bad_in, "--out", bad_out, "--work", os.path.join(tmp, "bad-work")])
        r = json.load(open(os.path.join(bad_out, "result.json"), encoding="utf-8"))
        check("bad-json-exit0", rc == 0, "exit code 0")
        check("bad-json-error-recorded", bool(r.get("errors")), "errors non-empty")

        # 4) 完整链路
        full_in = os.path.join(tmp, "full-in")
        full_out = os.path.join(tmp, "full-out")
        full_work = os.path.join(tmp, "full-work")
        os.makedirs(full_in)
        with open(os.path.join(full_in, "figure.png"), "wb") as fh:
            fh.write(PNG_1X1)
        write(os.path.join(full_in, "case.json"), json.dumps({
            "case_id": "demo-case",
            "title": "demo",
            "output_contract": {"case_id": None, "files": None},
        }))
        write(os.path.join(full_in, "task.md"), "# demo task\n")

        rc = M.main(["scaffold", "--input", full_in, "--out", full_out, "--work", full_work])
        check("scaffold-ok", rc == 0, "scaffold exit 0")
        rc = M.main(["extract", "--input", full_in, "--out", full_out, "--work", full_work])
        check("extract-ok", rc == 0, "extract exit 0")
        report = json.load(open(os.path.join(full_work, "extraction_report.json"), encoding="utf-8"))
        meta = (report.get("image_meta") or [{}])[0]
        check("png-meta", meta.get("width_px") == 1 and meta.get("height_px") == 1,
              "%sx%s" % (meta.get("width_px"), meta.get("height_px")))

        # 构造一个最小可复现的 figure_model.json（含每轴 2 锚点 + 1 条曲线 3 点）
        model_path = os.path.join(full_work, "figure_model.json")
        model = {
            "schema_version": C.SCHEMA_VERSION, "case_id": "demo-case",
            "source": {"image": "figure.png"}, "canvas": {"width_px": 400, "height_px": 300},
            "axes": {
                "x": {"label": "time", "unit": "s", "scale": "linear",
                      "calibration": [
                          {"data": 0.0, "pixel": [50, 250], "evidence_id": "ev_x_0"},
                          {"data": 10.0, "pixel": [350, 250], "evidence_id": "ev_x_1"}]},
                "y": {"label": "signal", "unit": "a.u.", "scale": "linear",
                      "calibration": [
                          {"data": 0.0, "pixel": [50, 250], "evidence_id": "ev_y_0"},
                          {"data": 1.0, "pixel": [50, 50], "evidence_id": "ev_y_1"}]},
            },
            "curves": [{
                "id": "c1", "label": "curve A", "source_ref": "figure.png",
                "points": [
                    {"id": "c1-pt0", "pixel": [50, 250], "data": {"x": 0.0, "y": 0.0}, "evidence_id": "ev_c1_0", "source_ref": "figure.png"},
                    {"id": "c1-pt1", "pixel": [200, 150], "data": {"x": 5.0, "y": 0.5}, "evidence_id": "ev_c1_1", "source_ref": "figure.png"},
                    {"id": "c1-pt2", "pixel": [350, 50], "data": {"x": 10.0, "y": 1.0}, "evidence_id": "ev_c1_2", "source_ref": "figure.png"},
                ],
            }],
            "legend": [{"curve_id": "c1", "label": "curve A", "evidence_id": "ev_legend_1"}],
            "uncertainty": [],
        }
        C.save_json(model_path, model)

        m_issues, _ = C.validate_model(model)
        check("model-valid", not m_issues, str(m_issues[:3]))

        svg_path = os.path.join(full_out, "figure.svg")
        rc = M.main(["render", "--input", full_in, "--out", full_out, "--work", full_work,
                     "--model", model_path, "--svg", svg_path])
        check("render-ok", rc == 0, "render exit 0")
        inv = C.svg_inventory(svg_path)
        check("svg-valid-xml", inv["valid_xml"], "XML 可解析")
        check("svg-curves", inv["curves"] == 1, "1 polyline")

        # 确定性：同一模型渲染两次应逐字节一致
        first = open(svg_path, encoding="utf-8").read()
        C.render_svg(model, svg_path)
        second = open(svg_path, encoding="utf-8").read()
        check("svg-deterministic", first == second, "重复渲染逐字节一致")

        # 导出：本机可能没有渲染器，必须优雅记录 failed 而非崩溃
        rc = M.main(["export", "--input", full_in, "--out", full_out, "--work", full_work,
                     "--svg", svg_path])
        records = json.load(open(os.path.join(full_work, "export_records.json"), encoding="utf-8"))
        check("export-graceful", rc == 0 and isinstance(records.get("records"), list),
              "%d records" % len(records.get("records", [])))

        write(os.path.join(full_work, "evidence_map.json"), json.dumps({"entries": [
            {"id": "ev_c1_0", "claim_kind": "point", "claim": "曲线在 (0,0) 处读值",
             "source_ref": "figure.png", "locator": {"pixel": [50, 250]},
             "quote": "图中该处曲线读值 x=0,y=0", "status": "confirmed",
             "basis": "image", "maps_to": ["c1-pt0"]},
        ]}))
        rc = M.main(["merge", "--input", full_in, "--out", full_out, "--work", full_work,
                     "--result", os.path.join(full_out, "result.json"),
                     "--model", model_path, "--plan", os.path.join(full_work, "plan.json"),
                     "--evidence", os.path.join(full_work, "evidence_map.json")])
        check("merge-ok", rc == 0, "merge exit 0")
        result = json.load(open(os.path.join(full_out, "result.json"), encoding="utf-8"))
        check("contract-preserved", result.get("case_id") == "demo-case" and "files" in result,
              "output_contract 键保留")
        check("data-files", os.path.exists(os.path.join(full_out, "curves.csv"))
              and os.path.exists(os.path.join(full_out, "curves.json")), "CSV/JSON 已写")
        check("evidence-locator-quote", all(e.get("locator") and "quote" in e
              for e in result.get("evidence_map", [])), "证据含 locator + quote")

        issues, warnings = C.validate_result(os.path.join(full_out, "result.json"),
                                             model_path, full_out)
        check("validate-clean", not issues, str(issues[:3]))
        check("status-honest", result.get("status") in C.RESULT_STATUS, result.get("status"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if _failures:
        print("\n%d check(s) failed: %s" % (len(_failures), ", ".join(_failures)))
        return 1
    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
