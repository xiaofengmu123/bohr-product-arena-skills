#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 包体自检（交付前运行，退出码 0 为通过）。

在临时目录构造一个最小合成案例（含 SVG 图稿 + case.json + output_contract），
端到端跑一遍 init → extract → apply → export → finalize → selfcheck，
机械校验：result.json 契约键齐全、SVG 可编辑文字、PNG 魔数、PDF 头、证据溯源。

只依赖 Python 标准库；不预写正式案例答案，也不伪造评测分数。
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG_ROOT = HERE.parent
MAIN = HERE / "main.py"

SAMPLE_SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="640" height="400">
  <g id="layer-1">
    <rect x="20" y="20" width="240" height="120" fill="#eef3fa"/>
    <text id="t1" x="40" y="80" font-size="20" font-family="Arial">Tube Furnance</text>
    <text id="t2" x="40" y="140" font-size="16" font-family="Arial">退火 1050℃ 30 min</text>
  </g>
</svg>
"""

CASE = {
    "case_id": "selftest-case",
    "task_instruction": "修正图稿文字并做中英双语排版",
    "output_contract": [
        "case_id", "status", "editable_source", "export_artifact",
        "content_map", "compliance_checks", "exceptions",
    ],
}

EDIT_SPEC = {
    "kind": "text_correction_bilingual",
    "source_ref": "S2",
    "layout": {"width": 640, "height": 400},
    "items": [
        {
            "id": "t1", "svg_id": "t1",
            "original": "Tube Furnance",
            "corrected_en": "Tube Furnace",
            "corrected_zh": "管式炉",
            "error_kind": "spelling",
            "confidence": "confirmed",
            "locator": "S2:figure.svg#t1",
            "quote": "Tube Furnance",
            "layout_mode": "stack",
        },
        {
            "id": "t2", "svg_id": "t2",
            "original": "退火 1050℃ 30 min",
            "corrected_en": "Annealing 1050 \u00b0C 30 min",
            "corrected_zh": "退火 1050 ℃ 30 分钟",
            "error_kind": "unit_format",
            "confidence": "inferred",
            "locator": "S2:figure.svg#t2",
            "quote": "退火 1050℃ 30 min",
            "layout_mode": "stack",
        },
    ],
}


def run(cmd: list, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", **kw)


def main() -> int:
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "input").mkdir()
        (root / "input" / "case.json").write_text(
            json.dumps(CASE, ensure_ascii=False), encoding="utf-8")
        (root / "input" / "figure.svg").write_text(SAMPLE_SVG, encoding="utf-8")
        work = root / "work"
        out = root / "output"
        # 显式建目录：避免依赖子进程参数编码，保证本脚本自身写文件一定成功
        work.mkdir(parents=True, exist_ok=True)
        out.mkdir(parents=True, exist_ok=True)

        def cmd(sub: str, *extra: str) -> list:
            # 子命令必须放在最前（argparse 子解析器约定）
            return [sys.executable, str(MAIN), sub,
                    "--input", str(root / "input"),
                    "--work", str(work), "--output", str(out), *extra]

        r = run(cmd("init"))
        if r.returncode != 0 or not (out / "result.json").is_file():
            failures.append(f"init 失败: rc={r.returncode} stderr={r.stderr[:200]}")

        r = run(cmd("extract"))
        report = work / "extraction_report.json"
        if r.returncode != 0 or not report.is_file():
            failures.append("extract 失败")

        (work / "edit_spec.json").write_text(
            json.dumps(EDIT_SPEC, ensure_ascii=False), encoding="utf-8")
        r = run(cmd("apply"))
        svg_path = out / "figure_bilingual.svg"
        if r.returncode != 0 or not svg_path.is_file():
            failures.append(f"apply 失败: rc={r.returncode} stderr={r.stderr[:200]}")
        elif "Tube Furnace" not in svg_path.read_text(encoding="utf-8"):
            failures.append("apply 未写入修正后的英文标签")

        r = run(cmd("export"))
        if r.returncode != 0:
            failures.append("export 失败")

        r = run(cmd("finalize"))
        if r.returncode != 0:
            failures.append("finalize 失败")

        r = run(cmd("selfcheck"))
        if r.returncode != 0:
            failures.append("selfcheck 失败")

        # 产物级机械校验
        res, err = _load_json(out / "result.json")
        if err:
            failures.append(f"result.json 不可解析: {err}")
        else:
            for key in CASE["output_contract"]:
                if key not in res:
                    failures.append(f"result.json 缺契约键: {key}")
            if res.get("case_id") != CASE["case_id"]:
                failures.append("case_id 不一致")
            if not res.get("content_map"):
                failures.append("content_map 为空（应含 2 条修正）")
            for c in res.get("content_map", []):
                if not c.get("locator") or not c.get("quote"):
                    failures.append(f"content_map 缺证据: {c.get('id')}")

        png = out / "figure_bilingual.png"
        if not _png_ok(png):
            failures.append("PNG 魔数或 IHDR 不合法")
        pdf = out / "figure_bilingual.pdf"
        if not pdf.is_file() or pdf.read_bytes()[:5] != b"%PDF-":
            failures.append("PDF 头不合法")

    if failures:
        print("SELFTEST FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("SELFTEST PASS")
    return 0


def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8")), ""
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)


def _png_ok(path: Path) -> bool:
    try:
        raw = path.read_bytes()
    except OSError:
        return False
    return (len(raw) >= 24 and raw[:8] == b"\x89PNG\r\n\x1a\n"
            and raw[12:16] == b"IHDR")


if __name__ == "__main__":
    sys.exit(main())
