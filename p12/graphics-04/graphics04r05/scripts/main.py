#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 「科研绘图·文字修正与中英双语排版」Skill 入口（薄调度层）。

子命令（从 Skill 根目录以相对路径调用，例如 python scripts/main.py scaffold）：

  scaffold  解析 case.json 的 output_contract，先落盘合法 partial result.json
  extract   发现材料并抽取 SVG 文字元素，写 /app/work 下的清单与计划模板
  apply     把 plan.json 的文字修正/双语方案确定性应用到 SVG
  export    把 SVG 导出为真实 PNG/PDF（缺工具时诚实降级）
  validate  校验 result.json 契约完整性与产物可打开性
  merge     把文字变更/证据合并进 result.json
  finalize  回填主产物/导出件/来源并诚实置 status

默认（无子命令）：打印帮助并退出 0；不静默覆盖已有产物。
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
    case_path, _task_path, _materials = C.discover_inputs(a.input)
    case_id, contract_raw, warnings = C.parse_case(case_path)
    fields, meta, source_kind = C.normalize_contract(contract_raw)
    now = C.now_iso()
    res = C.make_skeleton(case_id, fields, meta, now)
    res["runtime"]["contract_source_kind"] = source_kind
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
    case_id, _contract, _warnings = C.parse_case(case_path)
    report = {"case_id": case_id, "materials": [], "text_inventory": [],
              "ocr_needed": [], "warnings": []}
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m)}
        if low.endswith(".svg"):
            items, info = C.extract_svg_text(m)
            item["svg"] = {"text_count": info.get("count", 0), "note": info.get("error", "")}
            for it in items:
                it["source_ref"] = os.path.basename(m)
                report["text_inventory"].append(it)
        elif low.endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".pdf")):
            report["ocr_needed"].append(m)
            item["note"] = "位图/无文本层，需 OCR 或视觉识读后人工补文字坐标"
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    C.save_json(os.path.join(a.work, "text_inventory.json"), report["text_inventory"])
    C.save_json(os.path.join(a.work, "plan_template.json"),
                _make_plan_template(report["text_inventory"]))
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        case_id, contract_raw, _ = C.parse_case(case_path)
        fields, meta, _ = C.normalize_contract(contract_raw)
        res = C.make_skeleton(case_id, fields, meta, C.now_iso())
        C.save_json(result_path, res)
    print(json.dumps({"ok": True, "materials": len(materials),
                      "text_count": len(report["text_inventory"]),
                      "ocr_needed": report["ocr_needed"],
                      "report": os.path.join(a.work, "extraction_report.json"),
                      "template": os.path.join(a.work, "plan_template.json")},
                     ensure_ascii=False))
    return 0


def _make_plan_template(inventory):
    changes = []
    for i, it in enumerate(inventory):
        changes.append({
            "id": it.get("id", "text-%03d" % i),
            "type": it.get("type", "annotation"),
            "original_text": it.get("original_text", ""),
            "corrected_text": None,
            "correction": {"kind": None, "note": ""},
            "translation": None,
            "bilingual_mode": "line_below",
            "font_size_ratio": 0.78,
            "segments": None,
            "locale": it.get("locale", "unknown"),
            "source_ref": it.get("source_ref", ""),
            "evidence_id": "ev-%03d" % (i + 1),
        })
    return {"figure_model_version": "1.0", "text_changes": changes}


def cmd_apply(a):
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    plan = C.load_json(a.plan)
    if not isinstance(plan, dict):
        print(json.dumps({"ok": False, "error": "plan 缺失或不可解析: %s" % a.plan},
                         ensure_ascii=False))
        return 2
    applied, missing, inv = C.apply_text_plan(a.svg, plan, a.out)
    print(json.dumps({"ok": True, "applied": len(applied), "missing": missing,
                      "out": a.out, "inventory": inv}, ensure_ascii=False))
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


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not issues, "errors": issues,
                      "warnings": warnings}, ensure_ascii=False))
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    res = C.merge_plan(a.result, a.plan, a.evidence)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "text_elements": len((res.get("content_map") or {}).get("text_elements", [])),
                      "evidence": len(res.get("evidence_map", []))}, ensure_ascii=False))
    return 0


def cmd_finalize(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    res = C.finalize_result(a.result, a.work, a.svg)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "export_files": len(res.get("export_files", [])),
                      "sources": len(res.get("sources", []))}, ensure_ascii=False))
    return 0


def cmd_template(a):
    os.makedirs(a.work, exist_ok=True)
    _case_path, _task_path, materials = C.discover_inputs(a.input)
    inventory = []
    for m in materials:
        if m.lower().endswith(".svg"):
            items, _info = C.extract_svg_text(m)
            for it in items:
                it["source_ref"] = os.path.basename(m)
            inventory.extend(items)
    template = _make_plan_template(inventory)
    out_path = os.path.join(a.work, "plan_template.json")
    C.save_json(out_path, template)
    print(json.dumps({"ok": True, "out": out_path,
                      "text_count": len(inventory)}, ensure_ascii=False))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="文字修正与中英双语排版 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取 SVG 文字")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("apply", parents=[common], help="plan.json -> 双语 SVG")
    r.add_argument("--plan", required=True)
    r.add_argument("--svg", required=True)
    r.set_defaults(func=cmd_apply)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并文字变更/证据进 result.json")
    m.add_argument("--result", required=True)
    m.add_argument("--plan", default="")
    m.add_argument("--evidence", default="")
    m.set_defaults(func=cmd_merge)

    f = sub.add_parser("finalize", parents=[common], help="回填主产物/导出件/来源并置状态")
    f.add_argument("--result", required=True)
    f.add_argument("--svg", default="figure.svg")
    f.set_defaults(func=cmd_finalize)

    t = sub.add_parser("template", parents=[common], help="生成 plan 模板")
    t.set_defaults(func=cmd_template)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    try:
        return a.func(a)
    except Exception as exc:  # 任何异常都不让进程崩溃，打印错误并返回非零
        print(json.dumps({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)},
                         ensure_ascii=False))
        return 3


if __name__ == "__main__":
    sys.exit(main())
