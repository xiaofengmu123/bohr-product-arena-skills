#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 关系图箭头校正与版面重排 Skill 的调度入口（薄层）。

子命令：
  init-result   读 /input/case.json，镜像 output_contract，先落盘合法骨架
  discover      发现材料、解析 PDF、读回输入 SVG 图元清单
  render        把 correction_model.json 渲染为分层可编辑 SVG（含分层布局）
  verify        读回 SVG 做箭头方向几何与 marker 语义核对
  export        SVG -> PNG/PDF（降级链 + 参数测量）
  finalize      合并 evidence/verify/export 进 result.json 终稿
  validate      校验 result.json 契约完整性与产物可打开性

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


def cmd_init_result(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _m, _w = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    started = C.now_iso()
    res = C.make_skeleton(summary, started)
    if summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或无可解析 case_id",
            "impact": "无法确定案例标识", "mitigation": "补足输入后重跑 init-result",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    _emit({"ok": True, "case_id": res["case_id"],
           "contract_shape": summary["contract_shape"],
           "out": out_path})
    return 0


def cmd_discover(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings,
              "figure": None, "ocr_needed": []}
    for m in materials:
        low = m.lower()
        size = os.path.getsize(m) if os.path.isfile(m) else 0
        item = {"path": m, "rel": os.path.relpath(m, a.input), "bytes": size}
        if size > C.MAX_INPUT_BYTES:
            item["skipped"] = "超过 %dMB 上限" % (C.MAX_INPUT_BYTES // (1024 * 1024))
            report["warnings"].append("跳过超大文件: %s" % m)
        if low.endswith(".pdf"):
            index, note = C.extract_pdf_text(m, a.work)
            item["pdf"] = {"pages": list(index.keys()), "note": note}
            if not index:
                report["ocr_needed"].append(m)
        if low.endswith(".svg"):
            try:
                inv = C.inventory_svg(m)
                item["svg_inventory"] = {
                    "nodes": {k: {"label": v["label"], "bbox": v["bbox"]}
                              for k, v in inv["nodes"].items()},
                    "edges": [{"id": e["id"], "from": e["from"], "to": e["to"],
                               "type": e["type"], "direction": e["direction"],
                               "marker_end": e["marker_end"]}
                              for e in inv["edges"]],
                    "warnings": inv["warnings"],
                }
                report["figure"] = {"path": m, "kind": "svg",
                                    "nodes": inv["nodes"],
                                    "edges": inv["edges"]}
            except Exception as e:  # noqa: BLE001
                item["svg_error"] = str(e)
                report["warnings"].append("SVG 解析失败 %s: %s" % (m, e))
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    # 保底 result.json（若尚无）
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary, C.now_iso())
        C.save_json(result_path, res)
    _emit({"ok": True, "materials": len(materials),
           "figure": report["figure"] and report["figure"]["path"],
           "report": os.path.join(a.work, "extraction_report.json")})
    return 0


def cmd_render(a):
    model = C.load_model(a.model)
    if model is None:
        _emit({"ok": False, "error": "model 缺失或不可解析: %s" % a.model})
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    layout = C.layered_layout(model)
    C.render_svg(model, a.out, layout)
    C.save_json(os.path.join(os.path.dirname(a.out) or a.work, "layout.json"),
                layout)
    _emit({"ok": True, "out": a.out, "entities": len(model.get("entities", [])),
           "relations": len(model.get("relations", [])),
           "layout_warnings": layout["warnings"]})
    return 0


def cmd_verify(a):
    model = C.load_model(a.model)
    if model is None:
        _emit({"ok": False, "error": "model 缺失或不可解析"})
        return 2
    result = C.verify_svg(model, a.svg)
    C.save_json(a.report, result)
    _emit({"ok": result["ok"], "pass": result["pass"],
           "fail": result["fail"], "warn": result["warn"]})
    return 0 if result["ok"] else 1


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg})
        return 2
    records = C.export_svg(a.svg, a.out, a.work, a.name)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    _emit({"ok": any(r["ok"] for r in records), "records": records})
    return 0


def cmd_finalize(a):
    if not os.path.exists(a.result):
        _emit({"ok": False, "error": "result.json 不存在"})
        return 2
    export_records = None
    if a.export and os.path.exists(a.export):
        export_records = (C.load_json_robust(a.export) or {}).get("records")
    res = C.finalize_result(a.result, a.evidence, a.model, a.verify,
                            export_records, C.now_iso(), a.svg)
    _emit({"ok": True, "status": res.get("status"),
           "evidence": len(res.get("evidence_map", [])),
           "provenance": len(res.get("provenance", []))})
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    _emit({"ok": not issues, "errors": issues, "warnings": warnings})
    return 0 if not issues else 1


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="关系图箭头校正与版面重排 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("init-result", parents=[common],
                       help="镜像 output_contract 并落盘合法骨架")
    s.set_defaults(func=cmd_init_result)

    d = sub.add_parser("discover", parents=[common],
                       help="发现材料、解析 PDF、读回输入 SVG 图元")
    d.set_defaults(func=cmd_discover)

    r = sub.add_parser("render", parents=[common],
                       help="correction_model.json -> 分层可编辑 SVG")
    r.add_argument("--model", required=True)
    r.add_argument("--svg", dest="out", required=True)
    r.set_defaults(func=cmd_render)

    v = sub.add_parser("verify", parents=[common],
                       help="读回 SVG 核对箭头方向几何与 marker 语义")
    v.add_argument("--model", required=True)
    v.add_argument("--svg", required=True)
    v.add_argument("--report", required=True, help="verify.json 输出路径")
    v.set_defaults(func=cmd_verify)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.add_argument("--name", default="figure")
    x.set_defaults(func=cmd_export)

    f = sub.add_parser("finalize", parents=[common],
                       help="合并 evidence/verify/export 进 result.json")
    f.add_argument("--result", required=True)
    f.add_argument("--evidence", default="")
    f.add_argument("--model", default="")
    f.add_argument("--verify", default="")
    f.add_argument("--export", default="")
    f.add_argument("--svg", default="", help="校正后的 SVG（用于填充 editable_source_files）")
    f.set_defaults(func=cmd_finalize)

    c = sub.add_parser("validate", parents=[common],
                       help="校验 result.json 契约与产物")
    c.add_argument("--result", required=True)
    c.add_argument("--output-dir", default="/app/output")
    c.set_defaults(func=cmd_validate)
    return ap


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "func", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except Exception as e:  # noqa: BLE001
        _emit({"ok": False, "error": "%s: %s" % (type(e).__name__, e)})
        return 3


if __name__ == "__main__":
    sys.exit(main())
