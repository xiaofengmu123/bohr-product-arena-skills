#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — XRD 图稿自查与修复 Skill 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并抽取 PDF 文本/数据表，写 /app/work 索引
  audit     对 figure_spec.json 运行 XRD 领域自查，写 issues 与机器证据
  render    把 figure_spec.json 渲染为分层可编辑 SVG
  export    把 SVG 导出为 PNG/PDF，缺外部渲染器时用标准库降级
  validate  校验 result.json 契约与产物可打开性
  merge     把 evidence_map / provenance / sources 合并进 result.json

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False))


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, _warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    if summary["case_id"] == "unknown" and not summary["case_keys"]:
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识与 output_contract，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    _emit({"ok": True, "case_id": res["case_id"], "out": out_path})
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings, "pdf_index": {}}
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m)}
        if low.endswith(".pdf"):
            index, note = C.extract_pdf_text(m, a.work)
            item["pdf"] = {"pages": list(index.keys()), "note": note}
            if not index:
                item["pdf"]["no_text_layer"] = True
                report.setdefault("ocr_needed", []).append(m)
            else:
                report["pdf_index"].update({m: index})
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        C.save_json(result_path, C.make_skeleton(summary, C.now_iso()))
    _emit({"ok": True, "materials": len(materials),
           "ocr_needed": report.get("ocr_needed", []),
           "report": os.path.join(a.work, "extraction_report.json")})
    return 0


def cmd_audit(a):
    os.makedirs(a.work, exist_ok=True)
    spec = C.load_json(a.spec)
    if spec is None:
        _emit({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec})
        return 2
    summary, issues, machine_evidence = C.audit_spec(spec)
    C.save_json(os.path.join(a.work, "audit.json"), {"summary": summary, "issues": issues})
    ev_path = os.path.join(a.work, "evidence_map.json")
    existing = C.load_json(ev_path) or []
    if not isinstance(existing, list):
        existing = []
    # 机器证据每次按当前 spec 重新生成并覆盖，避免修复后残留旧结论
    existing = [e for e in existing
                if not str(e.get("id", "")).startswith("ev_aud_")]
    merged = existing + machine_evidence
    C.save_json(ev_path, merged)
    _emit({"ok": True, "summary": summary, "issues": issues,
           "evidence_map": ev_path})
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec)
    if spec is None:
        _emit({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec})
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    C.render_svg(spec, a.out)
    _emit({"ok": True, "out": a.out, **C.svg_inventory(a.out)})
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg})
        return 2
    records = C.export_svg(a.svg, a.spec, a.out, a.work)
    _emit({"ok": True, "records": records})
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    _emit({"ok": not issues, "errors": issues, "warnings": warnings})
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        _emit({"ok": False, "error": "result.json 不存在"})
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    _emit({"ok": True, "status": res.get("status"),
           "evidence": len(res.get("evidence_map", [])),
           "provenance": len(res.get("provenance", []))})
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="XRD 图稿自查与修复 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取 PDF 文本")
    e.set_defaults(func=cmd_extract)

    au = sub.add_parser("audit", parents=[common], help="对 spec 运行 XRD 自查")
    au.add_argument("--spec", required=True)
    au.set_defaults(func=cmd_audit)

    r = sub.add_parser("render", parents=[common], help="figure_spec.json -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="out", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.add_argument("--spec", default="")
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并 evidence_map/provenance")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_merge)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    try:
        return a.func(a)
    except Exception as e:  # 不崩溃，尽量给可读错误
        _emit({"ok": False, "error": "%s: %s" % (type(e).__name__, e)})
        return 3


if __name__ == "__main__":
    sys.exit(main())
