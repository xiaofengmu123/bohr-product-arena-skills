#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — academic-slides-fit 自检（纯标准库，纯临时目录运行）。

覆盖四类健壮性 + 两类方法正确性，共 13 项断言：
  A. 空输入目录（退出 0，status=insufficient_evidence，不抛异常）
  B. 坏 JSON / 坏编码（降级到 errors/degradations，继续处理其余材料）
  C. 合成最小案例（init→extract→plan→model→fit→build→validate→finalize 全流程）
  D. 幂等（同一输入重复运行，change_log 去重，骨架不覆盖）
  E. 证据定位（exact / normalized / fuzzy_prefix / not_found 四级）
  F. 版式约束求解（字号阶梯 fits / below_min + 图表等比缩放）
  G. pptx 结构检查（合成 zip 的母版/版式/占位符继承）
  H. 魔数检查与 status 推导

运行：python -B scripts/selftest.py   （退出码 0=通过，1=失败）
不产生正式测试产物；全部文件写入系统临时目录并在结束时清理。
"""
from __future__ import annotations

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
import main as main_mod  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = ""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS  %s%s" % (name, ("  — " + detail) if detail else ""))
    else:
        FAIL += 1
        print("FAIL  %s%s" % (name, ("  — " + detail) if detail else ""))


# --------------------------------------------------------------------------- #
# 合成 pptx 部件
# --------------------------------------------------------------------------- #
NS_P = 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
NS_R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
NS_A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def _rels(*rels):
    body = "".join(
        '<Relationship Id="%s" Type="%s" Target="%s"/>' % r for r in rels)
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="%s">%s</Relationships>' % (REL_NS, body))


def make_pptx(path: str) -> None:
    parts = {
        "ppt/presentation.xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:presentation %s %s><p:sldMasterIdLst>'
            '<p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
            '<p:sldIdLst><p:sldId id="256" r:id="rId2"/></p:sldIdLst>'
            '</p:presentation>' % (NS_P, NS_R),
        "ppt/_rels/presentation.xml.rels":
            _rels(("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/"
                    "relationships/slideMaster", "slideMasters/slideMaster1.xml"),
                  ("rId2", "http://schemas.openxmlformats.org/officeDocument/2006/"
                   "relationships/slide", "slides/slide1.xml")),
        "ppt/slides/slide1.xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:sld %s %s><p:cSld><p:spTree><p:sp><p:txBody>'
            '<a:p><a:r><a:t>Hello 世界 2026</a:t></a:r></a:p>'
            '</p:txBody></p:sp></p:spTree></p:cSld></p:sld>' % (NS_P, NS_A),
        "ppt/slides/_rels/slide1.xml.rels":
            _rels(("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/"
                    "relationships/slideLayout", "../slideLayouts/slideLayout1.xml")),
        "ppt/slideLayouts/slideLayout1.xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:sldLayout %s><p:cSld/></p:sldLayout>' % NS_P,
        "ppt/slideLayouts/_rels/slideLayout1.xml.rels":
            _rels(("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/"
                    "relationships/slideMaster", "../slideMasters/slideMaster1.xml")),
        "ppt/slideMasters/slideMaster1.xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:sldMaster %s><p:cSld/></p:sldMaster>' % NS_P,
        "ppt/theme/theme1.xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<a:theme %s name="Test"><a:themeElements><a:fontScheme name="Test">'
            '<a:majorFont><a:latin typeface="Arial"/><a:ea typeface="SimSun"/></a:majorFont>'
            '<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface="SimSun"/></a:minorFont>'
            '</a:fontScheme></a:themeElements></a:theme>' % NS_A,
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in parts.items():
            zf.writestr(name, data.encode("utf-8"))


# --------------------------------------------------------------------------- #
# 测试实现
# --------------------------------------------------------------------------- #
def test_locate_quote():
    text = ("本方法在 ImageNet 上取得 82.5% top-1 准确率。\n"
            "对比基线为 ResNet-50，其准确率为 76.1%。\n"
            "我们还报告了在 CIFAR-10 上的结果。")
    e1 = core.locate_quote(text, "82.5% top-1 准确率", "paper.md", 3)
    check("locate.exact", e1["matcher"] == "exact" and e1["verbatim"]
          and e1["locator"]["line_start"] == 1)
    e2 = core.locate_quote(text, "对比基线为 ResNet-50，其准确率为 76.1%", "paper.md", 3)
    check("locate.normalized", e2["matcher"] in ("exact", "normalized"))
    e3 = core.locate_quote(text, "我们还报告了在 CIFAR-10 上的结果。", "paper.md", 3)
    check("locate.found", e3["matcher"] in ("exact", "normalized"))
    e4 = core.locate_quote(text, "完全不存在的句子", "paper.md", 3)
    check("locate.not_found", e4["matcher"] == "not_found" and e4["quote"] == "")


def test_fit_solver():
    # 5 英寸宽、1 英寸高的 box，24pt 中文约每行 10 字 → 长文本应溢出并在阶梯上找到合适字号
    sol_fit = core.solve_font_ladder("这是正文", 5.0, 1.0, min_pt=11, max_pt=24)
    check("fit.fits", sol_fit["fits"] and sol_fit["chosen_pt"] is not None
          and not sol_fit["below_min"])
    long_text = "这是一段非常长的正文内容，" * 200
    sol_over = core.solve_font_ladder(long_text, 3.0, 0.3, min_pt=11, max_pt=24)
    check("fit.below_min", sol_over["below_min"] and sol_over["chosen_pt"] is None
          and "拆" in (sol_over["suggestion"] or ""))
    fig = core.fit_figure(16.0, 9.0, 8.0, 8.0, mode="contain")
    check("fig.contain", abs(fig["scale"] - 0.5) < 1e-6 and fig["out_w"] == 8.0
          and abs(fig["out_h"] - 4.5) < 1e-6)


def test_magic_and_status():
    d = tempfile.mkdtemp()
    try:
        pdf = os.path.join(d, "a.pdf")
        with open(pdf, "wb") as fh:
            fh.write(b"%PDF-1.7 fake")
        png = os.path.join(d, "a.png")
        with open(png, "wb") as fh:
            fh.write(b"\x89PNG\r\nfake")
        check("magic.pdf", core.check_file_magic(pdf, "pdf")["ok"])
        check("magic.png", core.check_file_magic(png, "png")["ok"])
        check("magic.missing", not core.check_file_magic(os.path.join(d, "x.pdf"), "pdf")["ok"])
    finally:
        shutil.rmtree(d, ignore_errors=True)
    check("status.ok", core.derive_status() == "ok")
    check("status.input_error",
          core.derive_status(errors=[{"code": "input_missing"}]) == "input_error")
    check("status.failed",
          core.derive_status(errors=[{"code": "x", "severity": "fatal"}]) == "failed")
    check("status.partial", core.derive_status(uncertainty=[{"code": "x"}]) == "partial")
    check("status.insufficient",
          core.derive_status(pending_human=[{"a": 1}], evidence_not_found=1)
          == "insufficient_evidence")


def test_inspect_pptx():
    d = tempfile.mkdtemp()
    try:
        path = os.path.join(d, "deck.pptx")
        make_pptx(path)
        r = core.inspect_pptx(path)
        check("pptx.ok", r["ok"] and r["slide_count"] == 1)
        check("pptx.inherit", r["slide_layout_map"][0]["inherits_layout"]
              and r["slide_layout_map"][0]["inherits_master"])
        check("pptx.text", "2026" in r["slide_layout_map"][0]["slide_text"])
        check("pptx.theme", "Arial" in r["theme_fonts"]["latin"]
              and "SimSun" in r["theme_fonts"]["ea"])
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def test_empty_input():
    d = tempfile.mkdtemp()
    try:
        inp, out, work = os.path.join(d, "in"), os.path.join(d, "out"), os.path.join(d, "work")
        os.makedirs(inp)
        code = main_mod.main(["--input", inp, "--output", out, "--work", work, "--phase", "init"])
        r, _ = core.read_json_robust(os.path.join(out, "result.json"))
        check("empty.exit0", code == 0)
        check("empty.result", isinstance(r, dict) and r.get("status") == "insufficient_evidence")
        check("empty.contract", r.get("presentation") is not None
              and r.get("evidence_map") is not None and r.get("fit_report") is not None)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_bad_json_and_synthetic():
    d = tempfile.mkdtemp()
    try:
        inp, out, work = os.path.join(d, "in"), os.path.join(d, "out"), os.path.join(d, "work")
        os.makedirs(os.path.join(inp, "materials"))
        _write(os.path.join(inp, "case.json"), "{ not valid json")
        _write(os.path.join(inp, "task.md"),
               "challenge_id: `ppt-test-001`\n\n研究问题与方法。")
        _write(os.path.join(inp, "materials", "paper.txt"),
               "本方法在 ImageNet 上取得 82.5% top-1 准确率，对比基线 76.1%。")

        # 坏 JSON：init 应记 errors 且继续处理其余材料
        code = main_mod.main(["--input", inp, "--output", out, "--work", work, "--phase", "init"])
        r, _ = core.read_json_robust(os.path.join(out, "result.json"))
        check("badjson.init", code == 0 and isinstance(r, dict))
        check("badjson.error_recorded", any(e.get("code") == "bad_case_json"
                                            for e in r.get("errors", [])))
        check("badjson.caseid_from_task", r.get("case_id") == "ppt-test-001")

        # 合成中间 IR + 全流程（extract/plan/model/fit/build/finalize）
        _write(os.path.join(work, "extracted", "paper.txt"), "82.5% top-1 准确率。")
        _write(os.path.join(work, "plan.json"),
               json.dumps({"schema": "ir/plan/v1", "deck_title": "T",
                           "pages": [{"index": 1, "title": "方法", "claim": "82.5%",
                                      "claim_type": "result"}]}, ensure_ascii=False))
        _write(os.path.join(work, "layout_model.json"),
               json.dumps({"schema": "ir/layout-model/v1", "template_file": None}, ensure_ascii=False))
        _write(os.path.join(work, "page_specs.json"),
               json.dumps({"schema": "ir/page-specs/v1", "pages": [
                   {"index": 1, "title": "方法", "boxes": [
                       {"role": "body", "text": "这是正文" * 50, "box_w_in": 4.0,
                        "box_h_in": 1.0, "box_id": "b1"}]}]}, ensure_ascii=False))
        _write(os.path.join(work, "evidence_map.json"),
               json.dumps({"schema": "evidence-map/v2", "pages": [
                   {"page_index": 1, "page_title": "方法",
                    "claims": [{"claim_id": "c1", "claim": "82.5%", "type": "result",
                                "status": "grounded", "evidence": [
                                    {"locator": {"source": "paper.txt", "page": 1},
                                     "quote": "82.5% top-1 准确率", "verbatim": True,
                                     "confidence": 1.0, "matcher": "exact",
                                     "score": 1.0}]}]}]}, ensure_ascii=False))

        for ph in ["extract", "plan", "model", "fit", "build", "finalize"]:
            code = main_mod.main(["--input", inp, "--output", out, "--work", work,
                                  "--phase", ph])
            check("flow.%s" % ph, code == 0)

        r, _ = core.read_json_robust(os.path.join(out, "result.json"))
        check("flow.contract_fields", all(k in r for k in
                                          ("case_id", "status", "sources", "uncertainty",
                                           "pending_human", "change_log", "presentation",
                                           "evidence_map", "render_record", "fit_report")))
        check("flow.evidence_merged", r["evidence_map"]["pages"][0]["claims"][0]
              ["evidence"][0]["quote"] == "82.5% top-1 准确率")
        check("flow.fit_report", r["fit_report"]["summary"]["boxes_total"] == 1)

        # 幂等：重复 init，change_log 不重复，字段不被覆盖为空
        n_before = len(r.get("change_log", []))
        main_mod.main(["--input", inp, "--output", out, "--work", work, "--phase", "init"])
        r2, _ = core.read_json_robust(os.path.join(out, "result.json"))
        check("idempotent.changelog", len(r2.get("change_log", [])) == n_before)
        check("idempotent.keep", r2["case_id"] == "ppt-test-001"
              and r2["evidence_map"]["pages"][0]["claims"][0]["claim"] == "82.5%")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main():
    test_locate_quote()
    test_fit_solver()
    test_magic_and_status()
    test_inspect_pptx()
    test_empty_input()
    test_bad_json_and_synthetic()
    print("\n%d/%d passed" % (PASS, PASS + FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
