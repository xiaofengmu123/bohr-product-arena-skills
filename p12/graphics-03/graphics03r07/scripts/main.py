#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-figure-patch 入口（薄调度层，实现见 core.py）。

子命令：
  scaffold   读 /input 的 case.json + task.md，先落盘合法 partial result.json
  discover   发现材料并抽取摘要，写 /app/work/discovery.json
  edit       按 edit_plan.json 对 SVG 做局部最小替换，写当前版 + 版本快照
  export     把 SVG 导出为 PNG/PDF（rsvg-convert/inkscape/magick/chromium）
  validate   校验 result.json 契约与产物可打开性
  merge      把 edit_plan / 版本信息合并进 result.json

默认（无子命令）打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


def _defaults(a):
    a.input = a.input or "/input"
    a.out = a.out or "/app/output"
    a.work = a.work or "/app/work"


def cmd_scaffold(a):
    _defaults(a)
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    for w in warnings:
        summary["warnings"].append(w)
    summary["materials"] = [os.path.relpath(m, a.input) for m in materials]
    started = C.now_iso()
    res = C.make_skeleton(summary, started)
    if summary["case_id"] == "unknown" and not summary["case_keys"]:
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识与输出契约，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold",
        })
    # 记录已发现的源图（只作来源登记，不覆盖输入文件）
    for m in materials:
        if m.lower().endswith((".svg", ".pdf", ".png", ".jpg", ".jpeg", ".eps")):
            res["sources"].append({
                "ref": os.path.basename(m), "path": m,
                "used_for": "待修改原图（只读）",
            })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"],
                      "status": res["status"], "out": out_path},
                     ensure_ascii=False))
    return 0


def cmd_discover(a):
    _defaults(a)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings,
              "svg_indexes": {}}
    for m in materials:
        rel = os.path.relpath(m, a.input)
        item = {"path": m, "rel": rel, "bytes": os.path.getsize(m)}
        if m.lower().endswith(".svg"):
            text, enc, warn = C.read_text(m)
            item["encoding"] = enc
            if warn:
                item["warning"] = warn
            if text is not None:
                idx = C.svg_index(text)
                item["ids"] = sorted((idx or {}).get("ids", {}).keys())
                item["texts"] = sorted((idx or {}).get("texts", {}).keys())
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "discovery.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        C.save_json(result_path, C.make_skeleton(summary))
    print(json.dumps({"ok": True, "materials": len(materials),
                      "report": os.path.join(a.work, "discovery.json")},
                     ensure_ascii=False))
    return 0


def cmd_edit(a):
    _defaults(a)
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    plan, err = C.read_json(a.plan)
    if plan is None:
        print(json.dumps({"ok": False, "error": "edit_plan 不可解析: %s" % err},
                         ensure_ascii=False))
        return 2
    if not isinstance(plan, dict) or "edits" not in plan:
        print(json.dumps({"ok": False, "error": "edit_plan 需为含 edits 的对象"},
                         ensure_ascii=False))
        return 2
    src = plan.get("source")
    if src and not os.path.isabs(src):
        src = os.path.join(a.input, src)
    if not src or not os.path.exists(src):
        print(json.dumps({"ok": False, "error": "source 不存在: %s" % src},
                         ensure_ascii=False))
        return 2
    text, _enc, warn = C.read_text(src)
    if text is None:
        print(json.dumps({"ok": False, "error": "source 不可读: %s" % warn},
                         ensure_ascii=False))
        return 2
    if not src.lower().endswith(".svg"):
        print(json.dumps({"ok": False,
                          "error": "仅支持 SVG 文本级局部修改，源为 %s" % src},
                         ensure_ascii=False))
        return 2

    # 编辑前快照上一版（版本保护：原文件永不覆盖）
    base = os.path.basename(src)
    current = os.path.join(a.out, base)
    if os.path.exists(current):
        C.snapshot_version(current, a.out, a.work, changes=[],
                           label="pre-edit")
    else:
        C.snapshot_version(src, a.out, a.work, changes=[],
                           label="original")

    results = []
    new_text = text
    for edit in plan["edits"]:
        before = new_text
        new_text, code, note = C.apply_edit(new_text, edit)
        results.append({"index": len(results), "op": edit.get("op"),
                        "target": edit.get("target") or edit.get("id"),
                        "code": code, "note": note,
                        "diff": C.diff_stats(before, new_text)})
    # 仅当确有改动才写文件，避免污染
    if new_text != text:
        with open(current, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(new_text)
    # 当前版也登记为版本快照
    version, manifest = C.snapshot_version(current, a.out, a.work,
                                           changes=results, label=plan.get("label"))
    summary = {
        "ok": True, "source": src, "out": current, "version": version,
        "edits": results, "total_diff": C.diff_stats(text, new_text),
    }
    C.save_json(os.path.join(a.work, "edit_report.json"), summary)
    print(json.dumps(summary, ensure_ascii=False))
    return 0


def cmd_export(a):
    _defaults(a)
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    _defaults(a)
    issues, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not issues, "errors": issues,
                      "warnings": warnings}, ensure_ascii=False))
    return 0 if not issues else 1


def cmd_merge(a):
    _defaults(a)
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"},
                         ensure_ascii=False))
        return 2
    obj, err = C.read_json(a.result)
    if obj is None:
        print(json.dumps({"ok": False, "error": "result.json 不可解析: %s" % err},
                         ensure_ascii=False))
        return 2
    C.ensure_standard_fields(obj)
    edits = []
    if a.plan and os.path.exists(a.plan):
        plan, _e = C.read_json(a.plan)
        if isinstance(plan, dict):
            edits = plan.get("edits", [])
    manifest = C.read_manifest(a.work)
    # 把版本信息并入 change_log / provenance（不覆盖既有记录）
    for v in manifest.get("versions", []):
        obj["change_log"].append({
            "time": v.get("time", C.now_iso()), "action": "version",
            "detail": "%s (%d 个文件)" % (v.get("label", ""),
                                          len(v.get("files", []))),
            "changes": v.get("changes", []),
        })
    for i, e in enumerate(edits):
        obj["provenance"].append({
            "element": "edit_%d" % i, "kind": "edit",
            "op": e.get("op"), "target": e.get("target") or e.get("id"),
            "value": e.get("value"),
            "source_ref": e.get("source_ref", ""),
            "version": "v%d" % (len(manifest.get("versions", [])) - 1
                                if manifest.get("versions") else 0),
            "confirmed": True,
        })
    C.save_json(a.result, obj)
    print(json.dumps({"ok": True, "status": obj.get("status"),
                      "change_log": len(obj.get("change_log", [])),
                      "provenance": len(obj.get("provenance", []))},
                     ensure_ascii=False))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(
        prog="main.py", description="科研图局部修改与连续版本保护管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 骨架")
    s.set_defaults(func=cmd_scaffold)

    d = sub.add_parser("discover", parents=[common], help="发现材料并建索引")
    d.set_defaults(func=cmd_discover)

    e = sub.add_parser("edit", parents=[common], help="局部编辑 SVG + 版本快照")
    e.add_argument("--plan", required=True, help="edit_plan.json 路径")
    e.set_defaults(func=cmd_edit)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并计划与版本到 result")
    m.add_argument("--result", required=True)
    m.add_argument("--plan", default="")
    m.set_defaults(func=cmd_merge)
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
        return 130
    except Exception as exc:  # 任何未预期异常都不崩溃，转成结构化错误
        print(json.dumps({"ok": False, "error": "%s: %s"
                          % (type(exc).__name__, exc)}, ensure_ascii=False))
        return 3


if __name__ == "__main__":
    sys.exit(main())
