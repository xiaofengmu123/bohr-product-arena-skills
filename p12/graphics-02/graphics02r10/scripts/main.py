#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 关系图「守恒-审计-重排」Skill 薄调度层（实现见 engine.py）。

子命令：
  scaffold     先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  inspect      发现材料并写 /app/work/inventory.json
  fingerprint  解析输入 SVG -> graph_model.json + fingerprint.json
  audit        graph_model 与 ground_truth 逐边裁决 -> audit.json
  render       最终图 -> 分层可编辑 SVG
  export       SVG -> PNG/PDF（渲染器链，诚实降级）
  verify       输出 SVG 回读校验 -> verify.json
  finalize     合并审计/指纹/回读/导出 -> 终版 result.json(status)
  pipeline     一条龙（无 ground_truth 时仅走骨架与发现，诚实标注）

默认（无子命令）：打印帮助并退出 0；不静默覆盖已有产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import engine as E  # noqa: E402


def _emit(obj):
    # ensure_ascii=True：跨平台（含 Windows GBK 控制台）安全输出，JSON 语义不变
    print(json.dumps(obj, ensure_ascii=True))
    return 0


def _case_path(a):
    return a.case or os.path.join(a.input or E.DEFAULT_INPUT, "case.json")


def cmd_scaffold(a):
    E.ensure_dir(a.out)
    E.ensure_dir(a.work)
    summary, _err = E.scan_case(_case_path(a))
    summary.setdefault("case_keys", [summary.get("case_id")] if summary.get("case_id") != "unknown" else [])
    res = E.make_skeleton(summary, E.now_iso())
    if summary.get("case_id") == "unknown":
        res.setdefault("uncertainty", [])
        if not isinstance(res.get("uncertainty"), list):
            res["uncertainty"] = []
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或 case_id 缺失",
            "impact": "无法确认案例标识，暂无法继续抽取", "mitigation": "补足输入后重跑 scaffold",
        })
        res["status"] = "insufficient_evidence"
    out_path = os.path.join(a.out, "result.json")
    E.save_json(out_path, res)
    return _emit({"ok": True, "case_id": res["case_id"], "status": res["status"], "out": out_path})


def cmd_inspect(a):
    E.ensure_dir(a.work)
    case_path, task_path, materials, warnings = E.discover_inputs(a.input)
    summary, _ = E.scan_case(case_path)
    inv = {"case": summary, "materials": [], "warnings": warnings}
    for m in materials:
        item = {"path": m, "rel": os.path.relpath(m, a.input), "bytes": os.path.getsize(m)}
        low = m.lower()
        if low.endswith(".svg"):
            graph, gw = E.parse_svg(m)
            item["svg"] = {"nodes": len(graph.get("nodes", [])),
                           "edges": len(graph.get("edges", [])), "warnings": gw}
            E.save_json(os.path.join(a.work, "graph_model.json"), graph)
            E.save_json(os.path.join(a.work, "fingerprint.json"),
                        {"before": E.compute_fingerprint(graph)})
        elif low.endswith((".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff")):
            item["note"] = "位图/PDF：无文本层时需 OCR/视觉识别，如实标注来源"
        inv["materials"].append(item)
    E.save_json(os.path.join(a.work, "inventory.json"), inv)
    return _emit({"ok": True, "materials": len(materials), "warnings": warnings,
                  "inventory": os.path.join(a.work, "inventory.json")})


def cmd_fingerprint(a):
    if not os.path.exists(a.svg):
        return _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg})
    graph, warnings = E.parse_svg(a.svg)
    fp = E.compute_fingerprint(graph)
    E.save_json(a.model, graph)
    E.save_json(a.fp, {"before": fp, "warnings": warnings})
    return _emit({"ok": True, "nodes": len(graph.get("nodes", [])),
                  "edges": len(graph.get("edges", [])), "warnings": warnings,
                  "model": a.model, "fingerprint": a.fp})


def cmd_audit(a):
    model, err = E.load_json(a.model)
    if model is None:
        return _emit({"ok": False, "error": "graph_model 不可解析: %s" % err})
    gt, err2 = E.load_json(a.ground)
    if gt is None:
        return _emit({"ok": False, "error": "ground_truth 不可解析: %s" % err2})
    gt_norm = E._normalize_gt(gt)
    audit = E.build_audit(model, gt_norm)
    E.save_json(a.audit_out, audit)
    return _emit({"ok": True, "summary": audit.get("summary", {}),
                  "pending": len(audit.get("pending_human", [])), "out": a.audit_out})


def cmd_render(a):
    model, err = E.load_json(a.model)
    if model is None:
        return _emit({"ok": False, "error": "graph_model 不可解析: %s" % err})
    audit = E.load_json(a.audit)[0] if a.audit and os.path.exists(a.audit) else {}
    # 有审计则用最终边替换
    if audit and "final_edges" in audit:
        model = dict(model)
        model["edges"] = audit["final_edges"]
    layout = E.run_layout(model)
    E.render_svg(model, layout, audit, a.svg)
    E.save_json(a.layout, layout)
    return _emit({"ok": True, "out": a.svg, "nodes": len(model.get("nodes", [])),
                  "edges": len(model.get("edges", [])),
                  "crossings": layout.get("crossings", 0)})


def cmd_export(a):
    if not os.path.exists(a.svg):
        return _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg})
    E.ensure_dir(a.out)
    records = E.export_svg(a.svg, a.out, a.work)
    E.save_json(os.path.join(a.work, "export_records.json"), {"svg": a.svg, "records": records})
    return _emit({"ok": True, "records": records})


def cmd_verify(a):
    model, err = E.load_json(a.model)
    if model is None:
        return _emit({"ok": False, "error": "graph_model 不可解析: %s" % err})
    audit = E.load_json(a.audit)[0] if a.audit and os.path.exists(a.audit) else {}
    if audit and "final_edges" in audit:
        model = dict(model)
        model["edges"] = audit["final_edges"]
    fp = E.load_json(a.fp)[0] if a.fp and os.path.exists(a.fp) else {}
    report = E.readback_verify(a.svg, model, audit, fp.get("before", {}))
    E.save_json(a.verify_out, report)
    return _emit({"ok": report.get("ok", False), "pass": report.get("pass"),
                  "fail": report.get("fail"), "warn": report.get("warn"),
                  "out": a.verify_out})


def cmd_finalize(a):
    sources = E.load_json(a.sources)[0] if a.sources and os.path.exists(a.sources) else []
    uncertainty = E.load_json(a.uncertainty)[0] if a.uncertainty and os.path.exists(a.uncertainty) else []
    change_log = E.load_json(a.change)[0] if a.change and os.path.exists(a.change) else []
    records = E.load_json(a.export)[0].get("records", []) if a.export and os.path.exists(a.export) else []
    res = E.merge_result(a.result, a.audit, a.fp, a.verify, records, sources, uncertainty, change_log)
    return _emit({"ok": True, "status": res.get("status"),
                  "evidence": len(res.get("evidence_map", [])),
                  "corrections": len(res.get("corrections", [])),
                  "out": a.result})


def cmd_pipeline(a):
    E.ensure_dir(a.out)
    E.ensure_dir(a.work)
    # 1) 骨架
    cmd_scaffold(a)
    # 2) 发现
    cmd_inspect(a)
    # 3) 有材料中的 SVG 则指纹；有 case.json 内嵌 ground truth 则审计
    model_path = os.path.join(a.work, "graph_model.json")
    fp_path = os.path.join(a.work, "fingerprint.json")
    if os.path.exists(model_path) and not os.path.exists(fp_path):
        graph, _ = E.parse_svg(a.input)
        E.save_json(fp_path, {"before": E.compute_fingerprint(graph)})
    summary, _ = E.scan_case(_case_path(a))
    if summary.get("ground_truth"):
        E.save_json(os.path.join(a.work, "ground_truth.json"), summary["ground_truth"])
        if os.path.exists(model_path):
            audit_path = os.path.join(a.work, "audit.json")
            a2 = argparse.Namespace(**{**vars(a), "model": model_path,
                                       "ground": os.path.join(a.work, "ground_truth.json"),
                                       "out": audit_path})
            cmd_audit(a2)
    return _emit({"ok": True, "note": "pipeline 骨架与发现完成；有 ground_truth 时已生成 audit.json"})


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="关系图守恒-审计-重排 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default=E.DEFAULT_INPUT)
    common.add_argument("--case", default=None, help="默认取 <input>/case.json")
    common.add_argument("--out", default=E.DEFAULT_OUT)
    common.add_argument("--work", default=E.DEFAULT_WORK)
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    i = sub.add_parser("inspect", parents=[common], help="发现材料并解析 SVG")
    i.set_defaults(func=cmd_inspect)

    f = sub.add_parser("fingerprint", parents=[common], help="解析输入 SVG -> graph_model + 指纹")
    f.add_argument("--svg", required=True)
    f.add_argument("--model", default="graph_model.json")
    f.add_argument("--fp", default="fingerprint.json")
    f.set_defaults(func=cmd_fingerprint)

    au = sub.add_parser("audit", parents=[common], help="graph_model vs ground_truth 逐边裁决")
    au.add_argument("--model", required=True)
    au.add_argument("--ground", required=True)
    au.add_argument("--audit-out", dest="audit_out", default="audit.json")
    au.set_defaults(func=cmd_audit)

    r = sub.add_parser("render", parents=[common], help="最终图 -> SVG")
    r.add_argument("--model", required=True)
    r.add_argument("--audit", default="")
    r.add_argument("--svg", required=True)
    r.add_argument("--layout", default="layout.json")
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("verify", parents=[common], help="回读校验 SVG")
    v.add_argument("--model", required=True)
    v.add_argument("--audit", default="")
    v.add_argument("--fp", default="")
    v.add_argument("--svg", required=True)
    v.add_argument("--verify-out", dest="verify_out", default="verify.json")
    v.set_defaults(func=cmd_verify)

    fn = sub.add_parser("finalize", parents=[common], help="合并 -> result.json")
    fn.add_argument("--result", required=True)
    fn.add_argument("--audit", default="")
    fn.add_argument("--fp", default="")
    fn.add_argument("--verify", default="")
    fn.add_argument("--sources", default="")
    fn.add_argument("--uncertainty", default="")
    fn.add_argument("--change", default="")
    fn.add_argument("--export", default="")
    fn.set_defaults(func=cmd_finalize)

    p = sub.add_parser("pipeline", parents=[common], help="一条龙（骨架+发现+可选审计）")
    p.set_defaults(func=cmd_pipeline)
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
