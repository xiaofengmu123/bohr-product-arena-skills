#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""errorbar-sample-counter 端到端自检（提交前运行：python -B scripts/selftest.py）。

覆盖：
  1) 主路径 init → check → build：result.json 契约键齐全、case_id 保留、产物真实可解析、
     误差线与 n 标注、content_map ↔ SVG 一一对应；
  2) 兜底：不写工作稿直接 build → status=partial + degradations 说明缺口，exit 0；
  3) 空输入目录 → exit 0 + status=input_error/partial；
  4) 坏 JSON → exit 0 + errors 记录原因；
  5) 两次运行一致性（除 runtime 外 result.json 业务字段一致，SVG/PNG/PDF 逐字节一致）。

退出码：0 = 全部通过；1 = 有 FAIL。全部在临时目录运行，不污染包。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAIN = HERE / "main.py"

CONTRACT = {
    "case_id": "string，原样回填",
    "status": "ok | partial | insufficient_evidence | input_error",
    "editable_source": "对象：可编辑 SVG 源",
    "export_artifact": "对象：PNG/PDF 导出件",
    "content_map": "数组：分组/误差线/样本计数溯源",
    "compliance_checks": "数组：合规检查",
    "exceptions": "数组：降级说明",
}

DRAFT = {
    "title": "Example: 处理组显著升高（含误差线）",
    "kind": "bar",
    "x_label": "Group",
    "y_label": "Fluorescence (a.u.)",
    "unit": "a.u.",
    "error_type": "SD",
    "groups": [
        {"id": "g1", "label": "Control", "mean": 12.5, "error": 1.8, "n": 6,
         "raw_mean": "12.5", "raw_error": "1.8", "raw_n": "6",
         "source": {"source_id": "S2", "locator": "line.2", "quote": "Control,12.5,1.8,6"}},
        {"id": "g2", "label": "Treatment", "mean": 18.2, "error": 2.4, "n": 8,
         "raw_mean": "18.2", "raw_error": "2.4", "raw_n": "8",
         "source": {"source_id": "S2", "locator": "line.3", "quote": "Treatment,18.2,2.4,8"}},
    ],
    "data_points": [],
    "nodes": [],
}


def run(args):
    return subprocess.run([sys.executable, "-B", str(MAIN)] + args,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=120)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def make_case(root: Path, with_case: bool = True, bad_case: bool = False):
    inp = root / "input"
    work = root / "work"
    out = root / "output"
    for d in (inp, work, out):
        d.mkdir(parents=True, exist_ok=True)
    if with_case and not bad_case:
        (inp / "case.json").write_text(json.dumps({
            "case_id": "selfcase-001",
            "task_instruction": "根据 data.csv 绘制带误差线（SD）与样本计数 n 的柱状图。",
            "output_contract": CONTRACT,
        }, ensure_ascii=False), encoding="utf-8")
    elif bad_case:
        (inp / "case.json").write_text('{"case_id": "broken", ', encoding="utf-8")
    (inp / "task.md").write_text(
        "示例：绘制分组均值误差线图。\n", encoding="utf-8")
    (inp / "data.csv").write_text(
        "Group,Mean,SD,n\nControl,12.5,1.8,6\nTreatment,18.2,2.4,8\n", encoding="utf-8")
    return inp, work, out


def _png_size(path: Path):
    raw = path.read_bytes()
    if len(raw) < 24 or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
        return (0, 0)
    return struct.unpack(">II", raw[16:24])


def _pdf_pages(path: Path):
    raw = path.read_bytes()
    return raw.count(b"/Type /Page") - raw.count(b"/Type /Pages")


def _sha(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    results = []

    def add(name, ok, detail=""):
        results.append((name, bool(ok), detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}{(': ' + detail) if detail else ''}")

    root = Path(tempfile.mkdtemp(prefix="errbar_selftest_"))
    try:
        # 1) 主路径
        inp, work, out = make_case(root / "main")
        p = run(["init", "--input", str(inp), "--work", str(work), "--output", str(out)])
        add("init.exit", p.returncode == 0, f"exit={p.returncode}")
        init_result = load(out / "result.json")
        add("init.partial.contract",
            all(k in init_result for k in CONTRACT) and init_result["case_id"] == "selfcase-001")
        (work / "draft.json").write_text(json.dumps(DRAFT, ensure_ascii=False), encoding="utf-8")
        p = run(["check", "--input", str(inp), "--work", str(work), "--output", str(out)])
        report = load(work / "check_report.json")
        add("check.fail_zero", p.returncode == 0 and report["fail"] == 0, f"fail={report['fail']}")
        p = run(["build", "--input", str(inp), "--work", str(work), "--output", str(out)])
        add("build.exit", p.returncode == 0, f"exit={p.returncode}")
        result = load(out / "result.json")
        add("build.contract", all(k in result for k in CONTRACT), "契约键齐全")
        add("build.case_id", result.get("case_id") == "selfcase-001")
        add("build.status", result.get("status") == "ok", f"status={result.get('status')}")
        svg = (out / "figure.svg").read_text(encoding="utf-8")
        add("svg.errorbar", 'id="errbar-g1"' in svg and 'id="errbar-g2"' in svg, "误差线 id 存在")
        add("svg.caps", 'id="errcap-g1-hi"' in svg and 'id="errcap-g2-lo"' in svg, "端帽存在")
        add("svg.nlabel", 'id="nlabel-g1"' in svg and 'id="nlabel-g2"' in svg, "n 标注存在")
        add("svg.text", svg.count("<text") >= 5, f"<text> 数={svg.count('<text')}")
        cm_ids = {c["id"] for c in result.get("content_map", []) if isinstance(c, dict)}
        svg_ids = set(__import__("re").findall(r'id="([^"]+)"', svg))
        add("content_map.ids", cm_ids <= svg_ids, f"缺失 {sorted(cm_ids - svg_ids)[:3]}")
        add("png.ihdr", _png_size(out / "figure.png")[0] > 0, str(_png_size(out / "figure.png")))
        add("pdf.pages", _pdf_pages(out / "figure.pdf") == 1, f"pages={_pdf_pages(out / 'figure.pdf')}")
        add("change_log.present", isinstance(result.get("change_log"), list) and len(result["change_log"]) >= 2,
            f"{len(result.get('change_log', []))} 条")

        # 2) 兜底：不写工作稿直接 build
        inp2, work2, out2 = make_case(root / "fallback")
        run(["init", "--input", str(inp2), "--work", str(work2), "--output", str(out2)])
        p = run(["build", "--input", str(inp2), "--work", str(work2), "--output", str(out2)])
        r2 = load(out2 / "result.json")
        add("fallback.build", p.returncode == 0 and r2.get("status") == "partial", f"status={r2.get('status')}")
        add("fallback.note", isinstance(r2.get("degradations"), list) and bool(r2["degradations"]))
        add("fallback.artifacts", (out2 / "figure.svg").is_file() and (out2 / "figure.png").is_file())

        # 3) 空输入
        inp3, work3, out3 = make_case(root / "empty", with_case=False)
        p = run(["build", "--input", str(inp3), "--work", str(work3), "--output", str(out3)])
        r3 = load(out3 / "result.json")
        add("empty.build", p.returncode == 0, f"exit={p.returncode}")
        add("empty.status", r3.get("status") in {"input_error", "partial"}, f"status={r3.get('status')}")

        # 4) 坏 JSON
        inp4, work4, out4 = make_case(root / "badjson", bad_case=True)
        p = run(["build", "--input", str(inp4), "--work", str(work4), "--output", str(out4)])
        r4 = load(out4 / "result.json")
        add("badjson.build", p.returncode == 0, f"exit={p.returncode}")
        add("badjson.errors", isinstance(r4.get("errors"), list) and bool(r4["errors"]))

        # 5) 两次运行一致性（同输入重跑 init+build，比较业务字段与产物字节）
        inp5, work5, out5 = make_case(root / "again")
        run(["init", "--input", str(inp5), "--work", str(work5), "--output", str(out5)])
        (work5 / "draft.json").write_text(json.dumps(DRAFT, ensure_ascii=False), encoding="utf-8")
        run(["build", "--input", str(inp5), "--work", str(work5), "--output", str(out5)])
        result_b = load(out5 / "result.json")
        a = {k: v for k, v in result.items() if k != "runtime"}
        b = {k: v for k, v in result_b.items() if k != "runtime"}
        add("deterministic.result", a == b)
        add("deterministic.artifacts",
            _sha(out / "figure.svg") == _sha(out5 / "figure.svg") and
            _sha(out / "figure.png") == _sha(out5 / "figure.png") and
            _sha(out / "figure.pdf") == _sha(out5 / "figure.pdf"))
    finally:
        shutil.rmtree(root, ignore_errors=True)

    fails = [r for r in results if not r[1]]
    print(f"\n结果：{len(results)} 项检查，FAIL={len(fails)}")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
