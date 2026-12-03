#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 自检（仅 Python 标准库，纯临时目录运行）。

覆盖五类健壮性与确定性用例：
  1) 空输入目录    -> 退出 0，写合法 result（insufficient_evidence）
  2) 坏 JSON 输入   -> 记录 errors/degradations，继续处理，不崩溃
  3) 合成最小案例   -> init -> evidence -> finalize 全链路，证据被定位
  4) 幂等 / 确定性  -> 同一输入重复运行，canonical result.json 字节一致
  5) 坏编码与证据定位 -> latin-1 文本可读；locate_evidence 输出确定

运行：python scripts/selftest.py    退出码 0=全部通过。
不产生任何正式测试产物，结束后清理临时目录。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl as core  # noqa: E402
import main  # noqa: E402
import zipfile  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print("  ok    %s" % name)
    else:
        FAILURES.append(name)
        print("  FAIL  %s   %s" % (name, detail))


def _run(phase, indir, outdir, workdir, **kw):
    return main.run_phase(phase, indir, outdir, workdir, kw or {})


def _load(outdir):
    return json.load(open(os.path.join(outdir, "result.json"), encoding="utf-8"))


def _bytes(outdir):
    return open(os.path.join(outdir, "result.json"), "rb").read()


# --------------------------------------------------------------------------- #
def test_empty(tmp):
    print("== 1 empty input ==")
    indir = os.path.join(tmp, "in_empty")
    os.makedirs(indir)
    outdir = os.path.join(tmp, "out_empty")
    workdir = os.path.join(tmp, "work_empty")
    code = _run("init", indir, outdir, workdir)
    check("exit0", code == 0, "code=%s" % code)
    check("result_exists", os.path.isfile(os.path.join(outdir, "result.json")))
    obj = _load(outdir)
    for k in ("case_id", "status", "sources", "uncertainty", "pending_human",
              "change_log", "presentation", "evidence_map", "render_record"):
        check("has_%s" % k, k in obj, "missing %s" % k)
    check("status_insufficient", obj.get("status") == "insufficient_evidence",
          "status=%s" % obj.get("status"))


def test_bad_json(tmp):
    print("== 2 bad JSON ==")
    indir = os.path.join(tmp, "in_bad")
    os.makedirs(indir)
    core.write_text(os.path.join(indir, "case.json"), "{ this is not json")
    core.write_text(os.path.join(indir, "task.md"),
                    "# t\n- challenge_id: `ppt-test-1`\n")
    outdir = os.path.join(tmp, "out_bad")
    workdir = os.path.join(tmp, "work_bad")
    code = _run("init", indir, outdir, workdir)
    check("exit0", code == 0, "code=%s" % code)
    obj = _load(outdir)
    check("case_id_from_task", obj.get("case_id") == "ppt-test-1",
          "case_id=%s" % obj.get("case_id"))
    errs = obj.get("errors", [])
    check("error_recorded", any(e.get("code") == "bad_case_json" for e in errs),
          "errors=%s" % errs)


def test_synthetic(tmp):
    print("== 3 synthetic minimal case (full pipeline) ==")
    indir = os.path.join(tmp, "in_syn")
    os.makedirs(os.path.join(indir, "materials"))
    core.write_json(os.path.join(indir, "case.json"), {
        "case_id": "case-syn-1",
        "output_contract": {"custom_field": "must be preserved"},
    })
    core.write_text(os.path.join(indir, "task.md"),
                    "# 题目\n- challenge_id: `ppt-syn-1`\n")
    paper = ("Abstract.\n"
             "The proposed method achieves 92.3% accuracy on the benchmark.\n"
             "Section 3 describes the model.\n")
    core.write_text(os.path.join(indir, "materials", "paper.txt"), paper)
    outdir = os.path.join(tmp, "out_syn")
    workdir = os.path.join(tmp, "work_syn")
    os.makedirs(os.path.join(workdir, "extracted"))
    core.write_text(os.path.join(workdir, "extracted", "paper.txt"), paper)
    core.write_json(os.path.join(workdir, "evidence_draft.json"), {
        "pages": [{
            "page_index": 0,
            "page_title": "Result",
            "claims": [{
                "claim_id": "c1",
                "claim": "方法在基准上达到 92.3% 精度",
                "type": "result",
                "status": "supported",
                "evidence": [{
                    "quote": "92.3% accuracy on the benchmark",
                }],
            }],
        }],
    })

    check("init_exit0", _run("init", indir, outdir, workdir) == 0)
    check("evidence_exit0", _run("evidence", indir, outdir, workdir) == 0)
    check("finalize_exit0", _run("finalize", indir, outdir, workdir) == 0)

    obj = _load(outdir)
    check("contract_preserved", "custom_field" in obj, "output_contract key missing")
    ev = obj["evidence_map"]["pages"][0]["claims"][0]["evidence"][0]
    check("evidence_found", ev.get("found") is True, "ev=%s" % ev)
    check("evidence_exact", ev.get("matcher") == "exact", "matcher=%s" % ev.get("matcher"))
    check("evidence_locator", ev.get("locator", {}).get("line_start") is not None
          and ev["locator"]["line_start"] >= 1)
    det = obj.get("determinism", {})
    ok, _stored, _re = core.determinism_verify(obj)
    check("seal_verifies", ok is True, "seal=%s" % det)


def test_determinism(tmp):
    print("== 4 idempotency / determinism ==")
    # 复用合成案例目录，若不存在则重建一次。
    indir = os.path.join(tmp, "in_syn")
    outdir = os.path.join(tmp, "out_syn")
    workdir = os.path.join(tmp, "work_syn")
    if not os.path.isfile(os.path.join(outdir, "result.json")):
        test_synthetic(tmp)

    before = _bytes(outdir)
    check("finalize_re_exit0", _run("finalize", indir, outdir, workdir) == 0)
    after = _bytes(outdir)
    check("finalize_idempotent", before == after,
          "bytes differ after re-finalize")

    # init 幂等（另建一个干净输入）。
    indir2 = os.path.join(tmp, "in_idem")
    os.makedirs(indir2)
    core.write_text(os.path.join(indir2, "task.md"), "# t\n- challenge_id: `ppt-x`\n")
    out2 = os.path.join(tmp, "out_idem")
    work2 = os.path.join(tmp, "work_idem")
    _run("init", indir2, out2, work2)
    b1 = _bytes(out2)
    _run("init", indir2, out2, work2)
    b2 = _bytes(out2)
    check("init_idempotent", b1 == b2, "init bytes differ")


def test_encoding_and_locate(tmp):
    print("== 5 bad encoding / deterministic evidence locate ==")
    lp = os.path.join(tmp, "latin.txt")
    with open(lp, "wb") as f:
        f.write("caf\xe9 and r\xe9sum\xe9".encode("latin-1"))
    text, err = core.read_text_robust(lp)
    check("latin_read_ok", err is None and text is not None, "err=%s" % err)
    check("latin_decoded", text is not None and "café" in text, "text=%r" % text)

    sample = "The accuracy is 92.3% on ImageNet.\nSecond line here.\n"
    r1 = core.locate_evidence(sample, "92.3% on ImageNet")
    r2 = core.locate_evidence(sample, "92.3% on ImageNet")
    check("locate_exact", r1.get("matcher") == "exact" and r1.get("found") is True)
    check("locate_deterministic", r1 == r2)
    check("locate_line", r1.get("line_start") == 1 and r1.get("line_end") == 1)
    r3 = core.locate_evidence(sample, "92.3%   on\nImageNet")
    check("locate_normalized", r3.get("matcher") == "normalized" and r3.get("confidence") == 0.8,
          "r3=%s" % r3)
    r4 = core.locate_evidence(sample, "does not exist anywhere")
    check("locate_miss", r4.get("found") is False and r4.get("verbatim") is False)


_RELS = ("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
         "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
         "%s</Relationships>")
_PRES = ("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
         "<p:presentation xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\"/>")
_SLIDE = ("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
          "<p:sld xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\"/>")


def test_pptx_happy(tmp):
    print("== 6 pptx slide->layout->master inheritance (happy path) ==")
    p = os.path.join(tmp, "deck.pptx")
    rels_layout = _RELS % ('<Relationship Id="rId1" '
                           'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" '
                           'Target="../slideLayouts/slideLayout1.xml"/>')
    rels_master = _RELS % ('<Relationship Id="rId1" '
                           'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" '
                           'Target="../slideMasters/slideMaster1.xml"/>')
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("ppt/presentation.xml", _PRES)
        z.writestr("ppt/slides/slide1.xml", _SLIDE)
        z.writestr("ppt/slides/_rels/slide1.xml.rels", rels_layout)
        z.writestr("ppt/slideLayouts/slideLayout1.xml", _SLIDE)
        z.writestr("ppt/slideLayouts/_rels/slideLayout1.xml.rels", rels_master)
        z.writestr("ppt/slideMasters/slideMaster1.xml", _SLIDE)
    integ = core.pptx_integrity(p)
    check("pptx_valid", integ.get("valid") is True)
    check("pptx_slide_count", integ.get("slide_count") == 1, "count=%s" % integ.get("slide_count"))
    check("pptx_layout_map", integ["slide_layout_map"].get("slide1") == "ppt/slideLayouts/slideLayout1.xml",
          "map=%s" % integ["slide_layout_map"])
    check("pptx_master_map", integ["layout_master_map"].get("ppt/slideLayouts/slideLayout1.xml")
          == "ppt/slideMasters/slideMaster1.xml", "map=%s" % integ["layout_master_map"])
    check("pptx_integrity_ok", integ.get("integrity_ok") is True, "errors=%s" % integ.get("errors"))
    scan = core.pptx_overflow_scan(p)
    check("pptx_overflow_scan_runs", isinstance(scan, list), "scan=%s" % scan)


def run_all():
    tmp = tempfile.mkdtemp(prefix="selftest_slides_")
    try:
        test_empty(tmp)
        test_bad_json(tmp)
        test_synthetic(tmp)
        test_determinism(tmp)
        test_encoding_and_locate(tmp)
        test_pptx_happy(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAILURES:
        print("SELFTEST FAILED: %d item(s)" % len(FAILURES))
        for name in FAILURES:
            print("  - %s" % name)
        return 1
    print("SELFTEST PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(run_all())
