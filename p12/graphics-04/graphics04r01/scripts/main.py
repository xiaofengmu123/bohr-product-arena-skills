#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-text-fix-bilingual 入口（薄调度层，实现见 core_impl.py）。

子命令：
  init       扫描输入，落盘 partial result.json + 工作稿模板（前 3 分钟内必须调用一次）
  show       发现材料并抽取图内文字（SVG <text> / PDF 文本层 / 位图标记 OCR），写 extraction_report.json
  check      机械校验 /app/work/draft.json（修正/译文逐条 locator+quote、目标 id 存在、保护符号不译）
  build      渲染分层 SVG → 导出 PNG/PDF → 组装 final result.json（无条件收口）
  selfcheck  只复检产物（SVG/PNG/PDF + 契约字段），不改动产物

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
所有子命令退出码恒为 0，除 selfcheck 在校验失败时返回 1（供自检脚本断言）。
"""
import argparse
import json
import os
import sys

# 跨平台输出编码：无论 locale，stdout/stderr 一律 UTF-8
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402

TASK_LABEL = "文字修正与中英双语排版"
ARTIFACT_NAMES = {"svg": "figure.svg", "png": "figure.png", "pdf": "figure.pdf"}
DRAFT_PATH = "draft.json"
REPORT_PATH = "extraction_report.json"


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False))
    return 0


def cmd_init(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    started = C.now_iso()
    res = C.make_skeleton(summary, started)
    if summary.get("case_error"):
        res["status"] = "input_error"
        res["errors"].append({"item": "case.json", "reason": summary["case_error"]})
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "case.json 存在但不可解析：%s" % summary["case_error"],
            "impact": "无案例标识与契约，无法继续",
            "mitigation": "修复 JSON 后重跑 init",
        })
    elif summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json",
            "impact": "无案例标识与契约，无法继续",
            "mitigation": "补足输入后重跑 init",
        })
        res["status"] = "input_error" if not os.path.exists(a.input) else "partial"
    for w in warnings:
        res["degradations"].append({"item": "discover", "reason": w, "impact": "部分输入不可用"})
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    # 工作稿模板：仅在不存在时落盘，重跑不覆盖 Agent 已写内容
    draft_path = os.path.join(a.work, DRAFT_PATH)
    if not os.path.exists(draft_path):
        C.save_json(draft_path, {
            "title": "", "mode": "auto", "locale": {"primary": "zh", "secondary": "en"},
            "source_figure": {"path": "", "format": "svg"},
            "text_elements": [], "corrections": [], "translations": [],
            "_note": "由 Agent 阅读 /input 材料后填写；每条必须带 source{source_id,locator,quote}",
        })
    return _emit({"ok": True, "case_id": res["case_id"], "status": res["status"],
                  "out": out_path, "draft": draft_path})


def cmd_show(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    report = C.material_inventory(materials, a.work)
    report["case"] = summary
    report["warnings"] = warnings
    C.save_json(os.path.join(a.work, REPORT_PATH), report)
    # 打印带 locator 的原文，便于 Agent 逐字抄录
    printable = {"case": summary, "materials": []}
    for m in report["materials"]:
        entry = {"path": m.get("path"), "note": m.get("note")}
        if m.get("svg_texts"):
            entry["svg_texts"] = m["svg_texts"]
        if m.get("pdf_pages"):
            entry["pdf_pages"] = [p[:500] for p in m["pdf_pages"]]
        if m.get("text"):
            entry["text"] = m["text"][:2000]
        printable["materials"].append(entry)
    printable["ocr_needed"] = report.get("ocr_needed", [])
    return _emit({"ok": True, "materials": len(materials),
                  "ocr_needed": report.get("ocr_needed", []),
                  "report": os.path.join(a.work, REPORT_PATH),
                  "detail": printable})


def cmd_check(a):
    draft_path = a.draft or os.path.join(a.work, DRAFT_PATH)
    if not os.path.exists(draft_path):
        return _emit({"ok": False, "error": "draft 不存在: %s" % draft_path,
                      "issues": ["draft_missing"]})
    draft, err = C.read_json_safe(draft_path)
    if err:
        return _emit({"ok": False, "error": err, "issues": [err]})
    report_path = os.path.join(a.work, REPORT_PATH)
    text_pool = []
    if os.path.exists(report_path):
        rep, _e = C.read_json_safe(report_path)
        if isinstance(rep, dict):
            text_pool = rep.get("text_pool") or []
    issues, warnings = C.validate_draft(draft, text_pool)
    return _emit({"ok": not issues, "issues": issues, "warnings": warnings,
                  "draft": draft_path})


def cmd_build(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    started = C.now_iso()
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)

    draft = {}
    draft_path = a.draft or os.path.join(a.work, DRAFT_PATH)
    if os.path.exists(draft_path):
        d, _e = C.read_json_safe(draft_path)
        if isinstance(d, dict):
            draft = d

    degradations = [{"item": "discover", "reason": w, "impact": "部分输入不可用"}
                    for w in warnings]
    errors = []
    change_log = [{"time": started, "action": "build", "detail": "开始收口"}]
    exceptions = []
    uncertainty = []

    # 工作稿校验
    report_path = os.path.join(a.work, REPORT_PATH)
    text_pool = []
    if os.path.exists(report_path):
        rep, _e = C.read_json_safe(report_path)
        if isinstance(rep, dict):
            text_pool = rep.get("text_pool") or []
    issues, wlist = C.validate_draft(draft, text_pool)
    if issues:
        degradations.append({"item": "draft", "reason": "; ".join(issues[:5]),
                             "impact": "按现有工作稿兜底渲染"})
    for w in wlist:
        degradations.append({"item": "draft_warn", "reason": w, "impact": "低置信"})

    # 渲染 SVG
    svg_path = os.path.join(a.out, ARTIFACT_NAMES["svg"])
    inventory, mode = C.render_bilingual_svg(draft, svg_path)
    if mode == "panel":
        exceptions.append({"item": "svg_render", "reason": "无可用源 SVG 或 overlay 失败，"
                           "采用双语对照 panel 版式", "impact": "未保留原图几何"})
    editable = {
        "path": ARTIFACT_NAMES["svg"], "format": "svg", "editable": True,
        "layers": inventory.get("layers", []),
        "text_count": inventory.get("text_count", 0),
        "sha256": C.sha256_file(svg_path),
    }

    # 导出 PNG / PDF
    png = C.export_png(svg_path, a.out, a.work)
    if not png.get("text_layer"):
        exceptions.append({"item": "png", "reason": png.get("note", ""),
                           "impact": "PNG 无文字层，仅作尺寸预览"})
    pdf_lines = []
    for c in (draft.get("corrections") or []):
        pdf_lines.append("%s -> %s" % (c.get("original", ""), c.get("corrected", "")))
    for t in (draft.get("translations") or []):
        pdf_lines.append("%s / %s" % (t.get("source_text", ""), t.get("translation", "")))
    pdf = C.export_pdf(svg_path, a.out, a.work,
                       title=draft.get("title") or TASK_LABEL, lines=pdf_lines or [TASK_LABEL])
    export = {"png": png, "pdf": pdf}

    # 证据与内容映射
    evidence_map = C.build_evidence_map(draft)
    content_map = C.build_content_map(draft)
    checks = C.build_compliance(draft, editable, export, wlist)

    sources = []
    seen = set()
    for m in (materials or []):
        key = os.path.basename(m)
        if key in seen:
            continue
        seen.add(key)
        sources.append({"ref": key, "path": m,
                        "used_for": "图内文字抽取与逐字溯源"})

    if not draft:
        uncertainty.append({"item": "draft", "reason": "无工作稿",
                            "impact": "输出为占位图", "mitigation": "阅读材料后补写 draft.json"})
        exceptions.append({"item": "draft_missing", "reason": "未写工作稿",
                           "impact": "status=partial 占位交付"})

    result = C.build_result(summary, draft, {
        "editable_source": editable, "export_artifact": export,
        "content_map": content_map, "compliance_checks": checks,
        "exceptions": exceptions, "evidence_map": evidence_map,
        "pending_human": draft.get("pending_human", []),
        "change_log": change_log,
    }, a.work, sources, uncertainty, degradations, errors, started)
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, result)
    return _emit({"ok": True, "status": result["status"],
                  "svg_mode": mode, "text_count": inventory.get("text_count"),
                  "corrections": len(draft.get("corrections") or []),
                  "translations": len(draft.get("translations") or []),
                  "evidence": len(evidence_map), "out": out_path})


def cmd_selfcheck(a):
    result_path = a.result or os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        print("selfcheck: result.json 不存在")
        return 1
    res, err = C.read_json_safe(result_path)
    if err:
        print("selfcheck: result.json 不可解析: %s" % err)
        return 1
    issues, warnings = C.validate_result(res, a.out)
    payload = {"ok": not issues, "errors": issues, "warnings": warnings,
               "status": res.get("status")}
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if not issues else 1


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description=TASK_LABEL + " Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("init", parents=[common], help="扫描输入并落盘 partial 骨架")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("show", parents=[common], help="发现材料并抽取图内文字")
    s.set_defaults(func=cmd_show)

    s = sub.add_parser("check", parents=[common], help="校验工作稿")
    s.add_argument("--draft", default="")
    s.set_defaults(func=cmd_check)

    s = sub.add_parser("build", parents=[common], help="渲染 + 导出 + 收口")
    s.add_argument("--draft", default="")
    s.set_defaults(func=cmd_build)

    s = sub.add_parser("selfcheck", parents=[common], help="复检产物")
    s.add_argument("--result", default="")
    s.set_defaults(func=cmd_selfcheck)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    try:
        return a.func(a)
    except Exception as e:  # 顶层兜底：绝不因未捕获异常留残局
        # 尝试写最小合法 result.json
        try:
            out_dir = getattr(a, "out", "/app/output")
            os.makedirs(out_dir, exist_ok=True)
            res = C.make_skeleton({"case_id": "unknown", "case_keys": [],
                                   "contract_keys": []})
            res["status"] = "input_error"
            res["errors"].append({"item": "uncaught", "reason": repr(e)})
            C.save_json(os.path.join(out_dir, "result.json"), res)
        except Exception:
            pass
        print(json.dumps({"ok": False, "error": repr(e)}, ensure_ascii=False))
        return 0


if __name__ == "__main__":
    sys.exit(main())
