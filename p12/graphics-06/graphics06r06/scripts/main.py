#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 电池充放电与循环性能作图 Skill 入口（薄调度层）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料、解析电池数据、写 plan.json + figure_model.json + evidence_map.json
  render    figure_model.json -> figure.svg（内置标准库渲染器）
  export    figure.svg -> figure.png/pdf（外部渲染器经 subprocess）
  validate  校验 result.json 契约与产物
  merge     把 evidence_map / provenance 合并进 result.json

默认（无子命令）：打印帮助并退出 0；不静默覆盖已有产物。
仅依赖 Python 标准库。实现见 core_impl.py。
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
    case_path, task_path, _materials, _warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    if summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或缺少 case_id",
            "impact": "无法确认案例标识，抽取仍可进行",
            "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "out": out_path},
                     ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    model, evidence, model_warnings = C.build_figure_model(
        summary, materials, a.work)
    all_warnings = warnings + model_warnings
    report = {
        "case": {"case_id": summary["case_id"]},
        "materials": [{"path": m, "rel": os.path.basename(m),
                       "bytes": os.path.getsize(m)} for m in materials],
        "warnings": all_warnings,
        "n_panels": len(model.get("figure", {}).get("panels", [])),
        "n_series": sum(len(p.get("series", []))
                        for p in model.get("figure", {}).get("panels", [])),
        "n_evidence": len(evidence),
    }
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)

    model_path = os.path.join(a.work, "figure_model.json")
    C.save_json(model_path, model)
    ev_path = os.path.join(a.work, "evidence_map.json")
    C.save_json(ev_path, {
        "evidence_map": evidence,
        "provenance": model.get("provenance", []),
        "sources": model.get("sources", []),
    })
    plan_path = os.path.join(a.work, "plan.json")
    C.save_json(plan_path, C.build_plan(summary, materials, model))

    # 更新 result.json 骨架（不覆盖已存在的正式产物）
    result_path = os.path.join(a.out, "result.json")
    res = C.load_json(result_path)
    if res is None:
        res = C.make_skeleton(summary, C.now_iso())
    res["sources"] = model.get("sources", [])
    res["provenance"] = model.get("provenance", [])
    res["evidence_map"] = evidence
    for w in all_warnings:
        res.setdefault("uncertainty", []).append({
            "item": "材料解析", "reason": w, "impact": "可能缺图面",
            "mitigation": "人工核对数据列名后重跑 extract",
        })
    res.setdefault("change_log", []).append({
        "time": C.now_iso(), "action": "extract",
        "detail": "写 plan.json/figure_model.json/evidence_map.json；%d 面板 %d 序列"
                  % (report["n_panels"], report["n_series"]),
    })
    C.save_json(result_path, res)

    print(json.dumps({
        "ok": True, "materials": len(materials),
        "panels": report["n_panels"], "series": report["n_series"],
        "warnings": all_warnings,
        "model": model_path, "evidence": ev_path, "plan": plan_path,
    }, ensure_ascii=False))
    return 0


def cmd_render(a):
    model = C.load_json(a.spec)
    if not model:
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec},
                         ensure_ascii=False))
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    C.render_svg(model, a.out)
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
    # 回写 result.json 的 export_files 与 primary_outputs
    result_path = os.path.join(a.out, "result.json")
    res = C.load_json(result_path)
    if res is not None:
        res["export_files"] = records
        ok_exports = [r["path"] for r in records if r.get("status") == "ok"]
        res["primary_outputs"] = [
            {"path": p, "kind": p.rsplit(".", 1)[-1]} for p in ok_exports]
        res["editable_source_files"] = [{
            "path": "figure.svg", "kind": "svg", "layers": True,
            "editable_text": True, "note": "内置标准库渲染器产出，可编辑",
        }]
        if any(r.get("status") == "failed" for r in records):
            res.setdefault("degradations", []).append({
                "item": "导出", "reason": "外部渲染器不可用",
                "fallback": "保留可编辑 SVG 源文件"})
            res["status"] = "partial"
        res.setdefault("change_log", []).append({
            "time": C.now_iso(), "action": "export",
            "detail": "%d 个导出文件（%d 成功）"
                      % (len(records), len(ok_exports))})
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
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    print(json.dumps({
        "ok": True, "status": res.get("status"),
        "evidence": len(res.get("evidence_map", [])),
        "provenance": len(res.get("provenance", [])),
    }, ensure_ascii=False))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(
        prog="main.py", description="电池充放电与循环性能作图 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="解析数据并构建中间表示")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", parents=[common], help="figure_model.json -> SVG")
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

    m = sub.add_parser("merge", parents=[common], help="合并 evidence/provenance")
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
    except Exception as e:  # 任何异常都尽量留下合法结果
        out = getattr(a, "out", "/app/output")
        os.makedirs(out, exist_ok=True)
        res_path = os.path.join(out, "result.json")
        res = C.load_json(res_path) or C.make_skeleton(
            {"case_id": "unknown", "case_keys": [], "output_contract": None})
        res.setdefault("errors", []).append({
            "cmd": a.cmd, "error": "%s: %s" % (type(e).__name__, e)})
        res["status"] = "failed"
        res.setdefault("change_log", []).append({
            "time": C.now_iso(), "action": "crash-" + a.cmd,
            "detail": "%s: %s" % (type(e).__name__, e)})
        C.save_json(res_path, res)
        print(json.dumps({"ok": False, "cmd": a.cmd,
                          "error": "%s: %s" % (type(e).__name__, e)},
                         ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
