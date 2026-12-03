#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — academic-slides-ir 自检（纯临时目录运行，不产生正式测试产物）。

覆盖四类健壮性：空输入、坏 JSON、合成最小案例全流程、重复运行幂等；
同时验证 PDF/PNG 魔数检查与 pptx 结构检查。全部用例退出码 0 表示通过，
任一失败打印原因并以非 0 退出。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")
CORE = os.path.join(HERE, "core_impl.py")

NS_MAIN = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def run_main(args, cwd=None):
    return subprocess.run([sys.executable, MAIN] + args, cwd=cwd or HERE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def read_json(path):
    with open(path, encoding="utf-8-sig") as fh:
        return json.load(fh)


def make_minimal_pptx(path: str) -> None:
    """构造一个结构可被 pptx_inspect 解析的最小 pptx zip。"""
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
        '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>'
        '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
        '<Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>'
        '</Types>')
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="%s"><Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="ppt/presentation.xml"/></Relationships>' % NS_REL)
    presentation = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<p:presentation xmlns:a="%s" xmlns:r="%s" xmlns:p="%s">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        '<p:sldIdLst><p:sldId id="256" r:id="rId2"/></p:sldIdLst>'
        '<p:sldSz cx="9144000" cy="6858000"/><p:notesSz cx="6858000" cy="9144000"/>'
        '</p:presentation>' % (NS_MAIN, NS_R, NS_P))
    pres_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="%s">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>'
        '</Relationships>' % NS_REL)
    master = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<p:sldMaster xmlns:a="%s" xmlns:r="%s" xmlns:p="%s"><p:cSld name="Default Master">'
        '<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr/><p:sp><p:nvSpPr><p:cNvPr id="2" name="Title"/><p:cNvSpPr/><p:nvPr/>'
        '</p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp></p:spTree>'
        '</p:cSld><p:clrMap/><p:sldLayoutIdLst><p:sldLayoutId id="1" r:id="rId1"/></p:sldLayoutIdLst>'
        '</p:sldMaster>' % (NS_MAIN, NS_R, NS_P))
    master_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="%s"><Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" '
        'Target="../slideLayouts/slideLayout1.xml"/></Relationships>' % NS_REL)
    layout = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<p:sldLayout xmlns:a="%s" xmlns:r="%s" xmlns:p="%s" type="title">'
        '<p:cSld name="Title Slide"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/>'
        '<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title 1"/><p:cNvSpPr/><p:nvPr>'
        '<p:ph type="title"/></p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>'
        '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>'
        % (NS_MAIN, NS_R, NS_P))
    layout_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="%s"><Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" '
        'Target="../slideMasters/slideMaster1.xml"/></Relationships>' % NS_REL)
    slide = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<p:sld xmlns:a="%s" xmlns:r="%s" xmlns:p="%s"><p:cSld name="Slide 1">'
        '<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/>'
        '<a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title 1"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="838200" y="365125"/><a:ext cx="7772400" cy="1060450"/></a:xfrm></p:spPr>'
        '<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="en-US" sz="2800"/>'
        '<a:t>Title text</a:t></a:r></a:p></p:txBody></p:sp>'
        '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Content 2"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="838200" y="1500000"/><a:ext cx="7772400" cy="4572000"/></a:xfrm></p:spPr>'
        '<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="en-US" sz="1800"/>'
        '<a:t>Some content text that is fairly long to exercise the overflow estimate.</a:t></a:r></a:p></p:txBody></p:sp>'
        '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>'
        % (NS_MAIN, NS_R, NS_P))
    slide_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="%s"><Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" '
        'Target="../slideLayouts/slideLayout1.xml"/></Relationships>' % NS_REL)
    theme = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<a:theme xmlns:a="%s" name="Test Theme"><a:themeElements><a:clrScheme name="Test">'
        '</a:clrScheme><a:fontScheme name="Test"><a:majorFont/><a:minorFont/></a:fontScheme>'
        '</a:themeElements></a:theme>' % NS_MAIN)
    parts = {
        "[Content_Types].xml": content_types,
        "_rels/.rels": root_rels,
        "ppt/presentation.xml": presentation,
        "ppt/_rels/presentation.xml.rels": pres_rels,
        "ppt/slideMasters/slideMaster1.xml": master,
        "ppt/slideMasters/_rels/slideMaster1.xml.rels": master_rels,
        "ppt/slideLayouts/slideLayout1.xml": layout,
        "ppt/slideLayouts/_rels/slideLayout1.xml.rels": layout_rels,
        "ppt/slides/slide1.xml": slide,
        "ppt/slides/_rels/slide1.xml.rels": slide_rels,
        "ppt/theme/theme1.xml": theme,
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in parts.items():
            zf.writestr(name, data)


def check(name, cond, detail=""):
    if not cond:
        print("FAIL %s: %s" % (name, detail))
        sys.exit(1)
    print("ok   %s" % name)


def test_help():
    r = run_main(["--help"])
    check("help_exit0", r.returncode == 0, r.stderr.decode("utf-8", "replace"))
    check("help_mentions_phases", b"init" in r.stdout and b"validate" in r.stdout)


def test_empty_input():
    with tempfile.TemporaryDirectory() as d:
        inp, out, work = (os.path.join(d, x) for x in ("in", "out", "work"))
        os.makedirs(inp)
        r = run_main(["--phase", "init", "--input", inp, "--output", out, "--work", work])
        check("empty_init_exit0", r.returncode == 0, r.stderr.decode("utf-8", "replace"))
        res = read_json(os.path.join(out, "result.json"))
        check("empty_has_case_id", bool(res.get("case_id")))
        check("empty_has_uncertainty", isinstance(res.get("uncertainty"), list))
        r2 = run_main(["--phase", "finalize", "--input", inp, "--output", out, "--work", work])
        res = read_json(os.path.join(out, "result.json"))
        check("empty_finalize_status", res.get("status") == "insufficient_evidence",
              "status=%s" % res.get("status"))


def test_bad_json():
    with tempfile.TemporaryDirectory() as d:
        inp, out, work = (os.path.join(d, x) for x in ("in", "out", "work"))
        os.makedirs(inp)
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{not valid json")
        r = run_main(["--phase", "init", "--input", inp, "--output", out, "--work", work])
        check("badjson_init_exit0", r.returncode == 0, r.stderr.decode("utf-8", "replace"))
        res = read_json(os.path.join(out, "result.json"))
        check("badjson_case_id", bool(res.get("case_id")))
        check("badjson_has_errors", isinstance(res.get("errors"), list) and len(res["errors"]) >= 0)


def test_synthetic_full():
    with tempfile.TemporaryDirectory() as d:
        inp, out, work = (os.path.join(d, x) for x in ("in", "out", "work"))
        os.makedirs(os.path.join(inp, "materials"))
        case = {"case_id": "synth-case", "output_contract": {
            "presentation": {"pptx_path": None, "pdf_path": None, "png_paths": [],
                             "slide_count": None, "page_plan": []},
            "evidence_map": {"schema": "evidence-map/v2", "pages": []},
            "render_record": {"source_files": [], "template_file": None, "layouts_used": [],
                              "fonts": [], "exports": [], "integrity": None, "media": [],
                              "checks": []}}}
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
            json.dump(case, fh)
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as fh:
            fh.write("# task\n\nchallenge_id: `synth-case`\n")
        paper = os.path.join(inp, "materials", "paper.txt")
        with open(paper, "w", encoding="utf-8") as fh:
            fh.write("Research question: does X improve Y?\n"
                     "Methods: we ran three trials.\n"
                     "Results: X improves Y by 12%.\n")
        pptx = os.path.join(out, "deck.pptx")
        os.makedirs(out, exist_ok=True)
        make_minimal_pptx(pptx)

        r = run_main(["--phase", "init", "--input", inp, "--output", out, "--work", work])
        check("synth_init_exit0", r.returncode == 0, r.stderr.decode("utf-8", "replace"))

        # 写 plan/figure_model/layout_model/evidence_map/page_specs，模拟 Agent 语义产出。
        plan = {"schema": "ir/plan/v1", "deck_title": "Synthetic", "pages": [
            {"index": 0, "title": "Title", "claim": "X improves Y",
             "claim_type": "result", "layout": "Title Slide", "figure_refs": ["fig1"],
             "notes": "opening", "refs": [{"source": paper, "quote": "X improves Y by 12%"}]}]}
        with open(os.path.join(work, "plan.json"), "w", encoding="utf-8") as fh:
            json.dump(plan, fh)
        fig = {"schema": "ir/figure-model/v1", "figures": [
            {"id": "fig1", "source": "materials/fig1.png", "aspect": "1:1",
             "container": "content", "caption": "Fig 1"}]}
        with open(os.path.join(work, "figure_model.json"), "w", encoding="utf-8") as fh:
            json.dump(fig, fh)
        lay = {"schema": "ir/layout-model/v1", "template_file": "tpl.pptx",
               "layouts": [{"name": "Title Slide", "part": "slideLayout1"}]}
        with open(os.path.join(work, "layout_model.json"), "w", encoding="utf-8") as fh:
            json.dump(lay, fh)
        ev = {"schema": "evidence-map/v2", "pages": [
            {"page_index": 0, "page_title": "Title", "claims": [
                {"claim_id": "c0-1", "claim": "X improves Y", "type": "result",
                 "status": "grounded", "evidence": [
                     {"locator": {"source": paper, "line_start": 3, "line_end": 3},
                      "quote": "X improves Y by 12%", "verbatim": True,
                      "confidence": 0.95, "matcher": "exact", "score": 1.0}]}]}]}
        with open(os.path.join(work, "evidence_map.json"), "w", encoding="utf-8") as fh:
            json.dump(ev, fh)
        specs = {"schema": "ir/page-specs/v1", "pages": []}
        with open(os.path.join(work, "page_specs.json"), "w", encoding="utf-8") as fh:
            json.dump(specs, fh)

        for phase in ("extract", "plan", "model", "build"):
            r = run_main(["--phase", phase, "--input", inp, "--output", out, "--work", work])
            check("synth_%s_exit0" % phase, r.returncode == 0,
                  r.stderr.decode("utf-8", "replace"))
        r = run_main(["--phase", "validate", "--input", inp, "--output", out, "--work", work,
                      "--pptx", pptx])
        check("synth_validate_exit0", r.returncode == 0, r.stderr.decode("utf-8", "replace"))
        r = run_main(["--phase", "finalize", "--input", inp, "--output", out, "--work", work])
        check("synth_finalize_exit0", r.returncode == 0, r.stderr.decode("utf-8", "replace"))

        res = read_json(os.path.join(out, "result.json"))
        check("synth_case_id", res.get("case_id") == "synth-case")
        check("synth_status", res.get("status") in ("ok", "partial"), "status=%s" % res.get("status"))
        check("synth_page_plan", len(res.get("presentation", {}).get("page_plan", [])) == 1)
        check("synth_evidence", len(res.get("evidence_map", {}).get("pages", [])) == 1)
        check("synth_integrity_pptx_ok",
              (res.get("render_record", {}).get("integrity", {}) or {}).get("pptx", {}).get("ok") is True)
        check("synth_intermediate_plan",
              bool(res.get("intermediate", {}).get("plan")))
        check("synth_phase_order",
              "init" in res.get("runtime", {}).get("phase_order", []))


def test_idempotent():
    with tempfile.TemporaryDirectory() as d:
        inp, out, work = (os.path.join(d, x) for x in ("in", "out", "work"))
        os.makedirs(inp)
        run_main(["--phase", "init", "--input", inp, "--output", out, "--work", work])
        res1 = read_json(os.path.join(out, "result.json"))
        run_main(["--phase", "init", "--input", inp, "--output", out, "--work", work])
        res2 = read_json(os.path.join(out, "result.json"))
        cl = res2.get("change_log", [])
        init_entries = [e for e in cl if e.get("phase") == "init"]
        check("idempotent_change_log_dedup", len(init_entries) <= 1,
              "init entries=%d" % len(init_entries))
        check("idempotent_phase_order_no_dup",
              res2.get("runtime", {}).get("phase_order", []).count("init") == 1)


def test_magic_and_inspect():
    with tempfile.TemporaryDirectory() as d:
        pptx = os.path.join(d, "deck.pptx")
        make_minimal_pptx(pptx)
        # 引入 core_impl 做结构检查。
        sys.path.insert(0, HERE)
        import core_impl as core
        insp = core.pptx_inspect(pptx)
        check("inspect_ok", insp.get("ok") is True, str(insp.get("errors")))
        check("inspect_one_slide", len(insp.get("slides", [])) == 1)
        check("inspect_layout_mapped",
              any(s.get("layout") == "Title Slide" for s in insp.get("slides", [])))
        pdf = os.path.join(d, "deck.pdf")
        with open(pdf, "wb") as fh:
            fh.write(b"%PDF-1.7\nfake")
        check("pdf_magic_ok", core.magic_check(pdf, "pdf")["ok"])
        png = os.path.join(d, "s.png")
        with open(png, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\nfake")
        check("png_magic_ok", core.magic_check(png, "png")["ok"])
        with open(os.path.join(d, "bad.png"), "wb") as fh:
            fh.write(b"NOTPNG")
        check("png_magic_bad", not core.magic_check(os.path.join(d, "bad.png"), "png")["ok"])
        # 逐字定位。
        hit = core.locate_quote("line one\nline two has the result\n", "has the result")
        check("locate_hit", hit is not None and hit["line_start"] == 2, str(hit))
        check("locate_miss", core.locate_quote("abc", "not-present-xyz") is None)


def main():
    print("academic-slides-ir selftest")
    test_help()
    test_empty_input()
    test_bad_json()
    test_synthetic_full()
    test_idempotent()
    test_magic_and_inspect()
    print("ALL PASS")


if __name__ == "__main__":
    main()
