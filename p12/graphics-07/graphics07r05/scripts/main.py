#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 荧光显微组图 Skill 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold  读 case.json/task.md，回填 output_contract 全字段，先落盘 partial 骨架
  inspect   发现图像与元数据，换算比例尺，写 /app/work 的 figure_spec/证据
  render    figure_spec.json -> 分层可编辑 SVG
  export    SVG -> PNG/PDF（外部渲染器优先，PIL 可选降级）
  finalize  合并产物/证据进 result.json，置 status，补 change_log
  validate  校验 result.json 契约完整性与产物可打开性
  pipeline  scaffold -> inspect -> render -> export -> finalize -> validate 一键跑通

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

# 确保 stdout/stderr 输出 UTF-8（Windows 控制台缺省为本地代码页，避免中文乱码）
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _ctx_from(discover, summary, meta, scale_info, spec):
    return {
        "case_id": summary["case_id"],
        "status": "partial",
        "title": (spec or {}).get("title", "荧光显微组图"),
    }


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    discover = C.discover_inputs(a.input)
    summary = C.scan_case(discover["case_path"])
    ctx = {"case_id": summary["case_id"], "status": "partial",
           "primary_outputs": [], "editable_source_files": [], "export_files": [],
           "sources": [], "uncertainty": [], "pending_human": [], "errors": [],
           "degradations": [], "provenance": [], "evidence_map": [],
           "change_log": [], "runtime": {"started_at": C.now_iso()}}
    res, descriptors = C.make_skeleton(summary, summary["contract"], ctx)
    if summary["case_id"] == "unknown":
        res["uncertainty"] = list(res.get("uncertainty", []))
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或缺少 case_id",
            "impact": "无法确认案例标识", "mitigation": "补足输入后重跑 scaffold"})
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    C.save_json(os.path.join(a.work, "contract_descriptors.json"),
                {"descriptors": descriptors, "time": C.now_iso()})
    print(json.dumps({"ok": True, "case_id": res["case_id"], "status": res["status"],
                      "contract_fields": len(descriptors), "out": out_path},
                     ensure_ascii=False))
    return 0


def cmd_inspect(a):
    os.makedirs(a.work, exist_ok=True)
    discover = C.discover_inputs(a.input)
    summary = C.scan_case(discover["case_path"])
    meta = None
    for m in discover["metadata_files"]:
        parsed = C.parse_metadata_file(m)
        if parsed is not None:
            meta = parsed
            break
    scale_info = C.extract_scale_info(meta)
    spec = C.build_figure_spec(summary, discover, meta, scale_info,
                               {"title": "荧光显微组图"})
    report = {
        "case": summary, "discover": {k: v for k, v in discover.items()},
        "metadata_file": discover["metadata_files"][0] if discover["metadata_files"] else None,
        "metadata": meta, "scale_info": scale_info,
        "image_dims": {img: C.read_image_dims(img) for img in discover["image_files"]},
        "time": C.now_iso(),
    }
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    C.save_json(os.path.join(a.work, "figure_spec.json"), spec)
    C.save_json(os.path.join(a.work, "evidence_map.json"), spec["evidence_map"])
    print(json.dumps({"ok": True, "case_id": summary["case_id"],
                      "images": len(discover["image_files"]),
                      "panels": len(spec["panels"]),
                      "scale_status": scale_info["status"],
                      "pixel_size": scale_info["pixel_size"],
                      "spec": os.path.join(a.work, "figure_spec.json")},
                     ensure_ascii=False))
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not isinstance(spec, dict):
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec},
                         ensure_ascii=False))
        return 2
    # 渲染前把证据 id 注入面板（供 data-evidence-id 引用）
    for i, p in enumerate(spec.get("panels", [])):
        p.setdefault("evidence_id", "ev_%03d" % (i + 1))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    C.render_svg(spec, a.out, getattr(a, "work", "."))
    inv = C.svg_inventory(a.out)
    print(json.dumps({"ok": True, "out": a.out, **inv}, ensure_ascii=False))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    spec = C.load_json(a.spec) or {}
    records = C.export_svg(a.svg, spec, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_finalize(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    spec = C.load_json(a.spec) or {"panels": [], "evidence_map": [],
                                   "scale_bars": [], "case_id": "unknown"}
    summary = C.scan_case(a.case)
    contract = summary["contract"] if a.case and os.path.exists(a.case) else None
    res = C.finalize(a.result, spec, a.work, a.out, contract)
    if res is None:
        return 2
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", [])),
                      "change_log": len(res.get("change_log", []))}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    res = C.load_json(a.result)
    if not isinstance(res, dict):
        print(json.dumps({"ok": False, "errors": ["result.json 不可解析"],
                          "warnings": []}, ensure_ascii=False))
        return 1
    summary = C.scan_case(a.case) if a.case and os.path.exists(a.case) else \
        {"contract": None, "case_id": res.get("case_id", "unknown")}
    contract = summary["contract"] if summary["contract"] is not None else \
        res.get("_contract", None)
    issues, warnings = C.validate_result(res, a.output_dir, contract)
    print(json.dumps({"ok": not issues, "errors": issues,
                      "warnings": warnings}, ensure_ascii=False))
    return 0 if not issues else 1


def cmd_pipeline(a):
    cmds = [("scaffold", cmd_scaffold, a), ("inspect", cmd_inspect, a),
            ("render", cmd_render,
             argparse.Namespace(spec=os.path.join(a.work, "figure_spec.json"),
                                out=os.path.join(a.out, "figure.svg"), work=a.work)),
            ("export", cmd_export,
             argparse.Namespace(svg=os.path.join(a.out, "figure.svg"),
                                spec=os.path.join(a.work, "figure_spec.json"),
                                out=a.out, work=a.work)),
            ("finalize", cmd_finalize,
             argparse.Namespace(result=os.path.join(a.out, "result.json"),
                                spec=os.path.join(a.work, "figure_spec.json"),
                                out=a.out, work=a.work, case=a.case)),
            ("validate", cmd_validate,
             argparse.Namespace(result=os.path.join(a.out, "result.json"),
                                output_dir=a.out, case=a.case))]
    codes = []
    for name, fn, args in cmds:
        rc = fn(args)
        codes.append((name, rc))
        if rc not in (0, 1):  # validate 可能返回 1，但不应中止后续
            if name not in ("validate",):
                break
    print(json.dumps({"ok": True, "steps": codes}, ensure_ascii=False))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="荧光显微组图 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("inspect", parents=[common], help="发现材料并换算比例尺")
    e.set_defaults(func=cmd_inspect)

    r = sub.add_parser("render", parents=[common], help="figure_spec.json -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="out", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.add_argument("--spec", required=True)
    x.set_defaults(func=cmd_export)

    f = sub.add_parser("finalize", parents=[common], help="合并产物/证据进 result.json")
    f.add_argument("--result", required=True)
    f.add_argument("--spec", required=True)
    f.set_defaults(func=cmd_finalize)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    p = sub.add_parser("pipeline", parents=[common], help="一键跑通全流程")
    p.set_defaults(func=cmd_pipeline)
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
