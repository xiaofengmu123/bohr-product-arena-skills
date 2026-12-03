#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — academic-slides-lite 自检（纯临时目录运行，不产生正式产物）。

覆盖：空输入 / 坏 JSON / 合成最小案例全流程 / 幂等 / 魔数 / pptx 结构检查 /
证据逐字定位 / 状态推导。全部 PASS 退出码 0；任一 FAIL 退出码 1。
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

import main as M  # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS  %s" % name)
    else:
        FAIL += 1
        print("FAIL  %s  %s" % (name, detail))


def _minimal_pptx(path):
    """构造一个含 1 页、1 个版式、1 个母版、1 条备注、1 张媒体图的最小 pptx。"""
    def w(z, name, data):
        z.writestr(name, data)

    slide = ('<?xml version="1.0"?>'
             '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
             ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
             '<p:cSld name="Slide1"><p:spTree>'
             '<p:sp><p:txBody><a:bodyPr/><a:lstStyle/>'
             '<a:p><a:r><a:rPr sz="1800"/><a:t>hello</a:t></a:r></a:p>'
             '</p:txBody></p:sp></p:spTree></p:cSld></p:sld>')
    layout = ('<?xml version="1.0"?>'
              '<p:sldLayout xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
              ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
              '<p:cSld name="Title Slide"><p:spTree/></p:cSld></p:sldLayout>')
    master = ('<?xml version="1.0"?>'
              '<p:sldMaster xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
              ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
              '<p:cSld name="Office Theme"><p:spTree/></p:cSld></p:sldMaster>')
    rel = ('<?xml version="1.0"?>'
           '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
           '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout"'
           ' Target="../slideLayouts/slideLayout1.xml"/>'
           '</Relationships>')
    mrel = ('<?xml version="1.0"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster"'
            ' Target="../slideMasters/slideMaster1.xml"/>'
            '</Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        w(z, "ppt/slides/slide1.xml", slide)
        w(z, "ppt/slides/_rels/slide1.xml.rels", rel)
        w(z, "ppt/slideLayouts/slideLayout1.xml", layout)
        w(z, "ppt/slideLayouts/_rels/slideLayout1.xml.rels", mrel)
        w(z, "ppt/slideMasters/slideMaster1.xml", master)
        w(z, "ppt/notesSlides/notesSlide1.xml", "<p:notes/>")
        w(z, "ppt/media/image1.png", b"\x89PNG\r\n\x1a\nfake")


def run_all(root):
    """root 为临时目录，其下建 input/output/work。返回 0/1。"""
    # 1. 空输入
    inp, out, work = os.path.join(root, "e_in"), os.path.join(root, "e_out"), os.path.join(root, "e_work")
    os.makedirs(inp)
    rc = M.main(["--input", inp, "--output", out, "--work", work, "--phase", "init"])
    r, _ = M.read_json(os.path.join(out, "result.json"))
    check("empty_input_init_exit0", rc == 0)
    check("empty_input_status", r.get("status") == "insufficient_evidence", str(r.get("status")))
    check("empty_input_contract_fields",
          all(k in r for k in ("presentation", "evidence_map", "render_record")))

    # 2. 坏 JSON
    inp2 = os.path.join(root, "b_in")
    os.makedirs(inp2, exist_ok=True)
    with open(os.path.join(inp2, "case.json"), "w", encoding="utf-8") as f:
        f.write("{not json")
    out2, work2 = os.path.join(root, "b_out"), os.path.join(root, "b_work")
    rc = M.main(["--input", inp2, "--output", out2, "--work", work2, "--phase", "init"])
    r2, _ = M.read_json(os.path.join(out2, "result.json"))
    check("bad_json_exit0", rc == 0)
    check("bad_json_has_error", any(e.get("code") == "bad_case_json" for e in r2.get("errors", [])),
          json.dumps(r2.get("errors")))

    # 3. 合成最小案例全流程
    inp3 = os.path.join(root, "c_in")
    os.makedirs(inp3, exist_ok=True)
    with open(os.path.join(inp3, "case.json"), "w", encoding="utf-8") as f:
        json.dump({"case_id": "synthetic-1", "output_contract": {
            "presentation": {}, "evidence_map": {}, "render_record": {}}}, f)
    with open(os.path.join(inp3, "task.md"), "w", encoding="utf-8") as f:
        f.write("challenge_id: `synthetic-1`\n")
    with open(os.path.join(inp3, "paper.md"), "w", encoding="utf-8") as f:
        f.write("## Method\nWe evaluated on the XYZ benchmark with 1,024 samples.\n")
    out3, work3 = os.path.join(root, "c_out"), os.path.join(root, "c_work")
    rc = M.main(["--input", inp3, "--output", out3, "--work", work3, "--phase", "init"])
    check("synthetic_init_exit0", rc == 0)
    r3, _ = M.read_json(os.path.join(out3, "result.json"))
    check("synthetic_case_id", r3.get("case_id") == "synthetic-1", str(r3.get("case_id")))
    # 提取
    M.main(["--input", inp3, "--output", out3, "--work", work3, "--phase", "extract"])
    idx, _ = M.read_json(os.path.join(work3, "extract_index.json"))
    check("synthetic_extract_index", isinstance(idx, list) and len(idx) >= 1, str(idx))
    # 证据：写 evidence_map.json 后合并复核
    em = {"schema": "evidence-map/v2", "pages": [{
        "page_index": 1, "page_title": "Method", "claims": [{
            "claim_id": "p1-c1", "claim": "XYZ benchmark 1,024 samples", "type": "fact",
            "status": "unchecked", "evidence": [{
                "locator": {"source": "extracted/paper.md", "line_start": 2, "line_end": 2},
                "quote": "We evaluated on the XYZ benchmark with 1,024 samples.",
                "verbatim": True, "confidence": None, "matcher": None, "score": None}]}]}]}
    M.write_json(os.path.join(work3, "evidence_map.json"), em)
    M.main(["--input", inp3, "--output", out3, "--work", work3, "--phase", "evidence"])
    r3b, _ = M.read_json(os.path.join(out3, "result.json"))
    claims = r3b["evidence_map"]["pages"][0]["claims"]
    check("evidence_verify_exact", claims[0]["status"] == "verified", claims[0]["status"])
    # 制作产物：最小 pptx + 假 PDF/PNG
    pptx = os.path.join(out3, "deck.pptx")
    _minimal_pptx(pptx)
    pdf = os.path.join(out3, "deck.pdf")
    with open(pdf, "wb") as f:
        f.write(b"%PDF-1.4\nfake")
    png = os.path.join(out3, "s1.png")
    with open(png, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\nfake")
    M.main(["--input", inp3, "--output", out3, "--work", work3, "--phase", "validate",
            "--pptx", pptx, "--pdf", pdf, "--png", png])
    r3c, _ = M.read_json(os.path.join(out3, "result.json"))
    integ = r3c["render_record"]["integrity"]
    check("pptx_zip_ok", integ.get("zip_ok") is True, str(integ))
    check("pptx_layout_map", integ.get("slide_layout_map", {}).get("1", {}).get("layout_name") == "Title Slide",
          json.dumps(integ.get("slide_layout_map")))
    check("pptx_notes", 1 in integ.get("notes_slides", []), str(integ.get("notes_slides")))
    check("pptx_media", any("image1.png" in m for m in integ.get("media", [])), str(integ.get("media")))
    M.main(["--input", inp3, "--output", out3, "--work", work3, "--phase", "finalize"])
    r3d, _ = M.read_json(os.path.join(out3, "result.json"))
    check("synthetic_status_ok", r3d.get("status") == "ok", str(r3d.get("status")))

    # 4. 幂等：再次 init 不重复记账、不破坏终态
    before = r3d.get("change_log") or []
    M.main(["--input", inp3, "--output", out3, "--work", work3, "--phase", "init"])
    r3e, _ = M.read_json(os.path.join(out3, "result.json"))
    after = r3e.get("change_log") or []
    check("idempotent_changelog", len(after) == len(before) or
          len(after) <= len(before) + 1, "%d->%d" % (len(before), len(after)))

    # 5. 证据逐字定位：精确与模糊
    text = "The model achieved 87.3% accuracy on\n the held-out test set."
    hit = M.locate_quote(text, "87.3% accuracy on the held-out test set")
    check("quote_exact", hit is not None and hit["confidence"] == "exact", str(hit))
    check("quote_verbatim", hit is not None and hit["verbatim"] is True)
    check("quote_lineloc", hit is not None and hit["locator"]["line_start"] == 1
          and hit["locator"]["line_end"] == 2, str(hit))
    fuzzy = M.locate_quote(text, "accuracy on held-out test")
    check("quote_fuzzy_fallback", fuzzy is not None and fuzzy["confidence"] in ("exact", "fuzzy"), str(fuzzy))
    miss = M.locate_quote(text, "totally absent phrase not present anywhere")
    check("quote_miss_none", miss is None, str(miss))

    # 6. 魔数
    check("magic_pdf", M.magic(pdf, "pdf"))
    check("magic_png", M.magic(png, "png"))
    check("magic_pdf_false", M.magic(pptx, "pdf") is False)

    # 7. 状态推导
    check("derive_insufficient", M.derive_status({"sources": []}) == "insufficient_evidence")
    return 0 if FAIL == 0 else 1


def main():
    root = tempfile.mkdtemp(prefix="slides_lite_selftest_")
    try:
        rc = run_all(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print("\n%d PASS, %d FAIL" % (PASS, FAIL))
    return rc


if __name__ == "__main__":
    sys.exit(main())
