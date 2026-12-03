#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — figure-local-edit Skill 入口（薄调度层，实现见 editcore/versions）。

子命令：
  scaffold   发现输入，落盘 partial result.json + v000 原始快照（前 3 分钟必须执行）
  inventory  列出当前可编辑源文件的元素清单（tag/id/文本/关键属性）
  plan       校验 edit_plan.json（原子编辑操作 + 证据）并写入工作区，不修改图稿
  patch      原子应用编辑计划，核对不变量，提交新版本，写 /app/output/figure.svg
  diff       输出两个版本（或当前版本与父版本）之间的统一 diff
  rollback   把历史版本检出到工作副本（连续版本保护的回滚能力）
  export     把当前 SVG 导出 PNG/PDF（发现可用转换器，缺失则如实降级）
  finalize   合并证据/溯源/版本历史进 result.json 并置 status
  validate   校验 result.json 契约与产物可打开性
  selftest   运行自检（等价于 scripts/selftest.py）

设计取舍（与“抽取实体 → 按 spec 整图重绘”不同）：中间表示是「编辑计划」
（目标定位 + 旧值 + 新值 + 证据），而非整图规格；校验顺序是「先计划校验 →
再原子落盘 → 后不变量核对」，而不是终态一次性门禁。
"""

import argparse
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import editcore as EC  # noqa: E402
import versions as V  # noqa: E402

ALLOWED_STATUS = ("complete", "partial", "failed", "insufficient_evidence",
                  "input_error")

SVG_NS_ATTRS = ("fill", "stroke")


# ---------------------------------------------------------------- 输入发现

def discover_inputs(inp):
    case_path, task_path, materials, warnings = None, None, [], []
    if not os.path.isdir(inp):
        return case_path, task_path, materials, ["输入目录不存在: %s" % inp]
    for root, dirs, files in os.walk(inp):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in sorted(files):
            if fn.startswith("."):
                continue
            p = os.path.join(root, fn)
            low = fn.lower()
            if low == "case.json":
                case_path = p
            elif low == "task.md":
                task_path = p
            else:
                materials.append(p)
    return case_path, task_path, materials, warnings


def scan_case(case_path, task_path):
    summary = {"case_id": "unknown", "output_contract": None, "task_text": "",
               "case_data": None, "errors": [], "warnings": []}
    if task_path:
        txt, err = V.read_text_safe(task_path)
        if err:
            summary["warnings"].append("读取 task.md 失败: %s" % err)
        else:
            summary["task_text"] = txt or ""
    if case_path:
        data, err = V.read_json_safe(case_path)
        if err:
            summary["errors"].append({"file": "case.json", "error": err})
        elif not isinstance(data, dict):
            summary["errors"].append({"file": "case.json", "error": "顶层不是对象"})
        else:
            summary["case_data"] = data
            for k in ("case_id", "id", "challenge_id", "armiId"):
                if data.get(k):
                    summary["case_id"] = str(data[k])
                    break
            summary["output_contract"] = data.get("output_contract")
    else:
        summary["warnings"].append("未找到 /input/case.json")
    return summary


def pick_source_svg(materials):
    candidates = [m for m in materials if m.lower().endswith(".svg")]
    if not candidates:
        return None
    named = [m for m in candidates if "figure" in os.path.basename(m).lower()]
    if named:
        return named[0]
    return candidates[0]


def current_svg_path(work, inp):
    cur = os.path.join(work, "current.svg")
    if os.path.exists(cur):
        return cur
    return None


# ---------------------------------------------------------------- 结果骨架

def make_skeleton(summary, now):
    res = {}
    oc = summary.get("output_contract")
    if isinstance(oc, dict):
        for k, v in oc.items():
            res[k] = v if v is not None else None
    for k in ("primary_outputs", "editable_source_files", "export_files",
              "provenance", "evidence_map", "sources", "uncertainty",
              "pending_human", "errors", "degradations", "change_log",
              "version_history"):
        res.setdefault(k, [])
    res["case_id"] = summary.get("case_id") or res.get("case_id") or "unknown"
    res["status"] = "partial"
    res["current_version"] = res.get("current_version")
    res["rollback_available"] = res.get("rollback_available", False)
    res.setdefault("runtime", {})
    res["runtime"].update({"started_at": now, "case_keys": [res["case_id"]],
                           "input_dir": "/input"})
    return res


def _svg_has_layers(svg_path):
    txt, err = V.read_text_safe(svg_path)
    if err or not txt:
        return False
    inv = EC.parse_inventory(txt)
    tags = [e["tag"] for e in inv.get("elements", [])]
    return "g" in tags


def _svg_has_text(svg_path):
    txt, err = V.read_text_safe(svg_path)
    if err or not txt:
        return False
    inv = EC.parse_inventory(txt)
    tags = [e["tag"] for e in inv.get("elements", [])]
    return ("text" in tags) or ("tspan" in tags)


# ---------------------------------------------------------------- 子命令

def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = discover_inputs(a.input)
    summary = scan_case(case_path, task_path)
    summary["warnings"] = (summary.get("warnings") or []) + warnings
    now = V.now_iso()
    res = make_skeleton(summary, now)
    res["change_log"].append({"time": now, "action": "scaffold",
                              "detail": "写入 partial 结果骨架"})
    V.ensure_work(a.work)
    svg = pick_source_svg(materials)
    if svg:
        dst_orig = os.path.join(a.work, "original", "figure.svg")
        dst_cur = os.path.join(a.work, "current.svg")
        shutil.copy2(svg, dst_orig)
        shutil.copy2(svg, dst_cur)
        entry, _ = V.commit_version(a.work, dst_cur, parent=None,
                                    message="原始输入（v000，只读基线）")
        res["current_version"] = entry["version"]
        res["version_history"] = V.history_summary(a.work)
        res["sources"].append({"ref": "figure.svg", "path": svg,
                               "used_for": "可编辑源图基线（copy-on-write）"})
        res["editable_source_files"].append({
            "path": "figure.svg", "kind": "svg",
            "layers": _svg_has_layers(dst_cur),
            "editable_text": _svg_has_text(dst_cur),
            "note": "源自输入 %s 的受保护副本，未改动元素逐项保持" % os.path.basename(svg)})
    else:
        res["degradations"].append({
            "item": "editable_source",
            "reason": "输入中未发现 SVG 源文件，只有栅格/其它材料时无法外科式修改",
            "impact": "局部修改需先忠实重建为 SVG，或降级为不可溯源的重绘",
            "mitigation": "从 PNG/PDF 重建 SVG，或向出题方索取可编辑源文件"})
    if not materials:
        res["status"] = "insufficient_evidence"
        res["uncertainty"].append({
            "item": "materials", "reason": "未发现任何材料文件",
            "impact": "无对象可修改，无法继续", "mitigation": "补足材料后重跑 scaffold"})
    res["errors"] = list(summary.get("errors", []))
    V.save_json(os.path.join(a.out, "result.json"), res)
    print(json.dumps({"ok": True, "case_id": res["case_id"],
                      "svg_found": bool(svg),
                      "out": os.path.join(a.out, "result.json")},
                     ensure_ascii=False))
    return 0


def cmd_inventory(a):
    src = current_svg_path(a.work, a.input)
    if not src or not os.path.exists(src):
        print(json.dumps({"ok": False, "error": "无可编辑源文件（先运行 scaffold）"},
                         ensure_ascii=False))
        return 2
    txt, err = V.read_text_safe(src)
    if err:
        print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
        return 2
    inv = EC.parse_inventory(txt)
    inv["source"] = src
    inv["element_count"] = len(inv.get("elements", []))
    print(json.dumps(inv, ensure_ascii=False))
    return 0 if inv.get("ok") else 1


def _load_plan(a):
    plan_path = getattr(a, "plan", None) or os.path.join(a.work, "edit_plan.json")
    plan, err = V.read_json_safe(plan_path)
    if err:
        return None, "读取编辑计划失败: %s" % err
    if not isinstance(plan, dict):
        return None, "编辑计划顶层必须是对象"
    return plan, None


def cmd_plan(a):
    plan, err = _load_plan(a)
    if err:
        print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
        return 2
    ops = plan.get("ops")
    src = current_svg_path(a.work, a.input)
    if not src:
        print(json.dumps({"ok": False, "error": "无可编辑源文件"}, ensure_ascii=False))
        return 2
    txt, err2 = V.read_text_safe(src)
    if err2:
        print(json.dumps({"ok": False, "error": err2}, ensure_ascii=False))
        return 2
    _, errors = EC.apply_plan(txt, ops if isinstance(ops, list) else [])
    missing_ev = [i for i, op in enumerate(ops or [])
                  if not (op.get("evidence") or {}).get("quote")
                  or not (op.get("evidence") or {}).get("locator")]
    report = {"ok": not errors, "errors": errors,
              "op_count": len(ops or []),
              "ops_missing_evidence": missing_ev,
              "protected_targets": sorted(EC.target_ids(ops or []))}
    V.save_json(os.path.join(a.work, "edit_plan.json"), plan)
    V.save_json(os.path.join(a.work, "plan_report.json"), report)
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["ok"] else 1


def cmd_patch(a):
    plan, err = _load_plan(a)
    if err:
        print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
        return 2
    ops = plan.get("ops")
    if not isinstance(ops, list) or not ops:
        print(json.dumps({"ok": False, "error": "编辑计划为空"}, ensure_ascii=False))
        return 2
    src = current_svg_path(a.work, a.input)
    if not src:
        print(json.dumps({"ok": False, "error": "无可编辑源文件"}, ensure_ascii=False))
        return 2
    before, err2 = V.read_text_safe(src)
    if err2:
        print(json.dumps({"ok": False, "error": err2}, ensure_ascii=False))
        return 2
    new_text, errors = EC.apply_plan(before, ops)
    if errors:
        print(json.dumps({"ok": False, "errors": errors}, ensure_ascii=False))
        return 1
    targets = EC.target_ids(ops)
    protected = plan.get("protected", []) or []
    global_scope = any(op.get("scope") == "global" for op in ops)
    report = EC.verify_invariants(before, new_text, targets, protected, global_scope)

    # 写回工作副本与交付产物
    V.write_text(src, new_text)
    out_svg = os.path.join(a.out, "figure.svg")
    os.makedirs(a.out, exist_ok=True)
    V.write_text(out_svg, new_text)

    journal = V.load_journal(a.work)
    parent = journal.get("current")
    entry, journal = V.commit_version(
        a.work, src, parent=parent, message=plan.get("message", ""),
        ops=ops, evidence_refs=[(op.get("evidence") or {}).get("id") for op in ops])
    diff_text = V.diff_between(a.work, parent, entry["version"]) if parent else ""

    # 增量更新 result.json
    result_path = os.path.join(a.out, "result.json")
    res, _ = V.read_json_safe(result_path)
    if not isinstance(res, dict):
        res = make_skeleton(scan_case(None, None), V.now_iso())
    res["status"] = "complete" if report["ok"] else "partial"
    res["current_version"] = entry["version"]
    res["rollback_available"] = len(journal.get("versions", [])) >= 2
    res["version_history"] = V.history_summary(a.work)
    res["provenance"] = _build_provenance(ops, entry["version"])
    res["evidence_map"] = _build_evidence_map(ops)
    res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
    res["editable_source_files"] = [{
        "path": "figure.svg", "kind": "svg",
        "layers": _svg_has_layers(out_svg),
        "editable_text": _svg_has_text(out_svg),
        "note": "当前受保护版本 %s" % entry["version"]}]
    res["change_log"].append({"time": V.now_iso(), "action": "patch",
                              "detail": "%s -> %s：%d 个原子操作" %
                                        (parent, entry["version"], len(ops))})
    if not report["ok"]:
        res["degradations"].append({
            "item": "collateral_changes",
            "reason": "存在未声明为目标的改动",
            "impact": "版本保护不完整，需人工复核这些元素",
            "mitigation": "将 collateral 元素显式加入目标或回滚"})
        res["uncertainty"].append({
            "item": "collateral_changes", "reason": json.dumps(report["collateral"],
                                                               ensure_ascii=False),
            "impact": "见上", "mitigation": "回滚或补声明"})
    V.save_json(result_path, res)
    V.save_json(os.path.join(a.work, "last_patch_report.json"),
                {"ok": report["ok"], "report": report, "diff": diff_text,
                 "entry": entry})
    print(json.dumps({"ok": report["ok"], "version": entry["version"],
                      "parent": parent, "report": report,
                      "diff": diff_text}, ensure_ascii=False))
    return 0 if report["ok"] else 1


def _build_provenance(ops, version):
    prov = []
    for op in ops:
        tgt = op.get("target") or {}
        ev = op.get("evidence") or {}
        prov.append({
            "element": tgt.get("id") or tgt.get("tag") or op.get("op"),
            "kind": op.get("op"),
            "evidence_id": ev.get("id"),
            "source_ref": ev.get("source_ref", ""),
            "mapping": EC.describe_op(op),
            "version": version,
            "confirmed": ev.get("status", "confirmed") == "confirmed",
        })
    return prov


def _build_evidence_map(ops):
    em, seen = [], set()
    for op in ops:
        ev = op.get("evidence") or {}
        eid = ev.get("id") or ("ev_%03d" % (len(em) + 1))
        if eid in seen:
            continue
        seen.add(eid)
        em.append({
            "id": eid,
            "claim_kind": ev.get("claim_kind", "edit"),
            "claim": ev.get("claim", EC.describe_op(op)),
            "source_ref": ev.get("source_ref", ""),
            "locator": ev.get("locator", {}),
            "quote": ev.get("quote", ""),
            "status": ev.get("status", "confirmed"),
            "basis": ev.get("basis", "text"),
            "maps_to": ev.get("maps_to", [(op.get("target") or {}).get("id")]),
            "notes": ev.get("notes", ""),
        })
    return em


def cmd_diff(a):
    journal = V.load_journal(a.work)
    v2 = a.v2 or journal.get("current") or "v000"
    v1 = a.v1 or "v000"
    text = V.diff_between(a.work, v1, v2)
    print(text if text else "(无可比对的差异)")
    return 0


def cmd_rollback(a):
    journal = V.load_journal(a.work)
    target = a.version or journal.get("current")
    dst_cur = os.path.join(a.work, "current.svg")
    dst_out = os.path.join(a.out, "figure.svg")
    ok, err = V.checkout(a.work, target, dst_cur)
    if not ok:
        print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
        return 2
    os.makedirs(a.out, exist_ok=True)
    shutil.copy2(dst_cur, dst_out)
    print(json.dumps({"ok": True, "rolled_back_to": target,
                      "note": "已检出到工作副本；请按需 commit 或 finalize"},
                     ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- 导出

def _svg_size(txt):
    try:
        root = EC._root(txt)
        w, h = root.get("width"), root.get("height")
        return _parse_dim(w), _parse_dim(h)
    except Exception:
        return None, None


def _parse_dim(s):
    if not s:
        return None
    s = str(s).strip()
    for unit in ("px", "pt", "mm", "cm", "in"):
        if s.lower().endswith(unit):
            s = s[: -len(unit)].strip()
            break
    try:
        return int(round(float(s)))
    except ValueError:
        return None


def _png_size(path):
    try:
        with open(path, "rb") as f:
            data = f.read(24)
    except OSError:
        return None, None
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return (int.from_bytes(data[16:20], "big"),
                int.from_bytes(data[20:24], "big"))
    return None, None


def _pdf_ok(path):
    try:
        with open(path, "rb") as f:
            return f.read(5) == b"%PDF-"
    except OSError:
        return False


def _run(cmd):
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=120)
        return r.returncode == 0, (r.stderr or b"").decode("utf-8", "replace")[:400]
    except Exception as e:
        return False, str(e)


def _try_export_png(svg, png, width, height, dpi):
    # cairosvg（可选安装）
    try:
        import cairosvg  # noqa: F401
        kw = {"url": svg, "write_to": png, "dpi": dpi}
        if width:
            kw["output_width"] = width
        if height:
            kw["output_height"] = height
        cairosvg.svg2png(**kw)
        if os.path.exists(png):
            return True, "cairosvg", ""
    except Exception:
        pass
    for tool in ("rsvg-convert", "inkscape", "magick", "convert"):
        if not shutil.which(tool):
            continue
        try:
            if tool == "rsvg-convert":
                cmd = [tool, "-o", png]
                if width:
                    cmd += ["-w", str(width)]
                if height:
                    cmd += ["-h", str(height)]
                cmd += [svg]
            elif tool == "inkscape":
                cmd = [tool, "--export-type=png", "--export-filename", png]
                if width:
                    cmd += ["-w", str(width)]
                if height:
                    cmd += ["-h", str(height)]
                cmd += [svg]
            else:
                cmd = [tool, "-density", str(dpi), svg, png]
            ok, err = _run(cmd)
            if ok and os.path.exists(png):
                return True, tool, ""
        except Exception:
            continue
    return False, None, "未发现可用 SVG→PNG 转换器（cairosvg/rsvg-convert/inkscape/magick）"


def _try_export_pdf(svg, pdf):
    try:
        import cairosvg  # noqa: F401
        cairosvg.svg2pdf(url=svg, write_to=pdf)
        if os.path.exists(pdf):
            return True, "cairosvg", ""
    except Exception:
        pass
    for tool in ("rsvg-convert", "inkscape"):
        if not shutil.which(tool):
            continue
        try:
            if tool == "rsvg-convert":
                cmd = [tool, "-f", "pdf", "-o", pdf, svg]
            else:
                cmd = [tool, "--export-type=pdf", "--export-filename", pdf, svg]
            ok, err = _run(cmd)
            if ok and os.path.exists(pdf):
                return True, tool, ""
        except Exception:
            continue
    return False, None, "未发现可用 SVG→PDF 转换器（cairosvg/rsvg-convert/inkscape）"


def cmd_export(a):
    svg = os.path.join(a.out, "figure.svg")
    if not os.path.exists(svg):
        svg = current_svg_path(a.work, a.input) or ""
    if not svg or not os.path.exists(svg):
        print(json.dumps({"ok": False, "error": "无可导出 SVG"}, ensure_ascii=False))
        return 2
    txt, err = V.read_text_safe(svg)
    if err:
        print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
        return 2
    width, height = _svg_size(txt)
    dpi = getattr(a, "dpi", 300) or 300
    png = os.path.join(a.out, "figure.png")
    pdf = os.path.join(a.out, "figure.pdf")
    records = []

    ok, tool, note = _try_export_png(svg, png, width, height, dpi)
    if ok:
        w, h = _png_size(png)
        records.append({"path": "figure.png", "format": "png",
                        "width_px": w, "height_px": h, "dpi": dpi,
                        "color_space": "RGB", "font_check": "rasterized",
                        "tool": tool, "status": "exported", "note": note})
    else:
        records.append({"path": "figure.png", "format": "png", "status": "not_exported",
                        "tool": None, "note": note})

    ok, tool, note = _try_export_pdf(svg, pdf)
    if ok:
        records.append({"path": "figure.pdf", "format": "pdf",
                        "vector": True, "font_check": "embedded_or_outlined",
                        "tool": tool, "status": "exported", "note": note})
    else:
        records.append({"path": "figure.pdf", "format": "pdf", "status": "not_exported",
                        "tool": None, "note": note})

    V.save_json(os.path.join(a.work, "export_records.json"), records)
    # 写回 result.json
    result_path = os.path.join(a.out, "result.json")
    res, _ = V.read_json_safe(result_path)
    if isinstance(res, dict):
        res["export_files"] = records
        exported = [r for r in records if r.get("status") == "exported"]
        if not exported:
            res["degradations"] = res.get("degradations", [])
            res["degradations"].append({
                "item": "export",
                "reason": "运行环境缺少 SVG→PNG/PDF 转换器",
                "impact": "仅交付可编辑 SVG，无栅格/矢量导出件",
                "mitigation": "安装 cairosvg 或 rsvg-convert 后重跑 export"})
        V.save_json(result_path, res)
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- 收尾与校验

def _compute_status(res, a):
    out_svg = os.path.join(a.out, "figure.svg")
    has_svg = os.path.exists(out_svg)
    hist = res.get("version_history") or []
    if not has_svg and not res.get("editable_source_files"):
        return "insufficient_evidence"
    if has_svg and len(hist) >= 2:
        return "complete"
    return "partial"


def cmd_finalize(a):
    result_path = os.path.join(a.out, "result.json")
    res, err = V.read_json_safe(result_path)
    if not isinstance(res, dict):
        print(json.dumps({"ok": False, "error": "result.json 缺失或不可解析: %s" % err},
                         ensure_ascii=False))
        return 2
    res["status"] = _compute_status(res, a)
    res["version_history"] = V.history_summary(a.work)
    res["change_log"].append({"time": V.now_iso(), "action": "finalize",
                              "detail": "终版状态: %s" % res["status"]})
    V.save_json(result_path, res)
    print(json.dumps({"ok": True, "status": res["status"],
                      "current_version": res.get("current_version")},
                     ensure_ascii=False))
    return 0


def validate_result(res, output_dir):
    issues, warnings = [], []
    if not isinstance(res, dict):
        return ["result.json 顶层不是对象"], []
    if not res.get("case_id"):
        issues.append("缺少 case_id")
    if res.get("status") not in ALLOWED_STATUS:
        issues.append("非法 status: %r" % res.get("status"))
    for f in res.get("editable_source_files", []):
        p = os.path.join(output_dir, f.get("path", ""))
        if not os.path.exists(p):
            issues.append("editable_source_files 指向不存在: %s" % f.get("path"))
        elif f.get("path", "").lower().endswith(".svg"):
            txt, err = V.read_text_safe(p)
            if err:
                issues.append("无法读取 SVG: %s" % err)
            else:
                ok, e = EC.is_wellformed(txt)
                if not ok:
                    issues.append("SVG 非良构: %s" % e)
    for f in res.get("export_files", []):
        if f.get("status") != "exported":
            continue
        p = os.path.join(output_dir, f.get("path", ""))
        if not os.path.exists(p):
            issues.append("export_files 指向不存在: %s" % f.get("path"))
        elif f.get("format") == "png" and _png_size(p)[0] is None:
            issues.append("PNG 文件头非法: %s" % f.get("path"))
        elif f.get("format") == "pdf" and not _pdf_ok(p):
            issues.append("PDF 文件头非法: %s" % f.get("path"))
    if res.get("status") == "complete":
        em = res.get("evidence_map", [])
        for ev in em:
            if not ev.get("quote") or not ev.get("locator"):
                warnings.append("证据 %s 缺少 locator 或逐字 quote" % ev.get("id"))
    return issues, warnings


def cmd_validate(a):
    res, err = V.read_json_safe(a.result)
    if err:
        print(json.dumps({"ok": False, "errors": ["无法读取 result.json: %s" % err],
                          "warnings": []}, ensure_ascii=False))
        return 1
    issues, warnings = validate_result(res, a.output_dir)
    print(json.dumps({"ok": not issues, "errors": issues, "warnings": warnings},
                     ensure_ascii=False))
    return 0 if not issues else 1


def cmd_selftest(a):
    sys.path.insert(0, HERE)
    import selftest as ST
    return ST.run()


# ---------------------------------------------------------------- CLI

def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="figure-local-edit Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    i = sub.add_parser("inventory", parents=[common], help="列出元素清单")
    i.set_defaults(func=cmd_inventory)

    p = sub.add_parser("plan", parents=[common], help="校验编辑计划")
    p.add_argument("--plan", help="edit_plan.json 路径")
    p.set_defaults(func=cmd_plan)

    pt = sub.add_parser("patch", parents=[common], help="应用编辑计划并提交版本")
    pt.add_argument("--plan", help="edit_plan.json 路径（默认 /app/work/edit_plan.json）")
    pt.set_defaults(func=cmd_patch)

    d = sub.add_parser("diff", parents=[common], help="版本差异")
    d.add_argument("--v1", help="旧版本")
    d.add_argument("--v2", help="新版本")
    d.set_defaults(func=cmd_diff)

    r = sub.add_parser("rollback", parents=[common], help="检出历史版本")
    r.add_argument("--version", help="目标版本号，如 v001")
    r.set_defaults(func=cmd_rollback)

    x = sub.add_parser("export", parents=[common], help="导出 PNG/PDF")
    x.add_argument("--dpi", type=int, default=300)
    x.set_defaults(func=cmd_export)

    f = sub.add_parser("finalize", parents=[common], help="收尾并置 status")
    f.set_defaults(func=cmd_finalize)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json")
    v.add_argument("--result", default="/app/output/result.json")
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    st = sub.add_parser("selftest", parents=[common], help="自检")
    st.set_defaults(func=cmd_selftest)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "func", None):
        ap.print_help()
        return 0
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
