#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 荧光显微组图与比例尺 Skill 的薄调度层（实现见 figure.py）。

子命令：
  scaffold   先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract    发现材料 + 抽取图像元数据 + 比例尺换算，写 work/ 中间文件
  render     把 figure_spec.json 渲染为分层可编辑 SVG
  export     SVG -> PNG/PDF，逐条记录渲染器成败
  validate   校验 result.json 契约与产物可打开性（退出码 0=通过）
  merge      把 evidence_map / spec 合并回 result.json 并置 status

无子命令时打印帮助并退出 0，不静默覆盖已有产物。
所有脚本只用 Python 标准库，从 Skill 根目录以相对路径调用。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import figure as F  # noqa: E402


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _m, _w = F.discover_inputs(a.input)
    summary = F.scan_case(case_path, task_path)
    res = F.make_skeleton(summary, F.now_iso())
    if summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或不可解析",
            "impact": "无案例标识与 output_contract，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold"})
    out_path = os.path.join(a.out, "result.json")
    F.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "out": out_path},
                     ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = F.discover_inputs(a.input)
    summary = F.scan_case(case_path, task_path)
    report = {"case": {"case_id": summary["case_id"], "title": summary["title"]},
              "materials": [], "warnings": warnings,
              "scale_params": summary["scale_params"],
              "channels": summary["channels"]}
    for m in materials:
        rel = F.rel_path(m, a.input)
        ext = os.path.splitext(m)[1].lower()
        item = {"path": m, "rel": rel,
                "bytes": os.path.getsize(m) if os.path.exists(m) else 0}
        if ext in F.IMAGE_EXTS:
            item["probe"] = F.probe_image(m)
        report["materials"].append(item)

    # 图元规格：比例尺换算发生在这里
    spec = F.build_figure_spec(summary, materials, a.input)
    F.save_json(os.path.join(a.work, "figure_spec.json"), spec)

    # 证据映射：每项带 locator + 逐字 quote
    ev = build_evidence(summary, spec, materials, report, a.input)
    F.save_json(os.path.join(a.work, "evidence_map.json"), ev)
    F.save_json(os.path.join(a.work, "extraction_report.json"), report)

    # 骨架不覆盖已存在的正式产物
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        F.save_json(result_path, F.make_skeleton(summary, F.now_iso()))
    print(json.dumps({"ok": True, "materials": len(materials),
                      "panels": len(spec["panels"]),
                      "evidence": len(ev["evidence_map"]),
                      "report": os.path.join(a.work, "extraction_report.json")},
                     ensure_ascii=False))
    return 0


def build_evidence(summary: dict, spec: dict, materials: list, report: dict,
                   input_dir: str) -> dict:
    """evidence_map：把比例尺、通道、材料三项结论写回可复核证据。"""
    em, prov, sources, unc, pend = [], [], [], [], []
    used = set()
    # 比例尺证据
    for i, p in enumerate(spec["panels"]):
        sb = p.get("scale_bar") or {}
        loc = sb.get("locator") or "unknown"
        quote = sb.get("quote") or ""
        st = "confirmed" if sb.get("length_um") else "pending_human"
        em.append({"id": "ev_sb_%d" % (i + 1), "claim_kind": "scale_bar",
                   "claim": "面板 %s 比例尺 %s µm = %s px（像素尺寸 %s µm/px）"
                            % (p.get("label"), sb.get("length_um"),
                               sb.get("length_px"), sb.get("pixel_size_um")),
                   "source_ref": loc.split(" > ")[0] or "unknown",
                   "locator": loc, "quote": quote, "status": st,
                   "basis": "text" if quote else "inferred",
                   "maps_to": ["scalebar-%s" % p.get("id")],
                   "notes": "" if st == "confirmed" else (sb.get("error") or "")})
        if not sb.get("length_um"):
            pend.append({"item": "pixel_size_um", "reason": "未找到像素尺寸",
                         "impact": "比例尺无法换算", "mitigation": "在 case.json 补 pixel_size_um/µm 或图像元数据"})
    # 通道 / 面板证据
    for i, p in enumerate(spec["panels"]):
        em.append({"id": "ev_panel_%d" % (i + 1), "claim_kind": "panel",
                   "claim": "面板 %s = 通道 %s（颜色 %s）"
                            % (p.get("label"), p.get("channel"), p.get("color")),
                   "source_ref": p.get("file") or summary["case_id"],
                   "locator": p.get("file") or "case.json > channels",
                   "quote": str(p.get("channel") or ""), "status": "confirmed"
                   if p.get("channel") else "inferred", "basis": "text",
                   "maps_to": [p.get("id")], "notes": ""})
        prov.append({"element": p.get("id"), "kind": "panel",
                     "evidence_id": "ev_panel_%d" % (i + 1),
                     "source_ref": p.get("file") or summary["case_id"],
                     "mapping": "label=%s channel=%s" % (p.get("label"), p.get("channel")),
                     "version": "v1", "confirmed": True})
    # 材料来源
    for m in materials:
        rel = F.rel_path(m, input_dir)
        if rel in used:
            continue
        used.add(rel)
        sources.append({"ref": rel, "path": m,
                        "used_for": "图像面板" if os.path.splitext(m)[1].lower() in F.IMAGE_EXTS else "文本材料"})
    return {"evidence_map": em, "provenance": prov, "sources": sources,
            "uncertainty": unc, "pending_human": pend}


def cmd_render(a):
    spec = F.load_json(a.spec)[0]
    if not spec:
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec},
                         ensure_ascii=False))
        return 2
    F.render_svg(spec, a.out)
    inv = F.svg_inventory(a.out)
    print(json.dumps({"ok": True, "out": a.out, **inv}, ensure_ascii=False))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    records = F.export_svg(a.svg, a.out, a.work)
    F.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": F.now_iso()})
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    errors, warnings = F.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not errors, "errors": errors, "warnings": warnings},
                     ensure_ascii=False))
    return 0 if not errors else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    res = F.merge_result(a.result, a.evidence, a.spec, a.work)
    # 依据比例尺是否全部标定 + 导出是否成功，给出诚实 status
    sb_ok = all(s.get("length_um") for s in res.get("scale_bars", []))
    exp_ok = any(e.get("format") == "png" and e.get("status") != "failed"
                 for e in res.get("export_files", []))
    if sb_ok and exp_ok:
        res["status"] = "complete"
    elif res.get("scale_bars") or res.get("editable_source_files"):
        res["status"] = "partial"
    else:
        res["status"] = "failed"
    res["change_log"].append({"time": F.now_iso(), "action": "merge",
                              "detail": "status=%s, evidence=%d, provenance=%d"
                                        % (res["status"], len(res.get("evidence_map", [])),
                                           len(res.get("provenance", [])))})
    F.save_json(a.result, res)
    print(json.dumps({"ok": True, "status": res["status"],
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))},
                     ensure_ascii=False))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="荧光显微组图与比例尺 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common])
    s.set_defaults(func=cmd_scaffold)
    e = sub.add_parser("extract", parents=[common])
    e.set_defaults(func=cmd_extract)
    r = sub.add_parser("render", parents=[common])
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="out", required=True)
    r.set_defaults(func=cmd_render)
    x = sub.add_parser("export", parents=[common])
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)
    v = sub.add_parser("validate", parents=[common])
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)
    m = sub.add_parser("merge", parents=[common])
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_merge)
    return ap


def _fix_stdio():
    """控制台编码统一为 UTF-8，避免 GBK 控制台打印中文/特殊字符时报错。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main(argv=None):
    _fix_stdio()
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except Exception as exc:  # 顶层兜底：不让 Skill 崩溃
        print(json.dumps({"ok": False, "error": "%s: %s"
                          % (type(exc).__name__, exc)}, ensure_ascii=False))
        return 3


if __name__ == "__main__":
    sys.exit(main())
