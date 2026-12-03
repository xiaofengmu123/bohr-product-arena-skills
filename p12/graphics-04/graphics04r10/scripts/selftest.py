#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 提交前自检：在临时目录跑一遍最小端到端冒烟。

覆盖：契约归一化 → 骨架落盘 → data-eid 注入与文字抽取 → lint（含 quote 逐字
命中 / 保护符号校验）→ build → 导出 → verify → finalize。退出码 0 为通过，1 为
失败；只依赖标准库，不写正式产物，不伪造评测分数。
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core_impl as C  # noqa: E402

SAMPLE_SVG = """<?xml version="1.0" encoding="utf-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="400" height="220" viewBox="0 0 400 220">
  <g id="frame"><rect x="0" y="0" width="400" height="220" fill="#fff"/></g>
  <g id="labels">
    <text id="t1" x="20" y="30" font-size="14" fill="#000">温度 (C)</text>
    <text id="t2" x="20" y="60" font-size="12" fill="#000">CO2 浓度</text>
    <text id="t3" x="20" y="90" font-size="12" fill="#000">PD-L1</text>
  </g>
</svg>
"""

SAMPLE_CASE = {
    "case_id": "case-selftest",
    "output_contract": {
        "case_id": "string",
        "status": "string",
        "editable_source": "object",
        "export_artifact": "object",
        "content_map": "array",
        "compliance_checks": "array",
        "exceptions": "array",
    },
}


def _fail(msg):
    print("FAIL:", msg)
    sys.exit(1)


def main():
    tmp = tempfile.mkdtemp(prefix="skill-selftest-")
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    os.makedirs(inp)
    os.makedirs(out)
    os.makedirs(work)

    # 1) 契约归一化
    fields, meta, kind = C.normalize_contract(SAMPLE_CASE["output_contract"])
    assert kind == "dict", "契约来源识别失败"
    assert "editable_source" in fields and "content_map" in fields, "list-7 契约字段抽取失败"
    assert meta["content_map"]["default"] == [], "content_map 默认应为数组"
    assert meta["editable_source"]["default"] == {}, "editable_source 默认应为对象"

    # 2) 骨架落盘
    res = C.make_skeleton("case-selftest", fields, meta, C.now_iso())
    assert res["status"] == "partial", "骨架 status 错误"
    assert res["case_id"] == "case-selftest", "骨架 case_id 错误"
    assert res["change_log"], "骨架 change_log 缺失"
    for f in fields:
        assert f in res, "契约字段缺失: %s" % f

    # 3) data-eid 注入 + 文字抽取
    svg_path = os.path.join(inp, "figure.svg")
    with open(svg_path, "w", encoding="utf-8") as fh:
        fh.write(SAMPLE_SVG)
    root, items, info = C.instrument_svg(svg_path)
    assert info.get("count") == 3, "抽取文字数量错误: %r" % info
    assert all(i["eid"] for i in items), "data-eid 注入失败"
    by_text = {i["original_text"]: i for i in items}
    assert "CO2 浓度" in by_text, "文字内容错误"

    # 4) lint：quote 必须逐字命中源文字，保护符号不得被译改
    model = C.make_model_template(items, "figure.svg", "svg", True)
    edits = {e["original_text"]: e for e in model["edits"]}
    edits["温度 (C)"].update({
        "issue_kind": "unit", "corrected_text": "温度 (°C)",
        "translation": {"lang": "en", "text": "Temperature (°C)",
                        "term_kind": "unit", "protected": False},
    })
    edits["CO2 浓度"].update({
        "issue_kind": "subscript", "corrected_text": "CO₂ 浓度",
        "segments": [{"text": "CO", "style": "normal"},
                     {"text": "2", "style": "sub"},
                     {"text": " 浓度", "style": "normal"}],
        "translation": {"lang": "en", "text": "CO₂ concentration",
                        "term_kind": "standard_term", "protected": False},
    })
    edits["PD-L1"].update({
        "issue_kind": "none",
        "translation": {"lang": "en", "text": "PD-L1",
                        "term_kind": "protected_symbol", "protected": True},
    })
    errors, warnings = C.validate_model(model, items)
    assert not errors, "lint 报错: %r" % errors

    # 引入一条 quote 伪造，lint 必须拦截
    bad = json.loads(json.dumps(model))
    bad["edits"][0]["evidence"]["quote"] = "温度 (°C)"
    bad_errors, _ = C.validate_model(bad, items)
    assert bad_errors, "lint 未拦截伪造 quote"

    # 5) build
    out_svg = os.path.join(out, "figure.svg")
    applied, missing, inv = C.apply_model(svg_path, model, out_svg)
    assert not missing, "build 有未命中: %r" % missing
    assert len(applied) == 3, "build 应用数量错误"
    assert inv.get("text_count") == 3, "build 后文字数量错误"
    with open(out_svg, encoding="utf-8") as fh:
        text = fh.read()
    assert "Temperature (°C)" in text, "双语英文未写入"
    assert "baseline-shift" in text, "下标未写入"
    assert "data-eid" in text, "data-eid 未保留"
    # 修正后不得残留「原文直接文本节点 + 修正 tspan」的双重文字
    import xml.etree.ElementTree as ET
    out_root = ET.parse(out_svg).getroot()
    t1 = [e for e in out_root.iter() if e.get("data-eid") == "e0001"][0]
    assert not (t1.text or "").strip(), "原文直接文本节点未清除，双重文字残留"

    # 6) 导出 + finalize + verify
    recs = C.export_artifacts(out_svg, out, work)
    C.save_json(os.path.join(work, "export_records.json"),
                {"svg": out_svg, "records": recs, "time": C.now_iso()})
    C.save_json(os.path.join(work, "extraction_report.json"),
                {"materials": [{"path": svg_path, "rel": "figure.svg", "bytes": 0}]})
    result_path = os.path.join(out, "result.json")
    C.save_json(result_path, res)
    C.finalize_result(result_path, os.path.join(work, "text_model.json"), work, "figure.svg")
    # finalize 需要 model 文件
    C.save_json(os.path.join(work, "text_model.json"), model)
    res2 = C.finalize_result(result_path, os.path.join(work, "text_model.json"), work, "figure.svg")
    assert res2["case_id"] == "case-selftest", "finalize 丢失 case_id"
    assert res2.get("editable_source", {}).get("path") == "figure.svg", "editable_source 错误"
    assert res2.get("content_map"), "content_map 为空"
    assert res2.get("evidence_map"), "evidence_map 为空"
    assert res2.get("compliance_checks"), "compliance_checks 为空"
    issues, warnings = C.validate_result(result_path, out)
    # 导出可能因无渲染器失败，但不应触发致命错误（诚实降级）
    fatal = [i for i in issues if "导出件缺失" in i or "签名非法" in i]
    print("validate issues:", issues)
    print("validate warnings:", warnings)
    print("export records:", json.dumps(recs, ensure_ascii=False))
    assert not fatal, "导出降级不应成为致命错误: %r" % fatal
    assert res2["status"] in ("complete", "partial"), "终态 status 异常"
    print("OK — selftest 通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
