#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-figure-exporter Skill 的薄调度入口（实现见 core.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并抽取 PDF 文本，写 /app/work 的索引与摘要
  render    figure_spec.json -> 分层可编辑 SVG
  export    SVG -> PNG/PDF（多后端降级）并记录参数
  validate  校验 result.json 契约、证据溯源与产物可打开性
  merge     把 evidence_map / provenance / sources 合并进 result.json
  run       scaffold+extract+render+export+validate+merge 一键重跑（增量）

默认（无子命令）：打印帮助，退出 0；不静默覆盖已有产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


def _ok(obj, **kw):
    obj.update(kw)
    print(json.dumps(obj, ensure_ascii=False))
    return obj.get("code", 0)


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_summary(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    if summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或缺少 case_id",
            "impact": "无法识别案例，后续抽取受限",
            "mitigation": "补足输入后重跑 scaffold",
        })
    for w in warnings:
        res["degradations"].append({"item": "input", "fallback": "跳过",
                                    "note": w})
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    return _ok({"ok": True, "case_id": res["case_id"], "out": out_path,
                "status": res["status"]})


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_summary(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings,
              "pdf_index": {}, "ocr_needed": []}
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m)}
        if low.endswith(".pdf"):
            pages, note = C.extract_pdf_text(m, a.work)
            item["pdf"] = {"pages": list(pages.keys()), "note": note,
                           "no_text_layer": not pages}
            report["pdf_index"][m] = {"pages": list(pages.keys()), "note": note}
            if not pages:
                report["ocr_needed"].append(m)
        elif low.endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff")):
            item["kind"] = "image"
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary, C.now_iso())
        C.save_json(result_path, res)
    return _ok({"ok": True, "materials": len(materials),
                "ocr_needed": report["ocr_needed"],
                "report": os.path.join(a.work, "extraction_report.json")})


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not spec:
        print(json.dumps({"ok": False, "code": 2,
                          "error": "spec 缺失或不可解析: %s" % a.spec},
                         ensure_ascii=False))
        return 2
    C.render_svg(spec, a.out)
    inv = C.svg_inventory(a.out)
    print(json.dumps({"ok": True, "out": a.out, **inv}, ensure_ascii=False))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "code": 2, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    records = C.export_svg(a.svg, a.out, a.work, a.spec or None)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not errors, "errors": errors, "warnings": warnings},
                     ensure_ascii=False))
    return 0 if not errors else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "code": 2, "error": "result.json 不存在"},
                         ensure_ascii=False))
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))},
                     ensure_ascii=False))
    return 0


def cmd_run(a):
    """一键重跑：只在产物缺失时生成，已存在则增量合并（幂等）。"""
    spec_path = a.spec
    if not spec_path or not os.path.exists(spec_path):
        spec_path = os.path.join(a.work, "figure_spec.json")
    evidence_path = a.evidence
    if not evidence_path or not os.path.exists(evidence_path):
        evidence_path = os.path.join(a.work, "evidence_map.json")
    svg_path = a.svg or os.path.join(a.out, "figure.svg")

    rc = cmd_scaffold(a)
    rc = cmd_extract(a) or rc
    if os.path.exists(spec_path):
        rc = cmd_render(type("A", (), {"spec": spec_path, "out": svg_path})()) or rc
        rc = cmd_export(type("A", (), {"svg": svg_path, "out": a.out, "work": a.work,
                                       "spec": spec_path})()) or rc
    else:
        print(json.dumps({"ok": False, "code": 3,
                          "note": "figure_spec.json 不存在，跳过 render/export；"
                                  "请先抽取实体并写 spec"},
                         ensure_ascii=False))
    rc = cmd_merge(type("A", (), {"result": os.path.join(a.out, "result.json"),
                                  "evidence": evidence_path, "spec": spec_path,
                                  "work": a.work})()) or rc
    rc = cmd_validate(type("A", (), {"result": os.path.join(a.out, "result.json"),
                                     "output_dir": a.out})()) or rc
    return rc


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="科研示意图·规范导出与文件检查 Skill 管线")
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

    run = sub.add_parser("run", parents=[common], help="一键重跑（增量、幂等）")
    run.add_argument("--spec", default="")
    run.add_argument("--evidence", default="")
    run.add_argument("--svg", default="")
    run.set_defaults(func=cmd_run)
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
