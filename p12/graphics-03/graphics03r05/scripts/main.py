#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 「局部修改与连续版本保护」Skill 入口（薄调度层）。

子命令：
  scaffold   先落盘合法 partial 骨架（前 3 分钟内必须调用）
  analyze    发现材料、抽取 SVG 图元与文本清单
  patch      按 patch.json 对 SVG 做最小局部修改
  version    计算最小 diff、保护 v0 原件、追加版本台账
  diff       单独比较两份 SVG
  export     把 SVG 导出 PNG/PDF（外部渲染器）
  render     兜底：无既有图时按 spec 渲染简单分层 SVG
  validate   校验 result.json 契约与产物
  merge      把证据/版本台账合并进 result.json

默认（无子命令）：打印帮助并退出 0。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# Windows/管道下强制 UTF-8 输出，避免非 ASCII 路径导致 stdout 解码错乱
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

import core_impl as C  # noqa: E402


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False))
    return 0


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _m, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    if summary.get("case_id") == "unknown":
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或缺少 case_id",
            "impact": "无法确认案例标识", "mitigation": "补足输入后重跑 scaffold",
        })
    out = os.path.join(a.out, "result.json")
    C.save_json(out, res)
    return _emit({"ok": True, "case_id": res["case_id"], "out": out,
                  "warnings": warnings})


def cmd_analyze(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings}
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m)}
        if low.endswith(".svg"):
            try:
                item["svg"] = C.svg_statistics(m)
                item["text_inventory"] = C.text_inventory(m)
            except Exception as exc:  # noqa: BLE001
                item["error"] = str(exc)
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    if not os.path.exists(os.path.join(a.out, "result.json")):
        C.save_json(os.path.join(a.out, "result.json"),
                    C.make_skeleton(summary, C.now_iso()))
    return _emit({"ok": True, "materials": len(materials),
                  "report": os.path.join(a.work, "extraction_report.json")})


def cmd_patch(a):
    spec = C.load_json(a.patch)
    if spec is None:
        return _emit({"ok": False, "error": "patch.json 缺失或不可解析"}) or 2
    try:
        result = C.apply_patch(a.svg, spec, a.out)
    except Exception as exc:  # noqa: BLE001
        return _emit({"ok": False, "error": str(exc)}) or 2
    C.save_json(os.path.join(a.work, "patch_records.json"), result)
    return _emit({"ok": True, **result})


def cmd_version(a):
    meta = C.load_json(a.meta, {}) or {}
    try:
        entry = C.record_version(a.old, a.new, meta, a.work, a.out)
    except Exception as exc:  # noqa: BLE001
        return _emit({"ok": False, "error": str(exc)}) or 2
    return _emit({"ok": True, "version": entry["version"], "entry": entry})


def cmd_diff(a):
    try:
        d = C.svg_diff(a.old, a.new)
    except Exception as exc:  # noqa: BLE001
        return _emit({"ok": False, "error": str(exc)}) or 2
    return _emit({"ok": True, **d})


def cmd_export(a):
    if not os.path.exists(a.svg):
        return _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg}) or 2
    records = C.export_svg(a.svg, a.out, a.work)
    return _emit({"ok": True, "records": records})


def cmd_render(a):
    spec = C.load_json(a.spec)
    if spec is None:
        return _emit({"ok": False, "error": "spec 缺失或不可解析"}) or 2
    try:
        info = C.render_svg(spec, a.out)
    except Exception as exc:  # noqa: BLE001
        return _emit({"ok": False, "error": str(exc)}) or 2
    return _emit({"ok": True, **info})


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir)
    return _emit({"ok": not errors, "errors": errors, "warnings": warnings}) or (1 if errors else 0)


def cmd_merge(a):
    if not os.path.exists(a.result):
        return _emit({"ok": False, "error": "result.json 不存在"}) or 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    return _emit({"ok": True, "status": res.get("status"),
                  "evidence": len(res.get("evidence_map", [])),
                  "versions": len(res.get("change_log", []))})


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="局部修改与连续版本保护 Skill 管线")
    sub = ap.add_subparsers(dest="cmd")

    def common(p, **kw):
        p.add_argument("--input", default="/input")
        p.add_argument("--out", default="/app/output")
        p.add_argument("--work", default="/app/work")
        p.set_defaults(**kw)

    common(sub.add_parser("scaffold", help="写 partial 结果骨架"), func=cmd_scaffold)
    common(sub.add_parser("analyze", help="发现材料并抽取 SVG 图元/文本"),
           func=cmd_analyze)

    p = sub.add_parser("patch", help="按 patch.json 局部修改 SVG")
    common(p, func=cmd_patch)
    p.add_argument("--svg", required=True)
    p.add_argument("--patch", required=True)

    p = sub.add_parser("version", help="记录版本：diff + 保护原件 + 追加台账")
    common(p, func=cmd_version)
    p.add_argument("--old", required=True)
    p.add_argument("--new", required=True)
    p.add_argument("--meta", required=True)

    p = sub.add_parser("diff", help="比较两份 SVG 的最小 diff")
    p.add_argument("--old", required=True)
    p.add_argument("--new", required=True)
    p.set_defaults(func=cmd_diff)

    p = sub.add_parser("export", help="SVG -> PNG/PDF")
    common(p, func=cmd_export)
    p.add_argument("--svg", required=True)

    p = sub.add_parser("render", help="无既有图时按 spec 渲染简单 SVG")
    common(p, func=cmd_render)
    p.add_argument("--spec", required=True)

    p = sub.add_parser("validate", help="校验 result.json 与产物")
    p.add_argument("--result", required=True)
    p.add_argument("--output-dir", default="/app/output")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("merge", help="合并证据/版本台账进 result.json")
    common(p, func=cmd_merge)
    p.add_argument("--result", required=True)
    p.add_argument("--evidence", default="")
    p.add_argument("--spec", default="")
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    try:
        return a.func(a)
    except Exception as exc:  # noqa: BLE001
        return _emit({"ok": False, "error": "未捕获异常: %s" % exc}) or 2


if __name__ == "__main__":
    sys.exit(main())
