#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 self-test (standard library only, deterministic).

Runs three scenarios in a temporary directory:
  1. empty input  -> scaffold writes result.json (insufficient_evidence), exit 0
  2. broken JSON  -> scaffold writes result.json (input_error flagged), exit 0
  3. synthetic draft -> validate passes, build emits a valid PPTX, finalize
     writes a contract-complete result.json

The synthetic draft is explicitly illustrative, not a prepared answer.
"""

from __future__ import annotations

import json
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402
import main  # noqa: E402


def scenario_empty(tmp: Path) -> bool:
    inp = tmp / "empty-in"
    out = tmp / "empty-out"
    core.ensure_dir(inp)
    code = main.cmd_scaffold(_ns("scaffold", ["--input", str(inp), "--output", str(out)]))
    result, err = core.read_json(out / "result.json")
    ok = (code == 0 and err is None and result.get("case_id") == "unknown-case"
          and result.get("status") == "partial" and isinstance(result.get("sources"), list))
    return ok


def scenario_bad_json(tmp: Path) -> bool:
    inp = tmp / "bad-in"
    out = tmp / "bad-out"
    core.ensure_dir(inp)
    (inp / "case.json").write_text("{not valid json", encoding="utf-8")
    code = main.cmd_scaffold(_ns("scaffold", ["--input", str(inp), "--output", str(out)]))
    result, err = core.read_json(out / "result.json")
    ok = (code == 0 and err is None and isinstance(result.get("errors"), list)
          and any("case.json" in e for e in result.get("errors", [])))
    return ok


def _synthetic_draft() -> dict:
    return {
        "title": "Synthetic demo (not a real case)",
        "audience": "review committee",
        "narrative": ["problem", "method", "result", "conclusion"],
        "slides": [
            {"index": 1, "role": "problem", "claim": "Problem statement (illustrative).",
             "points": ["Motivation.", "Gap."],
             "evidence": [{"source_id": "materials/paper.pdf", "locator": "p1 §1",
                           "quote": "The problem remains open.", "kind": "text",
                           "fidelity": "verbatim"}],
             "speaker_notes": "Frame the gap in one sentence."},
            {"index": 2, "role": "method", "claim": "Method (illustrative).",
             "points": ["Approach A.", "Setup B."],
             "evidence": [{"source_id": "materials/paper.pdf", "locator": "p3 §2",
                           "quote": "We use approach A.", "kind": "text",
                           "fidelity": "verbatim"}],
             "speaker_notes": "Emphasize the key choice."},
            {"index": 3, "role": "result", "claim": "Result 92.4% (illustrative).",
             "points": ["Number 92.4%.", "Trend."],
             "evidence": [{"source_id": "materials/paper.pdf", "locator": "p5 §3 Fig.2",
                           "quote": "accuracy 92.4%", "kind": "figure",
                           "fidelity": "verbatim"}],
             "speaker_notes": "Point at Fig.2."},
            {"index": 4, "role": "conclusion", "claim": "Conclusion (illustrative).",
             "points": ["Takeaway."],
             "evidence": [{"source_id": "materials/paper.pdf", "locator": "p7 §5",
                           "quote": "This work shows the takeaway.", "kind": "text",
                           "fidelity": "verbatim"}],
             "speaker_notes": "Close with the contribution."},
        ],
    }


def scenario_build_finalize(tmp: Path) -> bool:
    draft = _synthetic_draft()
    work = tmp / "work"
    core.ensure_dir(work)
    draft_path = work / "draft.json"
    draft_path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")

    findings = core.validate_draft(draft)
    if any(f["level"] == "error" for f in findings):
        print("draft errors:", findings)
        return False

    pptx_path = work / "presentation.pptx"
    ok, err, info = core.build_pptx(draft, pptx_path, template_path=None)
    if not ok:
        print("build error:", err)
        return False
    ok_v, verr = core.validate_pptx(pptx_path)
    if not ok_v:
        print("pptx invalid:", verr)
        return False

    # fabricate a minimal multi-page PDF for the page-count check
    pdf_path = work / "presentation.pdf"
    pdf_path.write_bytes(_fake_pdf(info.get("slides", 1)))
    pages = core.pdf_page_count(pdf_path)
    if pages != info.get("slides"):
        print("pdf pages:", pages, "expected", info.get("slides"))
        return False

    case = {"case_id": "synthetic-case",
            "output_contract": {"editable_source": "str", "export_artifact": "str",
                                "content_map": "list"}}
    inp = tmp / "case-in"
    out = tmp / "case-out"
    core.ensure_dir(inp)
    core.ensure_dir(out)
    core.write_json(inp / "case.json", case)
    core.write_json(out / "result.json", core.scaffold_result(case))

    code = main.cmd_finalize(_ns("finalize", ["--input", str(inp), "--output", str(out),
                                  "--draft", str(draft_path), "--pptx", str(pptx_path),
                                  "--pdf", str(pdf_path)]))
    result, err = core.read_json(out / "result.json")
    if code != 0 or err is not None:
        print("finalize failed:", err)
        return False
    contract_ok = (result.get("editable_source") == str(pptx_path)
                   and result.get("export_artifact") == str(pdf_path)
                   and isinstance(result.get("content_map"), list)
                   and isinstance(result.get("evidence_map"), list)
                   and len(result.get("evidence_map")) == 4)
    return contract_ok and result.get("status") in ("ok", "partial")


def _fake_pdf(page_count: int) -> bytes:
    body = b""
    for _ in range(page_count):
        body += b"1 0 obj\n<< /Type /Page /Parent 2 0 R >>\nendobj\n"
    return (b"%PDF-1.4\n" + body + b"%%EOF\n")


def _ns(command: str, argv: list[str]):
    return main.build_parser().parse_args([command] + argv)


def main_selftest() -> int:
    failures = []
    with tempfile.TemporaryDirectory(prefix="slides01-selftest-") as tmpdir:
        tmp = Path(tmpdir)
        checks = [
            ("empty-input", scenario_empty(tmp)),
            ("bad-json", scenario_bad_json(tmp)),
            ("build-finalize", scenario_build_finalize(tmp)),
        ]
        for name, passed in checks:
            print(f"[{'PASS' if passed else 'FAIL'}] {name}")
            if not passed:
                failures.append(name)
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main_selftest())
