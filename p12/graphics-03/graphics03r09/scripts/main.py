#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-figure-patch Skill 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  discover  发现材料、抽取 PDF 文本、清点 SVG 图元，写 /app/work/discovery.json
  edit      按 edit_spec.json 做最小局部修改，落盘 SVG + 版本链 + diff
  rollback  把主产物回滚到 versions/ 中的指定版本
  export    把修改后的 SVG 导出为 PNG/PDF（缺渲染器时如实降级）
  validate  校验 result.json 契约与产物可解析性
  merge     把 evidence_map / provenance / 版本链合并进 result.json

默认（无子命令）：打印帮助并退出 0；不静默覆盖正式产物。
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
    case_path, _task, _materials, _w = C.discover_inputs(a.input)
    summary = C.scan_case(case_path)
    res = C.make_skeleton(summary, C.now_iso())
    if summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 case.json 或缺失 case_id",
            "impact": "无案例标识，无法继续编辑", "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    _emit({"ok": True, "case_id": res["case_id"], "out": out_path})
    return 0


def cmd_discover(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path)
    report = {"case": summary, "task": C.scan_task(task_path),
              "materials": [], "warnings": warnings, "ocr_needed": []}
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m)}
        if low.endswith(".svg"):
            item["svg"] = C.svg_inventory(m)
        elif low.endswith(".pdf"):
            index, note = C.extract_pdf_text(m, a.work)
            item["pdf"] = {"pages": sorted(index.keys()), "note": note}
            if not index:
                report["ocr_needed"].append(m)
        elif low.endswith((".txt", ".md", ".csv", ".tsv", ".json")):
            item["text_head"] = C.read_text(m)[:4000]
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "discovery.json"), report)

    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        C.save_json(result_path, C.make_skeleton(summary, C.now_iso()))
    else:
        res = C.load_json(result_path)
        if isinstance(res, dict):
            res["case_id"] = summary.get("case_id", res.get("case_id", "unknown"))
            C.echo_contract(res, summary.get("output_contract") or {})
            C.save_json(result_path, res)
    _emit({"ok": True, "materials": len(materials),
           "ocr_needed": report["ocr_needed"],
           "report": os.path.join(a.work, "discovery.json")})
    return 0


def _resolve_source(spec, a):
    src = spec.get("source") or spec.get("source_svg") or ""
    candidates = []
    if src:
        candidates += [src, os.path.join(a.work, src), os.path.join(a.input, src)]
    if not candidates:
        _cp, _tp, materials, _w = C.discover_inputs(a.input)
        for m in materials:
            if m.lower().endswith(".svg"):
                candidates.append(m)
                break
    for p in candidates:
        if p and os.path.isfile(p):
            return os.path.abspath(p)
    return ""


def cmd_edit(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    spec = C.load_json(a.spec)
    if not spec:
        _emit({"ok": False, "error": "edit_spec 缺失或不可解析: %s" % a.spec})
        return 2
    edits = spec.get("edits") or []
    if not isinstance(edits, list):
        _emit({"ok": False, "error": "edit_spec.edits 必须是数组"})
        return 2
    source = _resolve_source(spec, a)
    if not source:
        _emit({"ok": False, "error": "找不到待修改 SVG（spec.source 或材料中均无）"})
        return 2
    raw = C.read_text(source)
    if not raw or not raw.lstrip().startswith("<"):
        _emit({"ok": False, "error": "源 SVG 读取失败、超限或非 SVG: %s" % source})
        return 2

    out_name = spec.get("output_name") or os.path.basename(source) or "figure.svg"
    if not out_name.lower().endswith(".svg"):
        out_name += ".svg"

    new_raw, report = C.apply_edits(raw, edits)
    if report["errors"]:
        _emit({"ok": False, "source": source, "errors": report["errors"],
               "edits_applied": len(report["edits"])})
        return 3
    new_raw, tagged = C.tag_evidence(new_raw, edits)
    try:
        C.ET.fromstring(new_raw)
    except C.ET.ParseError as e:
        _emit({"ok": False, "error": "修改后 SVG 无法解析: %s" % e})
        return 3

    out_path = os.path.join(a.out, out_name)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(new_raw)

    versions_dir = os.path.join(a.out, "versions")
    manifest, diff = C.build_version_chain(
        versions_dir, a.out, out_name, raw, new_raw)

    change = {
        "time": C.now_iso(), "action": "edit",
        "detail": "应用 %d 处局部修改；diff +%d/-%d 行；当前版本 %s；v0 原图保留"
                  % (len(report["edits"]), diff["lines_added"],
                     diff["lines_removed"], manifest.get("current", "v1")),
    }
    report_obj = {
        "source": source, "source_ref": spec.get("source_ref")
        or os.path.basename(source), "output_name": out_name,
        "sha256_before": C.file_sha256(source), "sha256_after": C.file_sha256(out_path),
        "diff": diff, "edits": report["edits"], "errors": report["errors"],
        "tagged": tagged, "manifest": manifest, "change_log": [change],
    }
    C.save_json(os.path.join(a.work, "edit_report.json"), report_obj)
    _emit({"ok": True, "out": out_path, "edits": len(report["edits"]),
           "errors": len(report["errors"]),
           "diff": {"added": diff["lines_added"], "removed": diff["lines_removed"]},
           "current": manifest.get("current"), "tagged": len(tagged)})
    return 0


def cmd_rollback(a):
    versions_dir = os.path.join(a.out, "versions")
    out_name = a.name or "figure.svg"
    r = C.rollback_to(versions_dir, a.out, out_name, a.version)
    _emit(r)
    return 0 if r.get("ok") else 2


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg})
        return 2
    records = C.export_svg(a.svg, a.out)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    _emit({"ok": any(r.get("ok") for r in records), "records": records})
    return 0


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir)
    _emit({"ok": not errors, "errors": errors, "warnings": warnings})
    return 0 if not errors else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        _emit({"ok": False, "error": "result.json 不存在"})
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    _emit({"ok": True, "status": res.get("status"),
           "evidence": len(res.get("evidence_map", [])),
           "provenance": len(res.get("provenance", [])),
           "versions": len(res.get("versions", []))})
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="科研示意图局部修改与连续版本保护 Skill")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    d = sub.add_parser("discover", parents=[common], help="发现材料并清点图元")
    d.set_defaults(func=cmd_discover)

    e = sub.add_parser("edit", parents=[common],
                       help="edit_spec.json -> 修改 SVG + 版本链")
    e.add_argument("--spec", required=True)
    e.set_defaults(func=cmd_edit)

    r = sub.add_parser("rollback", parents=[common], help="回滚到指定版本")
    r.add_argument("--version", required=True)
    r.add_argument("--name", default="figure.svg")
    r.set_defaults(func=cmd_rollback)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common],
                       help="合并 evidence/provenance/版本链")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_merge)
    return ap


def main(argv=None):
    a = build_parser().parse_args(argv)
    if not getattr(a, "cmd", None):
        build_parser().print_help()
        return 0
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
