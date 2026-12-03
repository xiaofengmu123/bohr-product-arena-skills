#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 曲线图数据恢复与可编辑重绘 Skill 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并解析图像元数据，写提取报告与 plan.json 骨架
  model     校验 plan/figure_model.json；--init 从 plan 初始化图模型（幂等）
  render    把 figure_model.json 渲染为分层可编辑 SVG（支持双 y 轴）
  export    把 SVG 导出为 PNG/PDF 并测量参数
  scorecard 生成评分维度对齐自审（五大维度逐条映射并求值）
  validate  校验 result.json 契约、figure_model.json 标定与产物
  merge     把证据/图模型合并进 result.json，并落数据文件、中间产物与 scorecard

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _out(res):
    print(json.dumps(res, ensure_ascii=False))
    return 0


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    started = C.now_iso()
    res = C.make_skeleton(summary, started)
    if summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识与 output_contract，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold",
        })
    for w in warnings:
        res["degradations"].append(w)
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    return _out({"ok": True, "case_id": res["case_id"], "out": out_path})


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings,
              "image_meta": [], "ocr_needed": []}
    image_meta = None
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input)}
        try:
            item["bytes"] = os.path.getsize(m)
        except OSError as e:
            item["bytes"] = None
            item["error"] = str(e)
        if low.endswith(C.IMAGE_EXT):
            meta = C.read_image_meta(m)
            item.update(meta)
            report["image_meta"].append(meta)
            if image_meta is None and meta.get("width_px"):
                image_meta = meta
        elif low.endswith(C.PDF_EXT):
            item["format"] = "pdf"
            item["note"] = "需 pdftoppm 栅格化后再数字化"
            report["ocr_needed"].append(m)
        elif low.endswith(C.DATA_EXT):
            item["format"] = low.lstrip(".").lower()
            item["note"] = "数据文件（可选辅助来源）"
        report["materials"].append(item)
    plan_path = os.path.join(a.work, "plan.json")
    if not os.path.exists(plan_path):
        C.save_json(plan_path, C.make_plan_skeleton(summary, image_meta))
    else:
        plan = C.load_json(plan_path) or {}
        if not plan.get("source_image") and image_meta:
            plan["source_image"] = image_meta
            C.save_json(plan_path, plan)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary, C.now_iso())
        C.save_json(result_path, res)
    return _out({"ok": True, "materials": len(materials),
                 "image_meta": report["image_meta"],
                 "ocr_needed": report["ocr_needed"],
                 "plan": plan_path,
                 "report": os.path.join(a.work, "extraction_report.json")})


def cmd_model(a):
    plan_path = a.plan or os.path.join(a.work, "plan.json")
    model_path = a.model or os.path.join(a.work, "figure_model.json")
    plan = C.load_json(plan_path) if os.path.exists(plan_path) else None
    model = C.load_json(model_path) if os.path.exists(model_path) else None
    if a.init:
        if model and (model.get("curves") or
                      any(((model.get("axes") or {}).get(k) or {}).get("calibration")
                          for k in ("x", "y", "y2"))):
            return _out({"ok": False,
                         "error": "figure_model.json 已有标定/曲线，拒绝覆盖；"
                                  "如确需重置请先删除该文件"})
        model = C.model_from_plan(plan)
        C.save_json(model_path, model)
    issues, warnings = C.validate_model(model or {})
    return _out({"ok": not issues, "errors": issues, "warnings": warnings,
                 "plan": plan_path, "model": model_path,
                 "curves": len((model or {}).get("curves", []))})


def cmd_render(a):
    model = C.load_json(a.model)
    if not model:
        return _out({"ok": False, "error": "figure_model.json 缺失或不可解析: %s"
                     % a.model})
    os.makedirs(os.path.dirname(os.path.abspath(a.svg)) or ".", exist_ok=True)
    C.render_svg(model, a.svg)
    inv = C.svg_inventory(a.svg)
    return _out({"ok": True, "out": a.svg, **inv})


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        return _out({"ok": False, "error": "SVG 不存在: %s" % a.svg})
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    return _out({"ok": True, "records": records})


def cmd_scorecard(a):
    model_path = a.model or os.path.join(a.work, "figure_model.json")
    plan_path = a.plan or os.path.join(a.work, "plan.json")
    result_path = a.result or os.path.join(a.out, "result.json")
    model = C.load_json(model_path) if os.path.exists(model_path) else {}
    plan = C.load_json(plan_path) if os.path.exists(plan_path) else {}
    result = C.load_json(result_path) if os.path.exists(result_path) else {}
    sc = C.build_scorecard(result, model, plan, a.out)
    out_path = os.path.join(a.out, "scorecard.json")
    C.save_json(out_path, sc)
    summary = {"ok": True, "out": out_path, "case_id": sc["case_id"],
               "total_pass": sc["total_pass"], "total": sc["total"],
               "dimensions": [
                   {"id": d["id"], "weight": d["weight"],
                    "passed": d["passed"], "total": d["total"]}
                   for d in sc["dimensions"]]}
    return _out(summary)


def cmd_validate(a):
    model_path = a.model or os.path.join(a.work, "figure_model.json")
    issues, warnings = C.validate_result(a.result, model_path, a.output_dir)
    return _out({"ok": not issues, "errors": issues, "warnings": warnings})


def cmd_merge(a):
    if not os.path.exists(a.result):
        return _out({"ok": False, "error": "result.json 不存在: %s" % a.result})
    result = C.load_json(a.result)
    if result is None:
        return _out({"ok": False, "error": "result.json 不可解析"})
    model_path = a.model or os.path.join(a.work, "figure_model.json")
    plan_path = a.plan or os.path.join(a.work, "plan.json")
    model = C.load_json(model_path) if os.path.exists(model_path) else {}
    plan = C.load_json(plan_path) if os.path.exists(plan_path) else {}
    evidence = []
    for ep in (a.evidence or "").split(os.pathsep) if a.evidence else []:
        ev = C.load_json(ep) if os.path.exists(ep) else None
        if isinstance(ev, list):
            evidence.extend(ev)
        elif isinstance(ev, dict) and isinstance(ev.get("evidence_map"), list):
            evidence.extend(ev["evidence_map"])
    if not evidence:
        ev_path = os.path.join(a.work, "evidence_map.json")
        ev = C.load_json(ev_path) if os.path.exists(ev_path) else None
        if isinstance(ev, list):
            evidence = ev
        elif isinstance(ev, dict) and isinstance(ev.get("evidence_map"), list):
            evidence = ev["evidence_map"]
    exp_rec = os.path.join(a.work, "export_records.json")
    if os.path.exists(exp_rec):
        er = C.load_json(exp_rec) or {}
        if er.get("records"):
            result["export_files"] = er["records"]
            result.setdefault("primary_outputs", [])
            result["primary_outputs"].append({"path": "figure.svg", "kind": "svg"})
            result.setdefault("editable_source_files", [])
            result["editable_source_files"].append(
                {"path": "figure.svg", "kind": "svg", "layers": True,
                 "editable_text": True,
                 "note": "分层可编辑：文本为 <text>，几何由 figure_model.json 驱动"})
    res = C.merge_result(result, model, plan, evidence, a.work, a.out)
    sc = res.get("scorecard", {})
    return _out({"ok": True, "status": res.get("status"),
                 "evidence": len(res.get("evidence_map", [])),
                 "provenance": len(res.get("provenance", [])),
                 "points": res.get("digitization", {}).get("n_points", 0),
                 "scorecard": "%d/%d" % (sc.get("total_pass"), sc.get("total"))})


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="曲线图数据恢复 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并解析图像元数据")
    e.set_defaults(func=cmd_extract)

    m = sub.add_parser("model", parents=[common], help="校验/初始化 figure_model.json")
    m.add_argument("--plan")
    m.add_argument("--model")
    m.add_argument("--init", action="store_true", help="从 plan.json 初始化图模型")
    m.set_defaults(func=cmd_model)

    r = sub.add_parser("render", parents=[common], help="figure_model.json -> SVG")
    r.add_argument("--model", required=True)
    r.add_argument("--svg", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    sc = sub.add_parser("scorecard", parents=[common], help="评分维度对齐自审")
    sc.add_argument("--result")
    sc.add_argument("--model")
    sc.add_argument("--plan")
    sc.set_defaults(func=cmd_scorecard)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--model")
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    g = sub.add_parser("merge", parents=[common], help="合并证据/图模型/数据文件")
    g.add_argument("--result", required=True)
    g.add_argument("--model")
    g.add_argument("--plan")
    g.add_argument("--evidence", default="")
    g.set_defaults(func=cmd_merge)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    try:
        return a.func(a)
    except KeyboardInterrupt:
        print(json.dumps({"ok": False, "error": "interrupted"}, ensure_ascii=False))
        return 130
    except Exception as e:  # noqa: BLE001 — 任何异常都不让进程崩溃退出
        print(json.dumps({"ok": False, "error": "%s: %s" % (type(e).__name__, e)},
                         ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
