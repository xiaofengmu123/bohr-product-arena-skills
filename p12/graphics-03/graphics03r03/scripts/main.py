#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-figure-patcher 的薄调度层（实现见 core_impl.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  inspect   发现材料、扫描案例、建立 SVG 可编辑清单与补丁线索
  patch     对既有 SVG 应用局部补丁，产出新版本 SVG（不覆盖原文件）
  render    把 figure_spec.json 渲染为分层可编辑 SVG（确定性）
  export    把 SVG 导出为 PNG/PDF 并记录工具与失败原因
  validate  校验 result.json 契约与产物可打开性
  merge     把 evidence/spec/patch 报告合并进 result.json 并置 status

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
全部只用 Python 标准库；相对路径经 abspath 归一。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _out(s, obj):
    print(json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2))


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, _warnings = C.discover_inputs(a.input)
    summary = C.scan_case_and_task(case_path, task_path)
    res = C.make_skeleton(summary)
    if summary["case_id"] == "unknown" and not summary["case_keys"]:
        case_obj = C.load_json(case_path)
        if os.path.exists(case_path) and case_obj is None:
            res["degradations"].append({
                "item": "case.json",
                "reason": "文件存在但不可解析（坏 JSON/坏编码）",
                "impact": "无案例标识与 output_contract，无法继续抽取",
                "mitigation": "修复 case.json 后重跑 scaffold",
            })
        else:
            res["uncertainty"].append({
                "item": "case.json",
                "reason": "未找到 /input/case.json 或为空",
                "impact": "无案例标识，无法继续抽取",
                "mitigation": "补足输入后重跑 scaffold",
            })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    _out(a.out, {"ok": True, "case_id": res["case_id"], "out": out_path})
    return 0


def cmd_inspect(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case_and_task(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings,
              "svg_inventory": {}, "patches_hint": []}
    for m in materials:
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m)}
        if m.lower().endswith(".svg"):
            item["inventory"] = C.svg_inventory(m)
        report["materials"].append(item)

    # 发现补丁文档：优先 patches.json / edits.json，其次 case.json 内嵌指令
    patch_doc = None
    patch_doc_path = None
    for cand in ("patches.json", "edits.json", "patch.json", "modifications.json"):
        p = os.path.join(a.input, cand)
        if os.path.exists(p):
            patch_doc = C.load_json(p)
            patch_doc_path = p
            break
    if patch_doc is None:
        for ins in summary.get("instructions", []):
            v = ins.get("value")
            if isinstance(v, dict) and "patches" in v:
                patch_doc = v
                patch_doc_path = "case.json#%s" % ins.get("key")
                break
    if patch_doc is not None:
        report["patches_hint"].append({"path": patch_doc_path,
                                       "patch_count": len(patch_doc.get("patches", []))})
        C.save_json(os.path.join(a.work, "patches_discovered.json"), patch_doc)

    C.save_json(os.path.join(a.work, "inspection_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary)
        C.save_json(result_path, res)
    _out(a.out, {"ok": True, "materials": len(materials),
                 "patch_hint": bool(report["patches_hint"]),
                 "report": os.path.join(a.work, "inspection_report.json")})
    return 0


def cmd_patch(a):
    patch_doc = C.load_json(a.patches)
    if not isinstance(patch_doc, dict):
        _out(a.out, {"ok": False, "error": "补丁文档缺失或不可解析: %s" % a.patches})
        return 2
    base = a.base or patch_doc.get("base") or ""
    if not base or not os.path.exists(base):
        _out(a.out, {"ok": False, "error": "base SVG 不存在: %s" % base})
        return 2
    out_dir = os.path.abspath(a.out or "/app/output")
    base_name = os.path.basename(base)
    default_name = os.path.basename(C.infer_next_version_path(base_name))
    out_svg = a.svg_out or patch_doc.get("output") or default_name
    if not os.path.isabs(out_svg):
        out_svg = os.path.join(out_dir, out_svg)
    out_svg = os.path.abspath(out_svg)
    # 版本保护：输出不得覆盖输入源文件
    if os.path.abspath(base) == out_svg:
        _out(a.out, {"ok": False, "error": "输出与源文件同路径，拒绝覆盖（版本保护）"})
        return 2
    svg_text = C.read_text_safe(base)
    if not svg_text.strip():
        _out(a.out, {"ok": False, "error": "base SVG 为空"})
        return 2
    patches = patch_doc.get("patches", [])
    if not isinstance(patches, list):
        _out(a.out, {"ok": False, "error": "patches 字段必须是数组"})
        return 2
    new_text, records = C.apply_patches(svg_text, patches)
    failed = [r for r in records if not r.get("ok")]
    # 原文件只读；任何失败也写出“尽力而为”的新版本，并如实记录
    os.makedirs(os.path.dirname(out_svg), exist_ok=True)
    with open(out_svg, "w", encoding="utf-8", newline="\n") as f:
        f.write(new_text)
    report = {
        "base": base,
        "output": out_svg,
        "patch_doc": patch_doc,
        "applied": records,
        "failed": failed,
        "applied_count": len(records) - len(failed),
        "failed_count": len(failed),
        "deterministic": True,
    }
    C.save_json(os.path.join(a.work, "patch_report.json"), report)
    inv = C.svg_inventory(out_svg)
    _out(a.out, {"ok": len(failed) == 0, "out": out_svg,
                 "applied": len(records) - len(failed), "failed": len(failed),
                 "inventory_ok": inv.get("ok")})
    return 0 if not failed else 1


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not isinstance(spec, dict):
        _out(a.out, {"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec})
        return 2
    d = os.path.dirname(os.path.abspath(a.out)) or "."
    os.makedirs(d, exist_ok=True)
    C.render_svg(spec, a.out)
    inv = C.svg_inventory(a.out)
    _out(a.out, {"ok": True, "out": a.out, **inv})
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        _out(a.out, {"ok": False, "error": "SVG 不存在: %s" % a.svg})
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records})
    _out(a.out, {"ok": True, "records": records})
    return 0


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir)
    _out(a.out, {"ok": not errors, "errors": errors, "warnings": warnings})
    return 0 if not errors else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        _out(a.out, {"ok": False, "error": "result.json 不存在"})
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.patches, a.work)
    _out(a.out, {"ok": True, "status": res.get("status"),
                 "evidence": len(res.get("evidence_map", [])),
                 "provenance": len(res.get("provenance", [])),
                 "change_log": len(res.get("change_log", []))})
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="科研示意图局部修改与版本保护 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    i = sub.add_parser("inspect", parents=[common], help="发现材料并建立 SVG 清单")
    i.set_defaults(func=cmd_inspect)

    p = sub.add_parser("patch", parents=[common], help="应用局部补丁生成新版本 SVG")
    p.add_argument("--base", default="")
    p.add_argument("--patches", required=True)
    p.add_argument("--svg-out", dest="svg_out", default="",
                   help="输出 SVG 文件路径；未给时取 patches.json 的 output 或推导下一版本")
    p.set_defaults(func=cmd_patch)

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

    m = sub.add_parser("merge", parents=[common], help="合并 evidence/spec/patch 报告")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.add_argument("--patches", default="")
    m.set_defaults(func=cmd_merge)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    # 路径归一，保证相对路径从调用处解析正确
    for key in ("input", "case", "out", "work", "base", "patches", "spec",
                "svg", "svg_out", "result", "evidence", "output_dir"):
        if hasattr(args, key) and getattr(args, key):
            setattr(args, key, os.path.abspath(getattr(args, key)))
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
