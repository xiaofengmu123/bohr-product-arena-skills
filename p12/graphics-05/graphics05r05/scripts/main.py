#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — XRD 图稿自查与修复 Skill 的薄调度层（实现见 core.py）。

子命令：
  scaffold  先落盘合法的 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料、解析 2θ/强度数据、跑 XRD 自查、写 evidence_map + figure_spec
  render    把 figure_spec.json 渲染为分层可编辑 SVG
  export    把 SVG 导出为 PNG/PDF（无可用导出器时如实记录 failed）
  validate  校验 result.json 契约完整性与产物存在性
  merge     把 evidence_map / provenance 合并进 result.json 并追加 change_log

默认（无子命令）：打印帮助并退出 0；不静默覆盖已存在的正式产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_info = C.read_case(a.input)
    started = C.now_iso()
    # 已存在 result.json 则只追加 change_log，不覆盖正式产物
    result_path = os.path.join(a.out, "result.json")
    res = C.load_or_skeleton(result_path, case_info)
    if os.path.exists(result_path):
        C.append_change_log(res, "scaffold", "重跑 scaffold：刷新骨架并保留已有字段")
    else:
        res = C.make_skeleton(case_info, started)
    C.apply_contract(case_info["contract"], res)
    C.save_json(result_path, res)
    print(json.dumps({"ok": True, "case_id": res.get("case_id"),
                      "contract_fields": len(case_info["contract"]),
                      "out": result_path}, ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_info = C.read_case(a.input)
    result_path = os.path.join(a.out, "result.json")
    res = C.load_or_skeleton(result_path, case_info)

    report = {"case": {"case_id": case_info["case_id"]}, "materials": [],
              "data_files": [], "issues": [], "warnings": case_info["warnings"]}
    evidence_map, provenance = [], []
    spec_series = []
    ev_counter = [0]

    for m in case_info["materials"]:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m) if os.path.exists(m) else 0,
                "kind": "unknown"}
        if low.endswith((".csv", ".txt", ".dat", ".xy", ".xye", ".ras", ".asc")):
            item["kind"] = "tabular"
            x, y, meta = C.parse_xy(m)
            item["meta"] = meta
            if meta.get("error"):
                report["issues"].append({"file": os.path.basename(m),
                                         "severity": "error",
                                         "message": meta["error"]})
            else:
                issues, peaks = C.check_xrd_data(x, y, meta)
                item["n_points"] = len(x)
                item["peaks"] = [{"index": i, "pos": round(x[i], 4),
                                  "intensity": round(y[i], 4)} for i in peaks]
                report["issues"].extend(issues)
                report["data_files"].append(os.path.basename(m))
                # evidence_map：解析成功的正向结论 + 逐条问题，均带 locator + 逐字 quote
                ev_counter[0] += 1
                first_line = None
                raw_text = C.read_text(m)
                if raw_text:
                    first_line = next((ln for ln in raw_text.splitlines()
                                       if ln.strip()), "")
                evidence_map.append({
                    "id": "ev_%03d" % ev_counter[0], "claim_kind": "data_parsed",
                    "claim": "解析 2θ/强度数据：n=%d, 2θ=%.4f..%.4f, 峰值 %d 个"
                             % (len(x), min(x), max(x), len(peaks)),
                    "source_ref": os.path.basename(m),
                    "locator": {"file": os.path.basename(m),
                                "where": "data rows 1..%d" % len(x)},
                    "quote": first_line or "", "status": "confirmed",
                    "basis": "text",
                    "maps_to": ["data:%s" % os.path.basename(m)], "notes": ""})
                for iss in issues:
                    ev_counter[0] += 1
                    eid = "ev_%03d" % ev_counter[0]  # 统一用递增计数，保证唯一
                    evidence_map.append({
                        "id": eid, "claim_kind": "data_check",
                        "claim": "%s: %s" % (iss["code"], iss["message"]),
                        "source_ref": os.path.basename(m),
                        "locator": {"file": iss["locator"]["file"],
                                    "where": iss["locator"]["where"]},
                        "quote": iss["quote"], "status": "confirmed",
                        "basis": "text", "maps_to": [iss["code"]], "notes": ""})
                # provenance：数据文件作为一个可追溯实体
                provenance.append({
                    "element": "data:%s" % os.path.basename(m), "kind": "data",
                    "evidence_id": "ev_data_%s" % os.path.basename(m),
                    "source_ref": os.path.basename(m),
                    "mapping": "series=%s (n=%d, x=%.4f..%.4f)"
                              % (os.path.basename(m), len(x), min(x), max(x)),
                    "version": "v1", "confirmed": True})
                spec_series.append({
                    "id": "data:%s" % os.path.basename(m),
                    "label": os.path.splitext(os.path.basename(m))[0],
                    "kind": "line", "x": x, "y": y,
                    "source_ref": os.path.basename(m),
                    "source_path": m, "locator": "data rows 1..%d" % len(x),
                    "used_for": "XRD 实测谱",
                    "peaks": [{"pos": x[i], "intensity": y[i], "hkl": ""}
                              for i in peaks[:60]],
                })
        elif low.endswith((".png", ".jpg", ".jpeg", ".gif", ".pdf", ".svg")):
            item["kind"] = "figure"
            res.setdefault("uncertainty", []).append({
                "item": os.path.basename(m),
                "reason": "图像/PDF 类图稿无法由纯标准库自动解析，需视觉/OCR 复核",
                "impact": "坐标轴、单位、hkl 标注需人工或模型视觉确认",
                "mitigation": "标注为 pending_human，由模型读取图像后补录",
            })
        report["materials"].append(item)

    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    C.save_json(os.path.join(a.work, "evidence_map.json"),
                {"evidence_map": evidence_map, "provenance": provenance})
    C.save_json(os.path.join(a.work, "figure_spec.json"),
                {"figure": {"title": case_info["case_id"],
                            "xlabel": "2θ / degree", "ylabel": "Intensity / a.u."},
                 "series": spec_series, "legend": {"show": True},
                 "evidence": []})
    res["evidence_map"] = evidence_map
    res["provenance"] = provenance
    for s in spec_series:
        if not any(x.get("ref") == s["source_ref"] for x in res.setdefault("sources", [])):
            res["sources"].append({"ref": s["source_ref"], "path": s["source_path"],
                                   "locator": s["locator"], "used_for": s["used_for"]})
    C.append_change_log(res, "extract", "发现 %d 个材料、解析 %d 个数据文件、检出 %d 条问题"
                        % (len(report["materials"]), len(report["data_files"]),
                           len(report["issues"])))
    C.save_json(result_path, res)
    print(json.dumps({"ok": True, "materials": len(report["materials"]),
                      "data_files": len(report["data_files"]),
                      "issues": len(report["issues"]),
                      "report": os.path.join(a.work, "extraction_report.json")},
                     ensure_ascii=False))
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not isinstance(spec, dict):
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec},
                         ensure_ascii=False))
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.svg_out)) or ".", exist_ok=True)
    C.render_xrd_svg(spec, a.svg_out)
    inv = C.svg_inventory(a.svg_out)
    if inv.get("parseable"):
        # 回写 result.json 的主产物与可编辑源文件字段（路径相对输出目录）
        result_path = os.path.join(a.out, "result.json")
        case_info = C.read_case(a.input)
        res = C.load_or_skeleton(result_path, case_info)
        rel = os.path.basename(a.svg_out)
        res["primary_outputs"] = [{"path": rel, "kind": "svg"}]
        res["editable_source_files"] = [{"path": rel, "kind": "svg",
                                         "layers": True, "editable_text": True,
                                         "note": "矢量可编辑源文件，标签可单独修改"}]
        C.append_change_log(res, "render", "渲染 SVG：%s（图元 %d，证据链接 %d）"
                            % (rel, inv.get("elements", 0),
                               inv.get("evidence_links", 0)))
        C.save_json(result_path, res)
    print(json.dumps({"ok": inv.get("parseable", False), "out": a.svg_out, **inv},
                     ensure_ascii=False))
    return 0 if inv.get("parseable") else 1


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    # 回写 result.json 的 export_files 与 change_log
    result_path = os.path.join(a.out, "result.json")
    case_info = C.read_case(a.input)
    res = C.load_or_skeleton(result_path, case_info)
    res["export_files"] = records
    ok_cnt = sum(1 for r in records if r.get("status") == "ok")
    if ok_cnt and ok_cnt == len(records):
        res["status"] = "complete"
    elif ok_cnt:
        res["status"] = "partial"
    C.append_change_log(res, "export", "导出 %d/%d 成功，工具=%s"
                        % (ok_cnt, len(records),
                           (records[0].get("tool") if records else "none")))
    if not ok_cnt:
        res.setdefault("degradations", []).append(
            "无可用导出器，PNG/PDF 未生成；保留可编辑 SVG 源文件")
    C.save_json(result_path, res)
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not errors, "errors": errors,
                      "warnings": warnings}, ensure_ascii=False))
    return 0 if not errors else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))}, ensure_ascii=False))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="XRD 图稿自查与修复 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并解析/自查 XRD 数据")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", parents=[common], help="figure_spec.json -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="svg_out", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并 evidence_map/provenance")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_merge)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    try:
        return a.func(a)
    except Exception as exc:  # 任何异常都不应让进程裸崩
        print(json.dumps({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)},
                         ensure_ascii=False))
        return 3


if __name__ == "__main__":
    sys.exit(main())
