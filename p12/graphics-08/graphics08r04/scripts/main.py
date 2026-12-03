#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 生物实验样本计数与误差线绘图 Skill 的薄调度层。

子命令（均从 Skill 根目录用相对路径调用）：
  scaffold  发现输入并先落盘合法的 partial result.json（前 3 分钟内必须调用一次）
  extract   解析表格材料，写 /app/work 的 evidence_map / figure_spec / meta
  render    figure_spec.json -> 分层可编辑 SVG
  export    SVG -> PNG/PDF（探测渲染器，缺工具如实降级）
  validate  校验 result.json 契约、证据 locator+quote、SVG 可解析
  merge     合并 evidence_map / provenance / sources / uncertainty / limitations
  autorun   scaffold + extract + render + export + merge + validate 一键执行
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import plot_core as C  # noqa: E402


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False))
    return 0


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, _warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    if summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或缺少 case_id",
            "impact": "无法关联案例标识", "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    return _emit({"ok": True, "case_id": res["case_id"], "out": out_path})


def _build_spec_from_groups(groups, error_type, summary):
    """把多系列 groups 归一化为 figure_spec 的 series 结构。"""
    series_map = {}
    order = []
    for g in groups:
        key = g.get("series", "") or ""
        if key not in series_map:
            series_map[key] = {"name": key, "groups": []}
            order.append(key)
        series_map[key]["groups"].append(g)
    series = [series_map[k] for k in order]
    first = groups[0] if groups else {}
    title = (summary.get("task_brief", "") or "").lstrip("# ").strip()
    spec = {
        "schema": C.SCHEMA,
        "kind": "bar_error",
        "title": title,
        "x_label": first.get("label_header", "Group"),
        "y_label": first.get("value_header", "Value"),
        "y_unit": "",
        "error_bar": {"type": error_type, "ci_level": 0.95},
        "size": {"width": 1600, "height": 1000},
        "series": series,
    }
    return spec


def cmd_extract(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    evidence_map = []
    all_groups = []
    sources = []
    uncertainty = list()
    limitations = list()
    degradations = list()
    errors = list()
    report = {"case": summary, "materials": [], "warnings": warnings,
              "pdf_index": {}}
    error_type = "not_reported"

    for m in sorted(materials):
        rel = os.path.relpath(m, a.input)
        item = {"path": m, "rel": rel, "bytes": os.path.getsize(m)}
        low = m.lower()
        if low.endswith((".csv", ".tsv", ".txt")):
            groups, ev, etype, unc, err = C.extract_table(m, rel)
            if err:
                item["error"] = err
                errors.append({"item": rel, "reason": err,
                               "impact": "该材料未参与成图", "mitigation": "人工检查格式"})
            else:
                all_groups.extend(groups)
                evidence_map.extend(ev)
                if etype != "not_reported" or error_type == "not_reported":
                    error_type = etype
                uncertainty.extend(unc)
                sources.append({
                    "ref": rel, "path": m, "locator": "table",
                    "used_for": "柱状图取值/误差线/样本量",
                })
        elif low.endswith(".json"):
            data = C.load_json(m)
            if isinstance(data, dict) and isinstance(data.get("groups"), list):
                groups = data["groups"]
                all_groups.extend(groups)
                sources.append({"ref": rel, "path": m, "locator": "json",
                                "used_for": "柱状图数据"})
                for gi, g in enumerate(groups):
                    ev_id = "ev_%03d" % (len(evidence_map) + 1)
                    evidence_map.append({
                        "id": ev_id, "claim_kind": "datapoint",
                        "claim": "组 %s: value=%s, error=%s, n=%s"
                                 % (g.get("label"), g.get("value"),
                                    g.get("error"), g.get("n")),
                        "source_ref": rel,
                        "locator": {"file": rel, "anchor": "groups[%d]" % gi},
                        "quote": json.dumps(g, ensure_ascii=False),
                        "status": "confirmed", "basis": "text",
                        "maps_to": [], "notes": "",
                    })
                    g["evidence_id"] = ev_id
        elif low.endswith(".pdf"):
            index, note = C.extract_pdf_text(m, a.work)
            item["pdf"] = {"pages": list(index.keys()), "note": note}
            if not index:
                item["pdf"]["no_text_layer"] = True
                report.setdefault("ocr_needed", []).append(m)
                degradations.append({
                    "item": rel, "reason": "PDF 无文本层且 pdftotext 不可用",
                    "impact": "无法自动抽取表格", "mitigation": "OCR 或人工提供数据表"})
            report["pdf_index"][rel] = {k: len(v) for k, v in index.items()}
        elif low.endswith((".png", ".jpg", ".jpeg", ".gif", ".tif", ".tiff")):
            degradations.append({
                "item": rel, "reason": "图片材料需 OCR，不自动读数值",
                "impact": "数值无法自动抽取", "mitigation": "人工提供数据表或标注"})
        elif low.endswith((".xlsx", ".xls")):
            degradations.append({
                "item": rel, "reason": "xlsx 需外部库（本包仅标准库），不自动解析",
                "impact": "电子表格未参与成图", "mitigation": "导出为 CSV 后重跑"})
        else:
            item["note"] = "未识别的材料类型，忽略"
        report["materials"].append(item)

    # 去重 uncertainty（按 item+reason）
    seen_unc = set()
    uniq_unc = []
    for u in uncertainty:
        key = (u.get("item", ""), u.get("reason", ""))
        if key not in seen_unc:
            seen_unc.add(key)
            uniq_unc.append(u)

    if not all_groups:
        limitations.append({
            "item": "no_numeric_data",
            "reason": "未从材料抽取到可成图的数值/误差/样本量数据",
            "impact": "无法生成柱状图", "mitigation": "补充数据表或人工提供 figure_spec.json"})

    # 没有任何误差值时，不宣称误差棒语义，图例诚实标注「无误差数据」
    if all_groups and all(
            C.to_number(g.get("error")) is None
            and C.to_number(g.get("error_low")) is None
            and C.to_number(g.get("error_high")) is None
            for g in all_groups):
        error_type = "none"

    spec = _build_spec_from_groups(all_groups, error_type, summary)

    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    C.save_json(os.path.join(a.work, "evidence_map.json"), evidence_map)
    C.save_json(os.path.join(a.work, "figure_spec.json"), spec)
    C.save_json(os.path.join(a.work, "extraction_meta.json"), {
        "sources": sources,
        "uncertainty": uniq_unc,
        "limitations": limitations,
        "degradations": degradations,
        "pending_human": [],
        "errors": errors,
    })

    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        C.save_json(result_path,
                    C.make_skeleton(summary, C.now_iso()))

    return _emit({
        "ok": True, "materials": len(materials), "groups": len(all_groups),
        "evidence": len(evidence_map), "error_type": error_type,
        "report": os.path.join(a.work, "extraction_report.json"),
        "spec": os.path.join(a.work, "figure_spec.json"),
        "uncertainty": len(uniq_unc), "limitations": len(limitations),
    })


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not isinstance(spec, dict):
        return _emit({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec})
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    C.render_svg(spec, a.out)
    inv = C.svg_inventory(a.out)
    return _emit({"ok": True, "out": a.out, **inv})


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        return _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg})
    records = C.export_svg(a.svg, a.out, a.work)
    return _emit({"ok": True, "records": records})


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    return _emit({"ok": not issues, "errors": issues, "warnings": warnings})


def cmd_merge(a):
    if not os.path.exists(a.result):
        return _emit({"ok": False, "error": "result.json 不存在"})
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    return _emit({"ok": True, "status": res.get("status"),
                  "evidence": len(res.get("evidence_map", [])),
                  "provenance": len(res.get("provenance", []))})


def cmd_autorun(a):
    steps = []
    # 1. scaffold：先落盘 partial
    r = cmd_scaffold(a)
    steps.append(("scaffold", r))
    # 2. extract
    r = cmd_extract(a)
    steps.append(("extract", r))
    spec_path = os.path.join(a.work, "figure_spec.json")
    svg_path = os.path.join(a.out, "figure.svg")
    # 3. render（有数据才渲染）
    if os.path.exists(spec_path):
        spec = C.load_json(spec_path)
        has_data = bool(spec.get("series")) if isinstance(spec, dict) else False
        if has_data:
            C.render_svg(spec, svg_path)
            steps.append(("render", {"ok": True, "out": svg_path}))
        else:
            steps.append(("render", {"ok": False, "error": "spec 无数据，跳过渲染"}))
    # 4. export（有 SVG 才导出）
    if os.path.exists(svg_path):
        records = C.export_svg(svg_path, a.out, a.work)
        steps.append(("export", {"ok": True, "records": records}))
    # 5. merge
    result_path = os.path.join(a.out, "result.json")
    res = C.merge_result(result_path, os.path.join(a.work, "evidence_map.json"),
                         spec_path, a.work)
    steps.append(("merge", {"ok": True, "status": res.get("status")}))
    # 6. validate
    issues, warnings = C.validate_result(result_path, a.out)
    steps.append(("validate", {"ok": not issues, "errors": issues,
                               "warnings": warnings}))
    return _emit({"ok": True, "status": res.get("status"), "steps": steps})


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="生物实验样本计数与误差线绘图 Skill")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="解析材料并抽取数据/证据")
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

    m = sub.add_parser("merge", parents=[common], help="合并证据与溯源")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_merge)

    au = sub.add_parser("autorun", parents=[common], help="一键完整管线")
    au.set_defaults(func=cmd_autorun)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return _emit({"ok": False, "error": "interrupted"})
    except Exception as exc:  # noqa: BLE001 —— 任何异常都不崩溃，转为可读输出
        return _emit({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})


if __name__ == "__main__":
    sys.exit(main())
