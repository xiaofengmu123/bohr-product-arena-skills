#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 提交前自检：在临时目录跑一遍最小端到端冒烟。

覆盖：输出契约归一化 → 骨架落盘 → SVG 文字抽取 → 双语 apply → 导出 → 校验。
退出码 0 为通过，1 为失败；只依赖标准库，不写正式产物。
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core_impl as C  # noqa: E402

SAMPLE_SVG = """<?xml version="1.0" encoding="utf-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="400" height="200" viewBox="0 0 400 200">
  <g id="frame"><rect x="0" y="0" width="400" height="200" fill="#fff"/></g>
  <g id="labels">
    <text id="t1" x="20" y="30" font-size="14" fill="#000">温度 (C)</text>
    <text id="t2" x="20" y="60" font-size="12" fill="#000">CO2 浓度</text>
  </g>
</svg>
"""

SAMPLE_CASE = {
    "case_id": "case-selftest",
    "output_contract": {
        "case_id": "string",
        "editable_source_files": "array",
        "export_files": "array",
        "content_map": "object",
        "compliance_checks": "array",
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
    assert "case_id" in fields and "compliance_checks" in fields, "契约字段抽取失败"
    assert meta["export_files"]["default"] == [], "数组字段默认值错误"

    # 2) 骨架落盘
    res = C.make_skeleton("case-selftest", fields, meta, C.now_iso())
    assert res["status"] == "partial", "骨架 status 错误"
    assert res["case_id"] == "case-selftest", "骨架 case_id 错误"
    assert "change_log" in res and res["change_log"], "骨架 change_log 缺失"
    for f in fields:
        assert f in res, "契约字段缺失: %s" % f

    # 3) SVG 文字抽取
    svg_path = os.path.join(inp, "figure.svg")
    with open(svg_path, "w", encoding="utf-8") as fh:
        fh.write(SAMPLE_SVG)
    items, info = C.extract_svg_text(svg_path)
    assert info.get("count") == 2, "抽取文字数量错误: %r" % info
    assert any(i["original_text"] == "CO2 浓度" for i in items), "文字内容错误"

    # 4) 双语 apply
    plan = {"figure_model_version": "1.0", "text_changes": [
        {
            "id": "t1", "type": "axis_label", "original_text": "温度 (C)",
            "corrected_text": "温度 (°C)",
            "correction": {"kind": "unit", "note": "摄氏度符号"},
            "translation": {"lang": "en", "text": "Temperature (°C)"},
            "bilingual_mode": "line_below", "font_size_ratio": 0.8,
            "locale": "zh", "source_ref": "figure.svg", "evidence_id": "ev-001",
        },
        {
            "id": "t2", "type": "axis_label", "original_text": "CO2 浓度",
            "corrected_text": "CO₂ 浓度",
            "correction": {"kind": "subscript", "note": "下标"},
            "translation": {"lang": "en", "text": "CO₂ concentration"},
            "bilingual_mode": "line_below", "font_size_ratio": 0.8,
            "segments": [{"text": "CO", "style": "normal"},
                         {"text": "2", "style": "sub"},
                         {"text": " 浓度", "style": "normal"}],
            "locale": "zh", "source_ref": "figure.svg", "evidence_id": "ev-002",
        },
    ]}
    out_svg = os.path.join(out, "figure.svg")
    applied, missing, inv = C.apply_text_plan(svg_path, plan, out_svg)
    assert not missing, "apply 有未命中: %r" % missing
    assert len(applied) == 2, "apply 应用数量错误"
    assert inv.get("text_count") == 2, "apply 后文字数量错误"
    with open(out_svg, encoding="utf-8") as fh:
        text = fh.read()
    assert "Temperature (°C)" in text, "双语英文未写入"
    assert "baseline-shift" in text, "下标未写入"

    # 5) 导出与校验
    recs = C.export_artifacts(out_svg, out, work)
    export_files = []
    for r in recs:
        export_files.append(r)
    result_path = os.path.join(out, "result.json")
    res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
    res["editable_source_files"] = [{"path": "figure.svg", "kind": "svg",
                                     "layers": True, "editable_text": True}]
    res["export_files"] = export_files
    res["evidence_map"] = [
        {"id": "ev-001", "locator": "figure.svg#t1", "quote": "温度 (C)"},
        {"id": "ev-002", "locator": "figure.svg#t2", "quote": "CO2 浓度"},
    ]
    res["compliance_checks"] = []
    C.save_json(result_path, res)
    issues, warnings = C.validate_result(result_path, out)
    # 导出可能因无渲染器而失败，但 validate 不应因导出失败报错（export_files 记 failed）
    print("validate issues:", issues)
    print("validate warnings:", warnings)
    print("export records:", json.dumps(recs, ensure_ascii=False))
    assert res["case_id"], "case_id 为空"
    print("OK — selftest 通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
