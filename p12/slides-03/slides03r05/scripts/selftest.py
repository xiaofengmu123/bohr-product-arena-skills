#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — academic-slides-contract 的自检脚本（纯标准库）。

覆盖五类自动验证：
  1. 空输入目录：退出正常、写合法 result.json（insufficient_evidence）
  2. 坏 JSON：记录 errors/degradations，继续落盘
  3. 合成最小案例：契约字段对齐、pptx 结构/版式继承关系可查、change_log 有记录
  4. 幂等：同一输入重复 init，result.json 内容不变、change_log 不重复
  5. 契约一致性：缺字段/坏类型被 core.validate_contract 检出

只在临时目录运行，不产生正式测试产物。退出码 0=全部通过，1=存在失败。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl as core  # noqa: E402
import main  # noqa: E402


def _ns(input_dir, output, work, pptx=None, pdf=None, png=None):
    return argparse.Namespace(
        input=input_dir, output=output, work=work,
        phase="init", pptx=pptx, pdf=pdf, png=png,
    )


def _read(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _make_pptx(path):
    """构造一个最小可解析的 pptx：内容类型、1 页、版式 rels、母版、备注。"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml",
                    '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/'
                    'package/2006/content-types"/>')
        zf.writestr("ppt/slides/slide1.xml",
                    '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>')
        zf.writestr("ppt/slides/_rels/slide1.xml.rels",
                    '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/'
                    'package/2006/relationships"><Relationship Id="rId1" '
                    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                    'slideLayout" Target="../slideLayouts/slideLayout1.xml"/></Relationships>')
        zf.writestr("ppt/slideMasters/slideMaster1.xml",
                    '<p:sldMaster xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>')
        zf.writestr("ppt/notesSlides/notesSlide1.xml",
                    '<p:notes xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>')


def _case(empty_input=False, bad_json=False, full=False):
    """返回 (input_dir, output_dir, work_dir, extras)，extras 含 pptx/pdf/png 路径。"""
    base = tempfile.mkdtemp(prefix="selftest_contract_")
    inp = os.path.join(base, "in")
    out = os.path.join(base, "out")
    work = os.path.join(base, "work")
    os.makedirs(inp)

    if empty_input:
        return inp, out, work, {}

    if bad_json:
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{ not valid json")
        return inp, out, work, {}

    # 合成最小案例
    case = {
        "case_id": "syn-0001",
        "output_contract": {
            "presentation": {"pptx_path": None, "pdf_path": None, "custom_field": None},
            "evidence_map": {"schema": "evidence-map/v2", "pages": []},
        },
    }
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
        json.dump(case, fh, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# 合成案例\nchallenge_id: syn-0001\n")
    os.makedirs(os.path.join(inp, "materials"))
    with open(os.path.join(inp, "materials", "paper.pdf"), "wb") as fh:
        fh.write(b"%PDF-1.4\nfake minimal pdf for selftest\n")

    os.makedirs(work)
    with open(os.path.join(work, "page_plan.json"), "w", encoding="utf-8") as fh:
        json.dump({"pages": [{"index": 1, "title": "研究问题", "claim": "c1",
                              "layout": "title", "notes": "讲稿", "refs": ["p1"]}]},
                  fh, ensure_ascii=False)
    with open(os.path.join(work, "evidence_map.json"), "w", encoding="utf-8") as fh:
        json.dump({"schema": "evidence-map/v2", "pages": [
            {"page_index": 1, "page_title": "研究问题", "claims": [
                {"claim_id": "c1", "claim": "研究问题", "type": "problem", "status": "ok",
                 "evidence": [{"locator": "materials/paper.pdf#p1", "quote": "fake",
                               "verbatim": True, "confidence": "high"}]}]}]},
            fh, ensure_ascii=False)

    extras = {}
    if full:
        pptx = os.path.join(out, "deck.pptx")
        pdf = os.path.join(out, "deck.pdf")
        png = os.path.join(out, "s1.png")
        os.makedirs(out, exist_ok=True)
        _make_pptx(pptx)
        with open(pdf, "wb") as fh:
            fh.write(b"%PDF-1.4\nfake pdf preview\n")
        with open(png, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\nfake png\n")
        extras = {"pptx": pptx, "pdf": pdf, "png": png}
    return inp, out, work, extras


def test_empty_input():
    inp, out, work, _ = _case(empty_input=True)
    main.phase_init(_ns(inp, out, work))
    main.phase_finalize(_ns(inp, out, work))
    r = _read(os.path.join(out, "result.json"))
    assert r.get("status") == "insufficient_evidence", r.get("status")
    for key in core.CANONICAL:
        assert key in r, "missing key %s" % key
    shutil.rmtree(os.path.dirname(inp), ignore_errors=True)
    return "empty input -> insufficient_evidence + full skeleton"


def test_bad_json():
    inp, out, work, _ = _case(bad_json=True)
    main.phase_init(_ns(inp, out, work))
    r = _read(os.path.join(out, "result.json"))
    codes = [e.get("code") for e in r.get("errors", [])]
    assert "bad_case_json" in codes, codes
    assert "case_id" in r
    shutil.rmtree(os.path.dirname(inp), ignore_errors=True)
    return "bad JSON -> errors recorded, result still written"


def test_synthetic():
    inp, out, work, extras = _case(full=True)
    main.phase_init(_ns(inp, out, work))
    main.phase_evidence(_ns(inp, out, work))
    main.phase_validate(_ns(inp, out, work, pptx=extras["pptx"],
                             pdf=extras["pdf"], png=[extras["png"]]))
    main.phase_finalize(_ns(inp, out, work))
    r = _read(os.path.join(out, "result.json"))
    assert r.get("case_id") == "syn-0001", r.get("case_id")
    assert r.get("status") == "ok", r.get("status")
    pres = r.get("presentation")
    assert pres.get("slide_count") == 1, pres.get("slide_count")
    assert pres.get("custom_field") is None, "custom contract key lost"
    assert len(pres.get("page_plan", [])) == 1
    integrity = r.get("render_record", {}).get("integrity", {})
    assert integrity.get("valid") is True, integrity
    assert integrity.get("slide_layout_map", {}).get("1") == "../slideLayouts/slideLayout1.xml"
    assert r.get("render_record", {}).get("checks")
    assert r.get("change_log"), "change_log empty"
    assert all("field_path" in c for c in r["change_log"]), "field-level change_log required"
    shutil.rmtree(os.path.dirname(inp), ignore_errors=True)
    return "synthetic case -> contract aligned + pptx integrity + field-level change_log"


def test_idempotent():
    inp, out, work, _ = _case(full=False)
    main.phase_init(_ns(inp, out, work))
    first = _read(os.path.join(out, "result.json"))
    main.phase_init(_ns(inp, out, work))
    second = _read(os.path.join(out, "result.json"))
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True), \
        "re-run produced different result.json"
    assert len(first.get("change_log", [])) == len(second.get("change_log", []))
    shutil.rmtree(os.path.dirname(inp), ignore_errors=True)
    return "idempotent init: identical result.json, no duplicated change_log"


def test_contract_check():
    bad = {"case_id": "", "status": "in_progress"}  # 缺字段 + 空 case_id + 缺列表字段
    issues = core.validate_contract(bad)
    fields = {i.get("field") for i in issues}
    assert "presentation" in fields, fields
    assert "sources" in fields, fields
    assert any(i.get("code") == "empty_case_id" for i in issues)
    return "contract conformance: missing fields / empty case_id detected"


def main_run() -> int:
    tests = [test_empty_input, test_bad_json, test_synthetic,
             test_idempotent, test_contract_check]
    failed = 0
    for fn in tests:
        try:
            msg = fn()
            print("PASS  %-22s %s" % (fn.__name__, msg))
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print("FAIL  %-22s %s" % (fn.__name__, exc))
    print("-" * 60)
    print("selftest: %d/%d passed" % (len(tests) - failed, len(tests)))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main_run())
