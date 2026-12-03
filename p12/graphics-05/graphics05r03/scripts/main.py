#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — XRD 图稿自查与修复 Skill 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold  前 3 分钟内先落盘合法 partial 结果骨架（必须最先调用）
  extract   发现材料并抽取 PDF 文本 / CSV-XY 数据，写 /app/work 索引
  analyze   对抽取文本运行 XRD 自查规则，写 /app/work/checks.json
  render    把 figure_spec.json 渲染为分层可编辑 SVG（确定性）
  export    把 SVG 导出为 PNG/PDF（探测外部渲染器，诚实降级）
  validate  校验 result.json 契约与产物可打开性
  merge     把 evidence_map / provenance 合并进 result.json

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
所有脚本只用 Python 标准库；外部渲染器经 subprocess 调用。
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
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    for w in warnings:
        res.setdefault("degradations", []).append(w)
    if summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或缺少 case_id",
            "impact": "无案例标识，无法精确回填 output_contract",
            "mitigation": "补足输入后重跑 scaffold",
        })
    res["sources"] = [{"ref": os.path.basename(m), "path": m,
                       "used_for": "待抽取"} for m in materials]
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"],
                      "materials": len(materials), "out": out_path},
                     ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings,
              "pdf_index": {}, "data_files": []}
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m)}
        if low.endswith(".pdf"):
            index, note = C.extract_pdf_text(m, a.work)
            item["pdf"] = {"pages": sorted(index.keys()), "note": note}
            report["pdf_index"][m] = index
            if not index:
                item["pdf"]["no_text_layer"] = True
                report.setdefault("ocr_needed", []).append(m)
        elif low.endswith((".csv", ".tsv", ".txt", ".dat", ".xy")):
            parsed = C.parse_delimited(m)
            item["data"] = {"columns": parsed["columns"],
                            "n_rows": len(parsed["rows"])}
            report["data_files"].append(m)
            # 自动生成 figure_spec（若尚未存在）
            spec_path = os.path.join(a.work, "figure_spec.json")
            if not os.path.exists(spec_path):
                spec = _spec_from_data(parsed, summary)
                C.save_json(spec_path, spec)
                item["data"]["spec"] = "figure_spec.json"
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary, C.now_iso())
        C.save_json(result_path, res)
    print(json.dumps({"ok": True, "materials": len(materials),
                      "data_files": len(report["data_files"]),
                      "ocr_needed": report.get("ocr_needed", []),
                      "report": os.path.join(a.work, "extraction_report.json")},
                     ensure_ascii=False))
    return 0


def _spec_from_data(parsed, summary):
    """从第一个 XY 数据表构造 figure_spec（确定性）。"""
    label = parsed["label"]
    series = [C.data_to_series(label, parsed["rows"], 0, 1)]
    spec = {
        "title": "XRD pattern: %s" % summary.get("case_id", "unknown"),
        "x_label": "2θ (°)",
        "y_label": "Intensity (a.u.)",
        "width_px": 1600,
        "height_px": 1000,
        "series": series,
        "peaks": [],
        "caption": "",
        "font_family": "Arial, Helvetica, sans-serif",
        "legend_position": "top-right",
    }
    # 自动峰位（局部极大值），供后续补 hkl 时参考
    pts = series[0]["points"]
    if pts:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        for pk in C.detect_peaks(xs, ys, window=3)[:12]:
            spec["peaks"].append({"x": round(pk["x"], 3), "hkl": ""})
    return spec


def cmd_analyze(a):
    report = C.load_json(os.path.join(a.work, "extraction_report.json")) or {}
    spec = C.load_json(os.path.join(a.work, "figure_spec.json")) or {}
    text = ""
    for m, index in (report.get("pdf_index") or {}).items():
        for _page, page_text in sorted(index.items()):
            text += page_text + "\n"
    series = spec.get("series") if isinstance(spec, dict) else None
    checks = C.run_xrd_checks(text, series)
    checks_path = os.path.join(a.work, "checks.json")
    C.save_json(checks_path, {"checks": checks, "n_pass": sum(
        1 for c in checks if c["pass"]), "n_total": len(checks)})
    print(json.dumps({"ok": True, "n_pass": sum(1 for c in checks if c["pass"]),
                      "n_total": len(checks),
                      "out": checks_path}, ensure_ascii=False))
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not spec:
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec},
                         ensure_ascii=False))
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    C.render_svg(spec, a.out)
    inv = C.svg_inventory(a.out)
    print(json.dumps({"ok": True, "out": a.out, **inv}, ensure_ascii=False))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "digest": C.sha256_file(a.svg)})
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not errors, "errors": errors,
                      "warnings": warnings}, ensure_ascii=False))
    return 0 if not errors else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"},
                         ensure_ascii=False))
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))},
                     ensure_ascii=False))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="XRD 图稿自查与修复 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取文本/数据")
    e.set_defaults(func=cmd_extract)

    an = sub.add_parser("analyze", parents=[common], help="运行 XRD 自查规则")
    an.set_defaults(func=cmd_analyze)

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
