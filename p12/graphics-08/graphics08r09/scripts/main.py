#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 科研绘图 Skill 入口（薄调度层，实现见 core.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并抽取分组样本/误差信息，写 figure_spec.json 与 evidence_map.json
  render    把 figure_spec.json 渲染为分层可编辑 SVG
  export    把 SVG 导出为 PNG/PDF（缺渲染器时纯标准库降级）
  validate  校验 result.json 契约与产物可打开性
  merge     把 evidence_map / provenance / export 记录合并进 result.json
  run       依次执行 scaffold→extract→render→export→merge→validate（快速自检路径）

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core as C  # noqa: E402


def _pdf_to_text(path, work):
    out = os.path.join(work, os.path.basename(path) + ".txt")
    rc, _o, _e = C.run_capture(["pdftotext", "-layout", path, out])
    if rc == 0 and os.path.isfile(out):
        return C.read_text(out) or "", True
    return "", False


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _m, _w = C.discover_inputs(a.input)
    summary = C.load_case(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    if summary["case_id"] == "unknown" and not summary["case_keys"]:
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识与输出契约，无法继续抽取", "mitigation": "补足输入后重跑 scaffold",
        })
    out = os.path.join(a.out, "result.json")
    C.save_json(out, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "out": out},
                     ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    os.makedirs(a.out, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.load_case(case_path, task_path)
    for m in summary.get("materials") or []:
        p = m if os.path.isabs(m) else os.path.join(a.input, m)
        if os.path.isfile(p) and p not in materials:
            materials.append(p)

    series, sources = [], []
    notes = []

    def tag_source(s, base, m, loc):
        s["source_ref"] = base
        s["source_path"] = m
        s["locator"] = loc

    # case.json 内联数据
    inline = summary.get("inline_data")
    if inline is not None:
        parsed, _note = C.parse_json_object(inline, "case.json")
        for s in parsed:
            tag_source(s, "case.json", os.path.join(a.input, "case.json"), "case.json:data")
            series.append(s)

    # 材料文件
    for m in materials:
        low = m.lower()
        base = os.path.basename(m)
        try:
            if low.endswith((".csv", ".tsv", ".txt", ".md")):
                txt = C.read_text(m)
                if txt is None:
                    notes.append("无法读取 %s" % base)
                    continue
                parsed, note = C.rows_to_series(C.parse_delimited(txt), base)
                if parsed:
                    for s in parsed:
                        tag_source(s, base, m, "%s:table" % base)
                    series.extend(parsed)
                    sources.append({"ref": base, "path": m, "locator": "table",
                                    "used_for": "分组样本与误差（%s）" % note})
                else:
                    notes.append("%s: %s" % (base, note))
            elif low.endswith(".json"):
                obj, err = C.read_json(m)
                if obj is None:
                    notes.append("%s: %s" % (base, err))
                    continue
                parsed, note = C.parse_json_object(obj, base)
                if parsed:
                    for s in parsed:
                        tag_source(s, base, m, "%s:data" % base)
                    series.extend(parsed)
                    sources.append({"ref": base, "path": m, "locator": "data",
                                    "used_for": "分组样本与误差（%s）" % note})
                else:
                    notes.append("%s: 未识别数据结构" % base)
            elif low.endswith(".pdf"):
                text, ok = _pdf_to_text(m, a.work)
                if ok and text:
                    rows = [ln.split() for ln in text.splitlines() if ln.strip()]
                    parsed, note = C.rows_to_series(rows, base)
                    if parsed:
                        for s in parsed:
                            tag_source(s, base, m, "%s:pdf-text" % base)
                        series.extend(parsed)
                        sources.append({"ref": base, "path": m, "locator": "pdf-text",
                                        "used_for": "PDF 文本层表格"})
                    else:
                        notes.append("%s: PDF 文本未识别出数据表，需人工复核" % base)
                else:
                    notes.append("%s: 无 PDF 文本层或 pdftotext 不可用，需 OCR/人工复核" % base)
            elif low.endswith((".xlsx", ".xls")):
                notes.append("%s: 需 openpyxl/pandas，当前仅标准库未解析，请转 CSV" % base)
            elif low.endswith((".png", ".jpg", ".jpeg")):
                sources.append({"ref": base, "path": m, "locator": "image",
                                "used_for": "参考图片（未做 OCR）"})
                notes.append("%s: 图片未 OCR，数值需人工核对" % base)
        except Exception as e:  # noqa: BLE001
            notes.append("%s: 解析异常 %s" % (base, e))

    hints = C.extract_plot_hints(summary)
    series, et = C.finalize_series(series, hints["error_bars"])

    # 统计量就绪后再生成 evidence_map（claim/quote 含真实 mean/n/sd/sem）
    evidence = []
    for i, s in enumerate(series):
        eid = "ev_%03d" % (i + 1)
        s["evidence_id"] = eid
        vals = [v for v in (s.get("values") or []) if v is not None]
        quote = ("label=%s; values=%s; mean=%s; n=%s; sd=%s; sem=%s"
                 % (s.get("label"), json.dumps(vals, ensure_ascii=False),
                    C.fmt_num(s.get("mean")), s.get("n"),
                    C.fmt_num(s.get("sd")), C.fmt_num(s.get("sem"))))
        claim = "%s: mean=%s, n=%s" % (s.get("label"), C.fmt_num(s.get("mean")), s.get("n"))
        evidence.append({
            "id": eid, "claim_kind": "mean", "claim": claim,
            "source_ref": s.get("source_ref", "unknown"), "source_path": s.get("source_path"),
            "locator": s.get("locator") or ("%s:table" % s.get("source_ref", "unknown")),
            "quote": quote, "status": "confirmed", "basis": "data",
            "maps_to": [eid], "notes": "",
        })

    uncertainty = []
    if not series:
        uncertainty.append({
            "item": "数据", "reason": "未从 case.json 或材料中提取到任何分组样本",
            "impact": "无法绘制有效图稿", "mitigation": "提供 CSV/JSON 数据表或核对材料路径",
        })
    for s in series:
        if s.get("n") == 1 and s.get("err") is not None and et in ("sd", "sem", "ci"):
            uncertainty.append({
                "item": s.get("label"), "reason": "n=1，无法估计离散度",
                "impact": "误差线不可靠", "mitigation": "补充重复观测或改用描述性展示",
            })
        if et == "ci" and s.get("n", 0) < 2:
            uncertainty.append({
                "item": s.get("label"), "reason": "CI 需要 n>=2",
                "impact": "置信区间无法计算", "mitigation": "改用 SD/SEM 或补充样本",
            })
    for w in warnings:
        uncertainty.append({"item": "输入", "reason": w, "impact": "可能漏材料", "mitigation": "核对 /input"})
    for n in notes:
        uncertainty.append({"item": "材料", "reason": n, "impact": "影响完整性", "mitigation": "人工核对"})

    spec = {
        "kind": "bar_errorbar",
        "title": hints["title"],
        "x_label": hints["x_label"],
        "y_label": hints["y_label"],
        "error_bars": et,
        "show_points": True,
        "show_n": True,
        "series": series,
        "has_data": bool(series and any(s.get("mean") is not None for s in series)),
    }

    C.save_json(os.path.join(a.work, "figure_spec.json"), spec)
    C.save_json(os.path.join(a.work, "evidence_map.json"), {"evidence_map": evidence})
    C.save_json(os.path.join(a.work, "extraction_report.json"), {
        "case": summary, "n_series": len(series), "error_bars": et,
        "materials": materials, "warnings": warnings, "notes": notes,
        "time": C.now_iso(),
    })

    # 增量更新 result.json（保持 partial 可读）
    result_path = os.path.join(a.out, "result.json")
    if os.path.isfile(result_path):
        res = C.load_json(result_path) or {}
    else:
        res = C.make_skeleton(summary, C.now_iso())
    res["sources"] = sources
    res["uncertainty"] = uncertainty
    res["change_log"] = (res.get("change_log") or []) + [{
        "time": C.now_iso(), "action": "extract",
        "detail": "抽取 %d 组样本，误差线类型 %s" % (len(series), et),
    }]
    C.save_json(result_path, res)

    print(json.dumps({
        "ok": True, "n_series": len(series), "error_bars": et,
        "materials": len(materials), "uncertainty": len(uncertainty),
        "spec": os.path.join(a.work, "figure_spec.json"),
    }, ensure_ascii=False))
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not spec:
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec},
                         ensure_ascii=False))
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    C.render_svg(spec, a.out)
    inv = C.svg_inventory(a.out)
    print(json.dumps({"ok": True, "out": a.out, **inv}, ensure_ascii=False))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    if not os.path.isfile(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg}, ensure_ascii=False))
        return 2
    spec = C.load_json(a.spec) if a.spec else C.load_json(os.path.join(a.work, "figure_spec.json"))
    records = C.export_svg(a.svg, a.out, a.work, spec)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    # 增量写回 export_files
    result_path = os.path.join(a.out, "result.json")
    if os.path.isfile(result_path):
        res = C.load_json(result_path) or {}
        res["export_files"] = records
        res["change_log"] = (res.get("change_log") or []) + [{
            "time": C.now_iso(), "action": "export", "detail": "导出 %d 个文件" % len(records),
        }]
        C.save_json(result_path, res)
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not issues, "errors": issues, "warnings": warnings},
                     ensure_ascii=False))
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.isfile(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))}, ensure_ascii=False))
    return 0


def cmd_run(a):
    spec = os.path.join(a.work, "figure_spec.json")
    evi = os.path.join(a.work, "evidence_map.json")
    result = os.path.join(a.out, "result.json")
    svg = os.path.join(a.out, "figure.svg")
    for fn, name in ((cmd_scaffold, "scaffold"), (cmd_extract, "extract")):
        rc = fn(a)
        if rc != 0:
            print(json.dumps({"ok": False, "step": name, "rc": rc}, ensure_ascii=False))
            return rc
    a.spec = spec
    a.out = svg
    rc = cmd_render(a)
    if rc != 0:
        return rc
    a.out = os.path.dirname(result)
    a.svg = svg
    a.spec = spec
    rc = cmd_export(a)
    if rc != 0:
        return rc
    a.result = result
    a.evidence = evi
    a.spec = spec
    rc = cmd_merge(a)
    if rc != 0:
        return rc
    a.output_dir = os.path.dirname(result)
    return cmd_validate(a)


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="科研绘图 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取数据")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", parents=[common], help="figure_spec.json -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="out", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.add_argument("--spec", default="")
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并 evidence_map/provenance")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_merge)

    run = sub.add_parser("run", parents=[common], help="一键执行完整管线")
    run.set_defaults(func=cmd_run)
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
