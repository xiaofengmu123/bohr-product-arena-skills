#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 生物实验样本计数与误差线绘图 Skill 的薄调度层。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并抽取数据表 → /app/work/extraction_report.json
  build     数据表 → figure_spec.json + evidence_map.json
  render    figure_spec.json → 分层可编辑 figure.svg
  export    figure.svg → figure.png / figure.pdf（多渲染器 + 纯 Python 兜底）
  merge     把 evidence/provenance/导出记录合并进 result.json
  validate  校验 result.json 契约与产物可打开性
  run       一键全流程（scaffold → extract → build → render → export → merge）

实现见 core_impl.py；所有脚本只依赖 Python 标准库。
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
    info = C.scan_case(case_path, task_path)
    started = C.now_iso()
    res = C.make_skeleton(info, started)
    if info["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或缺少 case_id",
            "impact": "无法定位案例，仅能继续按通用流程处理",
            "mitigation": "补足输入后重跑 scaffold"})
    for w in warnings:
        res["uncertainty"].append({"item": "input", "reason": w,
                                   "impact": "影响输入解析", "mitigation": ""})
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"],
                      "out": out_path}, ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    info = C.scan_case(case_path, task_path)
    tables = C.extract_tables(materials, a.work)
    report = {"case_id": info["case_id"], "materials": materials,
              "tables": tables, "warnings": warnings,
              "table_count": sum(1 for t in tables if t.get("rows"))}
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        C.save_json(result_path, C.make_skeleton(info, C.now_iso()))
    print(json.dumps({"ok": True, "materials": len(materials),
                      "tables": report["table_count"],
                      "report": os.path.join(a.work,
                                             "extraction_report.json")},
                     ensure_ascii=False))
    return 0


def cmd_build(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    info = C.scan_case(case_path, task_path)
    report = C.load_json(os.path.join(a.work, "extraction_report.json"))
    tables = (report or {}).get("tables") or C.extract_tables(materials, a.work)
    if info.get("case_data") is not None:
        tables = list(tables or []) + \
            C.table_from_obj(info.get("case_path", "case.json"),
                             info["case_data"],
                             info.get("hints", {}).get("_case_data_key", "data"))
    spec, evidence, sources, unc = C.build_spec(tables, info, a.work)
    C.save_json(os.path.join(a.work, "figure_spec.json"), spec)
    C.save_json(os.path.join(a.work, "evidence_map.json"), evidence)
    print(json.dumps({"ok": True, "groups": len(spec["x"]["groups"]),
                      "evidence": len(evidence),
                      "spec": os.path.join(a.work, "figure_spec.json"),
                      "uncertainty": len(unc)}, ensure_ascii=False))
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
    spec_path = a.spec or os.path.join(a.work, "figure_spec.json")
    spec = C.load_json(spec_path) or {"chart": {"type": "bar",
                                                "error_bar": "SEM"},
                                      "x": {"groups": [], "label": "Group"},
                                      "y": {"label": "Value", "unit": "",
                                            "min": 0, "max": 1},
                                      "title": ""}
    records = C.export_artifacts(a.svg, spec, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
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
    records = (C.load_json(os.path.join(a.work, "export_records.json")) or
               {}).get("records", [])
    case_path, task_path, _m, _w = C.discover_inputs(a.input)
    info = C.scan_case(case_path, task_path)
    res = C.merge_result(a.result, a.evidence, a.spec, a.work, records, info)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))},
                     ensure_ascii=False))
    return 0


def cmd_run(a):
    """一键全流程：任何一步失败都保留合法 result.json 并返回非零码。"""
    started = C.now_iso()
    errors = []
    try:
        os.makedirs(a.out, exist_ok=True)
        os.makedirs(a.work, exist_ok=True)
        case_path, task_path, materials, warnings = C.discover_inputs(a.input)
        info = C.scan_case(case_path, task_path)
        # ① 早落盘 partial 骨架
        res = C.make_skeleton(info, started)
        if info["case_id"] == "unknown":
            res["uncertainty"].append({
                "item": "case.json", "reason": "未找到 /input/case.json",
                "impact": "无案例标识", "mitigation": "补足输入后重跑"})
        C.save_json(os.path.join(a.out, "result.json"), res)

        # ② 抽取
        tables = C.extract_tables(materials, a.work)
        if info.get("case_data") is not None:
            tables = list(tables) + C.table_from_obj(
                info.get("case_path", "case.json"), info["case_data"],
                info.get("hints", {}).get("_case_data_key", "data"))
        C.save_json(os.path.join(a.work, "extraction_report.json"),
                    {"case_id": info["case_id"], "tables": tables,
                     "warnings": warnings})

        # ③ 建 spec + evidence
        spec, evidence, sources, unc = C.build_spec(tables, info, a.work)
        C.save_json(os.path.join(a.work, "figure_spec.json"), spec)
        C.save_json(os.path.join(a.work, "evidence_map.json"), evidence)

        # ④ 渲染 + 导出
        svg_path = os.path.join(a.out, "figure.svg")
        C.render_svg(spec, svg_path)
        records = C.export_artifacts(svg_path, spec, a.out, a.work)
        C.save_json(os.path.join(a.work, "export_records.json"),
                    {"svg": svg_path, "records": records, "time": C.now_iso()})

        # ⑤ 合并 + 校验
        res = C.merge_result(os.path.join(a.out, "result.json"),
                             os.path.join(a.work, "evidence_map.json"),
                             os.path.join(a.work, "figure_spec.json"),
                             a.work, records, info)
        issues, warns = C.validate_result(os.path.join(a.out, "result.json"),
                                          a.out)
        res["errors"] = list(set(res.get("errors", []) + issues))
        res["degradations"] = list(set(res.get("degradations", []) + warns))
        C.save_json(os.path.join(a.out, "result.json"), res)
        ok = not issues and res.get("status") in ("complete", "partial")
        print(json.dumps({"ok": ok, "case_id": res["case_id"],
                          "status": res["status"],
                          "groups": len(spec["x"]["groups"]),
                          "evidence": len(evidence),
                          "errors": res["errors"],
                          "degradations": res["degradations"]},
                         ensure_ascii=False))
        return 0 if ok else 1
    except Exception as e:  # noqa: BLE001
        errors.append("%s: %s" % (type(e).__name__, e))
        try:
            res = C.load_json(os.path.join(a.out, "result.json")) or \
                C.make_skeleton({"case_id": "unknown",
                                 "output_contract": None}, started)
            res["status"] = "failed"
            res["errors"] = list(set(res.get("errors", []) + errors))
            res["change_log"].append({"time": C.now_iso(), "action": "run",
                                      "detail": "流程异常，已保留最小合法结果"})
            C.save_json(os.path.join(a.out, "result.json"), res)
        except Exception:  # noqa: BLE001
            pass
        print(json.dumps({"ok": False, "status": "failed", "errors": errors},
                         ensure_ascii=False))
        return 1


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="生物实验样本计数与误差线绘图 Skill")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="抽取数据表")
    e.set_defaults(func=cmd_extract)

    b = sub.add_parser("build", parents=[common], help="数据表→spec+evidence")
    b.set_defaults(func=cmd_build)

    r = sub.add_parser("render", parents=[common], help="spec→SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="out", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG→PNG/PDF")
    x.add_argument("--svg", required=True)
    x.add_argument("--spec", default="")
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并证据/导出记录")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_merge)

    run = sub.add_parser("run", parents=[common], help="一键全流程")
    run.set_defaults(func=cmd_run)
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
