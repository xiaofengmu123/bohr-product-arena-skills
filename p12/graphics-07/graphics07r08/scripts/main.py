#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 荧光显微组图与比例尺 Skill 入口（薄调度层，实现见 core_impl.py）。

子命令（按推荐顺序）：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料、抽 PDF 文本、读图像头、由结构化字段生成草稿 spec
  render    把 figure_spec.json 渲染为分层可编辑 SVG
  export    把 SVG 导出为 PNG/PDF，探测可用渲染器并逐级降级
  merge     把 evidence_map / provenance / sources / 导出记录合并进 result.json
  validate  校验 result.json 契约与产物可打开性，并记录一次 validate 动作
  scorecard 运行「评分维度对齐」检查，把 selfcheck 写回 result.json 并定级 status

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
    if summary["case_id"] == "unknown":
        res["status"] = "partial"
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或缺少 case_id",
            "impact": "无案例标识，无法继续抽取", "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"],
                      "contract_keys": res["output_contract_keys"], "out": out_path},
                     ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    tools = C.probe_tools()
    report = {"case": summary, "materials": [], "warnings": warnings,
              "tools": {k: bool(v) for k, v in tools.items()}}
    img_meta_by_path = {}
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m)}
        if low.endswith(C.DOC_EXTS):
            index, note = C.extract_pdf_text(m, a.work)
            item["pdf"] = {"pages": sorted(index.keys()), "note": note}
            if not index:
                item["pdf"]["no_text_layer"] = True
                report.setdefault("ocr_needed", []).append(m)
        elif low.endswith(C.IMG_EXTS):
            meta = C.image_metadata(m)
            img_meta_by_path[m] = meta
            item["image"] = meta
        elif low.endswith(C.META_EXTS):
            item["text_preview"] = C.read_text(m, 4000)[:4000]
        report["materials"].append(item)

    spec, uncertainties, limitations = C.build_draft_spec(summary, materials,
                                                          img_meta_by_path)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    C.save_json(os.path.join(a.work, "figure_spec.json"), spec)
    C.save_json(os.path.join(a.work, "evidence_map.json"),
                {"evidence_map": spec.get("evidence_map", []),
                 "uncertainty": uncertainties, "limitations": limitations})

    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary, C.now_iso())
        res["uncertainty"].extend(uncertainties)
        res["limitations"].extend(limitations)
        C.save_json(result_path, res)
    print(json.dumps({
        "ok": True, "materials": len(materials),
        "ocr_needed": report.get("ocr_needed", []),
        "uncertainty": len(uncertainties), "limitations": len(limitations),
        "report": os.path.join(a.work, "extraction_report.json"),
        "spec": os.path.join(a.work, "figure_spec.json"),
    }, ensure_ascii=False))
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not isinstance(spec, dict):
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec},
                         ensure_ascii=False))
        return 2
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
    records = C.export_svg(a.svg, a.out, a.work)
    ok = [r for r in records if r.get("status") == "ok"]
    print(json.dumps({"ok": True, "records": records, "exported": len(ok)},
                     ensure_ascii=False))
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    C.record_validate_run(a.result, issues, warnings)
    print(json.dumps({"ok": not issues, "errors": issues, "warnings": warnings},
                     ensure_ascii=False))
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))}, ensure_ascii=False))
    return 0


def cmd_scorecard(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    sc = C.run_scorecard(a.result, a.out, a.work)
    res = C.load_json(a.result)
    summary = {k: {"passed": v["passed"], "total": v["total"]}
               for k, v in sc.get("dimensions", {}).items()}
    print(json.dumps({"ok": True, "status": res.get("status"), "dimensions": summary},
                     ensure_ascii=False))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="荧光显微组图与比例尺 Skill 管线（评分维度对齐版）")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料、读图像头、生成草稿 spec")
    e.set_defaults(func=cmd_extract)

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

    m = sub.add_parser("merge", parents=[common], help="合并 evidence_map/provenance/sources")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_merge)

    sc = sub.add_parser("scorecard", parents=[common], help="运行评分维度对齐检查")
    sc.add_argument("--result", required=True)
    sc.set_defaults(func=cmd_scorecard)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
