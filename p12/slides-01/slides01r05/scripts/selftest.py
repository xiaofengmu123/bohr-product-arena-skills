#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 自检脚本：不依赖网络与第三方库，全部用标准库在临时目录演练。

覆盖场景：
1. CLI --help 退出码 0；
2. 空输入目录 / 坏 JSON / 缺材料三种降级；
3. scaffold 落盘 partial 骨架且契约字段全占位；
4. validate 校验 draft 证据溯源与数值一致性；
5. build-pptx 生成可打开的可编辑 pptx，且继承模板；
6. pdf-pages 统计 PDF 页数；
7. finalize 回填 output_contract 全部键 + change_log。

退出码 0 表示全部通过。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAIN = HERE / "main.py"

FAILURES = []


def check(name, cond, detail=""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}" + (f"  {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(name)


def run_main(args, cwd=None):
    return subprocess.run(
        [sys.executable, "-B", str(MAIN), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=cwd,
    )


def main():
    # 1. CLI --help
    r = run_main(["--help"])
    check("main.py --help 退出码 0", r.returncode == 0, r.stderr[-300:])

    tmp = Path(tempfile.mkdtemp(prefix="slides01-selftest-"))
    inp = tmp / "input"
    out = tmp / "output"
    work = tmp / "work"
    inp.mkdir(parents=True)
    out.mkdir()
    work.mkdir()

    # 2. 空输入目录降级
    r = run_main(["scaffold", "--input", str(inp), "--output", str(out)])
    check("空输入目录 scaffold 不崩溃", r.returncode in (0, 1))
    if r.returncode == 0:
        result = json.loads((out / "result.json").read_text(encoding="utf-8"))
        check("空输入 result.json 含 case_id/status",
              "case_id" in result and "status" in result)

    # 3. 坏 JSON 降级
    (inp / "case.json").write_text("{ not valid json", encoding="utf-8")
    r = run_main(["scaffold", "--input", str(inp), "--output", str(out)])
    check("坏 JSON scaffold 不崩溃且退出码 0/1", r.returncode in (0, 1))
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    check("坏 JSON result 含 errors 记录", isinstance(result.get("errors"), list))

    # 4. 正常契约：scaffold 占位 + 契约键回填
    case = {
        "case_id": "selftest-case",
        "output_contract": {
            "editable_source": {"type": "string"},
            "export_artifact": {"type": "string"},
            "content_map": {"type": "array"},
            "evidence_map": {"type": "array"},
            "compliance_checks": {"type": "array"},
            "speaker_notes": {"type": "object"},
        },
    }
    (inp / "case.json").write_text(
        json.dumps(case, ensure_ascii=False), encoding="utf-8")
    (inp / "materials").mkdir(exist_ok=True)
    (inp / "materials" / "paper.pdf").write_bytes(b"%PDF-1.4\n%%EOF")

    r = run_main(["scaffold", "--input", str(inp), "--output", str(out)])
    check("scaffold 退出码 0", r.returncode == 0, r.stderr[-300:])
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    for k in case["output_contract"]:
        check(f"scaffold 契约键占位 {k}", k in result)
    check("scaffold case_id 真实值", result.get("case_id") == "selftest-case")
    check("scaffold change_log 非空", len(result.get("change_log") or []) >= 1)

    # 5. draft 校验（证据溯源 / 数值一致性）
    draft = {
        "slides": [
            {
                "index": 1, "title": "研究问题", "role": "question",
                "claim": "模型在 42% 场景下失效",
                "points": ["问题定义", "关键缺口"],
                "evidence": [{
                    "source_id": "materials/paper.pdf", "locator": "p3 §2 Fig.2",
                    "quote": "fails in 42% of cases", "kind": "figure",
                    "fidelity": "verbatim",
                }],
                "speaker_notes": "先讲动机，再引出本文做法",
            },
            {
                "index": 2, "title": "方法", "role": "method",
                "claim": "提出两阶段框架",
                "points": ["阶段一", "阶段二"],
                "evidence": [{
                    "source_id": "materials/paper.pdf", "locator": "p5 §3.1",
                    "quote": "a two-stage framework", "kind": "section",
                    "fidelity": "verbatim",
                }],
                "speaker_notes": "强调与基线的差异",
            },
        ],
    }
    draft_path = work / "draft.json"
    draft_path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
    r = run_main(["validate", "--draft", str(draft_path)])
    check("validate 合法 draft 通过", r.returncode == 0, r.stdout[-400:])

    # 数值不一致应报错
    bad = json.loads(json.dumps(draft))
    bad["slides"][0]["claim"] = "模型在 99% 场景下失效"
    bad_path = work / "bad.json"
    bad_path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
    r = run_main(["validate", "--draft", str(bad_path)])
    check("validate 数值未命中 quote 报错", r.returncode == 1)

    # 6. build-pptx（无模板）
    pptx = out / "presentation.pptx"
    r = run_main(["build-pptx", "--draft", str(draft_path), "--out", str(pptx)])
    check("build-pptx 退出码 0", r.returncode == 0, r.stdout[-400:])
    check("build-pptx 生成文件", pptx.is_file())
    if pptx.is_file():
        import zipfile
        with zipfile.ZipFile(pptx) as zf:
            names = zf.namelist()
        check("pptx 含 2 张幻灯片",
              len([n for n in names if "ppt/slides/slide" in n and n.endswith(".xml")]) == 2)

    # 7. pdf-pages（构造最小 PDF）
    pdf = out / "presentation.pdf"
    pdf.write_bytes(b"%PDF-1.4\n1 0 obj<</Type/Page>>endobj\n2 0 obj<</Type/Page>>endobj\n%%EOF")
    r = run_main(["pdf-pages", "--pdf", str(pdf)])
    check("pdf-pages 统计 2 页", '"pages": 2' in r.stdout, r.stdout)

    # 8. finalize 回填契约键 + change_log
    r = run_main(["finalize", "--input", str(inp), "--output", str(out),
                  "--draft", str(draft_path), "--pptx", str(pptx), "--pdf", str(pdf)])
    check("finalize 退出码 0", r.returncode == 0, r.stderr[-400:])
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    for k in case["output_contract"]:
        check(f"finalize 回填契约键 {k}", k in result and result[k] not in (None, "", [], {}))
    check("finalize change_log >= 2 条", len(result.get("change_log") or []) >= 2)
    check("finalize evidence_map 2 条", len(result.get("evidence_map") or []) == 2)

    # 9. 模板继承
    if pptx.is_file():
        r = run_main(["build-pptx", "--draft", str(draft_path),
                      "--out", str(out / "from-template.pptx"), "--template", str(pptx)])
        check("build-pptx 继承模板退出码 0", r.returncode == 0, r.stdout[-400:])
        check("build-pptx 报告 inherited_template",
              '"inherited_template": true' in r.stdout, r.stdout)

    print()
    if FAILURES:
        print(f"SELFTEST FAILED: {len(FAILURES)} 项未通过 -> {FAILURES}")
        return 1
    print("SELFTEST ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
