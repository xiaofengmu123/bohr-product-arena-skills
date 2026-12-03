#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 科研绘图「规范导出与文件检查」Skill 入口（薄调度层）。

子命令（均从 Skill 根目录用相对路径调用）：
  scaffold   发现输入并先落盘 status=partial 的结果骨架（前 3 分钟内必须调用一次）
  inspect    发现材料、解析规范、二进制级检查图件，写 /app/work 中间结果
  export     按规范 best-effort 导出/转换到目标格式，写 export_records.json
  finalize   读取 work 中间结果，组装终版 /app/output/result.json 并判定 status
  validate   校验 result.json 契约字段与产物可打开性

默认（无子命令）：打印帮助并退出 0。实现见 core_impl.py。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _ensure_dirs(out, work):
    os.makedirs(out, exist_ok=True)
    os.makedirs(work, exist_ok=True)


def cmd_scaffold(a):
    _ensure_dirs(a.out, a.work)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    case_obj, _ = C.load_json(case_path) if case_path else (None, None)
    summary = C.scan_cases(case_obj)
    res = C.make_skeleton(summary, C.now_iso())
    if summary["case_id"] == "unknown" and not materials:
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或无材料",
            "impact": "无案例标识与图件，无法继续检查/导出",
            "mitigation": "补足输入后重跑 scaffold"})
        res["degradations"].extend(warnings)
    if warnings:
        res["degradations"].extend(warnings)
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "out": out_path,
                      "materials": len(materials)}, ensure_ascii=False))
    return 0


def cmd_inspect(a):
    _ensure_dirs(a.out, a.work)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    case_obj, case_err = C.load_json(case_path) if case_path else (None, None)
    task_text, _ = C.read_text(task_path) if task_path else (None, None)
    summary = C.scan_cases(case_obj)
    contract_fields, _ = C.parse_output_contract(case_obj)
    spec = C.parse_spec(case_obj, task_text)
    inspections, errors = [], []
    for m in materials:
        ext = os.path.splitext(m)[1].lower()
        if ext not in C.FIGURE_EXT:
            continue
        info = C.inspect_file(m)
        inspections.append((os.path.relpath(m, a.input), info))
        if not info.get("ok"):
            errors.append("图件解析失败: %s (%s)"
                          % (os.path.basename(m), "; ".join(info.get("errors", []))))
    spec_items = []
    for rel, info in inspections:
        spec_items.extend(C.check_against_spec(rel, info, spec))
    report = {"case": summary, "contract_fields": contract_fields, "spec": spec,
              "inspections": [{"rel": rel, "info": info}
                              for rel, info in inspections],
              "spec_items": spec_items, "errors": errors,
              "materials": [os.path.relpath(m, a.input) for m in materials],
              "warnings": warnings}
    C.save_json(os.path.join(a.work, "inspection.json"), report)
    # 更新骨架：写入 file_checks，仍为 partial
    result_path = os.path.join(a.out, "result.json")
    res, rerr = C.load_json(result_path)
    if res is None:
        res = C.make_skeleton(summary, C.now_iso())
    res["file_metadata"] = [{"file": rel, **info} for rel, info in inspections]
    res["file_checks"] = list(spec_items)
    res["compliance"] = {"total": len(spec_items),
                         "passed": sum(1 for c in spec_items if c.get("pass")),
                         "failed": sum(1 for c in spec_items if not c.get("pass")
                                       and c.get("level") == "error"),
                         "warnings": sum(1 for c in spec_items if not c.get("pass")
                                         and c.get("level") == "warn")}
    if errors:
        res["errors"] = errors
    C._append_log(res, "inspect", "检查 %d 个图件，产出 %d 条合规项"
                  % (len(inspections), len(spec_items)))
    C.save_json(result_path, res)
    print(json.dumps({"ok": True, "figures": len(inspections),
                      "checks": len(spec_items), "errors": len(errors),
                      "report": os.path.join(a.work, "inspection.json")},
                     ensure_ascii=False))
    return 0


def cmd_export(a):
    _ensure_dirs(a.out, a.work)
    report, err = C.load_json(os.path.join(a.work, "inspection.json"))
    if report is None:
        print(json.dumps({"ok": False, "error": "缺少 inspection.json，先运行 inspect"},
                         ensure_ascii=False))
        return 2
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    spec = report.get("spec") or C.parse_spec(None, None)
    tools = C.find_tools()
    records = []
    for m in materials:
        ext = os.path.splitext(m)[1].lower()
        if ext not in C.FIGURE_EXT:
            continue
        # 对每个目标格式尝试导出（源格式与目标一致时透传）
        targets = spec.get("formats", ["pdf", "png"])
        for tf in targets:
            records.append(C.export_one(m, tf, a.out, spec, tools))
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"records": records, "tools": tools, "time": C.now_iso()})
    print(json.dumps({"ok": True, "exports": len(records),
                      "success": sum(1 for r in records if r["ok"]),
                      "records": os.path.join(a.work, "export_records.json")},
                     ensure_ascii=False))
    return 0


def cmd_finalize(a):
    _ensure_dirs(a.out, a.work)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    case_obj, case_err = C.load_json(case_path) if case_path else (None, None)
    task_text, _ = C.read_text(task_path) if task_path else (None, None)
    summary = C.scan_cases(case_obj)
    contract_fields, _ = C.parse_output_contract(case_obj)
    spec = C.parse_spec(case_obj, task_text)
    report, rerr = C.load_json(os.path.join(a.work, "inspection.json"))
    rec_obj, _ = C.load_json(os.path.join(a.work, "export_records.json"))
    inspections = [(i["rel"], i["info"]) for i in report.get("inspections", [])] \
        if report else []
    spec_items = report.get("spec_items", []) if report else []
    records = rec_obj.get("records", []) if rec_obj else []
    # 对导出产物复检
    extra_items = []
    for r in records:
        if r.get("ok") and os.path.exists(r["target_path"]):
            info = C.inspect_file(r["target_path"])
            extra_items.extend(C.check_against_spec(
                os.path.basename(r["target_path"]), info, spec))
    spec_items = spec_items + extra_items
    sources = []
    for m in materials:
        ext = os.path.splitext(m)[1].lower()
        used = "图件检查与导出源" if ext in C.FIGURE_EXT else "参考材料"
        sources.append({"ref": os.path.basename(m), "path": m, "used_for": used})
    uncertainty, pending, errors, degradations = [], [], [], []
    if case_err:
        errors.append("case.json 读取失败: %s" % case_err)
    if rerr:
        errors.append("inspection.json 缺失: %s" % rerr)
    errors.extend(report.get("errors", []) if report else [])
    degradations.extend(warnings)
    failed_exports = [r for r in records if not r.get("ok")]
    for r in failed_exports:
        if r.get("status") == "not_attempted":
            degradations.append("未执行导出 %s→%s：%s"
                                % (r["source"], r["format"], r["note"]))
        else:
            uncertainty.append({"item": "导出 %s→%s" % (r["source"], r["format"]),
                                "reason": r["note"], "impact": "缺少目标格式产物",
                                "mitigation": "安装/配置相应渲染器后重跑 export"})
    if not materials:
        uncertainty.append({"item": "材料", "reason": "输入目录无图件材料",
                            "impact": "无对象可检查/导出", "mitigation": "补足图件"})
    tools = C.find_tools()
    if not any(tools.values()):
        degradations.append("未检测到任何外部渲染器，导出能力受限（检查能力不受影响）")
    # 保留前序阶段（scaffold/inspect/export）写入的 change_log 与起始时间
    prev_res, _ = C.load_json(os.path.join(a.out, "result.json"))
    prev_log = prev_res.get("change_log", []) if isinstance(prev_res, dict) else []
    prev_started = (prev_res.get("runtime", {}).get("started_at")
                    if isinstance(prev_res, dict) else None)
    res = C.build_result(summary, spec, contract_fields, inspections, spec_items,
                         records, sources, uncertainty, errors, degradations, [],
                         prev_started or C.now_iso(), warnings)
    res["change_log"] = prev_log + res["change_log"]
    C.save_json(os.path.join(a.out, "result.json"), res)
    print(json.dumps({"ok": True, "status": res["status"],
                      "checks": res["compliance"], "exports": len(records)},
                     ensure_ascii=False))
    return 0


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not errors, "errors": errors,
                      "warnings": warnings}, ensure_ascii=False))
    return 0 if not errors else 1


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="科研绘图「规范导出与文件检查」管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    i = sub.add_parser("inspect", parents=[common], help="发现并检查图件")
    i.set_defaults(func=cmd_inspect)

    x = sub.add_parser("export", parents=[common], help="导出/转换到目标格式")
    x.set_defaults(func=cmd_export)

    f = sub.add_parser("finalize", parents=[common], help="组装终版 result.json")
    f.set_defaults(func=cmd_finalize)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)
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
