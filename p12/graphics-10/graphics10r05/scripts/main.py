#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 科研绘图「规范导出与文件检查」Skill 入口（薄调度层）。

子命令：
  run            端到端机械步骤：scaffold → extract → (render/export/merge) → 契约校验
  scaffold       先落盘合法 partial 结果骨架，逐字段对齐 output_contract
  extract        发现材料并抽取 PDF/CSV/JSON/文本，写 extraction_report.json
  spec-template  生成可手工填写的 figure_spec.json 骨架（不预填任何科学内容）
  render         figure_spec.json → 分层可编辑 SVG
  export         SVG → PNG/PDF 并做真实文件检查
  inspect        检查给定文件（magic/尺寸/DPI/色彩空间/字体）
  validate       校验 result.json 契约对齐与产物可打开性
  merge          把 evidence_map/figure_spec 合并进 result.json

默认（无子命令）：打印帮助并退出 0。
实现见 core_impl.py。全部仅用 Python 标准库。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _out(a):
    return json.dumps(a, ensure_ascii=False)


def cmd_run(a):
    return 0 if _report(C.run_pipeline(a.input, a.out, a.work)) else 1


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    case_obj = C.load_json(case_path, {}) if case_path else {}
    contract = C.parse_output_contract(case_obj, summary.get("task_text", ""))
    result_path = os.path.join(a.out, "result.json")
    res = C.ensure_skeleton(result_path, summary, contract)
    if warnings:
        res.setdefault("uncertainty", []).extend(
            [{"item": w, "reason": "输入发现告警", "impact": "", "mitigation": ""}
             for w in warnings])
        C.save_json(result_path, res)
    print(_out({"ok": True, "case_id": res.get("case_id"),
                "out": result_path, "contract": C.contract_summary(contract)}))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings}
    for m in materials:
        item = C.extract_material(m, a.work)
        item["rel"] = C.relpath(m, a.input)
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if os.path.exists(result_path):
        res = C.load_json(result_path, {}) or {}
        C.append_change(res, "extract", "抽取材料 %d 件" % len(materials),
                        res.get("status"))
        C.save_json(result_path, res)
    print(_out({"ok": True, "materials": len(materials),
                "ocr_needed": [m["path"] for m in report["materials"]
                               if m.get("no_text_layer")],
                "report": os.path.join(a.work, "extraction_report.json")}))
    return 0


def cmd_spec_template(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _m, _w = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    spec = C.spec_template(summary)
    out = os.path.join(a.work, "figure_spec.json")
    if os.path.exists(out):
        print(_out({"ok": False, "error": "已存在 %s，拒绝覆盖" % out}))
        return 2
    C.save_json(out, spec)
    print(_out({"ok": True, "out": out, "hint":
                "按 references/contract.md 填 entities/relations/series/legend"}))
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec, None)
    if spec is None:
        print(_out({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec}))
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    C.render_svg(spec, a.out)
    inv = C.svg_inventory(a.out)
    print(_out({"ok": True, "out": a.out, **inv}))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        print(_out({"ok": False, "error": "SVG 不存在: %s" % a.svg}))
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    print(_out({"ok": True, "records": records}))
    return 0


def cmd_inspect(a):
    if not os.path.exists(a.file):
        print(_out({"ok": False, "error": "文件不存在: %s" % a.file}))
        return 2
    print(_out({"ok": True, **C.inspect_file(a.file)}))
    return 0


def cmd_validate(a):
    case_path, task_path, _m, _w = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    case_obj = C.load_json(case_path, {}) if case_path else {}
    contract = C.parse_output_contract(case_obj, summary.get("task_text", ""))
    issues, warnings = C.validate_result(a.result, a.output_dir, contract)
    print(_out({"ok": not issues, "errors": issues, "warnings": warnings,
                "contract": C.contract_summary(contract)}))
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(_out({"ok": False, "error": "result.json 不存在: %s" % a.result}))
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    print(_out({"ok": True, "status": res.get("status"),
                "evidence": len(res.get("evidence_map", [])),
                "provenance": len(res.get("provenance", []))}))
    return 0


def _report(r):
    print(_out({"ok": r.get("status") != "failed", "status": r.get("status"),
                "result": r.get("result"), "issues": r.get("issues", []),
                "warnings": r.get("warnings", []),
                "contract": r.get("contract")}))
    return not r.get("issues")


def build_parser():
    ap = argparse.ArgumentParser(
        prog="main.py", description="科研绘图·规范导出与文件检查 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    r = sub.add_parser("run", parents=[common], help="端到端机械步骤")
    r.set_defaults(func=cmd_run)

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="抽取材料文本")
    e.set_defaults(func=cmd_extract)

    t = sub.add_parser("spec-template", parents=[common], help="生成空 spec 骨架")
    t.set_defaults(func=cmd_spec_template)

    r2 = sub.add_parser("render", parents=[common], help="figure_spec.json -> SVG")
    r2.add_argument("--spec", required=True)
    r2.add_argument("--svg", dest="out", required=True)
    r2.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF + 文件检查")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    i = sub.add_parser("inspect", parents=[common], help="检查文件参数")
    i.add_argument("--file", required=True)
    i.set_defaults(func=cmd_inspect)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 契约")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并 evidence/provenance")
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
    except KeyboardInterrupt:
        print(_out({"ok": False, "error": "interrupted"}))
        return 130
    except Exception as exc:  # noqa: BLE001 —— 顶层兜底，确保不留下崩溃痕迹
        print(_out({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
