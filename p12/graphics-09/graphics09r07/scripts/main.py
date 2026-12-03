#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — curve-digitizer 薄调度层（实现见 core_impl.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料、解析图像元数据，写 extraction_report 与 plan.json 骨架
  model     校验 plan/figure_model.json；--init 从 plan 初始化图模型
  render    把 figure_model.json 渲染为分层可编辑 SVG
  export    把 SVG 导出为 PNG/PDF（缺渲染器时如实标注 failed）
  validate  校验 result.json 契约、模型标定与产物存在性
  merge     合并证据/模型，落数据文件与中间产物，回填 result.json

设计约定：所有受控降级路径返回 0（不崩溃），逻辑失败写入 JSON 的 ok/error；
仅未预期的异常返回 1 并尽量补写最小合法 result.json。
"""

import argparse
import json
import os
import sys

# 控制台编码兜底：避免 GBK 等非 UTF-8 终端在 print 时抛 UnicodeEncodeError。
# 重配置为 UTF-8 + errors="replace"，保证 JSON 输出永远可打印、绝不因字符集崩溃。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _emit(payload):
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def _fail(payload):
    print(json.dumps(payload, ensure_ascii=False))
    return 1


def cmd_scaffold(args):
    os.makedirs(args.out, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(args.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    started = C.now_iso()
    result = C.make_skeleton(summary, started)
    if summary["case_id"] == "unknown":
        result["uncertainty"].append(C._degradation(
            "case.json", "未找到 /input/case.json 或无法解析", "无案例标识与 output_contract",
            "补足输入后重跑 scaffold"))
    for warn in warnings:
        result["degradations"].append(warn)
    # 空输入与坏 case.json 是两种不同的诚实状态：前者直接 insufficient_evidence，
    # 后者保留 partial 并在 errors 中记录，等待人工补料。
    if summary["case_id"] == "unknown" and not materials and case_path is None:
        result["status"] = "insufficient_evidence"
    out_path = os.path.join(args.out, "result.json")
    ok, err = C.save_json(out_path, result)
    if not ok:
        result["errors"].append({"item": "result.json", "message": err})
    return _emit({"ok": True, "case_id": result["case_id"], "out": out_path,
                  "status": result["status"]})


def cmd_extract(args):
    os.makedirs(args.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(args.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings,
              "image_meta": [], "ocr_needed": []}
    image_meta = None
    for material in materials:
        low = material.lower()
        item = {"path": material, "rel": os.path.relpath(material, args.input)}
        try:
            item["bytes"] = os.path.getsize(material)
        except OSError as exc:
            item["bytes"] = None
            item["error"] = str(exc)
        if low.endswith(C.IMAGE_EXT):
            meta = C.read_image_meta(material)
            item.update(meta)
            report["image_meta"].append(meta)
            if image_meta is None and meta.get("width_px"):
                image_meta = meta
        elif low.endswith(C.PDF_EXT):
            item["format"] = "pdf"
            item["note"] = "需 pdftoppm 栅格化后再数字化"
            report["ocr_needed"].append(material)
        elif low.endswith(C.DATA_EXT):
            item["format"] = low.lstrip(".").lower()
            item["note"] = "数据文件（可选辅助来源）"
        report["materials"].append(item)

    plan_path = os.path.join(args.work, "plan.json")
    if not os.path.exists(plan_path):
        C.save_json(plan_path, C.make_plan_skeleton(summary, image_meta))
    else:
        plan, _ = C.load_json_robust(plan_path)
        if isinstance(plan, dict) and not plan.get("source_image") and image_meta:
            plan["source_image"] = image_meta
            C.save_json(plan_path, plan)
    C.save_json(os.path.join(args.work, "extraction_report.json"), report)

    result_path = os.path.join(args.out, "result.json")
    if not os.path.exists(result_path):
        C.save_json(result_path, C.make_skeleton(summary, C.now_iso()))
    return _emit({"ok": True, "materials": len(materials),
                  "image_meta": report["image_meta"],
                  "ocr_needed": report["ocr_needed"],
                  "plan": plan_path,
                  "report": os.path.join(args.work, "extraction_report.json")})


def cmd_model(args):
    plan_path = args.plan or os.path.join(args.work, "plan.json")
    model_path = args.model or os.path.join(args.work, "figure_model.json")
    plan, _ = C.load_json_robust(plan_path) if os.path.exists(plan_path) else (None, "plan 不存在")
    model, _ = C.load_json_robust(model_path) if os.path.exists(model_path) else (None, "model 不存在")
    if args.init:
        if model and (model.get("curves") or
                      any(((model.get("axes") or {}).get(axis) or {}).get("calibration")
                          for axis in ("x", "y"))):
            return _emit({"ok": False, "error": "figure_model.json 已有标定/曲线，拒绝覆盖；如需重置请先删除该文件"})
        model = C.model_from_plan(plan)
        C.save_json(model_path, model)
    issues, warnings = C.validate_model(model or {})
    return _emit({"ok": not issues, "errors": issues, "warnings": warnings,
                  "plan": plan_path, "model": model_path,
                  "curves": len((model or {}).get("curves", []))})


def cmd_render(args):
    model_path = args.model or os.path.join(args.work, "figure_model.json")
    svg_path = args.svg or os.path.join(args.out, "figure.svg")
    model, err = C.load_json_robust(model_path)
    if model is None:
        return _emit({"ok": False, "error": "figure_model.json 缺失或不可解析: %s" % (err or model_path)})
    os.makedirs(os.path.dirname(os.path.abspath(svg_path)) or ".", exist_ok=True)
    C.render_svg(model, svg_path)
    inv = C.svg_inventory(svg_path)
    return _emit({"ok": True, "out": svg_path, **inv})


def cmd_export(args):
    svg_path = args.svg or os.path.join(args.out, "figure.svg")
    if not os.path.exists(svg_path):
        return _emit({"ok": False, "error": "SVG 不存在: %s" % svg_path})
    os.makedirs(args.out, exist_ok=True)
    records = C.export_svg(svg_path, args.out, args.work)
    return _emit({"ok": True, "records": records})


def cmd_validate(args):
    result_path = args.result or os.path.join(args.out, "result.json")
    model_path = args.model or os.path.join(args.work, "figure_model.json")
    output_dir = args.output_dir or args.out
    issues, warnings = C.validate_result(result_path, model_path, output_dir)
    return _emit({"ok": not issues, "errors": issues, "warnings": warnings})


def cmd_merge(args):
    result_path = args.result or os.path.join(args.out, "result.json")
    model_path = args.model or os.path.join(args.work, "figure_model.json")
    plan_path = args.plan or os.path.join(args.work, "plan.json")
    evidence_path = args.evidence or os.path.join(args.work, "evidence_map.json")
    if not os.path.exists(result_path):
        return _emit({"ok": False, "error": "result.json 不存在: %s" % result_path})
    result, issues, warnings = C.merge_all(result_path, model_path, plan_path,
                                           evidence_path, args.out, args.work)
    return _emit({"ok": not issues, "errors": issues, "warnings": warnings,
                  "status": result.get("status"), "out": result_path})


def build_parser():
    parser = argparse.ArgumentParser(prog="curve-digitizer",
                                     description="科研曲线图数据恢复与可编辑重绘 Skill")
    sub = parser.add_subparsers(dest="cmd")

    def add_common(p):
        p.add_argument("--input", default="/input", help="输入目录（默认 /input）")
        p.add_argument("--out", default="/app/output", help="输出目录（默认 /app/output）")
        p.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")

    s = sub.add_parser("scaffold", help="先落盘 partial 结果骨架")
    add_common(s)

    e = sub.add_parser("extract", help="发现材料并写 plan.json 骨架")
    add_common(e)

    m = sub.add_parser("model", help="校验/初始化 figure_model.json")
    add_common(m)
    m.add_argument("--init", action="store_true", help="从 plan 初始化模型（不覆盖已有内容）")
    m.add_argument("--plan", help="plan.json 路径")
    m.add_argument("--model", help="figure_model.json 路径")

    r = sub.add_parser("render", help="渲染分层可编辑 SVG")
    add_common(r)
    r.add_argument("--model", help="figure_model.json 路径")
    r.add_argument("--svg", help="输出 SVG 路径")

    x = sub.add_parser("export", help="导出 PNG/PDF")
    add_common(x)
    x.add_argument("--svg", help="输入 SVG 路径")

    v = sub.add_parser("validate", help="校验 result.json 契约")
    add_common(v)
    v.add_argument("--result", help="result.json 路径")
    v.add_argument("--model", help="figure_model.json 路径")
    v.add_argument("--output-dir", help="产物所在目录")

    g = sub.add_parser("merge", help="合并证据/模型并落数据文件")
    add_common(g)
    g.add_argument("--result", help="result.json 路径")
    g.add_argument("--model", help="figure_model.json 路径")
    g.add_argument("--plan", help="plan.json 路径")
    g.add_argument("--evidence", help="evidence_map.json 路径")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.cmd is None:
        parser.print_help()
        return 0
    handlers = {
        "scaffold": cmd_scaffold, "extract": cmd_extract, "model": cmd_model,
        "render": cmd_render, "export": cmd_export, "validate": cmd_validate,
        "merge": cmd_merge,
    }
    try:
        return handlers[args.cmd](args)
    except Exception as exc:  # noqa: BLE001
        payload = {"ok": False, "error": "unexpected: %s" % exc}
        # 尽力补写最小合法结果，避免评审遇到空产物
        try:
            if args.cmd == "scaffold":
                os.makedirs(args.out, exist_ok=True)
                C.save_json(os.path.join(args.out, "result.json"), {
                    "case_id": "unknown", "status": "input_error",
                    "sources": [], "uncertainty": [{"item": "unexpected", "reason": str(exc),
                                                    "impact": "流程中断", "mitigation": "查看错误信息"}],
                    "change_log": [{"time": C.now_iso(), "action": "error",
                                    "detail": str(exc)}]})
        except Exception:  # noqa: BLE001
            pass
        return _fail(payload)


if __name__ == "__main__":
    sys.exit(main())
