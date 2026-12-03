#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 电池充放电与循环性能作图 Skill 的薄调度层。

子命令：
  scaffold   先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract    发现并解析数据材料，写 /app/work/extraction_report.json
  build-spec 由解析数据构建确定性 figure_spec.json
  render     把 figure_spec.json 渲染为分层可编辑 SVG
  export     把 SVG 导出为 PNG/PDF 并测量参数
  validate   校验 result.json 契约与产物可打开性
  merge      把 evidence_map / provenance 合并进 result.json（幂等）

默认（无子命令）：打印帮助并退出 0。所有实现见 core.py。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False, sort_keys=True))
    return 0


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, _warns = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    res = C.make_skeleton(summary)
    if summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识与 output_contract，无法校验回填",
            "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    return _emit({"ok": True, "case_id": res["case_id"], "out": out_path,
                  "status": res["status"]})


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings,
              "tables": [], "ocr_needed": []}
    datasets = []
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m)}
        if low.endswith(".pdf"):
            text, note = C.read_text(m, max_bytes=2 * 1024 * 1024)
            # PDF 通常无文本层；有文本层时抽取，否则标记 OCR 需求
            if text is not None and text.startswith("%PDF-"):
                item["pdf"] = {"note": "no_text_layer",
                               "hint": "pdftoppm/OCR 提取后另存为 csv/txt"}
                report["ocr_needed"].append(m)
            else:
                item["note"] = note or "text_extracted"
        elif low.endswith((".csv", ".tsv", ".txt", ".dat", ".xy", ".json")):
            table, note = C.parse_table(m)
            if table is None:
                item["parse_error"] = note
                report["warnings"].append("%s: %s" % (m, note))
            else:
                item["table"] = {
                    "columns": [c["name"] for c in table["columns"]],
                    "roles": {c["name"]: c["role"] for c in table["columns"]},
                    "n_rows": table["n_rows"],
                }
                ds_path = os.path.join(a.work, "dataset_%02d.json" % len(datasets))
                C.save_json(ds_path, table)
                datasets.append(ds_path)
                item["dataset_file"] = os.path.basename(ds_path)
        elif low.endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp")):
            item["note"] = "image_needs_ocr"
            report["ocr_needed"].append(m)
        elif low.endswith((".xlsx", ".xls")):
            item["note"] = "spreadsheet_convert_to_csv"
            report["warnings"].append(
                "%s: 电子表格需先转 CSV（标准库不支持），用可用工具转换后重跑" % m)
        else:
            item["note"] = "unsupported_format"
            report["warnings"].append("%s: 不支持的格式，跳过" % m)
        report["materials"].append(item)
    report["datasets"] = [os.path.basename(d) for d in datasets]
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    if not os.path.exists(os.path.join(a.out, "result.json")):
        C.save_json(os.path.join(a.out, "result.json"), C.make_skeleton(summary))
    return _emit({"ok": True, "materials": len(materials),
                  "datasets": len(datasets),
                  "ocr_needed": report["ocr_needed"],
                  "report": os.path.join(a.work, "extraction_report.json")})


def cmd_build_spec(a):
    tables = []
    work = a.work
    if a.data:
        for p in a.data.split(os.pathsep):
            t, note = C.parse_table(p)
            if t is not None:
                tables.append(t)
    else:
        for name in sorted(os.listdir(work)):
            if name.startswith("dataset_") and name.endswith(".json"):
                t, _ = C.load_json(os.path.join(work, name))
                if isinstance(t, dict) and t.get("columns"):
                    tables.append(t)
    if not tables:
        return _emit({"ok": False, "error": "无可解析的数据表，先运行 extract"})
    case_path = os.path.join(a.input, "case.json")
    task_path = os.path.join(a.input, "task.md")
    summary = C.scan_case(case_path, task_path)
    spec = C.build_spec(tables, summary)
    spec["case_id"] = summary["case_id"]
    os.makedirs(work, exist_ok=True)
    evidence = spec.pop("_evidence", [])
    C.save_json(os.path.join(work, "figure_spec.json"), spec)
    C.save_json(os.path.join(work, "evidence_map.json"), evidence)
    return _emit({"ok": True, "panes": len(spec.get("panes", [])),
                  "series": sum(len(p.get("series", []))
                                for p in spec.get("panes", [])),
                  "evidence": len(evidence),
                  "spec": os.path.join(work, "figure_spec.json")})


def cmd_render(a):
    spec, note = C.load_json(a.spec)
    if spec is None:
        return _emit({"ok": False, "error": "spec 缺失或不可解析: %s (%s)"
                      % (a.spec, note)})
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    C.render_svg(spec, a.out)
    inv = C.svg_inventory(a.out)
    return _emit({"ok": inv.get("ok", False), "out": a.out, **inv})


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    if not os.path.exists(a.svg):
        return _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg})
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    return _emit({"ok": True, "records": records})


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir, a.case)
    return _emit({"ok": not issues, "errors": issues, "warnings": warnings})


def cmd_merge(a):
    if not os.path.exists(a.result):
        return _emit({"ok": False, "error": "result.json 不存在"})
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    return _emit({"ok": True, "status": res.get("status"),
                  "evidence": len(res.get("evidence_map", [])),
                  "provenance": len(res.get("provenance", []))})


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="电池作图 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现并解析数据材料")
    e.set_defaults(func=cmd_extract)

    b = sub.add_parser("build-spec", parents=[common], help="构建 figure_spec.json")
    b.add_argument("--data", default="", help="可选，冒号分隔的数据文件路径")
    b.set_defaults(func=cmd_build_spec)

    r = sub.add_parser("render", parents=[common], help="spec -> SVG")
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

    m = sub.add_parser("merge", parents=[common], help="合并 evidence/provenance")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_merge)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "func", None):
        ap.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
