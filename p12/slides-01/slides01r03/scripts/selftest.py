#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 自检脚本。

覆盖五类目标（全部通过才退出码 0）：
  1. 空输入目录 → insufficient_evidence，合法 result.json，不抛异常；
  2. 坏 case.json → input_error + errors，仍落盘 result.json；
  3. 最小合法输入 → 全流程：scaffold -> build-pptx -> render-pdf -> finalize，
     pptx 可解析、PDF 页数 == slide 数、契约键全回填；
  4. 确定性：同输入两次 build/render 产物字节一致，finalize 后除 runtime 外一致；
  5. 证据校验：缺 quote / 缺 locator / 数值未命中 / 示意图当数据 均被识别。

脚本只依赖 Python 标准库，可独立运行：python3 -B scripts/selftest.py
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

# 允许以任何 cwd 运行：把脚本目录加入 sys.path
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import core_impl as core  # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  [PASS] %s%s" % (name, (" — " + detail) if detail else ""))
    else:
        FAIL += 1
        print("  [FAIL] %s%s" % (name, (" — " + detail) if detail else ""))


def make_case(case_id="case-1", contract=None):
    return {"case_id": case_id, "output_contract": contract or {
        "editable_source": "presentation.pptx",
        "export_artifact": "presentation.pdf",
        "content_map": [],
        "compliance_checks": [],
        "exceptions": [],
    }}


def make_slide(i, role="method", claim="方法：使用 95% 置信区间估计", quote="95%", kind="data"):
    return {
        "index": i,
        "role": role,
        "title": "P%d 标题" % i,
        "claim": claim,
        "bullets": ["要点一", "要点二"],
        "figure_refs": ["Fig.%d" % i],
        "speaker_notes": "过渡说明：下一页展开证据。",
        "numeric_inference": False,
        "evidence": [{
            "source_id": "materials/paper.pdf",
            "locator": "p3 §2 Fig.%d" % i,
            "quote": "原文数值 %s" % quote,
            "kind": kind,
            "fidelity": "verbatim",
            "uncertain": False,
        }],
    }


def make_draft(n=4, numeric_ok=True):
    slides = []
    roles = ["problem", "method", "result", "conclusion"]
    for i in range(n):
        role = roles[min(i, len(roles) - 1)]
        if numeric_ok:
            s = make_slide(i + 1, role=role)
        else:
            s = make_slide(i + 1, role=role)
            s["claim"] = "结果：p = 0.012 显著"
            s["evidence"][0]["quote"] = "显著但未写数字"
            s["numeric_inference"] = False
        slides.append(s)
    return {"title": "selftest deck", "sources": ["materials/paper.pdf"],
            "slides": slides, "uncertainty": [], "pending_human": []}


def test_empty_input():
    print("\n[1] 空输入目录")
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        inp, out = root / "input", root / "output"
        inp.mkdir()
        case, errs = core.read_json(inp / "case.json")
        result = core.scaffold_result({} if errs else case, status="partial")
        result = core.finalize_result(result, {"slides": [], "sources": [],
                                               "uncertainty": [], "pending_human": []},
                                       [], "insufficient_evidence", 0.0)
        core.write_json(out / "result.json", result)
        check("result.json 落盘", (out / "result.json").is_file())
        check("status=insufficient_evidence", result.get("status") == "insufficient_evidence")
        check("case_id=unknown-case", result.get("case_id") == "unknown-case")
        check("契约回退键存在", all(k in result for k in core.FALLBACK_CONTRACT_KEYS))


def test_bad_json():
    print("\n[2] 坏 case.json")
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        inp, out = root / "input", root / "output"
        inp.mkdir()
        (inp / "case.json").write_text("{not valid json", encoding="utf-8")
        case, err = core.read_json(inp / "case.json")
        result = core.scaffold_result(case if isinstance(case, dict) else {}, status="partial")
        if err:
            result.setdefault("errors", []).append(err)
            result["status"] = "input_error"
            result["case_id"] = "unknown-case"
        core.write_json(out / "result.json", result)
        check("识别坏 JSON", err is not None)
        check("status=input_error", result.get("status") == "input_error")
        check("errors 记录原因", bool(result.get("errors")))


def _run_pipeline(root, draft, contract, with_template=False):
    inp, out = root / "input", root / "output"
    inp.mkdir(parents=True, exist_ok=True)
    (inp / "case.json").write_text(
        json.dumps(make_case(contract=contract), ensure_ascii=False), encoding="utf-8")
    (inp / "task.md").write_text("# task\n", encoding="utf-8")
    (inp / "materials").mkdir()
    (inp / "materials" / "paper.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    work = root / "work"
    work.mkdir()
    draft_path = work / "draft.json"
    draft_path.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")

    case, _ = core.read_json(inp / "case.json")
    result = core.scaffold_result(case)
    core.write_json(out / "result.json", result)

    template = None
    if with_template:
        # 先产一个空 deck 作模板，验证"继承模板"路径能跑通
        template = root / "template.pptx"
        ok, _, _ = core.build_pptx(make_draft(1), template, template_path=None)
        assert ok
    ok, err, info = core.build_pptx(draft, out / "presentation.pptx", template_path=template)
    pptx_valid, pmsg = core.validate_pptx(out / "presentation.pptx")
    rok, rerr, pages = core.render_pdf_fallback(draft, out / "presentation.pdf")
    pdf_pages = core.pdf_page_count(out / "presentation.pdf")
    final = core.finalize_result(
        dict(result), draft,
        core.artifact_manifest(out, ["presentation.pptx", "presentation.pdf"]),
        "ok" if (pptx_valid and pdf_pages == len(draft["slides"])) else "partial",
        1.234, notes=["selftest"],
    )
    core.write_json(out / "result.json", final)
    core.render_report(final, draft, out / "report.md")
    return {
        "out": out, "pptx": out / "presentation.pptx", "pdf": out / "presentation.pdf",
        "result": final, "pptx_valid": pptx_valid, "pmsg": pmsg, "pdf_pages": pdf_pages,
        "info": info,
    }


def test_full_pipeline():
    print("\n[3] 最小合法输入 · 全流程")
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        draft = make_draft(4)
        r = _run_pipeline(root, draft, make_case()["output_contract"])
        check("build-pptx 成功", r["info"].get("slides") == 4)
        check("pptx 结构合法", r["pptx_valid"], r["pmsg"])
        check("PDF 页数 == slide 数", r["pdf_pages"] == 4)
        keys = make_case()["output_contract"].keys()
        check("契约键全回填", all(k in r["result"] for k in keys))
        check("信封字段齐备", all(k in r["result"] for k in
                                  ("case_id", "status", "sources", "uncertainty", "pending_human", "change_log")))
        check("evidence_map 逐页生成", len(r["result"]["evidence_map"]) == 4)
        check("report.md 落盘", (r["out"] / "report.md").is_file())


def test_determinism():
    print("\n[4] 确定性（同输入两次产物一致）")
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        draft = make_draft(4)
        r1 = _run_pipeline(root, draft, make_case()["output_contract"])
        root2 = root / "again"
        root2.mkdir()
        r2 = _run_pipeline(root2, draft, make_case()["output_contract"])
        h1 = core.sha256_file(r1["pptx"])
        h2 = core.sha256_file(r2["pptx"])
        check("pptx 字节一致", h1 == h2, "%s == %s" % (h1[:8], h2[:8]))
        p1 = core.sha256_file(r1["pdf"])
        p2 = core.sha256_file(r2["pdf"])
        check("pdf 字节一致", p1 == p2)
        j1 = {k: v for k, v in r1["result"].items() if k != "runtime"}
        j2 = {k: v for k, v in r2["result"].items() if k != "runtime"}
        check("result.json 除 runtime 外一致",
              core.stability_digest(j1) == core.stability_digest(j2))
        # 确定性关键来源：固定 zip 时间戳 + ZIP_STORED
        import zipfile as zf
        with zf.ZipFile(r1["pptx"]) as z:
            dt = z.infolist()[0].date_time
        check("zip 时间戳固定", dt == core.FIXED_DT)


def test_evidence_validation():
    print("\n[5] 证据溯源校验（六个失败模式）")
    # 缺 quote
    d1 = make_draft(1)
    d1["slides"][0]["evidence"] = [{"source_id": "x", "locator": "p1", "kind": "data"}]
    f1 = [f for f in core.validate_draft(d1) if f["code"] == "missing_quote"]
    check("缺 quote 被识别", bool(f1))

    # 缺 locator
    d2 = make_draft(1)
    d2["slides"][0]["evidence"] = [{"source_id": "x", "quote": "95%"}]
    f2 = [f for f in core.validate_draft(d2) if f["code"] == "missing_locator"]
    check("缺 locator 被识别", bool(f2))

    # 数值未命中且未标 numeric_inference
    d3 = make_draft(1, numeric_ok=False)
    f3 = [f for f in core.validate_draft(d3) if f["code"] == "numeric_unverified"]
    check("数值未逐字命中被识别", bool(f3))

    # 示意图当结果数据
    d4 = make_draft(1)
    d4["slides"][0]["role"] = "result"
    d4["slides"][0]["evidence"][0]["kind"] = "schematic"
    f4 = [f for f in core.validate_draft(d4) if f["code"] == "schematic_as_result"]
    check("示意图当数据被警告", bool(f4))

    # speaker_notes 复读正文
    d5 = make_draft(1)
    d5["slides"][0]["speaker_notes"] = d5["slides"][0]["claim"]
    f5 = [f for f in core.validate_draft(d5) if f["code"] == "notes_duplicate"]
    check("备注复读被警告", bool(f5))


def test_template_inheritance():
    print("\n[7] 模板真继承（master/layout/theme 复用）")
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        tmpl = root / "template.pptx"
        one = make_draft(1)
        ok, _, _ = core.build_pptx(one, tmpl, template_path=None)
        check("模板 deck 生成", ok)
        r = _run_pipeline(root, make_draft(2), make_case()["output_contract"], with_template=True)
        check("build-pptx 继承模板", r["info"].get("inherited_template") is True)
        import zipfile as zf
        with zf.ZipFile(r["pptx"]) as z, zf.ZipFile(tmpl) as tz:
            inherited = all(
                z.read(p) == tz.read(p)
                for p in ("ppt/slideMasters/slideMaster1.xml",
                          "ppt/slideLayouts/slideLayout1.xml",
                          "ppt/theme/theme1.xml")
            )
        check("master/layout/theme 字节一致", inherited)
        check("pptx 仍合法", r["pptx_valid"])


def test_contract_echo():
    print("\n[6] 契约回填（不改名不删键）")
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        contract = {"主产物": "x.pptx", "evidence": [], "custom_weird": None, "N": 3}
        r = _run_pipeline(root, make_draft(2), contract)
        check("未知契约键原样保留", all(k in r["result"] for k in contract.keys()))
        check("不发明未知标准键", "editable_source" not in r["result"])
        check("content_map 已回填", len(r["result"].get("content_map", [])) == 2)


def main():
    global PASS, FAIL
    print("=== slides-01 selftest ===")
    tests = [test_empty_input, test_bad_json, test_full_pipeline,
             test_determinism, test_evidence_validation, test_contract_echo,
             test_template_inheritance]
    for t in tests:
        try:
            t()
        except Exception as e:  # 自检本身出错也算失败
            FAIL += 1
            print("  [FAIL] %s raised %s: %s" % (t.__name__, type(e).__name__, e))
    print("\n=== 结果: %d PASS, %d FAIL ===" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
