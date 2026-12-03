#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 包内自检（退出码 0 为通过）。

覆盖：
  1. happy-path：合成案例 init → check → build → selfcheck 全链路
  2. 确定性：同一 curve_model 连续 build 两次，SVG/PNG/PDF/CSV 字节完全一致
  3. 契约：output_contract 全部键 + 信封字段齐全、status 合法
  4. 鲁棒性：空输入目录、坏 JSON 两种降级，均退出码 0 且落盘合法 result.json

只依赖标准库；不预写正式答案，只用合成案例验证脚本自身可运行。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import hashlib
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402

PY = [sys.executable, "-B"]


def run(args, cwd):
    proc = subprocess.run(
        PY + args, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=120,
    )
    return proc.returncode, proc.stdout, proc.stderr


def make_synthetic_case(root: Path):
    (root / "input").mkdir(parents=True, exist_ok=True)
    (root / "work").mkdir(parents=True, exist_ok=True)
    (root / "output").mkdir(parents=True, exist_ok=True)
    contract = {
        "case_id": "string", "status": "string", "editable_source": "object",
        "export_artifact": "object", "content_map": "array",
        "compliance_checks": "array", "exceptions": "array",
    }
    case = {
        "case_id": "selftest-001",
        "task_instruction": "从 plot.png 恢复两条曲线并重绘为可编辑 SVG。",
        "output_contract": contract,
    }
    (root / "input" / "case.json").write_text(
        json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
    (root / "input" / "task.md").write_text("# 曲线恢复自检任务\n", encoding="utf-8")
    # 生成一张 8x8 红色 PNG（仅作输入材料占位，不参与渲染）
    buf = [[(214, 39, 40) for _ in range(8)] for _ in range(8)]
    (root / "input" / "plot.png").write_bytes(C.png_encode_rgb(8, 8, buf))

    model = {
        "schema_version": C.SCHEMA_VERSION,
        "case_id": "selftest-001",
        "title": "Selftest recovery",
        "source_image": "plot.png",
        "axes": {
            "x": {"label": "Time", "unit": "s", "scale": "linear",
                  "range": [0, 10], "ticks": [0, 2, 4, 6, 8, 10],
                  "calibration": [{"data": 0, "pixel": [70, 520]},
                                  {"data": 10, "pixel": [730, 520]}]},
            "y": {"label": "Signal", "unit": "a.u.", "scale": "linear",
                  "range": [0, 1], "ticks": [0, 0.2, 0.4, 0.6, 0.8, 1.0],
                  "calibration": [{"data": 0, "pixel": [70, 520]},
                                  {"data": 1, "pixel": [70, 90]}]},
        },
        "series": [
            {"id": "s1", "label": "Sample A", "color": "#1f77b4", "marker": "circle",
             "source": {"source_id": "S1", "locator": "px(312,220)", "quote": "stroke #1f77b4",
                        "basis": "pixel"},
             "points": [
                 {"x": 0, "y": 0.0, "pixel": [70, 520],
                  "source": {"source_id": "S1", "locator": "px(70,520)", "quote": "#1f77b4", "basis": "pixel"}},
                 {"x": 2, "y": 0.3, "pixel": [202, 391],
                  "source": {"source_id": "S1", "locator": "px(202,391)", "quote": "#1f77b4", "basis": "pixel"}},
                 {"x": 4, "y": 0.55, "pixel": [334, 283],
                  "source": {"source_id": "S1", "locator": "px(334,283)", "quote": "#1f77b4", "basis": "pixel"}},
                 {"x": 6, "y": 0.74, "pixel": [466, 202],
                  "source": {"source_id": "S1", "locator": "px(466,202)", "quote": "#1f77b4", "basis": "pixel"}},
                 {"x": 8, "y": 0.88, "pixel": [598, 142],
                  "source": {"source_id": "S1", "locator": "px(598,142)", "quote": "#1f77b4", "basis": "pixel"}},
                 {"x": 10, "y": 1.0, "pixel": [730, 90],
                  "source": {"source_id": "S1", "locator": "px(730,90)", "quote": "#1f77b4", "basis": "pixel"}},
             ]},
            {"id": "s2", "label": "Sample B", "color": "#d62728", "marker": "circle",
             "source": {"source_id": "S1", "locator": "px(150,300)", "quote": "stroke #d62728",
                        "basis": "pixel"},
             "points": [
                 {"x": 0, "y": 0.0, "pixel": [70, 520],
                  "source": {"source_id": "S1", "locator": "px(70,520)", "quote": "#d62728", "basis": "pixel"}},
                 {"x": 2, "y": 0.5, "pixel": [202, 305],
                  "source": {"source_id": "S1", "locator": "px(202,305)", "quote": "#d62728", "basis": "pixel"}},
                 {"x": 4, "y": 0.65, "pixel": [334, 240],
                  "source": {"source_id": "S1", "locator": "px(334,240)", "quote": "#d62728", "basis": "pixel"}},
                 {"x": 6, "y": 0.7, "pixel": [466, 219],
                  "source": {"source_id": "S1", "locator": "px(466,219)", "quote": "#d62728", "basis": "pixel"}},
                 {"x": 8, "y": 0.72, "pixel": [598, 210],
                  "source": {"source_id": "S1", "locator": "px(598,210)", "quote": "#d62728", "basis": "pixel"}},
                 {"x": 10, "y": 0.75, "pixel": [730, 197],
                  "source": {"source_id": "S1", "locator": "px(730,197)", "quote": "#d62728", "basis": "pixel"}},
             ]},
        ],
        "legend": [
            {"id": "s1", "label": "Sample A", "color": "#1f77b4"},
            {"id": "s2", "label": "Sample B", "color": "#d62728"},
        ],
    }
    (root / "work" / "curve_model.json").write_text(
        json.dumps(model, ensure_ascii=False, indent=2), encoding="utf-8")
    return contract


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(result: list, label: str):
    ok = True
    for name, cond in result:
        mark = "PASS" if cond else "FAIL"
        if not cond:
            ok = False
        print(f"[{mark}] {label}: {name}")
    return ok


def main() -> int:
    all_ok = True
    tmp = Path(tempfile.mkdtemp(prefix="curve_selftest_"))
    try:
        # ---------- 1. happy-path ----------
        root = tmp / "happy"
        contract = make_synthetic_case(root)
        rc, out, err = run(["main.py", "init", "--input", str(root / "input"),
                            "--work", str(root / "work"), "--output", str(root / "output")], HERE)
        r1 = [
            ("init 退出码 0", rc == 0),
            ("partial result.json 已落盘", (root / "output" / "result.json").is_file()),
        ]
        all_ok &= check(r1, "init")

        rc, out, err = run(["main.py", "check", "--input", str(root / "input"),
                            "--work", str(root / "work"), "--output", str(root / "output")], HERE)
        all_ok &= check([("check 退出码 0", rc == 0)], "check")

        rc, out, err = run(["main.py", "build", "--input", str(root / "input"),
                            "--work", str(root / "work"), "--output", str(root / "output")], HERE)
        result_path = root / "output" / "result.json"
        result = json.loads(result_path.read_text(encoding="utf-8")) if result_path.is_file() else {}
        artifacts = [C.SVG_NAME, C.PNG_NAME, C.PDF_NAME, C.CSV_NAME]
        r2 = [
            ("build 退出码 0", rc == 0),
            ("result.json 可解析", isinstance(result, dict)),
            ("status=complete", result.get("status") == "complete"),
            ("contract 键齐全", all(k in result for k in contract)),
            ("信封字段齐全", all(k in result for k in C.ENVELOPE_KEYS)),
            ("四种产物均落盘", all((root / "output" / f).is_file() for f in artifacts)),
            ("SVG 有 <text>", b"<text" in (root / "output" / C.SVG_NAME).read_bytes()),
            ("SVG 分层", b'id="layer-curves"' in (root / "output" / C.SVG_NAME).read_bytes()),
            ("PNG 魔数", (root / "output" / C.PNG_NAME).read_bytes()[:8] == C.PNG_SIG),
            ("PDF 头", (root / "output" / C.PDF_NAME).read_bytes()[:5] == b"%PDF-"),
        ]
        all_ok &= check(r2, "build")

        rc, out, err = run(["main.py", "selfcheck", "--input", str(root / "input"),
                            "--work", str(root / "work"), "--output", str(root / "output")], HERE)
        all_ok &= check([("selfcheck 退出码 0", rc == 0)], "selfcheck")

        # ---------- 2. determinism：连跑两次 build 比较产物字节 ----------
        out2 = tmp / "happy2"
        out2.mkdir(parents=True, exist_ok=True)
        for tag, od in (("run1", root / "output"), ("run2", out2)):
            run(["main.py", "build", "--input", str(root / "input"),
                 "--work", str(root / "work"), "--output", str(od)], HERE)
        det = []
        for f in artifacts:
            det.append((f"两次 build {f} 字节一致", sha(root / "output" / f) == sha(out2 / f)))
        all_ok &= check(det, "determinism")

        # ---------- 3. 空输入目录 ----------
        empty = tmp / "empty"
        (empty / "input").mkdir(parents=True, exist_ok=True)
        rc, out, err = run(["main.py", "init", "--input", str(empty / "input"),
                            "--work", str(empty / "work"), "--output", str(empty / "output")], HERE)
        eres = json.loads((empty / "output" / "result.json").read_text(encoding="utf-8")) \
            if (empty / "output" / "result.json").is_file() else {}
        all_ok &= check([
            ("空输入 init 退出码 0", rc == 0),
            ("空输入仍落盘 result.json", isinstance(eres, dict)),
            ("空输入 status 合法", eres.get("status") in C.ALLOWED_STATUS),
        ], "empty-input")

        # ---------- 4. 坏 JSON ----------
        bad = tmp / "badjson"
        (bad / "input").mkdir(parents=True, exist_ok=True)
        (bad / "input" / "case.json").write_text("{not valid json", encoding="utf-8")
        rc, out, err = run(["main.py", "init", "--input", str(bad / "input"),
                            "--work", str(bad / "work"), "--output", str(bad / "output")], HERE)
        bres = json.loads((bad / "output" / "result.json").read_text(encoding="utf-8")) \
            if (bad / "output" / "result.json").is_file() else {}
        all_ok &= check([
            ("坏 JSON init 退出码 0", rc == 0),
            ("坏 JSON 落盘合法 result.json", isinstance(bres, dict)),
            ("坏 JSON 记录 error", bool(bres.get("errors"))),
        ], "bad-json")

        print("\nSELFTEST " + ("PASS" if all_ok else "FAIL"))
        return 0 if all_ok else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
