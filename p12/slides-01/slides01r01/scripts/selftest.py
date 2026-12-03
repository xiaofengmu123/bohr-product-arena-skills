#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 自检脚本（纯标准库，退出码 0 才算过）。

覆盖：scaffold 骨架、契约回填、证据账本校验（坏 quote / 数字改写被拦截）、
pptx 生成与结构校验、模板继承、PDF 页数统计、finalize 合并、重复运行确定性。
"""

from __future__ import annotations

import json
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import core_impl as core  # noqa: E402

PASS = 0
FAIL = 0
CHECKS = []


def check(name, cond, detail=""):
    global PASS, FAIL
    CHECKS.append((name, bool(cond), detail))
    if cond:
        PASS += 1
        print("  [PASS] %s" % name)
    else:
        FAIL += 1
        print("  [FAIL] %s %s" % (name, detail))


def _write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data, encoding="utf-8")


def _tiny_pdf(pages=2) -> bytes:
    # 手写最小 PDF，含 N 个 /Type /Page
    objs = []
    for i in range(1, pages + 1):
        objs.append("%d 0 obj\n<< /Type /Page /Parent 1 0 R >>\nendobj\n" % (i + 1))
    body = "1 0 obj\n<< /Type /Pages /Kids [%s] /Count %d >>\nendobj\n" % (
        " ".join("%d 0 R" % (i + 1) for i in range(1, pages + 1)), pages)
    body += "".join(objs)
    return (b"%PDF-1.4\n" + body.encode("utf-8") + b"%%EOF")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="slides01-selftest-"))
    input_dir = tmp / "input"
    output_dir = tmp / "output"
    work_dir = tmp / "work"
    input_dir.mkdir(parents=True, exist_ok=True)

    print("== scaffold / 契约发现 ==")
    _write(input_dir / "case.json", json.dumps({
        "case_id": "case-selftest",
        "output_contract": {
            "editable_source": "pptx path",
            "export_artifact": "pdf path",
            "content_map": "page plans",
            "compliance_checks": "checks",
        },
    }, ensure_ascii=False))
    _write(input_dir / "task.md", "# 自检任务\n15 分钟，12 页以内。")
    _write(input_dir / "materials" / "paper.md", "# 方法\n处理 3.2 mg/mL 样本。Fig.1 显示结果。")

    case, errs = None, None
    case, _ = core.read_json(input_dir / "case.json")
    case_id, keys, degraded = core.discover_contract(case)
    check("契约键发现", keys == ["editable_source", "export_artifact", "content_map", "compliance_checks"],
          "keys=%s" % keys)
    check("case_id 发现", case_id == "case-selftest")

    result = core.scaffold_result(case, status="partial")
    core.ensure_dir(output_dir)
    core.write_json(output_dir / "result.json", result)
    check("骨架含全部契约键", all(k in result for k in keys), str(keys))
    check("骨架含信封字段", all(k in result for k in
                                 ("sources", "uncertainty", "pending_human", "change_log", "runtime")))

    print("== 证据账本校验 ==")
    good_draft = {
        "case_id": "case-selftest",
        "deck": {"title": "样本", "audience": "评审", "duration_min": 15, "slide_limit": 8,
                 "narrative": "问题→方法→结果→结论"},
        "slides": [
            {"index": 1, "role": "title", "claim": "样本论文", "title": "样本论文",
             "bullets": [], "figure_refs": [], "speaker_notes": "开场说明背景。",
             "evidence": [{"source_id": "materials/paper.md", "locator": "p1 §1",
                           "quote": "样本论文", "kind": "text", "fidelity": "verbatim"}]},
            {"index": 2, "role": "result", "claim": "样本浓度 3.2 mg/mL",
             "title": "浓度结果", "bullets": ["3.2 mg/mL"], "figure_refs": ["Fig. 1"],
             "speaker_notes": "强调单位。",
             "evidence": [{"source_id": "materials/paper.md", "locator": "p1 §2 Fig.1",
                           "quote": "处理 3.2 mg/mL 样本", "kind": "data", "fidelity": "verbatim"}]},
        ],
        "numeric_facts": [
            {"page_id": 2, "value": "3.2", "unit": "mg/mL", "claim": "样本浓度 3.2 mg/mL",
             "source_id": "materials/paper.md", "locator": "p1 §2", "quote": "处理 3.2 mg/mL 样本",
             "verified": True},
        ],
    }
    findings = core.validate_draft(good_draft)
    check("好草稿无 error", not any(f["level"] == "error" for f in findings), str(findings))

    bad_draft = json.loads(json.dumps(good_draft))
    bad_draft["slides"][1]["evidence"][0]["quote"] = "处理 3.2 mg/mL 样本"
    bad_draft["slides"][1]["claim"] = "样本浓度 9.9 mg/mL"  # 数字未命中 quote
    bad_findings = core.validate_draft(bad_draft)
    codes = {f["code"] for f in bad_findings}
    check("数字改写被拦截", "numeric_mismatch" in codes, str(bad_findings))

    bad_draft2 = json.loads(json.dumps(good_draft))
    bad_draft2["slides"][1]["evidence"][0]["quote"] = ""
    codes2 = {f["code"] for f in core.validate_draft(bad_draft2)}
    check("空 quote 被拦截", "no_quote" in codes2)

    print("== pptx 生成（无模板）==")
    ok, err, info = core.build_pptx(good_draft, output_dir / "presentation.pptx")
    check("无模板 pptx 生成", ok, str(err))
    ok_v, verr = core.validate_pptx(output_dir / "presentation.pptx")
    check("无模板 pptx 结构合法", ok_v, verr)
    check("页数一致", info.get("slides") == 2, str(info))

    print("== pptx 生成（模板继承）==")
    # 先产一个 deck 当模板，再在其上继承
    _write(input_dir / "template.pptx", "")
    ok_t, _, _ = core.build_pptx(good_draft, input_dir / "template.pptx")
    ok2, err2, info2 = core.build_pptx(good_draft, output_dir / "presentation_tpl.pptx",
                                       template_path=input_dir / "template.pptx")
    check("模板继承 pptx 生成", ok2, str(err2))
    check("模板继承标记", info2.get("inherited_template") is True, str(info2))
    if ok2:
        ok2v, verr2 = core.validate_pptx(output_dir / "presentation_tpl.pptx")
        check("模板继承结构合法", ok2v, verr2)
        with zipfile.ZipFile(output_dir / "presentation_tpl.pptx") as z:
            names = set(z.namelist())
        check("继承保留主题", "ppt/theme/theme1.xml" in names)
        check("继承保留 master", any(n.startswith("ppt/slideMasters/") for n in names))

    print("== PDF 页数 ==")
    pdf = output_dir / "t.pdf"
    pdf.write_bytes(_tiny_pdf(2))
    check("PDF 页数统计", core.pdf_page_count(pdf) == 2, str(core.pdf_page_count(pdf)))

    print("== finalize 合并 ==")
    res2, fin_findings, ok_w = core.finalize(
        input_dir, output_dir, work_dir, good_draft,
        str(output_dir / "presentation.pptx"), str(pdf), case=case)
    check("finalize 写盘成功", ok_w)
    check("evidence_map 扁平化", len(res2.get("evidence_map", [])) == 2,
          str(len(res2.get("evidence_map", []))))
    check("numeric_facts 自动提取", len(res2.get("numeric_facts", [])) >= 1,
          str(len(res2.get("numeric_facts", []))))
    check("sources 含哈希", all("sha256" in s for s in res2.get("sources", [])))

    print("== 确定性 ==")
    b1 = output_dir / "a.pptx"
    b2 = output_dir / "b.pptx"
    core.build_pptx(good_draft, b1)
    core.build_pptx(good_draft, b2)
    check("重复运行产物一致", b1.read_bytes() == b2.read_bytes())

    print("\n结果：%d PASS / %d FAIL" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
