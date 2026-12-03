#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 自检脚本（纯 Python 标准库，仅在临时目录运行，不产生正式测试产物）。

覆盖四类健壮性：
  1. 空输入目录：退出码 0，写 insufficient_evidence 合法结果，不抛异常。
  2. 坏 JSON：捕获并记录 errors/degradations，仍产出合法 result.json。
  3. 合成最小案例：init→evidence→validate→finalize 全链路可跑，pptx 结构检查通过。
  4. 幂等：init 重复运行 change_log 去重，结果一致。

用法：python scripts/selftest.py；退出码 0=全部通过，非 0=有失败。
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

import main as entry  # noqa: E402

FAILED = []


def check(name, cond, detail=""):
    if cond:
        print("PASS  %-28s %s" % (name, detail))
    else:
        print("FAIL  %-28s %s" % (name, detail))
        FAILED.append(name)


def _write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


def _build_minimal_pptx(path):
    """构造仅含母版/版式关系的最小 pptx，供 inspect_pptx 检查（非正式答案）。"""
    slide_xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                 '<p:cSld><p:spTree><p:sp><p:nvSpPr><p:cNvPr id="2" name="Title"/>'
                 '<p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:txBody><a:bodyPr/><a:lstStyle/>'
                 '<a:p><a:r><a:t>Example</a:t></a:r></a:p></p:txBody></p:sp>'
                 '</p:spTree></p:cSld></p:sld>')
    slide_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                  '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                  '<Relationship Id="rId1" '
                  'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" '
                  'Target="../slideLayouts/slideLayout1.xml"/></Relationships>')
    pres_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" '
                 'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" '
                 'Target="slideMasters/slideMaster1.xml"/>'
                 '<Relationship Id="rId2" '
                 'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
                 'Target="slides/slide1.xml"/></Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("ppt/slides/slide1.xml", slide_xml)
        zf.writestr("ppt/slides/_rels/slide1.xml.rels", slide_rels)
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels)


def test_empty_input(tmp):
    ind, out, work = tmp + "/in", tmp + "/out", tmp + "/work"
    os.makedirs(ind)
    rc = entry.main(["--phase", "init", "--input", ind, "--output", out, "--work", work])
    r = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("empty_input.exit0", rc == 0, "rc=%d" % rc)
    check("empty_input.status", r.get("status") == "insufficient_evidence",
          r.get("status"))
    check("empty_input.limitation", any(l["code"] == "no_input"
                                        for l in r.get("limitations", [])),
          "limitations=%d" % len(r.get("limitations", [])))


def test_bad_json(tmp):
    ind, out, work = tmp + "/in", tmp + "/out", tmp + "/work"
    _write(os.path.join(ind, "case.json"), "{not valid json")
    _write(os.path.join(ind, "task.md"), "# task\nchallenge_id: `ppt-test`\n")
    rc = entry.main(["--phase", "init", "--input", ind, "--output", out, "--work", work])
    r = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("bad_json.exit0", rc == 0, "rc=%d" % rc)
    check("bad_json.error_recorded", any(e["code"] == "bad_case_json"
                                         for e in r.get("errors", [])),
          "errors=%d" % len(r.get("errors", [])))
    check("bad_json.result_valid", isinstance(r.get("presentation"), dict)
          and isinstance(r.get("evidence_map"), dict),
          "presentation=%s" % type(r.get("presentation")).__name__)


def test_synthetic(tmp):
    ind, out, work = tmp + "/in", tmp + "/out", tmp + "/work"
    _write(os.path.join(ind, "case.json"),
           json.dumps({"case_id": "ppt-selftest-001",
                       "output_contract": {"presentation": {},
                                           "evidence_map": {},
                                           "render_record": {}}}))
    _write(os.path.join(ind, "task.md"),
           "# 学术 PPT\nchallenge_id: `ppt-selftest-001`\n")
    paper = "We measured a peak efficiency of 23.4%. The method is robust.\n"
    _write(os.path.join(ind, "materials", "paper.txt"), paper)
    _write(os.path.join(work, "extracted", "paper.txt"), paper)
    _write(os.path.join(work, "page_plan.json"),
           json.dumps({"pages": [{
               "index": 1, "title": "Results",
               "claims": [{"claim_id": "c1", "claim": "efficiency 23.4%",
                           "type": "result", "quote": "peak efficiency of 23.4%",
                           "source": "paper.txt", "page": 1}],
           }]}))

    rc = entry.main(["--phase", "all", "--input", ind, "--output", out, "--work", work])
    r = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("synthetic.exit0", rc == 0, "rc=%d" % rc)
    check("synthetic.case_id", r.get("case_id") == "ppt-selftest-001", r.get("case_id"))
    check("synthetic.contract_preserved",
          all(k in r for k in ("presentation", "evidence_map", "render_record")),
          "keys=%s" % sorted(r.keys()))

    # 再次跑 validate，验证 pptx 结构检查
    pptx = os.path.join(out, "deck.pptx")
    _build_minimal_pptx(pptx)
    rc2 = entry.main(["--phase", "validate", "--input", ind, "--output", out,
                      "--work", work, "--pptx", pptx])
    r2 = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    integ = r2.get("render_record", {}).get("integrity") or {}
    check("synthetic.validate.exit0", rc2 == 0, "rc=%d" % rc2)
    check("synthetic.pptx_valid", integ.get("valid") is True,
          "valid=%s slide_count=%s" % (integ.get("valid"), integ.get("slide_count")))


def test_idempotent(tmp):
    ind, out, work = tmp + "/in", tmp + "/out", tmp + "/work"
    _write(os.path.join(ind, "case.json"), json.dumps({"case_id": "ppt-idem-002"}))
    _write(os.path.join(ind, "task.md"), "# t\nchallenge_id: `ppt-idem-002`\n")
    entry.main(["--phase", "init", "--input", ind, "--output", out, "--work", work])
    r1 = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    entry.main(["--phase", "init", "--input", ind, "--output", out, "--work", work])
    r2 = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("idempotent.change_log_dedup", len(r1.get("change_log", [])) == len(r2.get("change_log", [])),
          "log1=%d log2=%d" % (len(r1.get("change_log", [])), len(r2.get("change_log", []))))
    check("idempotent.case_id_same", r1.get("case_id") == r2.get("case_id"),
          r1.get("case_id"))


def main():
    tmp = tempfile.mkdtemp(prefix="selftest_ppt_")
    try:
        test_empty_input(os.path.join(tmp, "empty"))
        test_bad_json(os.path.join(tmp, "badjson"))
        test_synthetic(os.path.join(tmp, "synthetic"))
        test_idempotent(os.path.join(tmp, "idem"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if FAILED:
        print("\n%d check(s) failed: %s" % (len(FAILED), ", ".join(FAILED)))
        return 1
    print("\nAll selftest checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
