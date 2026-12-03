#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — XRD 图稿自查与修复 Skill 的薄调度层（实现见 contract.py / engine.py）。

子命令：
  init      契约优先：回显 output_contract，先落盘 result.json(partial) 与 workbook.json
  audit     审计优先：读材料，机械审计（数据列/2θ/强度/峰位），写 workbook.json
  render    从 workbook.json 的 plan 视图重绘分层可编辑 SVG
  export    把 SVG 导出 PNG/PDF，缺转换器时如实记 failed
  validate  三道闸门校验 result.json（契约键/证据完整性/产物可打开性）
  finalize  把 workbook 合并进 result.json，诚实判定 status
  selftest  内存级自检（退出码 0 为通过）

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import contract as C  # noqa: E402
import engine as E  # noqa: E402


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False))
    return 0


def cmd_init(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    case = C.load_json(case_path)
    bad_json = case_path is not None and case is None
    started = C.now_iso()
    res = C.build_skeleton(case, task_path, case_path, materials, warnings,
                           started_at=started)
    if bad_json:
        res["errors"].append("case.json 存在但不可解析（坏 JSON/坏编码）")
        res["degradations"].append({"item": "case.json",
                                    "reason": "JSON 不可解析",
                                    "impact": "无法回显 output_contract",
                                    "mitigation": "修复 case.json 后重跑 init"})
    workbook = C.build_workbook_skeleton(case, task_path, case_path, materials,
                                         warnings, started_at=started)
    workbook["_work_path"] = a.work
    C.save_json(os.path.join(a.work, "workbook.json"), workbook)
    C.save_json(os.path.join(a.out, "result.json"), res)
    _emit({"ok": True, "case_id": res["case_id"], "status": res["status"],
           "contract_found": (res.get("runtime") or {}).get("contract_found"),
           "case_keys": (res.get("runtime") or {}).get("case_keys", []),
           "materials": len(materials),
           "result": os.path.join(a.out, "result.json"),
           "workbook": os.path.join(a.work, "workbook.json")})
    return 0


def cmd_audit(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    case = C.load_json(case_path)
    workbook_path = os.path.join(a.work, "workbook.json")
    workbook = C.load_json(workbook_path)
    if not isinstance(workbook, dict):
        started = C.now_iso()
        workbook = C.build_workbook_skeleton(case, task_path, case_path,
                                             materials, warnings, started_at=started)
    workbook["_work_path"] = a.work
    workbook = E.run_audit(case, task_path, case_path, materials, workbook, a.input)
    E.build_plan(workbook)
    C.save_json(workbook_path, workbook)
    n_series = len(workbook["data_summary"]["numeric_series"])
    n_checks = len(workbook["audit"]["checks"])
    n_auto = sum(1 for c in workbook["audit"]["checks"] if c.get("status") != "pending")
    _emit({"ok": True, "materials": len(materials), "numeric_series": n_series,
           "checks": n_checks, "auto_confirmed": n_auto,
           "workbook": workbook_path,
           "next": "Agent 补 audit 逐字证据后运行 render/export/finalize"})
    return 0


def cmd_render(a):
    workbook_path = a.workbook or os.path.join(a.work, "workbook.json")
    workbook = C.load_json(workbook_path)
    if not isinstance(workbook, dict) or "plan" not in workbook:
        _emit({"ok": False, "error": "workbook.json 缺失或不可解析: %s" % workbook_path})
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.svg)) or ".", exist_ok=True)
    E.render_svg(workbook["plan"], a.svg)
    inv = E.svg_inventory(a.svg)
    _emit({"ok": inv.get("ok", False), "out": a.svg, **inv})
    return 0 if inv.get("ok") else 1


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    if not os.path.exists(a.svg):
        _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg})
        return 2
    records = E.export_svg(a.svg, a.out, a.work)
    ok_any = any(r.get("ok") for r in records)
    _emit({"ok": ok_any, "records": records})
    return 0 if ok_any else 1


def cmd_validate(a):
    issues, warnings = E.validate_result(a.result, a.output_dir)
    _emit({"ok": not issues, "errors": issues, "warnings": warnings})
    return 0 if not issues else 1


def cmd_finalize(a):
    if not os.path.exists(a.result):
        _emit({"ok": False, "error": "result.json 不存在: %s" % a.result})
        return 2
    res = E.finalize(a.result, a.work)
    if res is None:
        _emit({"ok": False, "error": "result.json 不可解析"})
        return 2
    _emit({"ok": True, "status": res.get("status"),
           "evidence": len(res.get("evidence_map", [])),
           "provenance": len(res.get("provenance", [])),
           "uncertainty": len(res.get("uncertainty", []))})
    return 0


def cmd_selftest(_a):
    return E.selftest()


def build_parser():
    ap = argparse.ArgumentParser(
        prog="main.py", description="XRD 图稿自查与修复 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("init", parents=[common],
                       help="契约优先：回显 output_contract 并落盘 partial 骨架")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("audit", parents=[common],
                       help="审计优先：机械审计材料并写 workbook.json")
    s.set_defaults(func=cmd_audit)

    s = sub.add_parser("render", parents=[common],
                       help="workbook.json 的 plan 视图 -> SVG")
    s.add_argument("--workbook", default=None,
                   help="缺省为 <work>/workbook.json")
    s.add_argument("--svg", required=True)
    s.set_defaults(func=cmd_render)

    s = sub.add_parser("export", parents=[common],
                       help="SVG -> PNG/PDF（缺转换器如实记 failed）")
    s.add_argument("--svg", required=True)
    s.set_defaults(func=cmd_export)

    s = sub.add_parser("validate", parents=[common],
                       help="校验 result.json 契约与产物")
    s.add_argument("--result", required=True)
    s.add_argument("--output-dir", default="/app/output")
    s.set_defaults(func=cmd_validate)

    s = sub.add_parser("finalize", parents=[common],
                       help="合并 workbook -> result.json 并判定 status")
    s.add_argument("--result", required=True)
    s.set_defaults(func=cmd_finalize)

    s = sub.add_parser("selftest", help="内存级自检，退出码 0 为通过")
    s.set_defaults(func=cmd_selftest)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except Exception as exc:  # noqa: BLE001 —— 任何异常都不能裸崩
        print(json.dumps({"ok": False, "error": "%s: %s"
                          % (type(exc).__name__, exc)}, ensure_ascii=False))
        return 3


if __name__ == "__main__":
    sys.exit(main())
