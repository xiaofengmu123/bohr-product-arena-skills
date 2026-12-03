#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 「科研绘图·文字修正与中英双语排版」Skill 入口（薄调度层）。

单向幂等流水线（从 Skill 根目录以相对路径调用）：

  scaffold  解析 case.json 的 output_contract，先落盘合法 partial result.json
  extract   发现材料，注入 data-eid 并抽取文字清单 + 生成 text_model 模板
  lint      渲染前校验 text_model.json（引用可解析、quote 逐字命中、保护符号不译）
  build     把 text_model.json 确定性应用到 SVG，生成修正 + 双语可编辑 SVG
  export    把 SVG 导出为真实 PNG/PDF（缺工具时诚实降级）
  verify    渲染后校验 result.json 契约完整性与产物可打开性
  finalize  从 text_model 派生 content_map/evidence_map 并回填 result.json

默认（无子命令）：打印帮助并退出 0；不静默覆盖已有产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _write_model_work(model, work_dir):
    os.makedirs(work_dir, exist_ok=True)
    out = os.path.join(work_dir, "text_model.json")
    C.save_json(out, model)
    return out


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, _task_path, _materials = C.discover_inputs(a.input)
    case_id, contract_raw, task_text, warnings = C.parse_case(case_path)
    fields, meta, source_kind = C.normalize_contract(contract_raw)
    now = C.now_iso()
    res = C.make_skeleton(case_id, fields, meta, now)
    res["runtime"]["contract_source_kind"] = source_kind
    if task_text:
        res["runtime"]["task_excerpt"] = task_text[:500]
    if not case_path or not os.path.exists(case_path):
        res["status"] = "failed"
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json",
            "impact": "无案例标识与输出契约", "mitigation": "补足输入后重跑 scaffold",
        })
        C.append_change_log(res, "scaffold", "case.json 缺失，置 failed")
    for w in warnings:
        res["uncertainty"].append({"item": "case.json", "reason": w,
                                   "impact": "按默认契约处理", "mitigation": ""})
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"],
                      "contract_fields": fields, "contract_source_kind": source_kind,
                      "out": out_path}, ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, _task_path, materials = C.discover_inputs(a.input)
    case_id, _contract, _task_text, _warnings = C.parse_case(case_path)
    report = {"case_id": case_id, "materials": [], "text_inventory": [],
              "ocr_needed": [], "source_svg": "", "source_kind": "", "warnings": []}
    inventory = []
    source_svg = ""
    source_kind = ""
    source_ref = ""
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m)}
        if low.endswith(".svg"):
            root, items, info = C.instrument_svg(m)
            item["svg"] = {"text_count": info.get("count", 0),
                           "note": info.get("error", "")}
            if root is not None and not source_svg:
                source_svg = m
                source_kind = "svg"
                source_ref = os.path.basename(m)
                inventory = items
                # 写 instrumented 副本供 Agent 核对 eid
                C.write_svg(root, os.path.join(a.work, "instrumented_source.svg"))
            for it in items:
                it["source_ref"] = os.path.basename(m)
                report["text_inventory"].append(it)
        elif low in C.RASTER_EXTS:
            report["ocr_needed"].append(m)
            item["note"] = "位图，需视觉识读/OCR 后人工补文字坐标"
            if not source_svg and not source_kind:
                source_svg = m
                source_kind = "raster"
                source_ref = os.path.basename(m)
        elif low.endswith(".pdf"):
            report["ocr_needed"].append(m)
            item["note"] = "PDF，先用 pdftotext 探测文本层，无文本层则 OCR"
            if not source_svg and not source_kind:
                source_svg = m
                source_kind = "pdf"
                source_ref = os.path.basename(m)
        report["materials"].append(item)
    report["source_svg"] = source_svg
    report["source_kind"] = source_kind
    report["source_ref"] = source_ref
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    C.save_json(os.path.join(a.work, "text_inventory.json"), inventory)
    model = C.make_model_template(inventory, source_ref, source_kind or "unknown",
                                  text_layer=(source_kind == "svg"))
    C.save_json(os.path.join(a.work, "text_model.json"), model)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        case_id, contract_raw, _, _ = C.parse_case(case_path)
        fields, meta, _ = C.normalize_contract(contract_raw)
        res = C.make_skeleton(case_id, fields, meta, C.now_iso())
        C.save_json(result_path, res)
    print(json.dumps({"ok": True, "materials": len(materials),
                      "source_kind": source_kind, "source_svg": source_svg,
                      "text_count": len(inventory),
                      "ocr_needed": report["ocr_needed"],
                      "report": os.path.join(a.work, "extraction_report.json"),
                      "inventory": os.path.join(a.work, "text_inventory.json"),
                      "model": os.path.join(a.work, "text_model.json")},
                     ensure_ascii=False))
    return 0


def cmd_lint(a):
    model = C.load_json(a.model)
    if not isinstance(model, dict):
        print(json.dumps({"ok": False, "error": "text_model.json 缺失或不可解析"},
                         ensure_ascii=False))
        return 2
    inventory = C.load_json(a.inventory) or []
    errors, warnings = C.validate_model(model, inventory)
    print(json.dumps({"ok": not errors, "errors": errors, "warnings": warnings},
                     ensure_ascii=False))
    return 0 if not errors else 1


def cmd_build(a):
    model = C.load_json(a.model)
    if not isinstance(model, dict):
        print(json.dumps({"ok": False, "error": "text_model.json 缺失或不可解析"},
                         ensure_ascii=False))
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    kind = model.get("source_kind", "svg")
    if kind == "raster":
        if not a.raster:
            print(json.dumps({"ok": False, "error": "位图输入需 --raster 指定底图"},
                             ensure_ascii=False))
            return 2
        C.build_from_raster(a.raster, model, a.out, os.path.dirname(os.path.abspath(a.out)))
        inv = C.svg_inventory(a.out)
        print(json.dumps({"ok": True, "out": a.out, "mode": "raster", **inv},
                         ensure_ascii=False))
        return 0
    if not a.svg:
        print(json.dumps({"ok": False, "error": "SVG 输入需 --svg 指定源图"},
                         ensure_ascii=False))
        return 2
    applied, missing, inv = C.apply_model(a.svg, model, a.out)
    print(json.dumps({"ok": True, "out": a.out, "applied": len(applied),
                      "missing": missing, "inventory": inv}, ensure_ascii=False))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    records = C.export_artifacts(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_verify(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not issues, "errors": issues,
                      "warnings": warnings}, ensure_ascii=False))
    return 0 if not issues else 1


def cmd_finalize(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    res = C.finalize_result(a.result, a.model, a.work, a.svg)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "content_map": len(res.get("content_map", [])),
                      "evidence": len(res.get("evidence_map", [])),
                      "compliance_checks": len(res.get("compliance_checks", []))},
                     ensure_ascii=False))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="文字修正与中英双语排版 Skill 流水线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="注入 data-eid 并抽取文字")
    e.set_defaults(func=cmd_extract)

    l = sub.add_parser("lint", parents=[common], help="渲染前校验 text_model.json")
    l.add_argument("--model", default="/app/work/text_model.json")
    l.add_argument("--inventory", default="/app/work/text_inventory.json")
    l.set_defaults(func=cmd_lint)

    b = sub.add_parser("build", parents=[common], help="text_model.json -> 修正+双语 SVG")
    b.add_argument("--model", default="/app/work/text_model.json")
    b.add_argument("--svg", default="")
    b.add_argument("--raster", default="")
    b.set_defaults(func=cmd_build)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("verify", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_verify)

    f = sub.add_parser("finalize", parents=[common], help="回填 result.json 并置状态")
    f.add_argument("--result", required=True)
    f.add_argument("--model", default="/app/work/text_model.json")
    f.add_argument("--svg", default="figure.svg")
    f.set_defaults(func=cmd_finalize)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    try:
        return a.func(a)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)},
                         ensure_ascii=False))
        return 3


if __name__ == "__main__":
    sys.exit(main())
