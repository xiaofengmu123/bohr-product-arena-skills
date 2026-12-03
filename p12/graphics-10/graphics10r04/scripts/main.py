#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-figure-export-check 薄调度层。

子命令：
  scaffold   先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract    发现材料并抽取 PDF 文本，写 /app/work 的索引与摘要
  render     figure_spec.json -> 分层可编辑 SVG
  export     SVG -> PNG/PDF（外部渲染器优先，缺失时标准库回退）并测量参数
  validate   校验 result.json 契约、产物可打开性与诚实性
  merge      把 evidence_map / provenance 合并进 result.json

默认（无子命令）：打印帮助并退出 0；不静默覆盖已存在产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _out_json(obj):
    print(json.dumps(obj, ensure_ascii=False))


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    case, case_err = C.load_json(case_path) if case_path else (None, "no case.json")
    contract = C.extract_output_contract(case) if isinstance(case, dict) else {}
    now = C.now_iso()
    res = C.make_skeleton(case, contract, now)
    if not case_path:
        res["status"] = "insufficient_evidence"
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json",
            "impact": "无案例标识与输出契约，无法继续", "mitigation": "补足输入后重跑 scaffold"})
    elif case_err or not isinstance(case, dict):
        res["status"] = "input_error"
        res["errors"].append("case.json 不可解析: %s" % case_err)
        res["uncertainty"].append({
            "item": "case.json", "reason": "坏 JSON: %s" % case_err,
            "impact": "无法回填输出契约字段", "mitigation": "修复 JSON 后重跑"})
    else:
        res["sources"] = [{"ref": os.path.basename(p), "path": p, "used_for": "待分析"}
                          for p in materials]
        if not materials:
            res["uncertainty"].append({
                "item": "materials", "reason": "未发现材料文件",
                "impact": "无实体/数据可抽取", "mitigation": "补材料后重跑 extract"})
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    _out_json({"ok": True, "case_id": res["case_id"], "status": res["status"],
               "out": out_path, "contract_fields": len(contract),
               "materials": len(materials)})
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    case, case_err = C.load_json(case_path) if case_path else (None, None)
    report = {"case": C.case_identity(case)[0], "materials": [],
              "warnings": warnings, "pdf_index": {}, "ocr_needed": []}
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m)}
        if low.endswith(".pdf"):
            pages, note = C.extract_pdf_text(m, a.work)
            item["pdf"] = {"pages": sorted(pages.keys()), "note": note}
            if pages:
                report["pdf_index"][m] = pages
            else:
                item["pdf"]["no_text_layer"] = True
                report["ocr_needed"].append(m)
        elif low.endswith((".png", ".jpg", ".jpeg")):
            item["note"] = "image material; requires visual inspection (read_image)"
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        contract = C.extract_output_contract(case) if isinstance(case, dict) else {}
        res = C.make_skeleton(case, contract, C.now_iso())
        C.save_json(result_path, res)
    _out_json({"ok": True, "materials": len(materials),
               "ocr_needed": report["ocr_needed"],
               "report": os.path.join(a.work, "extraction_report.json")})
    return 0


def cmd_render(a):
    spec, err = C.load_json(a.spec)
    if err or not isinstance(spec, dict):
        _out_json({"ok": False, "error": "spec 缺失或不可解析: %s" % (a.spec, err)})
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    try:
        C.render_svg(spec, a.out)
    except Exception as e:  # noqa: BLE001
        _out_json({"ok": False, "error": "render failed: %s" % e})
        return 2
    inv = C.svg_inventory(a.out)
    _out_json({"ok": True, "out": a.out, **inv})
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        _out_json({"ok": False, "error": "SVG 不存在: %s" % a.svg})
        return 2
    target = {}
    if a.dpi:
        target["dpi"] = a.dpi
    if a.width:
        target["width_px"] = a.width
    if a.height:
        target["height_px"] = a.height
    records = C.export_svg(a.svg, a.out, a.work, target)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    _out_json({"ok": True, "records": records})
    return 0


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir)
    _out_json({"ok": not errors, "errors": errors, "warnings": warnings})
    return 0 if not errors else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        _out_json({"ok": False, "error": "result.json 不存在"})
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    _out_json({"ok": True, "status": res.get("status"),
               "evidence": len(res.get("evidence_map", [])),
               "provenance": len(res.get("provenance", []))})
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="科研绘图·规范导出与文件检查 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取 PDF 文本")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", parents=[common], help="figure_spec.json -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="out", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.add_argument("--dpi", type=int, default=None)
    x.add_argument("--width", type=int, default=None)
    x.add_argument("--height", type=int, default=None)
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
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
