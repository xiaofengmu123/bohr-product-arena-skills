#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 自检脚本（纯 Python 标准库，纯临时目录运行）。

覆盖四类健壮性验证：
  1. 空输入目录      → 返回 insufficient_evidence，退出码 0，不抛异常
  2. 坏 JSON / 坏编码 → 记录 errors/degradations，继续处理
  3. 合成最小案例     → init → evidence → validate → finalize 全链路，结果字段齐全
  4. 幂等            → 重复运行 init 不覆盖未知键、change_log 去重

不产生正式测试产物（全部在 tempfile 临时目录）。退出码 0=通过，1=失败。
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


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print("[PASS] %s" % name)
    else:
        FAIL += 1
        print("[FAIL] %s %s" % (name, detail))


def run_main(args_list) -> int:
    """调用 main.main() 并返回退出码。"""
    return main_mod.main(args_list)


# --------------------------------------------------------------------------- #
# 合成最小 pptx（仅用于检查器验证，非正式产物）
# --------------------------------------------------------------------------- #
P_NS = 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
A_NS = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
R_NS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
PR_NS = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'


def build_minimal_pptx(path: str) -> None:
    parts = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
            '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>'
            '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
            '<Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
            '</Types>'
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships %s>'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
            '</Relationships>' % PR_NS
        ),
        "ppt/presentation.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:presentation %s %s %s>'
            '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
            '<p:sldIdLst><p:sldId id="256" r:id="rId2"/></p:sldIdLst>'
            '<p:sldSz cx="9144000" cy="6858000" type="screen4x3"/>'
            '</p:presentation>' % (P_NS, A_NS, R_NS)
        ),
        "ppt/_rels/presentation.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships %s>'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>'
            '</Relationships>' % PR_NS
        ),
        "ppt/slideMasters/slideMaster1.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:sldMaster %s %s %s>'
            '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/></p:spTree></p:cSld>'
            '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
            '<p:sldLayoutIdLst><p:sldLayoutId id="1" r:id="rId1"/></p:sldLayoutIdLst>'
            '</p:sldMaster>' % (P_NS, A_NS, R_NS)
        ),
        "ppt/slideMasters/_rels/slideMaster1.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships %s>'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
            '</Relationships>' % PR_NS
        ),
        "ppt/slideLayouts/slideLayout1.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:sldLayout type="title" %s %s %s>'
            '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/></p:spTree></p:cSld>'
            '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'
            '</p:sldLayout>' % (P_NS, A_NS, R_NS)
        ),
        "ppt/slideLayouts/_rels/slideLayout1.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships %s>'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>'
            '</Relationships>' % PR_NS
        ),
        "ppt/slides/slide1.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:sld %s %s %s>'
            '<p:cSld><p:spTree>'
            '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr/>'
            '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title 1"/><p:cNvSpPr/><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
            '<p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="9144000" cy="685800"/></a:xfrm></p:spPr>'
            '<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>Test Title</a:t></a:r></a:p></p:txBody>'
            '</p:sp>'
            '</p:spTree></p:cSld>'
            '</p:sld>' % (P_NS, A_NS, R_NS)
        ),
        "ppt/slides/_rels/slide1.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships %s>'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
            '</Relationships>' % PR_NS
        ),
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in parts.items():
            zf.writestr(name, content)


# --------------------------------------------------------------------------- #
# 测试用例
# --------------------------------------------------------------------------- #
def test_empty_input() -> None:
    tmp = tempfile.mkdtemp(prefix="selftest_empty_")
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(inp)
        code = run_main(["--phase", "init", "--input", inp, "--output", out, "--work", work])
        check("空输入退出码 0", code == 0, "code=%s" % code)
        res, _ = core.read_json_robust(os.path.join(out, "result.json"))
        check("空输入落盘 result.json", isinstance(res, dict))
        check("空输入 status=insufficient_evidence",
              isinstance(res, dict) and res.get("status") == "insufficient_evidence",
              "status=%s" % (res or {}).get("status"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_bad_json() -> None:
    tmp = tempfile.mkdtemp(prefix="selftest_badjson_")
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(inp)
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ this is not valid json ")
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write("# task\nchallenge_id: `test-123`\n")
        code = run_main(["--phase", "init", "--input", inp, "--output", out, "--work", work])
        check("坏 JSON 退出码 0", code == 0, "code=%s" % code)
        res, _ = core.read_json_robust(os.path.join(out, "result.json"))
        codes = [e.get("code") for e in (res or {}).get("errors", [])]
        check("坏 JSON 记录 errors", "bad_case_json" in codes, "codes=%s" % codes)
        check("坏 JSON 提取 case_id 兜底", (res or {}).get("case_id") == "test-123",
              "case_id=%s" % (res or {}).get("case_id"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_synthetic_case() -> None:
    tmp = tempfile.mkdtemp(prefix="selftest_case_")
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(inp)
        os.makedirs(os.path.join(inp, "materials"))
        case = {
            "case_id": "synthetic-1",
            "output_contract": {
                "presentation": {"pptx_path": None, "page_plan": []},
                "evidence_map": {"pages": []},
                "custom_field": "must_keep",
            },
        }
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            json.dump(case, f, ensure_ascii=False)
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write("# task\nchallenge_id: `synthetic-1`\n")
        paper = os.path.join(inp, "materials", "paper.txt")
        with open(paper, "w", encoding="utf-8") as f:
            f.write("Methods\nWe used a deterministic layout engine.\n"
                    "Results\nThe accuracy reached 92.5 percent on the benchmark.\n")
        tpl = os.path.join(inp, "materials", "template.pptx")
        build_minimal_pptx(tpl)

        # 提取文本（模拟提取阶段）
        os.makedirs(os.path.join(work, "extracted"))
        with open(os.path.join(work, "extracted", "paper.txt"), "w", encoding="utf-8") as f:
            f.write("Methods\nWe used a deterministic layout engine.\n"
                    "Results\nThe accuracy reached 92.5 percent on the benchmark.\n")

        # evidence_map（agent 语义产出）
        em = {
            "pages": [{
                "page_index": 0, "page_title": "结果",
                "claims": [{
                    "claim_id": "c1", "claim": "准确率达到 92.5%",
                    "type": "result", "status": "verified",
                    "evidence": [{"quote": "The accuracy reached 92.5 percent on the benchmark."}],
                }],
            }],
        }
        core.write_json(os.path.join(work, "evidence_map.json"), em)
        plan = [{"index": 0, "title": "结果", "claim": "准确率达到 92.5%",
                 "layout": "Title Slide", "notes": "讲稿", "claim_ids": ["c1"]}]
        core.write_json(os.path.join(work, "page_plan.json"), plan)

        code = run_main(["--phase", "init", "--input", inp, "--output", out, "--work", work])
        check("合成案例 init 退出码 0", code == 0)
        res, _ = core.read_json_robust(os.path.join(out, "result.json"))
        check("保留题目契约未知键", "custom_field" in res, "keys=%s" % sorted(res.keys()))
        check("补齐三字段骨架", all(k in res for k in ("presentation", "evidence_map", "render_record")))
        check("sources 含材料", len(res.get("sources", [])) >= 2, "sources=%s" % res.get("sources"))

        run_main(["--phase", "evidence", "--input", inp, "--output", out, "--work", work])
        res, _ = core.read_json_robust(os.path.join(out, "result.json"))
        ev = res.get("evidence_map", {}).get("pages", [{}])[0].get("claims", [{}])[0].get("evidence", [{}])[0]
        check("证据自动定位 matcher=exact", ev.get("matcher") == "exact", "matcher=%s" % ev.get("matcher"))
        check("证据 line_start 定位", ev.get("locator", {}).get("line_start") is not None,
              "locator=%s" % ev.get("locator"))

        # 生成 pptx 与 PDF/PNG 供 validate
        deck = os.path.join(out, "deck.pptx")
        build_minimal_pptx(deck)
        pdf = os.path.join(out, "deck.pdf")
        with open(pdf, "wb") as f:
            f.write(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n")
        png = os.path.join(out, "s1.png")
        with open(png, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        run_main(["--phase", "validate", "--input", inp, "--output", out, "--work", work,
                  "--pptx", deck, "--pdf", pdf, "--png", png])
        run_main(["--phase", "finalize", "--input", inp, "--output", out, "--work", work])
        res, _ = core.read_json_robust(os.path.join(out, "result.json"))
        integ = res.get("render_record", {}).get("integrity", {})
        check("pptx 结构有效", integ.get("pptx", {}).get("valid") is True)
        check("pptx slide_layout_map 继承关系可查",
              integ.get("pptx", {}).get("slide_layout_map", {}).get("1") == "slideLayout1.xml",
              "map=%s" % integ.get("pptx", {}).get("slide_layout_map"))
        check("layout_master_map 继承到 master",
              integ.get("pptx", {}).get("layout_master_map", {}).get("slideLayout1.xml") is not None)
        check("PDF 魔数通过", integ.get("pdf", {}).get("valid") is True)
        check("PNG 魔数通过", integ.get("pngs", [{}])[0].get("valid") is True)
        check("finalize 状态 ok", res.get("status") == "ok", "status=%s" % res.get("status"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_idempotency() -> None:
    tmp = tempfile.mkdtemp(prefix="selftest_idem_")
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(inp)
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            json.dump({"case_id": "idem-1"}, f)
        run_main(["--phase", "init", "--input", inp, "--output", out, "--work", work])
        # 用户侧注入一个未知键与一条自定义 change_log 条目
        res, _ = core.read_json_robust(os.path.join(out, "result.json"))
        res["user_extra_key"] = "keep"
        res["change_log"].append({"at": "x", "phase": "custom", "detail": "user-note"})
        core.write_json(os.path.join(out, "result.json"), res)
        run_main(["--phase", "init", "--input", inp, "--output", out, "--work", work])
        res2, _ = core.read_json_robust(os.path.join(out, "result.json"))
        check("幂等保留未知键", res2.get("user_extra_key") == "keep")
        details = [c.get("detail") for c in res2.get("change_log", [])]
        check("幂等 change_log 不重复 init 条目", details.count("落盘结果骨架并清点输入（材料 0 项、模板 0 项）") == 1,
              "details=%s" % details)
        check("幂等保留用户 change_log", "user-note" in details)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_core_units() -> None:
    # locate_quote 精确/模糊/缺失
    src = "Methods\nWe used a deterministic layout engine.\nResults\nThe accuracy reached 92.5 percent."
    r = core.locate_quote(src, "The accuracy reached 92.5 percent.")
    check("locate_quote exact", r["matcher"] == "exact" and r["line_start"] == 4,
          "r=%s" % r)
    r2 = core.locate_quote(src, "the accuracy reached 92.5 percent")
    check("locate_quote 大小写折叠为 casefold", r2["matcher"] == "casefold", "r=%s" % r2)
    r2b = core.locate_quote(src, "The   accuracy  reached\n92.5 percent.")
    check("locate_quote 折叠空白为 exact", r2b["matcher"] == "exact", "r=%s" % r2b)
    r3 = core.locate_quote(src, "完全不存在的句子")
    check("locate_quote missing 不编造", r3["matcher"] == "missing" and r3["line_start"] is None)
    # 溢出启发式
    flag, ratio = core.estimate_overflow("一" * 200, 9144000, 685800, 18.0)
    check("溢出启发式可运行", isinstance(ratio, float) and ratio >= 0, "ratio=%s" % ratio)
    # sha256 一致性
    with tempfile.NamedTemporaryFile(delete=False, mode="w", encoding="utf-8") as f:
        f.write("hello")
        path = f.name
    h1 = core.sha256_file(path)
    h2 = core.sha256_file(path)
    check("sha256 确定一致", h1 == h2 and len(h1) == 64)
    os.unlink(path)


def main() -> int:
    print("== academic-slides-provenance selftest ==")
    test_core_units()
    test_empty_input()
    test_bad_json()
    test_synthetic_case()
    test_idempotency()
    print("== %d passed, %d failed ==" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
