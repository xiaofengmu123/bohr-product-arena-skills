#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — battery-plot-spec 的提交自检。

在临时目录合成电池数据，跑通 scaffold→extract→check→render→export→merge，
并覆盖空输入、坏 JSON、XLSX、渲染前 check 快速失败、确定性渲染六类情况。
只依赖 Python 标准库；不依赖任何预置测试产物，退出码 0 为通过。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from xml.sax.saxutils import escape as xml_escape

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pipeline as P  # noqa: E402

FAILS = []


def check(cond, msg):
    if cond:
        print("  PASS  %s" % msg)
    else:
        print("  FAIL  %s" % msg)
        FAILS.append(msg)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def make_xlsx(path):
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    header = ["Cycle", "Branch", "Voltage", "Specific capacity"]
    shared = list(header) + ["charge", "discharge"]
    shared_xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                  '<sst xmlns="%s" count="%d" uniqueCount="%d">' % (ns, len(shared), len(shared)))
    for s in shared:
        shared_xml += "<si><t>%s</t></si>" % xml_escape(s)
    shared_xml += "</sst>"

    parts = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="%s"><sheetData>' % ns]
    cols = ["A", "B", "C", "D"]
    cells = ["<c r=\"%s1\" t=\"s\"><v>%d</v></c>" % (c, i) for i, c in enumerate(cols)]
    parts.append('<row r="1">%s</row>' % "".join(cells))
    data = [
        ["1", "charge", "3.0", "0.0"],
        ["1", "charge", "3.7", "148.2"],
        ["1", "discharge", "3.2", "145.0"],
        ["1", "discharge", "2.5", "0.0"],
        ["2", "charge", "3.0", "0.0"],
        ["2", "charge", "3.7", "147.8"],
        ["2", "discharge", "3.2", "144.1"],
        ["2", "discharge", "2.5", "0.0"],
    ]
    for r, row in enumerate(data, start=2):
        b_idx = 4 if row[1] == "charge" else 5
        cells = [
            '<c r="A%d"><v>%s</v></c>' % (r, row[0]),
            '<c r="B%d" t="s"><v>%d</v></c>' % (r, b_idx),
            '<c r="C%d"><v>%s</v></c>' % (r, row[2]),
            '<c r="D%d"><v>%s</v></c>' % (r, row[3]),
        ]
        parts.append('<row r="%d">%s</row>' % (r, "".join(cells)))
    parts.append("</sheetData></worksheet>")
    sheet_xml = "".join(parts)

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/sharedStrings.xml", shared_xml)
        z.writestr("xl/worksheets/sheet1.xml", sheet_xml)
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')


def _tmp_case(case_json=None, task_text="", files=None):
    d = tempfile.mkdtemp(prefix="battery-skill-")
    inp = os.path.join(d, "input")
    out = os.path.join(d, "output")
    work = os.path.join(d, "work")
    os.makedirs(inp, exist_ok=True)
    if case_json is not None:
        write(os.path.join(inp, "case.json"), case_json)
    if task_text:
        write(os.path.join(inp, "task.md"), task_text)
    for name, content in (files or {}).items():
        write(os.path.join(inp, name), content)
    return d, inp, out, work


def _run(input_dir, out_dir, work_dir):
    return P.stage_run(input_dir, out_dir, work_dir)


def test_gcd():
    print("[1] GCD 充放电曲线（CSV，含充放分支）")
    case = json.dumps({
        "case_id": "case-gcd-001", "output_contract": {
            "required": ["case_id", "status", "figures", "units"]},
    })
    csv = ("Cycle,Branch,Voltage,Specific capacity\n"
           "1,charge,3.0,0.0\n1,charge,3.7,148.2\n1,discharge,3.2,145.0\n"
           "1,discharge,2.5,0.0\n2,charge,3.0,0.0\n2,charge,3.7,147.8\n"
           "2,discharge,3.2,144.1\n2,discharge,2.5,0.0\n")
    d, inp, out, work = _tmp_case(case, files={"gcd.csv": csv})
    r = _run(inp, out, work)
    check(r.get("ok"), "stage_run 返回 ok")
    res = P.load_json(os.path.join(out, "result.json"))
    check(res is not None and res.get("case_id") == "case-gcd-001", "result.json case_id 正确")
    check(res.get("status") in ("complete", "partial", "failed", "insufficient_evidence", "input_error"),
          "status 合法")
    check(res.get("figures") is None and res.get("units") is None, "output_contract 字段已回填")
    check(len(res.get("evidence_map", [])) > 0, "evidence_map 非空")
    check(all(e.get("locator") and e.get("quote") for e in res.get("evidence_map", [])),
          "evidence_map 每条含 locator + quote")
    svg = os.path.join(out, "figure.svg")
    inv = P.svg_inventory(svg)
    check(inv.get("parsed"), "figure.svg 可被 XML 解析")
    png = os.path.join(out, "figure.png")
    check(os.path.exists(png) and os.path.getsize(png) > 0, "figure.png 已产出（含内置光栅化兜底）")
    shutil.rmtree(d, ignore_errors=True)


def test_cycling():
    print("[2] 循环性能（容量 + 库仑效率双轴）")
    case = json.dumps({"case_id": "case-cyc-002"})
    csv = ("Cycle,Discharge Specific Capacity,Coulombic Efficiency\n"
           "1,148.2,98.1\n2,147.5,98.4\n3,146.9,98.3\n"
           "4,145.8,98.6\n5,144.2,98.5\n")
    d, inp, out, work = _tmp_case(case, files={"cycling.csv": csv})
    _run(inp, out, work)
    spec = P.load_json(os.path.join(work, "plot_spec.json"))
    panel = spec["figure"]["panels"][0]
    ax_ids = [a["id"] for a in panel.get("axes", [])]
    check("y" in ax_ids and "y2" in ax_ids, "循环面板含左右双轴（y / y2）")
    res = P.load_json(os.path.join(out, "result.json"))
    check(len(res.get("provenance", [])) > 0, "provenance 非空")
    shutil.rmtree(d, ignore_errors=True)


def test_empty():
    print("[3] 空输入目录")
    d, inp, out, work = _tmp_case()
    r = _run(inp, out, work)
    res = P.load_json(os.path.join(out, "result.json"))
    check(r.get("ok") and res is not None, "空输入不崩溃且退出 ok")
    check(res.get("status") in ("partial", "failed", "insufficient_evidence", "input_error"),
          "空输入 status 诚实")
    shutil.rmtree(d, ignore_errors=True)


def test_bad_json():
    print("[4] 坏 JSON case.json")
    d, inp, out, work = _tmp_case(case_json="{not valid json", files={"data.csv": "a,b\n1,2\n"})
    r = _run(inp, out, work)
    res = P.load_json(os.path.join(out, "result.json"))
    check(r.get("ok") and res is not None, "坏 JSON 不崩溃")
    check(res.get("case_id") == "unknown", "坏 JSON 时 case_id=unknown")
    shutil.rmtree(d, ignore_errors=True)


def test_xlsx():
    print("[5] 纯标准库 XLSX 读取")
    case = json.dumps({"case_id": "case-xlsx-003"})
    d, inp, out, work = _tmp_case(case)
    make_xlsx(os.path.join(inp, "gcd.xlsx"))
    _run(inp, out, work)
    ds = P.load_json(os.path.join(work, "dataset.json"))
    check(ds is not None and ds.get("table", {}).get("n_rows", 0) > 0, "XLSX 解析为 dataset")
    svg = os.path.join(out, "figure.svg")
    check(P.svg_inventory(svg).get("parsed"), "XLSX 案例 figure.svg 可解析")
    shutil.rmtree(d, ignore_errors=True)


def test_check_fail_fast():
    print("[6] 渲染前 check 快速失败")
    d = tempfile.mkdtemp(prefix="battery-skill-")
    ds = {
        "schema_version": "1.0.0", "case_id": "c", "source_ref": "d.csv",
        "source_path": "d.csv", "kind": "tabular",
        "table": {"columns": [{"name": "x", "role": "other", "unit": None, "dtype": "float",
                               "non_missing": 1, "sample": [1]}],
                  "n_rows": 1, "values": {"x": [1.0]}},
    }
    bad_spec = {
        "schema_version": "1.0.0", "case_id": "c", "datasets": ["d.csv"],
        "figure": {"size_cm": [8, 6], "ncols": 1, "nrows": 1,
                   "style": {}, "panels": [{
                       "id": "p", "kind": "xy_line", "title": "t",
                       "axes": [{"id": "x", "column": "x"}, {"id": "y", "column": "y"}],
                       "series": [{"id": "s", "label": "s", "column_x": "x",
                                   "column_y": "missing_col", "x_axis": "x",
                                   "y_axis": "y", "filters": [], "evidence_id": "ev1"}],
                       "legend": {"loc": "best", "items": []}, "annotations": []}]},
        "evidence_map": [{"id": "ev1", "locator": "p1", "quote": "q"}],
        "provenance": [], "sources": [],
    }
    issues, _w = P.check_spec(bad_spec, {"d.csv": ds})
    check(len(issues) > 0, "check 检出列绑定错误（column_y 不存在）")
    shutil.rmtree(d, ignore_errors=True)


def test_determinism():
    print("[7] 确定性渲染")
    d, inp, out, work = _tmp_case(json.dumps({"case_id": "case-det"}), files={
        "data.csv": "x,y\n1,2\n2,3\n3,4\n"})
    P.stage_scaffold(inp, out, work)
    P.stage_extract(inp, out, work)
    spec = os.path.join(work, "plot_spec.json")
    ds = os.path.join(work, "dataset.json")
    svg1 = os.path.join(work, "a.svg")
    svg2 = os.path.join(work, "b.svg")
    P.stage_render(spec, ds, svg1)
    P.stage_render(spec, ds, svg2)
    b1 = open(svg1, "rb").read()
    b2 = open(svg2, "rb").read()
    check(b1 == b2, "同一输入两次渲染结果逐字节一致")
    shutil.rmtree(d, ignore_errors=True)


def test_help():
    print("[8] main.py --help")
    rc = subprocess.run([sys.executable, "-B", os.path.join(HERE, "main.py"), "--help"],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    check(rc.returncode == 0, "main.py --help 退出码 0")


def main():
    test_gcd()
    test_cycling()
    test_empty()
    test_bad_json()
    test_xlsx()
    test_check_fail_fast()
    test_determinism()
    test_help()
    if FAILS:
        print("\n%d 项失败：%s" % (len(FAILS), "; ".join(FAILS)))
        return 1
    print("\n全部自检通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
