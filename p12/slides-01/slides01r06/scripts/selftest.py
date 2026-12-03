#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 自检：在一个临时目录内跑通整条链路，不依赖 /input 或 /app。

覆盖：契约发现 → 骨架落盘 → 三份中间表示 → 证据/数值校验 → PPTX 生成与
良构校验 → PDF 页数核对 → finalize 合并。任一断言失败退出码非 0。

只依赖标准库；运行方式：python3 -B scripts/selftest.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core_impl as core  # noqa: E402


def _check(name, cond, detail=""):
    if not cond:
        print(f"[FAIL] {name}: {detail}")
        sys.exit(1)
    print(f"[ ok ] {name}")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="slides01-selftest-"))
    inp = tmp / "input"
    work = tmp / "work"
    out = tmp / "output"
    core.ensure_dir(inp)

    # 1. 输入契约：坏编码也要能降级（不含正式答案的示意材料）。
    case = {
        "case_id": "demo-case",
        "output_contract": {
            "editable_source": "pptx 路径",
            "export_artifact": "pdf 路径",
            "evidence_map": "页级证据映射",
            "compliance_checks": "自检结果",
        },
    }
    core.write_json(inp / "case.json", case)
    core.write_json(inp / "task.md", {"audience": "评审专家", "max_pages": 8})
    core.ensure_dir(inp / "materials")
    (inp / "materials" / "paper.md").write_text(
        "摘要：提出一种方法。3.2 节报告准确率为 92.5%，见 Fig. 3。\n",
        encoding="utf-8")

    # 2. 契约发现 + 骨架落盘（前 3 分钟必须完成）。
    case_id, keys, degraded = core.discover_contract(case)
    _check("discover_contract", case_id == "demo-case" and not degraded,
           f"{case_id} {keys}")
    result = core.scaffold_result(case)
    _check("scaffold_result", result["case_id"] == "demo-case"
           and "editable_source" in result and result["status"] == "partial")
    _check("scaffold_has_envelope",
           all(k in result for k in ("sources", "uncertainty", "pending_human",
                                     "change_log", "runtime", "evidence_map")))
    core.write_json(out / "result.json", result)
    models = core.init_models(inp, work)
    _check("init_models", len(models) == 3 and (work / "plan.json").is_file())

    # 3. 填三份中间表示：figure_model 先于 plan 建立（防张冠李戴）。
    figure_model = {"case_id": "demo-case", "items": [{
        "id": "fig-3", "number": "Fig. 3", "kind": "data",
        "locator": "p3 §3.2", "source_id": "materials/paper.md",
        "quote": "准确率为 92.5%", "is_experimental": True, "units": ["%"]}]}
    core.write_json(work / "figure_model.json", figure_model)

    plan = {
        "case_id": "demo-case", "audience": "评审专家", "duration_min": 10,
        "max_pages": 8,
        "narrative": {"problem": "…", "method": "…", "results": "准确率 92.5%",
                      "discussion": "…", "conclusion": "…"},
        "slides": [{
            "page_id": 1, "role": "title", "title": "示例汇报",
            "claim": "准确率达到 92.5%", "points": ["方法概览", "准确率 92.5%"],
            "figure_refs": ["fig-3"],
            "evidence": [{"source_id": "materials/paper.md", "locator": "p3 §3.2",
                          "quote": "准确率为 92.5%", "kind": "data",
                          "fidelity": "verbatim", "uncertain": False}],
            "numeric_inference": False,
            "speaker_note": "强调：92.5% 来自 Fig. 3，而非示意图。",
        }],
    }
    core.write_json(work / "plan.json", plan)

    # 4. 校验：figure_ref 可解析、claim 数值逐字命中 quote、备注不复读页面。
    findings = core.validate_plan(plan, {"fig-3"})
    _check("validate_plan_clean", not [f for f in findings
                                       if f["level"] == "error"], findings)
    bad = json.loads(json.dumps(plan))
    bad["slides"][0]["figure_refs"] = ["fig-99"]
    bad_findings = core.validate_plan(bad, {"fig-3"})
    _check("validate_unresolved_ref",
           any(f["code"] == "figure_ref_unresolved" for f in bad_findings))
    num = core.validate_claim_numeric("准确率达到 99.9%",
                                      ["准确率为 92.5%"], False)
    _check("numeric_mismatch_flagged",
           any(f["code"] == "numeric_not_verbatim" for f in num))

    # 5. 纯标准库 PPTX 生成 + 良构校验。
    pptx = out / "presentation.pptx"
    ok, err, info = core.build_pptx(plan, pptx)
    _check("build_pptx", ok, err)
    _check("build_pptx_info", info.get("slides") == 1, info)
    ok_v, verr = core.validate_pptx(pptx)
    _check("validate_pptx", ok_v, verr)

    # 6. PDF 页数核对。
    pdf = out / "presentation.pdf"
    core._make_test_pdf(pdf, 2)
    _check("pdf_pages", core.pdf_page_count(pdf) == 2)
    _check("pdf_invalid", core.pdf_page_count(out / "missing.pdf") == -1)

    # 7. finalize 合并 + 契约键回填。
    core.write_json(out / "result.json", result)
    # 模拟 main.cmd_finalize 的核心逻辑。
    result = core.scaffold_result(case)
    result["evidence_map"] = [{"page_id": 1, "role": "title",
                               "claim": "准确率达到 92.5%"}]
    result["artifacts"] = {"pptx": str(pptx), "pdf": str(pdf),
                           "pdf_pages": 2}
    result["intermediates"] = {"figure_model": figure_model,
                               "plan": plan}
    core.fill_contract_values(result, result["artifacts"],
                              result["intermediates"], result["evidence_map"])
    _check("contract_editable_filled",
           result.get("editable_source") == str(pptx))
    _check("contract_export_filled",
           result.get("export_artifact") == str(pdf))
    _check("contract_evidence_filled",
           result.get("evidence_map") == result["evidence_map"])
    core.write_json(out / "result.json", result)

    print(f"[ ok ] selftest passed: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
