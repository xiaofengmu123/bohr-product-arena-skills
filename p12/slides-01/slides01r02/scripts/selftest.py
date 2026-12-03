#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 自检脚本（仅标准库，无网络）。全部在临时目录内运行，不写正式产物。

覆盖：
  A. main.py --help 退出码 0；
  B. scaffold 在坏 JSON/缺 JSON 时不崩溃并落盘合法骨架；
  C. 契约发现与回填（不假设 output_contract 字段名）；
  D. draft 校验（证据溯源硬性项、数值命中、role 集合）；
  E. from-scratch 与 template 两种路径都能生成可打开 pptx（页数一致、备注存在）；
  F. 预算台账 checkpoint 的硬停止线/请求超限告警。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MAIN = ROOT / "main.py"

SAMPLE_CASE = {
    "case_id": "selftest-case",
    "output_contract": {
        "editable_source": "path",
        "export_artifact": "path",
        "content_map": "list",
        "compliance_checks": "list",
        "exceptions": "list",
    },
}

SAMPLE_DRAFT = {
    "meta": {"title": "Self-test deck", "audience": "internal", "slide_limit": 3},
    "slides": [
        {
            "index": 1,
            "role": "problem",
            "title": "研究问题",
            "claim": "该材料围绕一个可证伪的问题展开。",
            "bullets": ["问题背景", "现有缺口"],
            "evidence": [{
                "source_id": "materials/paper.pdf",
                "locator": "p1 §1",
                "quote": "Here the gap is explicitly stated.",
                "kind": "text",
                "fidelity": "verbatim",
                "uncertain": False,
            }],
            "numeric_inference": False,
            "speaker_notes": ["过渡：先讲背景，再讲缺口。"],
        },
        {
            "index": 2,
            "role": "method",
            "title": "方法",
            "claim": "采用标准方法，其中速率约为 2.5 µm/s。",
            "bullets": ["关键步骤"],
            "evidence": [{
                "source_id": "materials/paper.pdf",
                "locator": "p3 §2 Fig.1",
                "quote": "the rate was 2.5 µm/s",
                "kind": "figure",
                "fidelity": "verbatim",
                "uncertain": False,
            }],
            "numeric_inference": False,
            "speaker_notes": ["强调方法边界。"],
        },
        {
            "index": 3,
            "role": "conclusion",
            "title": "结论",
            "claim": "结论与证据一致。",
            "bullets": ["结论一"],
            "evidence": [{
                "source_id": "materials/paper.pdf",
                "locator": "p5 §4",
                "quote": "the conclusion follows from the evidence",
                "kind": "text",
                "fidelity": "paraphrase",
                "uncertain": False,
            }],
            "numeric_inference": False,
            "speaker_notes": ["收束主线。"],
        },
    ],
}


def run(*args, cwd=None):
    return subprocess.run(
        [sys.executable, "-B", str(MAIN), *args],
        cwd=str(cwd) if cwd else str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _make_input(root: Path, case=None):
    (root / "input").mkdir(parents=True, exist_ok=True)
    (root / "input" / "case.json").write_text(
        json.dumps(case if case is not None else SAMPLE_CASE), encoding="utf-8"
    )
    (root / "input" / "task.md").write_text("# task\nmake slides\n", encoding="utf-8")


def test_help():
    r = run("--help")
    assert r.returncode == 0, r.stderr


def test_scaffold_and_contract():
    root = Path(tempfile.mkdtemp(prefix="s01selftest"))
    _make_input(root)
    r = run("scaffold", "--input", str(root / "input"), "--output", str(root / "output"))
    assert r.returncode == 0, r.stdout + r.stderr
    res = json.loads((root / "output" / "result.json").read_text(encoding="utf-8"))
    assert res["case_id"] == "selftest-case"
    for k in SAMPLE_CASE["output_contract"]:
        assert k in res, k
    for k in ("status", "sources", "uncertainty", "change_log", "runtime"):
        assert k in res, k
    shutil.rmtree(root, ignore_errors=True)


def test_bad_json_no_crash():
    root = Path(tempfile.mkdtemp(prefix="s01selftest"))
    (root / "input").mkdir(parents=True)
    (root / "input" / "case.json").write_text("{ not json", encoding="utf-8")
    r = run("scaffold", "--input", str(root / "input"), "--output", str(root / "output"))
    assert r.returncode == 0, r.stdout + r.stderr
    res = json.loads((root / "output" / "result.json").read_text(encoding="utf-8"))
    assert res["case_id"] == "unknown-case"
    assert res.get("errors"), "坏 JSON 应记录 errors"
    shutil.rmtree(root, ignore_errors=True)


def test_validate_and_build():
    root = Path(tempfile.mkdtemp(prefix="s01selftest"))
    _make_input(root)
    draft_p = root / "draft.json"
    draft_p.write_text(json.dumps(SAMPLE_DRAFT, ensure_ascii=False), encoding="utf-8")

    r = run("validate", "--draft", str(draft_p))
    assert r.returncode == 0, r.stdout + r.stderr

    pptx = root / "deck.pptx"
    r = run("build-pptx", "--draft", str(draft_p), "--out", str(pptx))
    assert r.returncode == 0, r.stdout + r.stderr
    with zipfile.ZipFile(pptx) as z:
        names = z.namelist()
        assert "ppt/presentation.xml" in names
        slides = [n for n in names if n.startswith("ppt/slides/slide") and n.endswith(".xml")]
        assert len(slides) == 3, slides
        assert any("notesSlides/notesSlide" in n for n in names)

    # template 路径：复制 from-scratch 产物作为模板，再追加一页
    tpl = root / "template.pptx"
    shutil.copyfile(pptx, tpl)
    pptx2 = root / "deck2.pptx"
    r = run("build-pptx", "--draft", str(draft_p), "--out", str(pptx2), "--template", str(tpl))
    assert r.returncode == 0, r.stdout + r.stderr
    with zipfile.ZipFile(pptx2) as z:
        names = z.namelist()
        slides = [n for n in names if n.startswith("ppt/slides/slide") and n.endswith(".xml")]
        assert len(slides) == 6, slides  # 模板 3 页 + 追加 3 页

    r = run("finalize", "--input", str(root / "input"), "--output", str(root / "output"),
            "--draft", str(draft_p), "--pptx", str(pptx))
    assert r.returncode == 0, r.stdout + r.stderr
    res = json.loads((root / "output" / "result.json").read_text(encoding="utf-8"))
    assert res["case_id"] == "selftest-case"
    assert res["status"] == "ok"
    assert len(res["evidence_map"]) == 3
    assert res["editable_source"] == str(pptx)
    shutil.rmtree(root, ignore_errors=True)


def test_checkpoint():
    root = Path(tempfile.mkdtemp(prefix="s01selftest"))
    _make_input(root)
    out = root / "output"
    out.mkdir()
    (out / "result.json").write_text("{}", encoding="utf-8")
    r = run("checkpoint", "--phase", "0", "--seconds", "200", "--requests", "2",
            "--work", str(root / "work"), "--output", str(out))
    assert r.returncode == 0, r.stdout + r.stderr
    state = json.loads((root / "work" / "state.json").read_text(encoding="utf-8"))
    assert state["scaffold_done"] is True
    assert any("150s" in w for w in state["warnings"]), state
    r = run("checkpoint", "--phase", "3", "--seconds", "850", "--requests", "50",
            "--work", str(root / "work"), "--output", str(out))
    state = json.loads((root / "work" / "state.json").read_text(encoding="utf-8"))
    assert any("90s" in w for w in state["warnings"]), state
    shutil.rmtree(root, ignore_errors=True)


def main():
    tests = [test_help, test_scaffold_and_contract, test_bad_json_no_crash,
             test_validate_and_build, test_checkpoint]
    for t in tests:
        t()
        print(f"PASS {t.__name__}")
    print("ALL PASS")


if __name__ == "__main__":
    main()
