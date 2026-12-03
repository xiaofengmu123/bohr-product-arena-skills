#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 关系图箭头校正与版面重排 Skill 的薄调度层。

子命令（脚本均从 Skill 根目录用相对路径调用）：

  scaffold   发现输入并先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract    发现材料、抽取文本、解析来源图、抽取关系断言，写 figure_spec 与 evidence_map
  render     把 figure_spec.json 渲染为分层可编辑 SVG
  export     把 SVG 导出为 PNG/PDF（外部渲染器，缺失时如实降级）
  validate   校验 result.json 契约与产物可打开性
  merge      合并 evidence_map/provenance/sources 进 result.json，回填契约字段

确定性约定：同一 /input 两次运行，figure.svg / figure_spec.json / evidence_map.json
字节一致；设置 SKILL_FROZEN_TIME 后 result.json 亦字节一致。默认不覆盖已有产物。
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
    if not summary.get("case_keys") and summary.get("case_id") == "unknown":
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识与 output_contract，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold",
        })
    if warnings:
        res["degradations"] = res.get("degradations", []) + warnings
    out_path = os.path.join(a.out, "result.json")
    if os.path.exists(out_path):
        # 不静默覆盖：保留既有产物，仅刷新骨架字段
        old = C.load_json(out_path) or {}
        for k in ("case_id", "runtime"):
            if k in res:
                old.setdefault(k, res[k])
        C.save_json(out_path, old)
    else:
        C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"],
                      "out": out_path, "materials": len(materials),
                      "warnings": warnings}, ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)

    report = {"case": summary, "materials": [], "warnings": list(warnings)}
    assertions = []
    graph = {"nodes": [], "edges": []}
    diagram_path = None
    diagram_text = None

    # 1) 先定位来源图（优先级：DOT/Mermaid/GraphML/JSON > SVG）
    for m in materials:
        low = m.lower()
        if low.endswith((".dot", ".gv", ".mmd", ".mermaid", ".graphml")):
            diagram_path, diagram_text = m, C.read_text(m)
            break
    if diagram_path is None:
        for m in materials:
            low = m.lower()
            if low.endswith(".json"):
                obj = C.load_json(m)
                if isinstance(obj, dict) and ("nodes" in obj or "edges" in obj
                                              or "entities" in obj or "relations" in obj):
                    diagram_path, diagram_text = m, C.read_text(m)
                    break
    if diagram_path is None:
        for m in materials:
            if m.lower().endswith(".svg"):
                diagram_path, diagram_text = m, C.read_text(m)
                break

    # 2) 遍历材料：抽取文本与关系断言、解析图
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m)}
        if low.endswith(".pdf"):
            pages, note = C.extract_pdf_text(m, a.work)
            item["pdf"] = {"pages": list(pages.keys()), "note": note}
            if not pages:
                item["pdf"]["no_text_layer"] = True
                report.setdefault("ocr_needed", []).append(m)
            for pno in sorted(pages):
                loc = {"page": pno}
                assertions += C.extract_relations_from_text(
                    pages[pno], os.path.basename(m), locator_base=loc)
        elif m == diagram_path:
            item["role"] = "diagram-source"
        else:
            txt = C.read_material_text(m)
            if txt.strip():
                assertions += C.extract_relations_from_text(
                    txt, os.path.basename(m))
                item["text_bytes"] = len(txt)
        report["materials"].append(item)

    # 3) 解析来源图；若未找到结构图但材料 JSON 可作结构，则回退
    if diagram_path is not None:
        graph, gw = C.parse_graph(diagram_path, diagram_text)
        report["diagram"] = {"path": diagram_path, "warnings": gw}
    else:
        report["diagram"] = {"path": None,
                             "warnings": ["未发现来源图（DOT/Mermaid/GraphML/JSON/SVG）"]}

    # 4) 补充任务说明里的显式修正（“X 抑制 Y”“X→Y”）
    task_assertions = C.extract_relations_from_text(
        summary.get("task_text", ""), "task.md")
    assertions += task_assertions

    # 5) 生成证据映射与图稿规格
    evidence = C.build_evidence(assertions, graph["nodes"])
    changes = C.apply_assertions(graph, assertions, evidence)
    # 版面：任务要求“版面重排”默认 layered；仅箭头校正用 preserve 亦可，由 task 关键词决定
    mode = "layered" if _wants_relayout(summary.get("task_text", "")) else "preserve"
    C.layout_graph(graph, mode=mode)
    spec = {
        "case_id": summary.get("case_id"),
        "source_file": os.path.basename(diagram_path) if diagram_path else None,
        "format": C.detect_format(diagram_path or "", diagram_text or ""),
        "layout": {"mode": mode, "width": C.DEFAULT_W, "height": C.DEFAULT_H},
        "graph": graph,
        "legend": _default_legend(),
        "uncertainty": _build_uncertainty(changes, report, graph),
        "change_log": [{"time": C.now_iso(), "action": "extract",
                        "detail": "抽取 %d 实体 / %d 关系 / %d 条断言" %
                        (len(graph["nodes"]), len(graph["edges"]), len(assertions))}],
    }
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    C.save_json(os.path.join(a.work, "evidence_map.json"), evidence)
    C.save_json(os.path.join(a.work, "figure_spec.json"), spec)

    # 6) 写回 result.json 的 sources/uncertainty 增量（保留骨架其余字段）
    result_path = os.path.join(a.out, "result.json")
    res = C.load_json(result_path) or C.make_skeleton(summary, C.now_iso())
    res["case_id"] = res.get("case_id") or summary.get("case_id") or "unknown"
    res["sources"] = C.build_sources(a.input, spec, evidence)
    res["uncertainty"] = C.merge_uncertainty(res.get("uncertainty", []),
                                             spec.get("uncertainty", []))
    res["degradations"] = res.get("degradations", []) + warnings
    C.save_json(result_path, res)
    print(json.dumps({
        "ok": True, "materials": len(materials),
        "nodes": len(graph["nodes"]), "edges": len(graph["edges"]),
        "assertions": len(assertions), "changes": len(changes),
        "diagram": diagram_path, "ocr_needed": report.get("ocr_needed", []),
    }, ensure_ascii=False))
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
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    # 更新 result.json 的 export_files
    result_path = os.path.join(a.out, "result.json")
    if os.path.exists(result_path):
        res = C.load_json(result_path) or {}
        res["export_files"] = records
        C.save_json(result_path, res)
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
    res = C.merge_result(a.result, a.evidence, a.spec, a.input, a.work)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))}, ensure_ascii=False))
    return 0


def _wants_relayout(text):
    return bool(re_contains(text, r"重排|重画|重新布局|re-?layout|版面|布局"))


def re_contains(text, pat):
    import re as _re
    return _re.search(pat, text, _re.IGNORECASE)


def _default_legend():
    return [
        {"label": "激活/促进", "type": "activation"},
        {"label": "抑制/阻断", "type": "inhibition"},
        {"label": "结合/互作", "type": "binding"},
        {"label": "包含/组成", "type": "contains"},
    ]


def _build_uncertainty(changes, report, graph):
    out = []
    for c in changes:
        if c.get("kind") == "unmapped":
            a = c.get("assertion", {})
            out.append({
                "item": "关系断言未定位",
                "reason": "文本断言 %s --%s--> %s 的实体不在图中" %
                         (a.get("entity_a"), a.get("relation_type"), a.get("entity_b")),
                "impact": "该关系未绘制或校正",
                "mitigation": "核对实体别名后人工映射，或补实体节点",
            })
    if not graph.get("nodes"):
        out.append({"item": "图结构", "reason": "未解析出任何实体/关系",
                    "impact": "无法生成关系图", "mitigation": "提供 DOT/Mermaid/GraphML/JSON/SVG 来源图"})
    if report.get("ocr_needed"):
        out.append({"item": "PDF 文本层", "reason": "存在无文本层 PDF",
                    "impact": "证据抽取可能不完整", "mitigation": "OCR 并标注需人工复核"})
    return out


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="关系图箭头校正与版面重排 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="抽取材料与关系证据")
    e.set_defaults(func=cmd_extract)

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

    m = sub.add_parser("merge", parents=[common], help="合并证据/溯源/契约字段")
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
