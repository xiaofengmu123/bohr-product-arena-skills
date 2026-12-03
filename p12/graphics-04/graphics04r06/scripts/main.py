#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 科研图稿文字修正与中英双语排版 Skill 入口（薄调度层）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并提取 SVG 文字元素，写 /app/work/text_inventory.json
  model     把 text_inventory.json 转成可编辑的 plan.json 模板
  apply     把 plan.json 的 edits 应用到 SVG，产出修正/双语版 SVG + figure_model.json
  export    把 SVG 导出为 PNG/PDF，记录成功工具或诚实失败
  validate  校验 result.json 契约与产物可打开性
  merge     把 plan/figure_model/evidence 合并进 result.json

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

# 统一 stdout/stderr 为 UTF-8，保证 Linux 与 Windows 管道输出一致（中文不因
# 控制台代码页变成 GBK 字节）。不可用时静默降级，不影响纯标准库运行。
try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError, ValueError):
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _out_json(obj):
    print(json.dumps(obj, ensure_ascii=False))
    return 0


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case_and_task(case_path, task_path)
    res = C.make_skeleton(summary)
    if not summary.get("case_keys") and summary.get("case_id") == "unknown":
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识与输出契约，无法继续",
            "mitigation": "补足输入后重跑 scaffold",
        })
    for w in warnings:
        res.setdefault("degradations", []).append({"item": "input", "detail": w})
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    return _out_json({"ok": True, "case_id": res["case_id"],
                      "out": out_path, "status": res["status"]})


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case_and_task(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings,
              "ocr_needed": [], "svg_index": {}}
    inventory_all = []
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input)}
        try:
            item["bytes"] = os.path.getsize(m)
        except OSError:
            item["bytes"] = 0
        if low.endswith(".svg"):
            items, err = C.extract_svg_texts(m)
            if err:
                item["note"] = err
            else:
                item["text_count"] = len(items)
                report["svg_index"][os.path.basename(m)] = {"text_count": len(items)}
                for it in items:
                    it["source_figure"] = os.path.basename(m)
                    inventory_all.append(it)
        elif low.endswith(".pdf"):
            item["note"] = "PDF：若含图稿请转 SVG 或由 Agent 用 pdftotext/pdftoppm 处理"
            report.setdefault("ocr_needed", []).append(m)
        elif any(low.endswith(e) for e in C.RASTER_EXTS):
            item["note"] = "位图：无文本层，需 Agent 读图建 inventory"
            report.setdefault("ocr_needed", []).append(m)
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    C.save_json(os.path.join(a.work, "text_inventory.json"),
                {"schema_version": "1.0.0",
                 "case_id": summary.get("case_id", "unknown"),
                 "items": inventory_all})
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary)
        C.save_json(result_path, res)
    return _out_json({"ok": True, "materials": len(materials),
                      "text_count": len(inventory_all),
                      "ocr_needed": report.get("ocr_needed", []),
                      "inventory": os.path.join(a.work, "text_inventory.json")})


def cmd_model(a):
    inventory = C.load_json(a.inventory)
    if not inventory:
        return _out_json({"ok": False, "error": "inventory 缺失或不可解析"})
    case_id = inventory.get("case_id", "unknown")
    plan = C.build_plan_template(inventory.get("items", []), case_id)
    C.save_json(a.plan_out, plan)
    return _out_json({"ok": True, "plan": a.plan_out, "edits": len(plan["edits"])})


def cmd_apply(a):
    plan = C.load_json(a.plan)
    if not plan:
        return _out_json({"ok": False, "error": "plan 缺失或不可解析: %s" % a.plan})
    os.makedirs(a.work, exist_ok=True)
    if not os.path.exists(a.svg):
        return _out_json({"ok": False, "error": "SVG 不存在: %s" % a.svg})
    result = C.apply_svg_edits(a.svg, plan, a.out, a.work)
    return _out_json(result)


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        return _out_json({"ok": False, "error": "SVG 不存在: %s" % a.svg})
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    return _out_json({"ok": True, "records": records})


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir)
    return _out_json({"ok": not errors, "errors": errors, "warnings": warnings})


def cmd_merge(a):
    if not os.path.exists(a.result):
        return _out_json({"ok": False, "error": "result.json 不存在"})
    res = C.merge_result(a.result, a.plan, a.model, a.evidence, a.work)
    C.save_json(a.result, res)
    return _out_json({"ok": True, "status": res.get("status"),
                      "provenance": len(res.get("provenance", [])),
                      "evidence": len(res.get("evidence_map", []))})


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="科研图稿文字修正与双语排版 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.add_argument("--out", default="/app/output")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并提取 SVG 文字")
    e.add_argument("--out", default="/app/output")
    e.set_defaults(func=cmd_extract)

    m = sub.add_parser("model", parents=[common], help="inventory -> plan.json 模板")
    m.add_argument("--inventory", required=True)
    m.add_argument("--plan-out", required=True)
    m.set_defaults(func=cmd_model)

    p = sub.add_parser("apply", parents=[common], help="plan.json -> 修正 SVG")
    p.add_argument("--plan", required=True)
    p.add_argument("--svg", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_apply)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.add_argument("--out", default="/app/output")
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    g = sub.add_parser("merge", parents=[common], help="合并 plan/model/evidence")
    g.add_argument("--result", required=True)
    g.add_argument("--plan", default="")
    g.add_argument("--model", default="")
    g.add_argument("--evidence", default="")
    g.set_defaults(func=cmd_merge)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except Exception as exc:  # 顶层兜底：不让进程崩溃
        print(json.dumps({"ok": False, "error": "unhandled: %s" % exc},
                         ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
