#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 关系图箭头校正与版面重排 Skill 的薄调度层（鲁棒性变体）。

子命令（脚本均从 Skill 根目录用相对路径调用）：
  scaffold  发现输入并先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料、抽取文本、解析来源图、抽取关系断言并校正箭头，写中间产物
  render    把 figure_spec.json 渲染为分层可编辑 SVG
  export    把 SVG 导出为 PNG/PDF（外部渲染器链，缺失/失败如实降级）
  validate  校验 result.json 契约与产物可打开性
  merge     合并 evidence_map/provenance/sources 进 result.json，回填契约字段
  pipeline  按 scaffold→extract→render→export→merge→validate 一条龙跑，阶段故障隔离

退出码约定：
  0  成功（含优雅降级，errors/degradations 已记录）
  1  validate 发现契约错误（产物不满足契约）
  2  用法/输入错误（缺参数、缺输入文件、坏 spec 等），绝不抛 traceback
"""

import argparse
import json
import os
import re
import sys
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _out_json(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    found = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(found["case_path"], found["task_path"])
    res = C.make_skeleton(summary, C.now_iso())
    if not summary.get("case_keys") and summary.get("case_id") == "unknown":
        res.setdefault("uncertainty", []).append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或为空/坏 JSON",
            "impact": "无案例标识与 output_contract，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold",
        })
    for w in found["warnings"]:
        C.append_degradation(res, w)
    for s in found["skipped"]:
        C.append_degradation(res, "跳过材料 %s：%s" % (s["path"], s["reason"]))
    out_path = os.path.join(a.out, "result.json")
    if os.path.exists(out_path):
        old = C.load_json(out_path)
        if not isinstance(old, dict):
            old = {}
        for k in ("case_id", "runtime"):
            if k in res:
                old.setdefault(k, res[k])
        C.save_json(out_path, old)
    else:
        C.save_json(out_path, res)
    print(_out_json({"ok": True, "case_id": res["case_id"], "out": out_path,
                     "materials": len(found["materials"]),
                     "skipped": len(found["skipped"]),
                     "warnings": found["warnings"]}))
    return 0


def cmd_extract(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    found = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(found["case_path"], found["task_path"])

    report = {"case": summary, "materials": [], "warnings": list(found["warnings"]),
              "skipped": found["skipped"]}
    assertions = []
    graph = {"nodes": [], "edges": []}
    diagram = None
    diagram_text = ""

    # 1) 定位来源图（优先级：DOT > GraphML > Mermaid > JSON(含图结构) > SVG）
    for m in found["materials"]:
        if m["kind"] in ("dot", "graphml", "mermaid"):
            diagram = m
            break
    if diagram is None:
        for m in found["materials"]:
            if m["kind"] == "json":
                obj = C.load_json(m["path"])
                if isinstance(obj, dict) and any(k in obj for k in
                                                 ("nodes", "edges", "entities", "relations")):
                    diagram = m
                    break
    if diagram is None:
        for m in found["materials"]:
            if m["kind"] == "svg":
                diagram = m
                break

    if diagram is not None:
        info = C.read_text(diagram["path"])
        diagram_text = info["text"] if info["error"] is None else ""

    # 2) 遍历材料：抽取文本/PDF 文本与关系断言
    for m in found["materials"]:
        item = {"path": m["path"], "rel": m["rel"], "bytes": m["bytes"],
                "kind": m["kind"]}
        if m["kind"] == "pdf":
            pages, note = C.extract_pdf_text(m["path"], a.work)
            item["pdf"] = {"pages": list(pages.keys()), "note": note}
            if not pages:
                item["pdf"]["no_text_layer"] = True
                report.setdefault("ocr_needed", []).append(m["path"])
            for pno in sorted(pages):
                assertions += C.extract_relations_from_text(
                    pages[pno], os.path.basename(m["path"]), locator_base={"page": pno})
        elif m["kind"] == "raster":
            item["note"] = "位图材料，需视觉/OCR 识读（本包不自动 OCR）"
            report.setdefault("vision_needed", []).append(m["path"])
        elif diagram is not None and m["path"] == diagram["path"]:
            item["role"] = "diagram-source"
        else:
            txt = C.read_text(m["path"]).get("text", "")
            if txt.strip():
                assertions += C.extract_relations_from_text(
                    txt, os.path.basename(m["path"]))
                item["text_bytes"] = len(txt)
        report["materials"].append(item)

    # 3) 解析来源图；把实体证据指回实际来源图文件
    if diagram is not None:
        graph, gw = C.parse_graph(diagram["path"], diagram_text)
        dref = os.path.basename(diagram["path"])
        for n in graph["nodes"]:
            n.setdefault("source_ref", dref)
        report["diagram"] = {"path": diagram["path"], "warnings": gw}
    else:
        report["diagram"] = {"path": None,
                             "warnings": ["未发现来源图（DOT/Mermaid/GraphML/JSON/SVG）"]}

    # 4) 任务说明里的显式修正（“X 抑制 Y”“X→Y”）
    assertions += C.extract_relations_from_text(summary.get("task_text", ""), "task.md")

    # 5) 生成证据与图稿规格；先校正箭头再重排（任务要求「重排」时用 layered）
    evidence = C.build_evidence(assertions, graph["nodes"])
    changes = C.apply_assertions(graph, assertions, evidence)
    mode = "layered" if _wants_relayout(summary.get("task_text", "")) else "preserve"
    C.layout_graph(graph, mode=mode)
    spec = {
        "case_id": summary.get("case_id"),
        "source_file": os.path.basename(diagram["path"]) if diagram else None,
        "format": C.detect_format(diagram["path"] if diagram else "", diagram_text),
        "layout": {"mode": mode, "width": C.DEFAULT_W, "height": C.DEFAULT_H},
        "graph": graph,
        "legend": _default_legend(),
        "uncertainty": _build_uncertainty(changes, report, graph, found),
        "change_log": [{"time": C.now_iso(), "action": "extract",
                        "detail": "抽取 %d 实体 / %d 关系 / %d 条断言 / %d 处校正"
                        % (len(graph["nodes"]), len(graph["edges"]),
                           len(assertions), len(changes))}],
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
    for w in found["warnings"]:
        C.append_degradation(res, w)
    for s in found["skipped"]:
        C.append_degradation(res, "跳过材料 %s：%s" % (s["path"], s["reason"]))
    C.save_json(result_path, res)
    print(_out_json({
        "ok": True, "materials": len(found["materials"]),
        "nodes": len(graph["nodes"]), "edges": len(graph["edges"]),
        "assertions": len(assertions), "changes": len(changes),
        "diagram": diagram["path"] if diagram else None,
        "ocr_needed": report.get("ocr_needed", []),
        "vision_needed": report.get("vision_needed", []),
    }))
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not isinstance(spec, dict):
        print(_out_json({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec}))
        return 2
    out_dir = os.path.dirname(os.path.abspath(a.out))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    rendered = C.render_svg(spec, a.out)
    if not rendered.get("ok"):
        print(_out_json({"ok": False, "error": rendered.get("error"),
                         "out": a.out}))
        return 2
    inv = C.svg_inventory(a.out)
    print(_out_json({"ok": True, "out": a.out, **inv}))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        print(_out_json({"ok": False, "error": "SVG 不存在: %s" % a.svg}))
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    result_path = os.path.join(a.out, "result.json")
    if os.path.exists(result_path):
        res = C.load_json(result_path)
        if not isinstance(res, dict):
            res = {}
        res["export_files"] = records
        C.save_json(result_path, res)
    print(_out_json({"ok": True, "records": records}))
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    print(_out_json({"ok": not issues, "errors": issues, "warnings": warnings}))
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(_out_json({"ok": False, "error": "result.json 不存在"}))
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.input, a.work)
    print(_out_json({"ok": True, "status": res.get("status"),
                     "evidence": len(res.get("evidence_map", [])),
                     "provenance": len(res.get("provenance", []))}))
    return 0


def cmd_pipeline(a):
    """一条龙执行；每个阶段故障隔离，一个阶段失败不阻断后续（尽力产出）。"""
    result_path = os.path.join(a.out, "result.json")
    stages = [
        ("scaffold", cmd_scaffold, dict(input=a.input, out=a.out, work=a.work)),
        ("extract", cmd_extract, dict(input=a.input, out=a.out, work=a.work)),
        ("render", cmd_render, dict(spec=os.path.join(a.work, "figure_spec.json"),
                                    out=os.path.join(a.out, "figure.svg"))),
        ("export", cmd_export, dict(svg=os.path.join(a.out, "figure.svg"),
                                    out=a.out, work=a.work)),
        ("merge", cmd_merge, dict(result=result_path,
                                  evidence=os.path.join(a.work, "evidence_map.json"),
                                  spec=os.path.join(a.work, "figure_spec.json"),
                                  input=a.input, work=a.work)),
        ("validate", cmd_validate, dict(result=result_path, output_dir=a.out)),
    ]
    outcomes = []
    for name, fn, kw in stages:
        ns = SimpleNamespace(**kw)
        try:
            rc = fn(ns)
        except Exception as e:  # noqa: BLE001 —— 阶段故障隔离
            rc = 2
            _record_stage_failure(result_path, name,
                                  "%s: %s" % (type(e).__name__, e))
        if rc not in (0, 1, 2):
            rc = 2
        outcomes.append({"stage": name, "exit": rc})
    print(_out_json({"ok": True, "outcomes": outcomes, "result": result_path}))
    return 0


def _record_stage_failure(result_path, stage, detail):
    res = C.load_json(result_path)
    if not isinstance(res, dict):
        res = {"case_id": "unknown"}
    res.setdefault("errors", []).append("pipeline 阶段 %s 异常: %s" % (stage, detail))
    res.setdefault("change_log", []).append({
        "time": C.now_iso(), "action": "pipeline-stage-error",
        "detail": "%s: %s" % (stage, detail),
    })
    C.save_json(result_path, res)


def _wants_relayout(text):
    return bool(re.search(r"重排|重画|重新布局|re-?layout|版面|布局", text or "",
                          re.IGNORECASE))


def _default_legend():
    return [
        {"label": "激活/促进", "type": "activation"},
        {"label": "抑制/阻断", "type": "inhibition"},
        {"label": "结合/互作", "type": "binding"},
        {"label": "包含/组成", "type": "contains"},
    ]


def _build_uncertainty(changes, report, graph, found):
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
                    "impact": "无法生成关系图",
                    "mitigation": "提供 DOT/Mermaid/GraphML/JSON/SVG 来源图"})
    if report.get("ocr_needed"):
        out.append({"item": "PDF 文本层", "reason": "存在无文本层 PDF",
                    "impact": "证据抽取可能不完整", "mitigation": "OCR 并标注需人工复核"})
    if report.get("vision_needed"):
        out.append({"item": "位图来源图", "reason": "存在位图材料",
                    "impact": "无法自动解析箭头与节点", "mitigation": "用视觉/OCR 识读并标注需人工复核"})
    if found["skipped"]:
        out.append({"item": "被跳过的材料", "reason": "存在超过大小/数量上限的文件",
                    "impact": "输入可能不完整", "mitigation": "核对文件大小后重跑或人工补读"})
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

    e = sub.add_parser("extract", parents=[common], help="抽取材料与关系证据并校正箭头")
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

    p = sub.add_parser("pipeline", parents=[common],
                       help="一条龙执行（阶段故障隔离）")
    p.set_defaults(func=cmd_pipeline)
    return ap


def main(argv=None):
    try:
        ap = build_parser()
        args = ap.parse_args(argv)
        if not getattr(args, "cmd", None):
            ap.print_help()
            return 0
        return args.func(args)
    except SystemExit as e:
        # argparse 对缺参数/未知参数会 sys.exit(2)，这里转成退出码而不是 traceback
        return int(e.code or 0)
    except Exception as e:  # noqa: BLE001 —— 顶层兜底
        print(_out_json({"ok": False, "error": "%s: %s" % (type(e).__name__, e)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
