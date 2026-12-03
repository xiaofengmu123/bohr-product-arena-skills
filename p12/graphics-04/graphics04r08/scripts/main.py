#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 科研图表文字修正与中英双语排版 Skill 的薄调度层。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并盘点 SVG 文本 / PDF 文本层，写 /app/work
  check     对已修正 SVG 运行规则自检，写 check_report.json
  export    把 SVG 导出为 PNG/PDF（多渲染器降级，不伪造产物）
  validate  校验 result.json 契约与产物可打开性
  merge     把 edit_log / inventory / checks / 导出记录合并进 result.json

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


def cmd_scaffold(a):
    C.ensure_dirs(a.out, a.work)
    case_path, task_path, _m, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    if not summary.get("contract_keys") and summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold",
        })
    for w in (warnings or [])[:5]:
        res.setdefault("degradations", []).append({
            "item": "input", "reason": w, "impact": "部分材料未纳入",
            "mitigation": "检查输入目录",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "out": out_path},
                     ensure_ascii=False))
    return 0


def cmd_extract(a):
    C.ensure_dirs(a.out, a.work)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings,
              "ocr_needed": [], "main_svg": None, "texts": [],
              "dimensions": {}}
    for m in materials:
        low = m.lower()
        rel = os.path.relpath(m, a.input)
        item = {"path": m, "rel": rel,
                "bytes": os.path.getsize(m) if os.path.exists(m) else 0}
        ext = os.path.splitext(low)[1]
        if ext == ".svg":
            item["kind"] = "svg"
            try:
                texts, dims = C.svg_text_inventory(m)
                item["text_count"] = len(texts)
                if report["main_svg"] is None:
                    report["main_svg"] = m
                    report["texts"] = texts
                    report["dimensions"] = dims
            except Exception as exc:
                item["parse_error"] = str(exc)
        elif ext == ".pdf":
            item["kind"] = "pdf"
            txt, note = C.pdf_to_text(m)
            item["pdf_text_len"] = len(txt or "")
            item["pdf_note"] = note
            if not txt:
                report["ocr_needed"].append(m)
        elif ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".tif", ".tiff"):
            item["kind"] = "raster"
            report["ocr_needed"].append(m)
        elif ext in (".csv", ".tsv", ".json", ".txt", ".md"):
            item["kind"] = "text-data"
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    C.save_json(os.path.join(a.work, "text_inventory.json"),
                {"svg_path": report["main_svg"],
                 "texts": report["texts"],
                 "dimensions": report["dimensions"]})
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        C.save_json(result_path, C.make_skeleton(summary, C.now_iso()))
    print(json.dumps({"ok": True, "materials": len(materials),
                      "main_svg": report["main_svg"],
                      "text_count": len(report["texts"]),
                      "ocr_needed": report["ocr_needed"]},
                     ensure_ascii=False))
    return 0


def cmd_render(a):
    spec = C.read_json(a.spec)
    if not isinstance(spec, dict):
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec},
                         ensure_ascii=False))
        return 2
    C.ensure_dirs(os.path.dirname(os.path.abspath(a.svg)) or ".")
    try:
        C.render_svg(spec, a.svg)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": "渲染失败: %s" % exc},
                         ensure_ascii=False))
        return 2
    try:
        texts, dims = C.svg_text_inventory(a.svg)
        inv = {"svg_path": a.svg, "texts": texts, "dimensions": dims}
    except Exception:
        inv = {"svg_path": a.svg, "texts": [], "dimensions": {}}
    print(json.dumps({"ok": True, "out": a.svg, "text_count": len(inv["texts"])},
                     ensure_ascii=False))
    return 0


def cmd_check(a):
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    inv = C.read_json(a.inventory) if a.inventory and os.path.exists(a.inventory) else {}
    if not (isinstance(inv, dict) and inv.get("texts")):
        try:
            texts, dims = C.svg_text_inventory(a.svg)
            inv = {"svg_path": a.svg, "texts": texts, "dimensions": dims}
        except Exception as exc:
            print(json.dumps({"ok": False, "error": "SVG 解析失败: %s" % exc},
                             ensure_ascii=False))
            return 2
    checks = C.check_svg_rules(a.svg, inv, inv.get("dimensions"))
    report = {"svg": a.svg, "checks": checks,
              "failures": [c for c in checks if c["status"] == "fail"],
              "warnings_count": sum(1 for c in checks if c["status"] == "warn"),
              "time": C.now_iso()}
    C.save_json(a.out, report)
    print(json.dumps({"ok": True, "checks": len(checks),
                      "warnings": report["warnings_count"],
                      "failures": len(report["failures"]),
                      "out": a.out}, ensure_ascii=False))
    return 0


def cmd_export(a):
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not issues, "errors": issues,
                      "warnings": warnings}, ensure_ascii=False))
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"},
                         ensure_ascii=False))
        return 2
    res = C.merge_result(a.result, a.edit_log, a.inventory, a.checks,
                         a.work, a.output_dir)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "corrections": len(res.get("corrections", [])),
                      "bilingual_pairs": len(res.get("bilingual_pairs", [])),
                      "evidence": len(res.get("evidence_map", [])),
                      "export_files": len(res.get("export_files", []))},
                     ensure_ascii=False))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="科研图表文字修正与中英双语排版 Skill 管线")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", help="写 partial 结果骨架")
    s.add_argument("--input", default="/input")
    s.add_argument("--out", default="/app/output")
    s.add_argument("--work", default="/app/work")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", help="发现材料并盘点文本")
    e.add_argument("--input", default="/input")
    e.add_argument("--out", default="/app/output")
    e.add_argument("--work", default="/app/work")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", help="figure_spec.json -> 分层可编辑 SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", required=True)
    r.set_defaults(func=cmd_render)

    c = sub.add_parser("check", help="对 SVG 运行规则自检")
    c.add_argument("--svg", required=True)
    c.add_argument("--inventory", default="")
    c.add_argument("--out", default="/app/work/check_report.json")
    c.set_defaults(func=cmd_check)

    x = sub.add_parser("export", help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.add_argument("--out", default="/app/output")
    x.add_argument("--work", default="/app/work")
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", help="合并 edit_log/inventory/checks/导出记录")
    m.add_argument("--result", required=True)
    m.add_argument("--edit-log", default="")
    m.add_argument("--inventory", default="")
    m.add_argument("--checks", default="")
    m.add_argument("--work", default="/app/work")
    m.add_argument("--output-dir", default="/app/output")
    m.set_defaults(func=cmd_merge)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # 顶层兜底：不崩溃，尽量留说明
        print(json.dumps({"ok": False, "error": "%s: %s" % (type(exc).__name__,
                                                            exc)},
                         ensure_ascii=False))
        return 3


if __name__ == "__main__":
    sys.exit(main())
