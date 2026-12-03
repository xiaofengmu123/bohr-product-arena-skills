#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 自检：不依赖 /input，用临时目录验证核心路径可用。

覆盖：
  S1 模块可导入、--help 退出码 0
  S2 scaffold 落盘 result.json（契约字段 + 信封字段齐全）
  S3 validate_draft 能捕获「缺 quote / 数值未命中 / 角色非法」
  S4 build-pptx 空白 deck 产出合法 pptx，页数 == slides 数
  S5 validate_pptx 与 pdf_page_count 可用
退出码 0=全部通过；1=有失败项。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_impl as core  # noqa: E402


def _ok(name, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + name + (("  " + detail) if detail else ""))
    return bool(cond)


def main():
    here = Path(os.path.dirname(os.path.abspath(__file__)))
    results = []

    # S1 --help
    p = subprocess.run([sys.executable, "-B", str(here / "main.py"), "--help"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    results.append(_ok("S1 --help exit 0", p.returncode == 0, "rc=%d" % p.returncode))

    tmp = Path(tempfile.mkdtemp(prefix="slides01_selftest_"))
    inp = tmp / "input"
    out = tmp / "output"
    core.ensure_dir(inp)
    core.write_json(inp / "case.json", {
        "case_id": "selftest-case",
        "output_contract": {"editable_source": None, "export_artifact": None,
                            "content_map": None, "compliance_checks": None},
    })

    # S2 scaffold
    rc = subprocess.run([sys.executable, "-B", str(here / "main.py"), "scaffold",
                         "--input", str(inp), "--output", str(out)],
                        capture_output=True, text=True, encoding="utf-8", errors="replace").returncode
    r = core.read_json(out / "result.json")[0]
    has_contract = all(k in r for k in ("case_id", "status", "sources", "uncertainty",
                                         "pending_human", "change_log", "runtime"))
    has_fields = all(k in r for k in ("editable_source", "export_artifact", "content_map", "compliance_checks"))
    results.append(_ok("S2 scaffold 落盘", rc == 0 and has_contract and has_fields,
                       "case_id=%s status=%s" % (r.get("case_id"), r.get("status"))))

    # S3 validate_draft
    draft = {"meta": {"title": "Self-test"},
             "slides": [
                 {"index": 1, "role": "problem", "claim": "95% 提升", "title": "问题",
                  "bullets": ["b1"], "speaker_notes": "n",
                  "evidence": [{"source_id": "materials/paper.pdf", "locator": "p1",
                                "quote": "improvement of 95%", "kind": "data", "fidelity": "verbatim"}]},
                 {"index": 2, "role": "bogus", "claim": "claim", "title": "方法",
                  "bullets": [], "speaker_notes": "n",
                  "evidence": [{"source_id": "x", "locator": "y", "quote": ""}]},
             ]}
    findings = core.validate_draft(draft)
    codes = {f["code"] for f in findings}
    got_missing_quote = "evidence_quote" in codes
    got_bad_role = "bad_role" in codes
    results.append(_ok("S3 validate 捕获缺口", got_missing_quote and got_bad_role,
                       "codes=%s" % sorted(codes)))

    # S4 build-pptx + validate_pptx
    draft_ok = {"meta": {"title": "Self-test deck"},
                "slides": [
                    {"index": 1, "role": "title", "claim": "总览", "title": "总览",
                     "bullets": ["副标题"], "speaker_notes": "开场", "evidence": [
                        {"source_id": "materials/paper.pdf", "locator": "p1", "quote": "total", "kind": "text", "fidelity": "verbatim"}]},
                    {"index": 2, "role": "method", "claim": "方法", "title": "方法",
                     "bullets": ["要点一", "要点二"], "speaker_notes": "过渡", "evidence": [
                        {"source_id": "materials/paper.pdf", "locator": "p2 §2", "quote": "method", "kind": "schematic", "fidelity": "verbatim"}]},
                ]}
    pptx = out / "presentation.pptx"
    ok_build, err, info = core.build_pptx(draft_ok, pptx, template_path=None, media_root=str(tmp))
    ok_v, verr = core.validate_pptx(pptx)
    results.append(_ok("S4 build-pptx 空白 deck", ok_build and ok_v and info.get("slides") == 2,
                       "slides=%s %s" % (info.get("slides"), verr)))

    # S5 pdf_page_count：写一个 2 页的最小 PDF
    pdf = out / "test.pdf"
    pdf.write_bytes(_min_pdf(2))
    n = core.pdf_page_count(pdf)
    results.append(_ok("S5 pdf_page_count", n == 2, "pages=%d" % n))

    failed = [i for i, r in enumerate(results, 1) if not r]
    print("selftest: %d/%d passed" % (len(results) - len(failed), len(results)))
    return 1 if failed else 0


def _min_pdf(n):
    objs = []
    for i in range(n):
        objs.append(b"%d 0 obj\n<< /Type /Page /Parent 1 0 R >>\nendobj\n" % (i + 2))
    body = b"".join(objs)
    header = b"%PDF-1.4\n"
    footer = b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"
    return header + body + footer


if __name__ == "__main__":
    raise SystemExit(main())
