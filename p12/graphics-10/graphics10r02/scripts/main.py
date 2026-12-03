#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-export-checker Skill 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold   先落盘合法 partial 结果骨架 + 阶段预算账本（前 3 分钟内必须调用一次）
  inventory  发现材料、字节级解析、写 inventory.json 与证据增量
  run-script 复现绘图脚本（只运行、不改脚本），产出图源后供 export 使用
  export     图源 -> PDF/PNG/SVG/EPS/TIFF 导出件
  check      对 /app/output 全部产物逐项检查，写 check_report.json
  finalize   合并导出记录/检查读数/证据，置 status，写终版 result.json
  validate   校验 result.json 契约与产物可打开性
  budget     显示剩余时间/请求预算与各阶段状态

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False))


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    started = C.now_iso()
    summary = C.scan_case(a.input)
    res = C.make_skeleton(summary, started)
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    C.save_json(os.path.join(a.work, "budget.json"), res["budget"])
    C.set_phase_state(a.work, "scaffold", "done")
    _emit({"ok": True, "case_id": res["case_id"], "status": res["status"],
           "out": out_path, "budget_phases": [p["phase"] for p in res["budget"]["phases"]]})
    return 0


def cmd_inventory(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(a.input)
    report = {"case": {"case_id": summary["case_id"],
                       "export_spec": summary.get("export_spec", {}),
                       "warnings": summary.get("warnings", [])},
              "warnings": warnings, "materials": []}
    for m in materials:
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m), "ext": C.ext_of(m)}
        if C.ext_of(m) in C.FIGURE_EXTS:
            item["reading"] = C.inspect_file(m)
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "inventory.json"), report)
    C.set_phase_state(a.work, "inventory", "done")
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary, C.now_iso())
        C.save_json(result_path, res)
    _emit({"ok": True, "materials": len(materials),
           "figures": sum(1 for m in materials if C.ext_of(m) in C.FIGURE_EXTS),
           "warnings": warnings,
           "report": os.path.join(a.work, "inventory.json")})
    return 0


def cmd_run_script(a):
    os.makedirs(a.work, exist_ok=True)
    _case, _task, materials, _warns = C.discover_inputs(a.input)
    scripts = [m for m in materials if C.ext_of(m) == ".py"]
    results = []
    for s in scripts:
        rec = C.run_cmd([sys.executable, s], timeout=300)
        results.append({"script": s, "rel": os.path.relpath(s, a.input), **rec})
    produced = []
    for d in (a.work, a.input):
        for f in C.list_files(d):
            if f in scripts:
                continue
            if C.ext_of(f) in C.FIGURE_EXTS:
                produced.append(f)
    C.save_json(os.path.join(a.work, "run_script.json"),
                {"scripts": results, "produced": produced, "time": C.now_iso()})
    _emit({"ok": True, "scripts": len(scripts), "produced": produced})
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    tools = C.discover_tools()
    records, sources = C.export_all(a.input, a.out, a.work, tools)
    C.set_phase_state(a.work, "export", "done")
    ok = all(r.get("ok") for r in records)
    _emit({"ok": ok, "sources": len(sources), "records": len(records),
           "records_path": os.path.join(a.work, "export_records.json"),
           "tools": {k: C.tool_version(k) for k in tools}})
    return 0 if ok else 0  # 导出失败也要写记录，退出码由 finalize 决定状态


def cmd_check(a):
    os.makedirs(a.work, exist_ok=True)
    summary = C.scan_case(a.input)
    spec = summary.get("export_spec", {})
    checks = C.check_outputs(a.out, spec)
    C.save_json(os.path.join(a.work, "check_report.json"),
                {"checks": checks, "spec": spec, "time": C.now_iso()})
    failed = [c for c in checks if not c.get("passed")]
    _emit({"ok": not failed, "checked": len(checks), "failed": len(failed),
           "report": os.path.join(a.work, "check_report.json")})
    return 0 if not failed else 1


def cmd_finalize(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    summary = C.scan_case(a.input)
    result_path = os.path.join(a.out, "result.json")
    res = C.load_json(result_path) if os.path.exists(result_path) else C.make_skeleton(summary, C.now_iso())
    if not isinstance(res, dict) or "case_id" not in res:
        res = C.make_skeleton(summary, C.now_iso())

    _case, _task, materials, _warns = C.discover_inputs(a.input)
    exp = C.load_json(os.path.join(a.work, "export_records.json")) or {}
    records = exp.get("records", []) if isinstance(exp, dict) else []
    chk = C.load_json(os.path.join(a.work, "check_report.json")) or {}
    checks = chk.get("checks", []) if isinstance(chk, dict) else []

    tools = C.discover_tools()
    versions = {k: v for k, v in ((k, C.tool_version(k)) for k in tools) if v}

    cid = summary.get("case_id", "unknown")
    if cid == "unknown":
        cid = res.get("case_id", "unknown")
    res["case_id"] = cid
    res["sources"] = C.build_sources(materials, a.input)
    res["export_files"] = [
        {"path": r.get("path"), "format": r.get("format"), "tool": r.get("tool", ""),
         "ok": r.get("ok"), "error": r.get("error"), "sha256": r.get("sha256"),
         "note": ("" if r.get("ok") else (r.get("error") or "导出失败"))}
        for r in records
    ]
    res["editable_source_files"] = [
        {"path": r.get("path"), "kind": r.get("kind"),
         "editable_text": r.get("kind") in ("editable",)}
        for r in records if r.get("kind") in ("editable", "raster")
    ]
    res["file_checks"] = checks
    res["evidence_map"] = C.evidence_from_checks(checks) + C.evidence_from_exports(records)
    res["provenance"] = [
        {"element": r.get("path"), "kind": "export",
         "evidence_id": C.export_evidence_id(r.get("path"), r.get("format")),
         "source_ref": os.path.basename(r.get("source", "")),
         "mapping": r.get("tool", ""), "version": "v1", "confirmed": bool(r.get("ok"))}
        for r in records
    ]
    # 诊断类字段按当前状态重建（不保留 scaffold 阶段的临时缺输入告警）
    res["uncertainty"] = []
    res["errors"] = []
    res["degradations"] = []
    res["pending_human"] = []
    for w in summary.get("warnings", []):
        res["uncertainty"].append({"item": "input", "reason": w,
                                   "impact": "可能缺少输入材料",
                                   "mitigation": "补足输入后重跑对应阶段"})
    if not summary.get("export_spec"):
        res["uncertainty"].append({"item": "export_spec", "reason": "case.json 未给导出参数",
                                   "impact": "使用默认参数（300 dpi / RGB 等）",
                                   "mitigation": "在 case.json 中显式指定目标参数"})
    for r in records:
        if not r.get("ok"):
            res["degradations"].append({"item": r.get("path"), "fallback": "保留源文件",
                                        "reason": r.get("error") or "导出失败"})
            res["uncertainty"].append({"item": r.get("path"),
                                       "reason": r.get("error") or "导出失败",
                                       "impact": "缺少该交付件",
                                       "mitigation": "安装对应渲染器后重跑 export"})
    # 主产物 = 真实存在的导出文件
    primary = []
    for r in records:
        p = r.get("path")
        if p and os.path.isfile(os.path.join(a.out, p)):
            primary.append({"path": p, "kind": r.get("kind", "export"),
                            "sha256": r.get("sha256")})
    res["primary_outputs"] = primary
    res["status"] = C._status_of(checks, records)
    res["runtime"]["tool_versions"] = versions
    res["runtime"]["case_keys"] = sorted((summary.get("output_contract") or {}).keys())
    res["budget"] = (C.read_budget(a.work) or {}).get("budget", res.get("budget", {}))
    res["change_log"].append({"time": C.now_iso(), "action": "finalize",
                              "detail": "status=%s; exports=%d; checks=%d; evidence=%d" % (
                                  res["status"], len(records), len(checks), len(res["evidence_map"]))})
    C.save_json(result_path, res)
    C.set_phase_state(a.work, "finalize", "done")
    _emit({"ok": True, "status": res["status"], "exports": len(records),
           "checks": len(checks), "evidence": len(res["evidence_map"]),
           "degradations": len(res["degradations"])})
    return 0


def cmd_validate(a):
    issues, warnings = validate_result(a.result, a.out)
    _emit({"ok": not issues, "errors": issues, "warnings": warnings})
    return 0 if not issues else 1


def cmd_budget(a):
    b = C.read_budget(a.work)
    if not b:
        _emit({"ok": False, "error": "未找到 budget.json（先跑 scaffold）"})
        return 1
    _emit({"ok": True, "elapsed_s": b["elapsed_s"], "remaining_s": b["remaining_s"],
           "recommendation": C.budget_recommendation(b),
           "phases": b["budget"].get("phases", [])})
    return 0


def validate_result(result_path, out_dir):
    issues, warnings = [], []
    if not os.path.exists(result_path):
        issues.append({"code": "missing_result", "message": "result.json 不存在"})
        return issues, warnings
    res = C.load_json(result_path)
    if not isinstance(res, dict):
        issues.append({"code": "bad_json", "message": "result.json 不是对象"})
        return issues, warnings
    if not res.get("case_id"):
        issues.append({"code": "missing_case_id", "message": "缺 case_id"})
    if res.get("status") not in ("complete", "partial", "failed"):
        issues.append({"code": "bad_status", "message": "status 非法: %s" % res.get("status")})
    for ev in res.get("evidence_map", []):
        if not ev.get("locator") or not ev.get("quote"):
            issues.append({"code": "bad_evidence", "message": "evidence 缺 locator/quote: %s" % ev.get("id")})
    ev_ids = {ev.get("id") for ev in res.get("evidence_map", [])}
    for p in res.get("provenance", []):
        eid = p.get("evidence_id")
        if eid and eid not in ev_ids:
            issues.append({"code": "dangling_provenance", "message": "provenance 证据不存在: %s" % eid})
    for f in res.get("export_files", []):
        p = f.get("path")
        if p and f.get("ok", True) and not os.path.isfile(os.path.join(out_dir, p)):
            issues.append({"code": "missing_export", "message": "导出件不存在: %s" % p})
    for p in res.get("primary_outputs", []):
        if p.get("path") and not os.path.isfile(os.path.join(out_dir, p["path"])):
            issues.append({"code": "missing_primary", "message": "主产物不存在: %s" % p.get("path")})
    if not res.get("sources"):
        warnings.append("sources 为空")
    return issues, warnings


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="科研图稿规范导出与文件检查管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 骨架与预算账本")
    s.set_defaults(func=cmd_scaffold)

    i = sub.add_parser("inventory", parents=[common], help="发现材料并字节级解析")
    i.set_defaults(func=cmd_inventory)

    r = sub.add_parser("run-script", parents=[common], help="复现绘图脚本")
    r.set_defaults(func=cmd_run_script)

    x = sub.add_parser("export", parents=[common], help="图源 -> 导出件")
    x.set_defaults(func=cmd_export)

    c = sub.add_parser("check", parents=[common], help="检查 /app/output 产物")
    c.set_defaults(func=cmd_check)

    f = sub.add_parser("finalize", parents=[common], help="合并并写终版 result.json")
    f.set_defaults(func=cmd_finalize)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json")
    v.add_argument("--result", required=True)
    v.set_defaults(func=cmd_validate)

    b = sub.add_parser("budget", parents=[common], help="显示剩余预算")
    b.set_defaults(func=cmd_budget)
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
        _emit({"ok": False, "error": "interrupted"})
        return 130
    except Exception as e:  # noqa: BLE001
        _emit({"ok": False, "error": "%s: %s" % (type(e).__name__, e)})
        return 2


if __name__ == "__main__":
    sys.exit(main())
