#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 关系图箭头校正与版面重排 Skill 的调度入口（薄层，实现见 core.py）。

子命令：
  scaffold  读 /input，先落盘合法的 partial 结果骨架（前 3 分钟内必须调一次）
  extract   发现材料并抽取图结构与文字证据，写 /app/work
  analyze   箭头审计（校正）+ 版面重排，写 figure_spec / arrow_audit / layout_audit
  render    figure_spec.json -> 分层可编辑 SVG
  export    SVG -> PNG/PDF（外部渲染器优先，纯标准库光栅兜底）
  validate  校验 result.json 契约与产物可打开性
  merge     合并证据/审计/产物，设定 status，写终版 result.json
  run       一键跑完整管线

默认（无子命令）：打印帮助并退出 0。脚本只用 Python 标准库，
从 Skill 根目录用相对路径调用（scripts/main.py ...）。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


def _load_result(path):
    return C.load_json(path) if os.path.exists(path) else None


def _result_path(out_dir):
    return os.path.join(out_dir, "result.json")


def _update(a, mutate):
    res = _load_result(_result_path(a.out)) or {}
    mutate(res)
    C.save_json(_result_path(a.out), res)
    return res


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    for w in warnings:
        res["errors"].append(w)
    if summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或缺少 case_id",
            "impact": "无法回填案例标识", "mitigation": "补足输入后重跑 scaffold"})
    C.save_json(_result_path(a.out), res)
    print(json.dumps({"ok": True, "case_id": res["case_id"],
                      "out": _result_path(a.out)}, ensure_ascii=False))
    return 0


def _classify(path):
    low = path.lower()
    if low.endswith(".svg"):
        return "svg"
    if low.endswith(".dot") or low.endswith(".gv"):
        return "dot"
    if low.endswith(".gml"):
        return "gml"
    if low.endswith(".graphml") or low.endswith(".xml"):
        return "graphml"
    if low.endswith(".csv") or low.endswith(".tsv") or low.endswith(".edges"):
        return "edgelist"
    if low.endswith(".json"):
        return "json"
    if low.endswith(".pdf"):
        return "pdf"
    if low.endswith((".md", ".txt", ".markdown")):
        return "text"
    if low.endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff")):
        return "image"
    return "other"


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": list(warnings),
              "ocr_needed": [], "needs_vision": []}
    graph = None
    text_sources = []
    evidence = []
    for m in sorted(materials):
        kind = _classify(m)
        item = {"path": m, "rel": os.path.relpath(m, a.input), "kind": kind}
        try:
            item["bytes"] = os.path.getsize(m)
        except OSError:
            item["bytes"] = -1
        if kind == "pdf":
            text, note = C.extract_pdf_text(m, a.work)
            item["note"] = note
            if not text.strip():
                report["ocr_needed"].append(m)
                item["no_text_layer"] = True
            else:
                text_sources.append({"ref": os.path.basename(m), "text": text,
                                     "path": m, "locator": "pdftotext"})
        elif kind in ("svg", "dot", "gml", "graphml", "edgelist", "json", "text"):
            text = C.read_text_safe(m)
            if text is None:
                item["note"] = "读取失败或超过大小上限"
            else:
                text_sources.append({"ref": os.path.basename(m), "text": text,
                                     "path": m, "locator": "text"})
                g = None
                if kind == "svg":
                    g = C.parse_svg(text)
                elif kind == "dot":
                    g = C.parse_dot(text)
                elif kind == "gml":
                    g = C.parse_gml(text)
                elif kind == "graphml":
                    g = C.parse_graphml(text)
                elif kind in ("edgelist", "json"):
                    g = C.parse_edgelist(text)
                if g is not None:
                    g["source_ref"] = os.path.basename(m)
                    if graph is None or (g.get("nodes") and not graph.get("nodes")):
                        graph = g
                    else:
                        report.setdefault("extra_graphs", []).append(
                            {"path": m, "nodes": len(g.get("nodes", [])),
                             "edges": len(g.get("edges", []))})
        elif kind == "image":
            report["needs_vision"].append(m)
            item["note"] = "位图输入，需要视觉/OCR，结构无法自动解析"
        else:
            item["note"] = "未识别的材料类型"
        report["materials"].append(item)

    if graph is None:
        graph = {"nodes": [], "edges": [], "format": "none", "source_ref": "",
                 "warnings": ["未发现结构化图源"]}
    labels = [n["label"] for n in graph.get("nodes", [])]
    for s in text_sources:
        evidence += C.extract_entity_evidence(s["text"], labels, s["ref"], s["locator"])
        evidence += C.extract_evidence_text(s["text"], s["ref"], s["locator"])
    # 跨来源统一重编号，保证证据 id 全局唯一
    for i, ev in enumerate(evidence):
        ev["id"] = "ev_%03d" % i
    blob = "\n".join(s["text"] for s in text_sources)
    if blob and not graph.get("nodes"):
        graph["warnings"] = graph.get("warnings", []) + \
            ["仅有文字材料、无结构化图源；按文字关系重建图"]
        for ev in evidence:
            if ev["claim_kind"] != "relation":
                continue
            sid = "n_" + C.norm_label(ev["subject"])[:20]
            tid = "n_" + C.norm_label(ev["object"])[:20]
            if not any(n["id"] == sid for n in graph["nodes"]):
                graph["nodes"].append(C.new_node(sid, ev["subject"]))
            if not any(n["id"] == tid for n in graph["nodes"]):
                graph["nodes"].append(C.new_node(tid, ev["object"]))
            graph["edges"].append(C.new_edge("e%d" % len(graph["edges"]),
                                             sid, tid, ev["relation"]))
    C.save_json(os.path.join(a.work, "graph.json"), graph)
    C.save_json(os.path.join(a.work, "evidence_map.json"), evidence)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)

    def mutate(res):
        res["sources"] = [
            {"ref": s["ref"], "path": s["path"], "locator": s["locator"],
             "used_for": "图结构/文字证据"} for s in text_sources]
        res["change_log"].append({
            "time": C.now_iso(), "action": "extract",
            "detail": "材料 %d 个，证据 %d 条，图节点 %d 边 %d"
            % (len(materials), len(evidence), len(graph["nodes"]),
               len(graph["edges"]))})
    _update(a, mutate)
    print(json.dumps({"ok": True, "materials": len(materials),
                      "evidence": len(evidence),
                      "nodes": len(graph["nodes"]),
                      "edges": len(graph["edges"]),
                      "ocr_needed": len(report["ocr_needed"]),
                      "needs_vision": len(report["needs_vision"])},
                     ensure_ascii=False))
    return 0


def cmd_analyze(a):
    graph = C.load_json(os.path.join(a.work, "graph.json"))
    evidence = C.load_json(os.path.join(a.work, "evidence_map.json")) or []
    if not graph:
        print(json.dumps({"ok": False, "error": "缺少 graph.json，先运行 extract"},
                         ensure_ascii=False))
        return 2
    edges, arrow_audit = C.audit_arrows(graph, evidence)
    graph["edges"] = edges
    ev_by_norm = {}
    for ev in evidence:
        if ev.get("claim_kind") == "entity":
            ev_by_norm.setdefault(C.norm_label(ev.get("claim", "")), ev)
    for n in graph["nodes"]:
        ev = ev_by_norm.get(C.norm_label(n["label"]))
        if ev:
            n["evidence_id"] = ev["id"]
            n["source_ref"] = ev.get("source_ref", "")
    layout = C.relayout(graph)
    spec = {"width": C.CANVAS_W, "height": C.CANVAS_H,
            "case_id": graph.get("case_id") or "unknown",
            "nodes": layout["nodes"], "edges": layout["edges"],
            "source_ref": graph.get("source_ref", "")}
    layout_audit = {"method": layout["method"],
                    "before": layout["before"], "after": layout["after"]}
    C.save_json(os.path.join(a.work, "figure_spec.json"), spec)
    C.save_json(os.path.join(a.work, "arrow_audit.json"), arrow_audit)
    C.save_json(os.path.join(a.work, "layout_audit.json"), layout_audit)
    corrected = [x for x in arrow_audit if x.get("status") == "corrected"]

    def mutate(res):
        res["arrow_audit"] = arrow_audit
        res["layout_audit"] = layout_audit
        if any(x.get("status") == "inferred" for x in arrow_audit):
            res["uncertainty"].append({
                "item": "关系方向",
                "reason": "部分边无直接文字证据，保留原始方向",
                "impact": "可能仍有方向错误",
                "mitigation": "补充文字描述或人工复核 arrow_audit 中 inferred 项"})
        res["change_log"].append({
            "time": C.now_iso(), "action": "analyze",
            "detail": "箭头修正 %d 处，布局 %s，重叠 %d->%d，交叉 %d->%d"
            % (len(corrected), layout_audit["method"],
               layout_audit["before"]["overlaps"], layout_audit["after"]["overlaps"],
               layout_audit["before"]["crossings"], layout_audit["after"]["crossings"])})
    _update(a, mutate)
    print(json.dumps({"ok": True, "corrections": len(corrected),
                      "method": layout_audit["method"],
                      "before": layout_audit["before"],
                      "after": layout_audit["after"]}, ensure_ascii=False))
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not spec:
        print(json.dumps({"ok": False, "error": "spec 缺失: %s" % a.spec},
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
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    _update(a, lambda res: res.update({"export_files": records}))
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
    evidence_path = a.evidence or os.path.join(a.work, "evidence_map.json")
    spec_path = a.spec or os.path.join(a.work, "figure_spec.json")
    rec = C.load_json(os.path.join(a.work, "export_records.json")) or {}
    export_records = rec.get("records", [])
    out_dir = os.path.dirname(os.path.abspath(a.result)) or a.out
    res = C.merge_result(a.result, evidence_path, spec_path, a.work, export_records)
    issues, _ = C.validate_result_from_dict(res, out_dir)
    has_source = bool(res.get("editable_source_files"))
    has_graph = bool(res.get("graph", {}).get("nodes"))
    if issues:
        res["status"] = "partial"
        res["errors"] = res.get("errors", []) + issues
    elif has_source and has_graph:
        res["status"] = "complete"
    else:
        res["status"] = "partial"
    C.save_json(a.result, res)
    print(json.dumps({"ok": True, "status": res["status"],
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", [])),
                      "arrow_audit": len(res.get("arrow_audit", [])),
                      "issues": issues}, ensure_ascii=False))
    return 0


def cmd_run(a):
    """一键管线：先骨架，逐步增量；最终以 validate 退出码反映。"""
    out_dir = a.out
    work_dir = a.work

    scaffold_args = argparse.Namespace(input=a.input, out=out_dir, work=work_dir)
    rc = cmd_scaffold(scaffold_args)

    extract_args = argparse.Namespace(input=a.input, out=out_dir, work=work_dir)
    rc = cmd_extract(extract_args) or rc

    analyze_args = argparse.Namespace(input=a.input, out=out_dir, work=work_dir)
    rc = cmd_analyze(analyze_args) or rc

    spec = os.path.join(work_dir, "figure_spec.json")
    svg = os.path.join(out_dir, "figure.svg")
    if os.path.exists(spec):
        render_args = argparse.Namespace(spec=spec, out=svg, input=a.input,
                                         work=work_dir)
        rc = cmd_render(render_args) or rc

    if os.path.exists(svg):
        export_args = argparse.Namespace(svg=svg, out=out_dir, work=work_dir,
                                         input=a.input)
        rc = cmd_export(export_args) or rc

    result_path = _result_path(out_dir)
    merge_args = argparse.Namespace(result=result_path, evidence="", spec="",
                                    work=work_dir, output_dir=out_dir,
                                    input=a.input, out=out_dir)
    rc = cmd_merge(merge_args) or rc

    issues, warnings = C.validate_result(result_path, out_dir)
    status = (_load_result(result_path) or {}).get("status")
    print(json.dumps({"ok": not issues, "status": status,
                      "errors": issues, "warnings": warnings}, ensure_ascii=False))
    return 0 if not issues else 1


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="关系图箭头校正与版面重排 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common])
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common])
    e.set_defaults(func=cmd_extract)

    an = sub.add_parser("analyze", parents=[common])
    an.set_defaults(func=cmd_analyze)

    r = sub.add_parser("render", parents=[common])
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="out", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common])
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common])
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common])
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_merge)

    ru = sub.add_parser("run", parents=[common], help="一键跑完整管线")
    ru.set_defaults(func=cmd_run)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except Exception as exc:  # 任何异常都不崩溃，留下可解释的失败
        try:
            res = _load_result(_result_path(args.out)) or {}
            res.setdefault("errors", []).append(str(exc))
            res.setdefault("status", "partial")
            C.save_json(_result_path(args.out), res)
        except Exception:
            pass
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
