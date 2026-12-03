#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 自检脚本（退出码 0 才算通过）。

覆盖四类场景：
  1. 完整合成案例：scaffold → inspect → validate → build-pptx（含模板继承）
     → pdf-preview → pdf-pages → finalize，并断言产物与页数一致；
  2. 坏 JSON 输入不崩溃；
  3. 空输入目录仍写出合法骨架；
  4. 校验器对缺证据的 draft 报 error（证明校验有效）。

所有合成材料都在临时目录内生成并清理，不代表任何正式案例或预写答案。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAIN = HERE / "main.py"

PASS = []
FAIL = []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  [PASS] {name}")
    else:
        FAIL.append(name)
        print(f"  [FAIL] {name} {detail}")


def run(args, cwd=None):
    cp = subprocess.run([sys.executable, "-B", str(MAIN)] + args,
                        cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                        errors="replace")
    out = cp.stdout.strip()
    try:
        data = json.loads(out) if out else {}
    except json.JSONDecodeError:
        data = {"_raw": out}
    return cp.returncode, data


def synthetic_draft(case_id="syn-case"):
    return {
        "case_id": case_id,
        "contract_fill": {
            "editable_source": "presentation.pptx",
            "export_artifact": "presentation.pdf",
            "page_plan": "presentation.pptx",
        },
        "sources": [{"source_id": "materials/fake_paper.txt", "type": "text",
                     "note": "synthetic"}],
        "uncertainty": [],
        "pending_human": [],
        "limitations": ["synthetic case, not a real paper"],
        "degradations": [],
        "change_log": [],
        "slides": [
            {"index": 1, "role": "title", "title": "Demo",
             "claim": "Demo deck", "bullet_points": ["Synthetic self-test"],
             "speaker_notes": "Welcome transition, not repeated text."},
            {"index": 2, "role": "problem", "title": "Problem",
             "claim": "The problem is X.",
             "bullet_points": ["gap 1", "gap 2"],
             "evidence": [{"source_id": "materials/fake_paper.txt", "locator": "p1 L1",
                           "quote": "The problem is X.", "kind": "text",
                           "fidelity": "verbatim", "confidence": "high"}],
             "speaker_notes": "Frame the gap."},
            {"index": 3, "role": "method", "title": "Method",
             "claim": "We used method M.",
             "bullet_points": ["step A", "step B"],
             "evidence": [{"source_id": "materials/fake_paper.txt", "locator": "p1 L2",
                           "quote": "We used method M.", "kind": "method",
                           "fidelity": "verbatim", "confidence": "high"}],
             "speaker_notes": "Why M fits the gap."},
            {"index": 4, "role": "result", "title": "Result",
             "claim": "Accuracy improved by 3.2%.",
             "bullet_points": ["3.2% improvement"],
             "numeric_inference": False,
             "evidence": [{"source_id": "materials/fake_paper.txt", "locator": "p1 L3",
                           "quote": "Accuracy improved by 3.2%.", "kind": "data",
                           "fidelity": "verbatim", "confidence": "high"}],
             "speaker_notes": "Emphasize the 3.2% number."},
            {"index": 5, "role": "conclusion", "title": "Conclusion",
             "claim": "M solves X.",
             "bullet_points": ["takeaway"],
             "evidence": [{"source_id": "materials/fake_paper.txt", "locator": "p1 L4",
                           "quote": "M solves X.", "kind": "text",
                           "fidelity": "verbatim", "confidence": "high"}],
             "speaker_notes": "Close the loop."},
        ],
    }


def write_json(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def full_case(tmp):
    case_dir = tmp / "full"
    in_dir = case_dir / "input"
    out_dir = case_dir / "output"
    work_dir = case_dir / "work"
    in_dir.mkdir(parents=True)
    out_dir.mkdir(parents=True)
    work_dir.mkdir(parents=True)
    write_json(in_dir / "case.json", {
        "case_id": "syn-case",
        "output_contract": {
            "editable_source": None,
            "export_artifact": None,
            "page_plan": None,
        },
    })
    (in_dir / "materials").mkdir()
    (in_dir / "materials" / "fake_paper.txt").write_text(
        "The problem is X.\nWe used method M.\nAccuracy improved by 3.2%.\nM solves X.\n",
        encoding="utf-8")
    draft = synthetic_draft()
    write_json(work_dir / "draft.json", draft)
    return case_dir, in_dir, out_dir, work_dir, draft


def test_full(tmp):
    print("\n[1] full synthetic case")
    case_dir, in_dir, out_dir, work_dir, draft = full_case(tmp)

    code, r = run(["scaffold", "--input", str(in_dir), "--output", str(out_dir)])
    check("scaffold exit 0", code == 0, f"code={code}")
    result = out_dir / "result.json"
    check("result.json exists", result.is_file())
    if result.is_file():
        obj = json.loads(result.read_text(encoding="utf-8"))
        check("scaffold has case_id", obj.get("case_id") == "syn-case")
        check("scaffold has contract keys", set(obj.get("contract", {}).get("keys", [])) ==
              {"editable_source", "export_artifact", "page_plan"})

    code, r = run(["inspect", "--input", str(in_dir)])
    check("inspect exit 0", code == 0)
    check("inspect lists material", any("fake_paper.txt" in m.get("path", "")
                                        for m in r.get("materials", [])))

    code, r = run(["validate", "--draft", str(work_dir / "draft.json")])
    check("validate draft ok", code == 0, json.dumps(r)[:200])

    pptx = out_dir / "presentation.pptx"
    code, r = run(["build-pptx", "--draft", str(work_dir / "draft.json"),
                   "--out", str(pptx)])
    check("build-pptx exit 0", code == 0, json.dumps(r)[:200])
    check("build-pptx 5 slides", r.get("slides") == 5)
    check("pptx validates", r.get("ok") is True, r.get("pptx_validate", ""))

    # 用首轮产物当模板，验证模板继承路径
    pptx2 = out_dir / "presentation2.pptx"
    code, r2 = run(["build-pptx", "--draft", str(work_dir / "draft.json"),
                    "--out", str(pptx2), "--template", str(pptx)])
    check("template build exit 0", code == 0, json.dumps(r2)[:200])
    check("template inherited", r2.get("inherited_template") is True)

    preview = out_dir / "presentation_preview.pdf"
    code, r = run(["pdf-preview", "--draft", str(work_dir / "draft.json"),
                   "--out", str(preview)])
    check("pdf-preview exit 0", code == 0)
    check("preview pages == 5", r.get("pages") == 5)

    code, r = run(["pdf-pages", "--pdf", str(preview)])
    check("pdf-pages == 5", r.get("pages") == 5)

    code, r = run(["finalize", "--input", str(in_dir), "--output", str(out_dir),
                   "--draft", str(work_dir / "draft.json"),
                   "--pptx", str(pptx), "--pdf", str(preview),
                   "--preview", str(preview)])
    check("finalize exit 0", code == 0, json.dumps(r)[:200])
    obj = json.loads(result.read_text(encoding="utf-8"))
    check("finalize status ok", obj.get("status") == "ok", obj.get("status"))
    check("contract keys filled", all(obj.get(k) not in (None, "")
                                      for k in ("editable_source", "export_artifact",
                                                "page_plan")))
    check("evidence_map 5 pages", len(obj.get("evidence_map", [])) == 5)
    check("report.md exists", (out_dir / "report.md").is_file())


def test_bad_json(tmp):
    print("\n[2] bad case.json does not crash")
    case_dir = tmp / "bad"
    in_dir = case_dir / "input"
    out_dir = case_dir / "output"
    in_dir.mkdir(parents=True)
    out_dir.mkdir(parents=True)
    (in_dir / "case.json").write_text("{not json", encoding="utf-8")
    code, r = run(["scaffold", "--input", str(in_dir), "--output", str(out_dir)])
    check("bad-json scaffold exit 0", code == 0, f"code={code}")
    result = out_dir / "result.json"
    check("bad-json result exists", result.is_file())
    if result.is_file():
        obj = json.loads(result.read_text(encoding="utf-8"))
        check("bad-json errors recorded", len(obj.get("errors", [])) >= 1)


def test_empty_dir(tmp):
    print("\n[3] empty input dir")
    case_dir = tmp / "empty"
    in_dir = case_dir / "input"
    out_dir = case_dir / "output"
    in_dir.mkdir(parents=True)
    out_dir.mkdir(parents=True)
    code, r = run(["scaffold", "--input", str(in_dir), "--output", str(out_dir)])
    check("empty scaffold exit 0", code == 0, f"code={code}")
    result = out_dir / "result.json"
    check("empty result exists", result.is_file())
    if result.is_file():
        obj = json.loads(result.read_text(encoding="utf-8"))
        check("empty uses fallback contract", obj.get("contract", {}).get("degraded") is True)
        check("empty has case_id", isinstance(obj.get("case_id"), str))


def test_validator_rejects(tmp):
    print("\n[4] validator rejects evidence-less draft")
    case_dir = tmp / "reject"
    work_dir = case_dir / "work"
    work_dir.mkdir(parents=True)
    draft = synthetic_draft()
    draft["slides"][3]["evidence"] = []  # 去掉 result 页证据
    write_json(work_dir / "draft.json", draft)
    code, r = run(["validate", "--draft", str(work_dir / "draft.json")])
    check("validator exit 1 on missing evidence", code == 1, f"code={code}")
    check("validator reports error", any(f.get("level") == "error"
                                         for f in r.get("findings", [])))


def main():
    tmp = Path(tempfile.mkdtemp(prefix="slides01-selftest-"))
    try:
        test_full(tmp)
        test_bad_json(tmp)
        test_empty_dir(tmp)
        test_validator_rejects(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\nselftest: {len(PASS)} passed, {len(FAIL)} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
