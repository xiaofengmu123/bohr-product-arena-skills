#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 关系图箭头校正与版面重排 Skill 的薄调度层。

子命令（均从 Skill 根目录用相对路径调用，仅依赖标准库）：
  scaffold   发现输入并先落盘 partial 骨架（前 3 分钟内必须调用一次）
  extract    发现材料、解析来源图、抽取关系断言，写 figure_spec / evidence_map
  render     把 figure_spec.json 渲染为分层可编辑 SVG
  export     把 SVG 导出为 PNG/PDF（缺工具时如实降级）
  merge      合并 evidence_map/provenance/sources 进 result.json，回填契约字段
  validate   校验 result.json 与产物
  run        一键跑完整管线（scaffold→extract→render→export→merge→validate）

默认不覆盖已有产物；实现见 core.py。同一 /input 两次运行产物字节一致。
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core as C  # noqa: E402


def _want_relayout(text):
    return bool(re.search(r"重排|重画|重新布局|re-?layout|版面|布局", text or "", re.IGNORECASE))


def _legend():
    return [{"label": "激活/促进", "type": "activation"},
            {"label": "抑制/阻断", "type": "inhibition"},
            {"label": "结合/互作", "type": "binding"},
            {"label": "包含/组成", "type": "contains"}]


def _uncertainty(changes, report, graph):
    out = []
    for c in changes:
        if c.get("kind") == "unmapped":
            a = c.get("assertion", {})
            out.append({"item": "关系断言未定位",
                        "reason": "文本断言 %s --%s--> %s 的实体不在图中"
                        % (a.get("entity_a"), a.get("relation_type"), a.get("entity_b")),
                        "impact": "该关系未绘制或校正",
                        "mitigation": "核对实体别名后人工映射，或补实体节点"})
    if not graph.get("nodes"):
        out.append({"item": "图结构", "reason": "未解析出任何实体/关系",
                    "impact": "无法生成关系图",
                    "mitigation": "提供 DOT/Mermaid/GraphML/JSON/SVG 来源图"})
    if report.get("ocr_needed"):
        out.append({"item": "PDF 文本层", "reason": "存在无文本层 PDF",
                    "impact": "证据抽取可能不完整", "mitigation": "OCR 并标注需人工复核"})
    return out


# --------------------------------------------------------------------------- #
def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    if summary["case_id"] == "unknown" and not summary.get("case_keys"):
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识与 output_contract，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold"})
    if warnings:
        res["degradations"] += warnings
    out = os.path.join(a.out, "result.json")
    C.save_json(out, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "out": out,
                      "materials": len(materials), "warnings": warnings},
                     ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": list(warnings)}
    assertions, graph = [], {"nodes": [], "edges": []}
    diagram_path, diagram_text = None, None

    for m in materials:
        if m.lower().endswith((".dot", ".gv", ".mmd", ".mermaid", ".graphml")):
            diagram_path, diagram_text = m, C.read_text(m)
            break
    if diagram_path is None:
        for m in materials:
            if m.lower().endswith(".json"):
                obj = C.load_json(m)
                if isinstance(obj, dict) and any(k in obj for k in ("nodes", "edges", "entities", "relations")):
                    diagram_path, diagram_text = m, C.read_text(m)
                    break
    if diagram_path is None:
        for m in materials:
            if m.lower().endswith(".svg"):
                diagram_path, diagram_text = m, C.read_text(m)
                break

    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input), "bytes": os.path.getsize(m)}
        if low.endswith(".pdf"):
            pages, note = C.extract_pdf_text(m, a.work)
            item["pdf"] = {"pages": list(pages.keys()), "note": note}
            if not pages:
                item["pdf"]["no_text_layer"] = True
                report.setdefault("ocr_needed", []).append(m)
            for pno in sorted(pages):
                assertions += C.extract_assertions(pages[pno], os.path.basename(m),
                                                   {"page": pno})
        elif m == diagram_path:
            item["role"] = "diagram-source"
        else:
            txt = C.read_text(m)
            if txt.strip():
                assertions += C.extract_assertions(txt, os.path.basename(m))
                item["text_bytes"] = len(txt)
        report["materials"].append(item)

    if diagram_path:
        graph, gw = C.parse_graph(diagram_path, diagram_text)
        report["diagram"] = {"path": diagram_path, "warnings": gw}
    else:
        report["diagram"] = {"path": None, "warnings": ["未发现来源图（DOT/Mermaid/GraphML/JSON/SVG）"]}

    task_assertions = C.extract_assertions(summary.get("task_text", ""), "task.md")
    assertions += task_assertions

    evidence = C.build_evidence(assertions, graph["nodes"],
                                os.path.basename(diagram_path) if diagram_path else None)
    changes = C.apply_assertions(graph, assertions, evidence)
    mode = "layered" if _want_relayout(summary.get("task_text", "")) else "preserve"
    C.layout_graph(graph, mode=mode)
    spec = {
        "case_id": summary.get("case_id"),
        "source_file": os.path.basename(diagram_path) if diagram_path else None,
        "format": C.detect_format(diagram_path or "", diagram_text or ""),
        "layout": {"mode": mode, "width": C.DEFAULT_W, "height": C.DEFAULT_H},
        "graph": graph,
        "legend": _legend(),
        "uncertainty": _uncertainty(changes, report, graph),
        "change_log": [{"time": C.now_iso(), "action": "extract",
                        "detail": "抽取 %d 实体 / %d 关系 / %d 条断言"
                        % (len(graph["nodes"]), len(graph["edges"]), len(assertions))}],
    }
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    C.save_json(os.path.join(a.work, "evidence_map.json"), evidence)
    C.save_json(os.path.join(a.work, "figure_spec.json"), spec)

    result_path = os.path.join(a.out, "result.json")
    res = C.load_json(result_path) or C.make_skeleton(summary, C.now_iso())
    res["case_id"] = res.get("case_id") or summary.get("case_id") or "unknown"
    res["sources"] = C.build_sources(a.input, spec, evidence)
    res["uncertainty"] = C.merge_uncertainty(res.get("uncertainty", []), spec.get("uncertainty", []))
    res["degradations"] = res.get("degradations", []) + warnings
    C.save_json(result_path, res)
    print(json.dumps({"ok": True, "materials": len(materials), "nodes": len(graph["nodes"]),
                      "edges": len(graph["edges"]), "assertions": len(assertions),
                      "changes": len(changes), "diagram": diagram_path,
                      "ocr_needed": report.get("ocr_needed", [])}, ensure_ascii=False))
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not spec:
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec}, ensure_ascii=False))
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    C.render_svg(spec, a.out)
    inv = C.svg_inventory(a.out)
    print(json.dumps({"ok": True, "out": a.out, **inv}, ensure_ascii=False))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg}, ensure_ascii=False))
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    result_path = os.path.join(a.out, "result.json")
    if os.path.exists(result_path):
        res = C.load_json(result_path) or {}
        res["export_files"] = records
        C.save_json(result_path, res)
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not errors, "errors": errors, "warnings": warnings}, ensure_ascii=False))
    return 0 if not errors else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.input)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))}, ensure_ascii=False))
    return 0


def cmd_run(a):
    """一键管线：任何一步失败都继续，最终以 validate 判定，尽量保留产物。"""
    steps = [
        lambda: cmd_scaffold(a),
        lambda: cmd_extract(a),
        lambda: cmd_render(argparse.Namespace(
            spec=os.path.join(a.work, "figure_spec.json"),
            out=os.path.join(a.out, "figure.svg"))),
        lambda: cmd_export(argparse.Namespace(
            svg=os.path.join(a.out, "figure.svg"), out=a.out, work=a.work)),
        lambda: cmd_merge(argparse.Namespace(
            result=os.path.join(a.out, "result.json"),
            evidence=os.path.join(a.work, "evidence_map.json"),
            spec=os.path.join(a.work, "figure_spec.json"), input=a.input)),
        lambda: cmd_validate(argparse.Namespace(
            result=os.path.join(a.out, "result.json"), output_dir=a.out)),
    ]
    codes = []
    for step in steps:
        try:
            codes.append(step())
        except Exception as exc:  # 异常不中断整条管线
            codes.append(2)
            print(json.dumps({"step": "run", "error": repr(exc)}, ensure_ascii=False))
    ok = codes[-1] in (0, 1) and os.path.exists(os.path.join(a.out, "result.json"))
    print(json.dumps({"ok": ok, "codes": codes, "out": os.path.join(a.out, "result.json")},
                     ensure_ascii=False))
    return 0


# --------------------------------------------------------------------------- #
def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="关系图箭头校正与版面重排 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common]); s.set_defaults(func=cmd_scaffold)
    e = sub.add_parser("extract", parents=[common]); e.set_defaults(func=cmd_extract)
    r = sub.add_parser("render", parents=[common]); r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="out", required=True); r.set_defaults(func=cmd_render)
    x = sub.add_parser("export", parents=[common]); x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)
    v = sub.add_parser("validate", parents=[common]); v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output"); v.set_defaults(func=cmd_validate)
    m = sub.add_parser("merge", parents=[common]); m.add_argument("--result", required=True)
    m.add_argument("--evidence", default=""); m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_merge)
    u = sub.add_parser("run", parents=[common], help="一键跑完整管线")
    u.set_defaults(func=cmd_run)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    if not getattr(args, "cmd", None):
        build_parser().print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
