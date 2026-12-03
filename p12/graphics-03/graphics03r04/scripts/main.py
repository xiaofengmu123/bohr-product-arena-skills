#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-figure-versioned-editor 的薄调度层（实现见 core_impl.py）。

子命令：
  scaffold   先落盘合法的 partial 结果骨架（前 3 分钟内必须调用一次）
  extract    发现材料并抽取 PDF/CSV/MD 文本，写 /app/work/extraction_report.json
  render     把 figure_spec.json 渲染为分层可编辑 SVG
  patch      只对 diff 判定的变更元素做局部修改（版本保护的关键能力）
  diff       比较新旧 spec，输出变更集合
  snapshot   把当前 spec + SVG 快照到 versions/（连续版本保护）
  export     把 SVG 导出为 PNG/PDF，缺渲染器时如实标注 failed
  validate   校验 result.json 契约与产物可打开性
  merge      把 evidence_map / provenance / sources / versioning 合并进 result.json

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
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
    if summary.get("case_id") == "unknown":
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或缺少 case_id",
            "impact": "无法确定案例标识与输出契约", "mitigation": "补足输入后重跑 scaffold"})
    C.log_change(res, "scaffold", "落盘 partial 骨架；case_id=%s" % res["case_id"])
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "out": out_path},
                     ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings}
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m), "type": low.rsplit(".", 1)[-1]}
        try:
            item.update(C.extract_text(m, a.work))
        except Exception as exc:  # noqa: BLE001
            item["error"] = str(exc)
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary, C.now_iso())
        C.log_change(res, "extract", "无既有骨架，补写 partial")
        C.save_json(result_path, res)
    print(json.dumps({"ok": True, "materials": len(materials),
                      "report": os.path.join(a.work, "extraction_report.json"),
                      "warnings": warnings}, ensure_ascii=False))
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not spec:
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec},
                         ensure_ascii=False))
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.svg)) or ".", exist_ok=True)
    C.render_svg(spec, a.svg)
    inv = C.svg_inventory(a.svg)
    print(json.dumps({"ok": True, "out": a.svg, **inv}, ensure_ascii=False))
    return 0


def cmd_diff(a):
    old = C.load_json(a.old, {})
    new = C.load_json(a.new, {})
    changes = C.diff_specs(old, new)
    if a.change_file:
        C.save_json(a.change_file, changes)
    print(json.dumps(changes, ensure_ascii=False))
    return 0


def cmd_patch(a):
    old = C.load_json(a.old, {})
    new = C.load_json(a.new, {})
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    result = C.patch_svg(a.svg, old, new, a.out)
    print(json.dumps({"ok": True, "out": a.out,
                      "changes": result["changes"]}, ensure_ascii=False))
    return 0


def cmd_snapshot(a):
    manifest = C.snapshot_version(a.work, a.spec, a.svg, a.label)
    print(json.dumps({"ok": True, "manifest": manifest}, ensure_ascii=False))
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
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not issues, "errors": issues,
                      "warnings": warnings}, ensure_ascii=False))
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", [])),
                      "sources": len(res.get("sources", []))}, ensure_ascii=False))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="科研示意图局部修改与连续版本保护 Skill 管线")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", help="写 partial 结果骨架")
    s.add_argument("--input", default="/input")
    s.add_argument("--out", default="/app/output")
    s.add_argument("--work", default="/app/work")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", help="发现材料并抽取文本")
    e.add_argument("--input", default="/input")
    e.add_argument("--out", default="/app/output")
    e.add_argument("--work", default="/app/work")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", help="figure_spec.json -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", required=True)
    r.set_defaults(func=cmd_render)

    d = sub.add_parser("diff", help="比较新旧 spec 得到变更集")
    d.add_argument("--old", required=True)
    d.add_argument("--new", required=True)
    d.add_argument("--change-file", default="")
    d.set_defaults(func=cmd_diff)

    p = sub.add_parser("patch", help="局部修改：只更新变更元素")
    p.add_argument("--svg", required=True)
    p.add_argument("--old", required=True)
    p.add_argument("--new", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_patch)

    sn = sub.add_parser("snapshot", help="版本快照")
    sn.add_argument("--work", default="/app/work")
    sn.add_argument("--spec", default="")
    sn.add_argument("--svg", default="")
    sn.add_argument("--label", default="")
    sn.set_defaults(func=cmd_snapshot)

    x = sub.add_parser("export", help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.add_argument("--out", default="/app/output")
    x.add_argument("--work", default="/app/work")
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", help="合并 evidence/provenance")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.add_argument("--work", default="/app/work")
    m.set_defaults(func=cmd_merge)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "func", None):
        ap.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
