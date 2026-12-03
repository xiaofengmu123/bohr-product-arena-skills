#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 关系图箭头校正与版面重排（G02）Skill 入口（薄调度层，实现见 core.py）。

子命令：
  scaffold  先落盘合法 partial/insufficient 结果骨架（前 3 分钟内必须调用一次）
  inspect   发现并分类 /input 材料，写 /app/work/inventory.json
  extract   解析原 SVG + 抽取 ground truth → diff 校正 → 重排 → figure_spec.json
  render    figure_spec.json → 分层可编辑 SVG
  export    SVG → PNG/PDF（外部渲染器链，失败如实降级）
  validate  校验 result.json 契约与产物可打开性
  finalize  把 evidence/corrections/spec 合并进 result.json

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False))
    return 0


def cmd_scaffold(a):
    case_path, task_path, _materials, warnings = C.discover_inputs(a.input)
    summary, cwarn = C.scan_case(case_path)
    res = C.make_skeleton(summary, C.now_iso())
    for w in warnings + cwarn:
        res["errors"].append(w)
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    out_path = os.path.join(a.out, "result.json")
    C.write_json(out_path, res)
    return _emit({"ok": True, "case_id": res["case_id"], "status": res["status"],
                  "out": out_path, "contract_keys": res.get("_contract_keys", [])})


def cmd_inspect(a):
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary, cwarn = C.scan_case(case_path)
    items = []
    for m in materials:
        try:
            size = os.path.getsize(m)
        except OSError:
            size = -1
        items.append({"path": m, "rel": os.path.relpath(m, a.input),
                      "kind": C.classify_material(m), "bytes": size})
    report = {"case": summary, "case_path": case_path, "task_path": task_path,
              "materials": items, "warnings": warnings + cwarn,
              "counts": {"materials": len(items),
                         "vector": sum(1 for i in items if i["kind"] == "vector"),
                         "image": sum(1 for i in items if i["kind"] == "image"),
                         "pdf": sum(1 for i in items if i["kind"] == "pdf"),
                         "text": sum(1 for i in items if i["kind"] == "text")}}
    os.makedirs(a.work, exist_ok=True)
    C.write_json(os.path.join(a.work, "inventory.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        os.makedirs(a.out, exist_ok=True)
        C.write_json(result_path, C.make_skeleton(summary, C.now_iso()))
    return _emit({"ok": True, "materials": len(items), "counts": report["counts"],
                  "report": os.path.join(a.work, "inventory.json")})


def _find_diagram(materials):
    """优先 SVG，其次 PNG/PDF。"""
    vec = [m for m in materials if C.classify_material(m) == "vector"]
    img = [m for m in materials if C.classify_material(m) in ("image", "pdf")]
    return (vec + img)[:1] or [None]


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, _task, materials, warnings = C.discover_inputs(a.input)
    summary, cwarn = C.scan_case(case_path)
    diag = _find_diagram(materials)
    diag_path = diag[0]
    graph, gerr = (None, [])
    if diag_path:
        graph, gerr = C.parse_svg_graph(diag_path)
    gt = summary.get("ground_truth")

    corrections, nodes, edges = [], [], []
    evidence = []
    uncertainty = []
    pending_human = []
    degradations = []

    if graph is None:
        uncertainty.append({
            "item": "关系图解析",
            "reason": "未找到或无法解析 SVG：%s" % "; ".join(gerr or ["无"]),
            "impact": "无法机器比对箭头方向，需 Agent 用视觉/OCR 识读",
            "mitigation": "用视觉/OCR 读图，人工登记 nodes/edges 后重跑",
        })
    else:
        if gerr:
            degradations.extend({"item": "SVG 解析", "reason": g, "impact": "部分边/节点缺失"} for g in gerr)
        # 证据：解析出的节点/边逐条引用
        for nd in graph.get("nodes") or []:
            evidence.append({
                "id": "ev_node_%s" % nd["id"],
                "claim_kind": "node",
                "claim": "节点 %s（%s）" % (nd["id"], nd.get("label")),
                "source_ref": os.path.basename(diag_path) if diag_path else "diagram",
                "locator": {"file": os.path.basename(diag_path) if diag_path else "",
                            "element": "node %s" % nd["id"]},
                "quote": 'data-object-id="%s" label="%s"' % (nd["id"], nd.get("label")),
                "status": "confirmed", "basis": "svg", "maps_to": [nd["id"]],
            })
        for e in graph.get("edges") or []:
            if e.get("from") == "unknown" or e.get("to") == "unknown":
                uncertainty.append({
                    "item": "边 %s" % e.get("id", "?"),
                    "reason": "SVG 边缺少 data-from/data-to，端点未知",
                    "impact": "该边无法自动校正方向",
                    "mitigation": "人工/视觉识别端点后补入 spec",
                })
                continue
            status = "confirmed" if e.get("kind") != "unknown" else "inferred"
            evidence.append({
                "id": "ev_edge_%s" % (e.get("id") or len(evidence)),
                "claim_kind": "edge",
                "claim": "%s -(%s)-> %s" % (e["from"], e.get("kind"), e["to"]),
                "source_ref": os.path.basename(diag_path) if diag_path else "diagram",
                "locator": {"file": os.path.basename(diag_path) if diag_path else "",
                            "element": "edge %s" % (e.get("id") or "")},
                "quote": 'data-from="%s" data-to="%s" data-kind="%s"'
                         % (e["from"], e["to"], e.get("kind")),
                "status": status, "basis": "svg", "maps_to": [e.get("id") or ""],
            })

    if gt is None:
        uncertainty.append({
            "item": "ground_truth",
            "reason": "case.json 未提供权威关系说明（nodes/edges/relationships 等）",
            "impact": "无法自动判定箭头方向对错，仅能重排，不能盲改箭头",
            "mitigation": "从 task.md/材料人工抽取正确关系后补入 ground_truth",
        })
    else:
        for nd in gt.get("nodes") or []:
            evidence.append({
                "id": "ev_gt_node_%s" % nd["id"],
                "claim_kind": "node",
                "claim": "权威节点 %s（%s）" % (nd["id"], nd.get("label")),
                "source_ref": "case.json",
                "locator": {"file": "case.json", "element": "ground_truth node %s" % nd["id"]},
                "quote": json.dumps(nd, ensure_ascii=False),
                "status": "confirmed", "basis": "text", "maps_to": [nd["id"]],
            })
        for e in gt.get("edges") or []:
            evidence.append({
                "id": "ev_gt_edge_%s" % e["id"],
                "claim_kind": "edge",
                "claim": "权威关系 %s -(%s)-> %s" % (e["from"], e["kind"], e["to"]),
                "source_ref": "case.json",
                "locator": {"file": "case.json", "element": "ground_truth edge %s" % e["id"]},
                "quote": json.dumps(e, ensure_ascii=False),
                "status": "confirmed", "basis": "text", "maps_to": [e["id"]],
            })
        if graph is not None:
            corrections = C.diff_graph(graph, gt)
            for c in corrections:
                evid = "ev_cor_%s" % c["id"]
                c["evidence_id"] = evid
                if c["status"] == "pending_human":
                    pending_human.append({
                        "item": "边 %s" % c["id"],
                        "reason": c["reason"],
                        "impact": "该边暂不删除/不自动改，交人工确认",
                    })
                else:
                    evidence.append({
                        "id": evid, "claim_kind": "correction",
                        "claim": c["action"] + " " + json.dumps(c.get("after"), ensure_ascii=False),
                        "source_ref": "case.json",
                        "locator": {"file": "case.json", "element": "correction %s" % c["id"]},
                        "quote": json.dumps(c, ensure_ascii=False),
                        "status": c["status"], "basis": "diff",
                        "maps_to": [c["from"], c["to"]],
                    })
            nodes, edges = C.apply_corrections(graph, gt, corrections)
        else:
            nodes = list(gt.get("nodes") or [])
            edges = list(gt.get("edges") or [])

    # 布局（先量前后，后重排）
    layout_opts = {}
    if isinstance(summary.get("_layout_opts"), dict):
        layout_opts = summary["_layout_opts"]
    positions, back = C.layout_graph(nodes, edges, layout_opts)
    metrics = C.layout_metrics(nodes, positions, edges)

    fig_id = "corrected"
    title = (graph or {}).get("title") or "关系图（箭头校正与重排后）"
    canvas_w = int(layout_opts.get("width") or 1200)
    canvas_h = int(layout_opts.get("height") or 800)
    spec = {
        "schema": "relgraph-spec/v1",
        "figure_id": fig_id,
        "width": canvas_w, "height": canvas_h,
        "title": title,
        "caption": "corrected",
        "layout": dict(layout_opts),
        "nodes": nodes,
        "edges": edges,
        "positions": {k: [round(v[0], 1), round(v[1], 1)] for k, v in positions.items()},
        "corrections": corrections,
        "layout_report": metrics,
        "feedback_edges": list(back),
        "figure_files": [{"path": "figure.svg", "kind": "svg"}],
    }
    C.write_json(os.path.join(a.work, "graph_before.json"), graph or {})
    C.write_json(os.path.join(a.work, "ground_truth.json"), gt or {})
    C.write_json(os.path.join(a.work, "evidence_map.json"), evidence)
    C.write_json(os.path.join(a.work, "corrections.json"), corrections)
    C.write_json(os.path.join(a.work, "figure_spec.json"), spec)

    # 增量写回 result.json（不覆盖已有，只补新字段）
    result_path = os.path.join(a.out, "result.json")
    res, _err = C.read_json(result_path)
    if res is None:
        res = C.make_skeleton(summary, C.now_iso())
    res["sources"] = [{"ref": os.path.basename(diag_path), "path": diag_path,
                       "used_for": "关系图箭头校正与重排"} for _ in ([0] if diag_path else [])]
    res["uncertainty"] = (res.get("uncertainty") or []) + uncertainty
    res["pending_human"] = (res.get("pending_human") or []) + pending_human
    res["degradations"] = (res.get("degradations") or []) + degradations
    res["change_log"] = (res.get("change_log") or []) + [{
        "time": C.now_iso(), "action": "extract",
        "detail": "解析 SVG=%s，corrections=%d，nodes=%d，edges=%d，crossings=%d"
                  % (os.path.basename(diag_path) if diag_path else "None",
                     len(corrections), len(nodes), len(edges),
                     metrics.get("edge_crossings", 0)),
    }]
    os.makedirs(a.out, exist_ok=True)
    C.write_json(result_path, res)
    return _emit({"ok": True, "diagram": diag_path,
                  "corrections": len(corrections),
                  "nodes": len(nodes), "edges": len(edges),
                  "layout_report": metrics,
                  "uncertainty": len(uncertainty),
                  "pending_human": len(pending_human)})


def cmd_render(a):
    spec, err = C.read_json(a.spec)
    if err or not spec:
        return _emit({"ok": False, "error": "spec 缺失或不可解析: %s" % err})
    style, _ = C.read_json(a.style) if getattr(a, "style", None) else (None, None)
    if not isinstance(style, dict):
        style = C.default_style()
    out = a.svg
    C.write_text(out, C.build_svg(spec, style))
    inv = C.svg_inventory(out)
    return _emit({"ok": True, "out": out, "nodes": (inv or {}).get("nodes"),
                  "edges": (inv or {}).get("edges")})


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        return _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg})
    records = C.export_svg(a.svg, a.out, a.work)
    C.write_json(os.path.join(a.work, "export_records.json"),
                 {"svg": a.svg, "records": records, "time": C.now_iso()})
    return _emit({"ok": True, "records": records})


def cmd_validate(a):
    case_path, _t, _m, _w = C.discover_inputs(a.input)
    summary, _cw = C.scan_case(case_path)
    errors, warnings = C.validate_result(a.result, a.output_dir,
                                         summary.get("contract_keys"))
    _emit({"ok": not errors, "errors": errors, "warnings": warnings})
    return 0 if not errors else 1


def cmd_finalize(a):
    res, err = C.finalize_result(a.result, a.evidence, a.spec, a.corrections, a.out)
    if err:
        return _emit({"ok": False, "error": err})
    return _emit({"ok": True, "status": res.get("status"),
                  "corrections": len(res.get("corrections", [])),
                  "evidence": len(res.get("evidence_map", [])),
                  "validation": res.get("_validation", {})})


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="关系图箭头校正与版面重排 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    i = sub.add_parser("inspect", parents=[common], help="发现并分类输入材料")
    i.set_defaults(func=cmd_inspect)

    e = sub.add_parser("extract", parents=[common], help="解析 SVG + 校正 + 重排 → spec")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", parents=[common], help="figure_spec.json → SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", required=True)
    r.add_argument("--style", default="")
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG → PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    f = sub.add_parser("finalize", parents=[common], help="合并进 result.json")
    f.add_argument("--result", required=True)
    f.add_argument("--evidence", default="")
    f.add_argument("--spec", default="")
    f.add_argument("--corrections", default="")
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
    except Exception as e:  # 顶层兜底：不因异常留下不完整产物
        try:
            _emit({"ok": False, "error": "unhandled: %s: %s"
                   % (type(e).__name__, e)})
        except Exception:
            pass
        return 2


if __name__ == "__main__":
    sys.exit(main())
