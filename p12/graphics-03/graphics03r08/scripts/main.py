#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-figure-local-edit 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并抽取 PDF 文本，写 /app/work/extraction_report.json
  render    按 figure_spec.json（base+patch 或从零生成）写出可编辑 SVG
  export    把 SVG 导出为 PNG/PDF，测量并记录；缺渲染器时如实降级
  validate  校验 result.json 契约、产物可打开性与证据溯源
  merge     合并 evidence_map / provenance，快照版本并写终版 result.json

默认（无子命令）：打印帮助并退出 0；绝不静默覆盖已有产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _m, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary.get("case_id", "unknown"),
                          summary.get("contract_keys", []), C.now_iso())
    if not summary.get("case_keys") and summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识与 output_contract，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold"})
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "out": out_path,
                      "warnings": warnings}, ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings,
              "pdf_index": {}}
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m)}
        if low.endswith(".pdf"):
            pages, note = C.extract_pdf_text(m, a.work)
            item["pdf"] = {"pages": sorted(pages.keys()), "note": note}
            if not pages:
                item["pdf"]["no_text_layer"] = True
                report.setdefault("ocr_needed", []).append(m)
            report["pdf_index"][m] = pages
        elif low.endswith((".png", ".jpg", ".jpeg")):
            item["raster"] = True
            report.setdefault("raster_inputs", []).append(m)
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary.get("case_id", "unknown"),
                              summary.get("contract_keys", []), C.now_iso())
        C.save_json(result_path, res)
    print(json.dumps({"ok": True, "materials": len(materials),
                      "ocr_needed": report.get("ocr_needed", []),
                      "report": os.path.join(a.work, "extraction_report.json")},
                     ensure_ascii=False))
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not spec:
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec},
                         ensure_ascii=False))
        return 2
    base_path = None
    base = spec.get("base") or {}
    if base.get("path"):
        base_path = C.resolve_path(base.get("path"), a.spec, a.input, a.work)
    out_dir = os.path.dirname(os.path.abspath(a.out)) or "."
    os.makedirs(out_dir, exist_ok=True)
    warnings = C.render_svg(spec, a.out, base_path=base_path)
    inv = C.svg_inventory(a.out)
    print(json.dumps({"ok": True, "out": a.out, "base": base.get("path"),
                      "patches": len(spec.get("patches", [])),
                      "warnings": warnings, **inv}, ensure_ascii=False))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir, a.input)
    print(json.dumps({"ok": not errors, "errors": errors, "warnings": warnings},
                     ensure_ascii=False))
    return 0 if not errors else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"},
                         ensure_ascii=False))
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work, a.out)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "version": res.get("runtime", {}).get("version"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))},
                     ensure_ascii=False))
    return 0


def cmd_selfcheck(_a):
    ok = C.selfcheck_core()
    print(json.dumps({"ok": ok, "detail": "core patch/escape 自检"},
                     ensure_ascii=False))
    return 0 if ok else 1


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="科研绘图·局部修改与连续版本保护 Skill 管线")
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
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并证据/溯源并快照版本")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_merge)

    c = sub.add_parser("selfcheck", parents=[common], help="核心纯函数自检")
    c.set_defaults(func=cmd_selfcheck)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
