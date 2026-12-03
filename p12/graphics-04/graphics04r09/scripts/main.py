#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sci-text-proofreader 入口：图稿文字清点、勘误与中英双语排版管线。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并抽取 SVG/PDF 文字，写清点报告与 work_plan 草稿
  render    按 work_plan 对 SVG 应用勘误与双语排版
  export    把 SVG 导出为 PNG/PDF（优先 rsvg-convert，退化 inkscape）
  validate  校验 result.json 契约与产物可打开性
  merge     把 work_plan 改动折叠成 evidence_map/provenance 并收尾

只用 Python 标准库；外部渲染器经 subprocess 调用，失败如实记录不伪造。
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
FIGURE_EXTS = {".svg", ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".eps"}
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
HERE = os.path.dirname(os.path.abspath(__file__))


# --------------------------------------------------------------------------- #
# 基础 IO 工具
# --------------------------------------------------------------------------- #
def now_iso():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def read_text(path):
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
    return ""


def load_json(path):
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return None


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def log(msg):
    print(msg, flush=True)


# --------------------------------------------------------------------------- #
# 输入发现与契约
# --------------------------------------------------------------------------- #
def discover_inputs(input_dir):
    warnings = []
    case_path = task_path = None
    materials = []
    if not os.path.isdir(input_dir):
        return None, None, [], ["输入目录不存在: %s" % input_dir]
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
        for fn in files:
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
    case_obj = load_json(case_path) or {}
    case_id = (case_obj.get("case_id") or case_obj.get("id")
               or case_obj.get("caseId") or "unknown")
    contract = (case_obj.get("output_contract") or case_obj.get("outputs")
                or case_obj.get("contract") or {})
    if isinstance(contract, list):
        contract = {k: None for k in contract}
    task_text = read_text(task_path) if task_path else ""
    return {
        "case_id": case_id,
        "output_contract": contract if isinstance(contract, dict) else {},
        "task_text": task_text,
        "case_obj": case_obj,
        "case_keys": sorted(contract.keys()) if isinstance(contract, dict) else [],
    }


def echo_contract(contract):
    """原样回填 output_contract 全部键，不删未知键、不改名。"""
    if not isinstance(contract, dict):
        return {}
    return {str(k): v for k, v in contract.items()}


def make_skeleton(summary, started_at):
    res = echo_contract(summary.get("output_contract") or {})
    res.update({
        "case_id": summary.get("case_id") or "unknown",
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [
            {"time": started_at, "action": "scaffold",
             "detail": "写入 partial 骨架，待后续阶段增量填充"}
        ],
        "runtime": {"started_at": started_at,
                    "case_keys": summary.get("case_keys", [])},
    })
    return res


# --------------------------------------------------------------------------- #
# SVG 文字工具
# --------------------------------------------------------------------------- #
def q(tag):
    return "{%s}%s" % (SVG_NS, tag)


def register_svg_ns():
    ET.register_namespace("", SVG_NS)
    for prefix, uri in (
        ("xlink", "http://www.w3.org/1999/xlink"),
        ("inkscape", "http://www.inkscape.org/namespaces/inkscape"),
        ("sodipodi", "http://sodipodi.sourceforge.net/DTD/sodipodi-0.0.dtd"),
        ("rdf", "http://www.w3.org/1999/02/22-rdf-syntax-ns#"),
        ("cc", "http://creativecommons.org/ns#"),
        ("dc", "http://purl.org/dc/elements/1.1/"),
    ):
        ET.register_namespace(prefix, uri)


def parse_svg(path):
    register_svg_ns()
    return ET.parse(path)


def text_of(el):
    parts = []
    if el.text:
        parts.append(el.text)
    for child in el:
        parts.append(text_of(child))
        if child.tail:
            parts.append(child.tail)
    return "".join(parts).strip()


def set_text(el, new):
    # 标签级替换：flatten 子节点，保留 x/y/anchor 等几何属性。
    for child in list(el):
        el.remove(child)
    el.text = new
    el.tail = ""


def visible_text_elements(root):
    defs_text = set()
    for d in root.iter(q("defs")):
        for t in d.iter(q("text")):
            defs_text.add(id(t))
    return [el for el in root.iter(q("text")) if id(el) not in defs_text]


def assign_text_ids(root):
    out = []
    for i, el in enumerate(visible_text_elements(root)):
        eid = el.get("id") or "text-%d" % (i + 1)
        out.append((el, eid))
    return out


def has_cjk(s):
    return bool(CJK_RE.search(s or ""))


def bilingual_pair(text):
    """从既有混排文本中抽 zh/en 对，用于词表同源。"""
    cjk = re.findall(r"[\u4e00-\u9fff][\u4e00-\u9fff，、：；（）()\-·\s]*", text or "")
    latin = re.findall(r"[A-Za-z][A-Za-z0-9 .\-/()%°μ]*", text or "")
    if cjk and latin:
        zh = cjk[0].strip(" ，、：；（）() ")
        en = latin[0].strip()
        if zh and en and zh != en:
            return zh, en
    return None, None


def svg_inventory(svg_path):
    tree = parse_svg(svg_path)
    root = tree.getroot()
    items = []
    for el, eid in assign_text_ids(root):
        items.append({
            "id": eid,
            "x": el.get("x"),
            "y": el.get("y"),
            "font_family": el.get("font-family"),
            "font_size": el.get("font-size"),
            "anchor": el.get("text-anchor"),
            "fill": el.get("fill"),
            "text": text_of(el),
            "evidence_id": el.get("data-evidence-id"),
        })
    return items


# --------------------------------------------------------------------------- #
# PDF / 字体 / 渲染工具
# --------------------------------------------------------------------------- #
def extract_pdf_text(pdf_path):
    tool = shutil.which("pdftotext")
    if not tool:
        return None, "pdftotext 不可用"
    ok, msg = _run([tool, "-layout", pdf_path, "-"], timeout=90)
    if not ok:
        return None, "pdftotext 失败: " + msg
    return msg, "ok"


def cjk_font_status():
    fc = shutil.which("fc-list")
    if not fc:
        return "unknown"
    ok, msg = _run([fc, ":lang=zh"], timeout=30)
    if not ok:
        return "unknown"
    return "ok" if msg.strip() else "missing"


def _run(cmd, timeout=120):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, (r.stdout or "") + (r.stderr or "")
    except Exception as e:  # OSError/TimeoutExpired 等一律降级
        return False, str(e)


def png_size(path):
    try:
        with open(path, "rb") as f:
            head = f.read(24)
    except Exception:
        return None
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")


def file_magic(path):
    try:
        with open(path, "rb") as f:
            return f.read(8)
    except Exception:
        return b""


def try_png(svg, png):
    for tool in ("rsvg-convert", "inkscape"):
        p = shutil.which(tool)
        if not p:
            continue
        if tool == "rsvg-convert":
            ok, msg = _run([p, "-b", "white", "-d", "300", "-p", "300",
                            "-w", "1600", "-o", png, svg])
        else:
            ok, msg = _run([p, "--export-type=png",
                            "--export-filename=%s" % png,
                            "--export-width=1600",
                            "--export-background=white", svg])
        if ok and os.path.exists(png):
            size = png_size(png)
            if size:
                return size[0], size[1], tool, ""
            return None, None, tool, "生成成功但无法读取尺寸"
    return None, None, "", "无可用 SVG 渲染器(rsvg-convert/inkscape)"


def try_pdf(svg, pdf):
    for tool in ("rsvg-convert", "inkscape"):
        p = shutil.which(tool)
        if not p:
            continue
        if tool == "rsvg-convert":
            ok, msg = _run([p, "-f", "pdf", "-o", pdf, svg])
        else:
            ok, msg = _run([p, "--export-type=pdf",
                            "--export-filename=%s" % pdf, svg])
        if ok and os.path.exists(pdf):
            return tool, ""
    return "", "无可用 SVG 渲染器(rsvg-convert/inkscape)"


def export_svg(svg, outdir, workdir):
    base = os.path.splitext(os.path.basename(svg))[0] or "figure"
    font = cjk_font_status()
    records = []

    png_path = os.path.join(outdir, base + ".png")
    w, h, tool, note = try_png(svg, png_path)
    if w and h:
        records.append({"path": base + ".png", "format": "png", "status": "complete",
                        "width_px": w, "height_px": h, "dpi": 300,
                        "color_space": "RGB", "font_check": font, "tool": tool,
                        "note": note})
    else:
        records.append({"path": base + ".png", "format": "png", "status": "failed",
                        "reason": note, "font_check": font,
                        "note": "保留 SVG 源文件，未伪造 PNG"})

    pdf_path = os.path.join(outdir, base + ".pdf")
    tool2, note2 = try_pdf(svg, pdf_path)
    if tool2:
        records.append({"path": base + ".pdf", "format": "pdf", "status": "complete",
                        "font_check": "embedded", "tool": tool2, "note": note2})
    else:
        records.append({"path": base + ".pdf", "format": "pdf", "status": "failed",
                        "reason": note2, "font_check": "none",
                        "note": "保留 SVG 源文件，未伪造 PDF"})
    return records


# --------------------------------------------------------------------------- #
# 勘误/双语：规则抽取与计划草稿
# --------------------------------------------------------------------------- #
def seed_glossary(case_obj):
    g = {}
    raw = (case_obj.get("glossary") or case_obj.get("terms")
           or case_obj.get("bilingual") or case_obj.get("translation") or {})
    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, str) and v.strip():
                g[str(k).strip()] = v.strip()
    return g


def seed_corrections(case_obj):
    raw = (case_obj.get("corrections") or case_obj.get("fixes")
           or case_obj.get("text_fixes") or [])
    out = []
    if isinstance(raw, list):
        for i, item in enumerate(raw):
            if isinstance(item, str):
                out.append({
                    "id": "seed_%03d" % (i + 1), "element": "", "match": "",
                    "original": item, "replacement": "", "kind": "case_rule",
                    "reason": "来自 case.json 的待办勘误项", "basis": "case_rule",
                    "confirmed": False,
                })
            elif isinstance(item, dict):
                out.append({
                    "id": item.get("id") or "seed_%03d" % (i + 1),
                    "element": item.get("element") or item.get("target") or "",
                    "match": item.get("match") or item.get("find") or "",
                    "original": (item.get("original") or item.get("from")
                                 or item.get("find") or ""),
                    "replacement": (item.get("replacement") or item.get("to")
                                    or item.get("correct") or ""),
                    "kind": item.get("kind") or "case_rule",
                    "reason": item.get("reason") or "",
                    "basis": item.get("basis") or "case_rule",
                    "confirmed": bool(item.get("confirmed", True)),
                })
    return out


def apply_plan(svg_path, plan, out_path):
    tree = parse_svg(svg_path)
    root = tree.getroot()
    id_map = {}
    for el, eid in assign_text_ids(root):
        id_map[eid] = el  # 兼容无 id 图元按序号定位（text-N）
    applied, skipped, failed = [], [], []
    for corr in plan.get("corrections", []):
        eid = corr.get("element", "")
        el = id_map.get(eid)
        if el is None:
            failed.append({"id": corr.get("id"), "element": eid,
                           "reason": "元素不存在"})
            continue
        current = text_of(el)
        match = corr.get("match") or corr.get("original")
        if match and match not in current:
            skipped.append({"id": corr.get("id"), "element": eid,
                            "reason": "match 不在当前文本", "current": current})
            continue
        repl = corr.get("replacement", "")
        if not repl and corr.get("kind") not in ("delete", "remove"):
            skipped.append({"id": corr.get("id"), "element": eid,
                            "reason": "replacement 为空且非删除类改动，跳过以防误删"})
            continue
        set_text(el, repl)
        el.set("data-evidence-id", corr.get("id", ""))
        el.set("data-source-ref", corr.get("source_ref", "work_plan"))
        applied.append({"id": corr.get("id"), "element": eid,
                        "original": current, "replacement": repl})
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tree.write(out_path, encoding="utf-8", xml_declaration=True)
    return {"applied": applied, "skipped": skipped, "failed": failed,
            "svg": out_path}


# --------------------------------------------------------------------------- #
# 校验与合并
# --------------------------------------------------------------------------- #
def svg_parses(path):
    try:
        ET.parse(path)
        return True
    except Exception:
        return False


def validate_result(result_path, output_dir):
    errors, warnings = [], []
    res = load_json(result_path)
    if res is None:
        return ["result.json 无法解析"], []
    for k in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if k not in res:
            errors.append("缺少字段 %s" % k)
    if res.get("status") == "complete" and not res.get("primary_outputs"):
        errors.append("status=complete 但 primary_outputs 为空")
    for i, ev in enumerate(res.get("evidence_map", [])):
        if not ev.get("locator"):
            errors.append("evidence_map[%d] 缺 locator" % i)
        if not ev.get("quote"):
            errors.append("evidence_map[%d] 缺 quote" % i)
    for i, pv in enumerate(res.get("provenance", [])):
        if not pv.get("element"):
            errors.append("provenance[%d] 缺 element" % i)
        if not pv.get("evidence_id"):
            errors.append("provenance[%d] 缺 evidence_id" % i)
    for f in res.get("editable_source_files", []):
        p = os.path.join(output_dir, f.get("path", ""))
        if not os.path.exists(p):
            errors.append("可编辑源文件缺失: %s" % f.get("path"))
        elif str(f.get("path", "")).lower().endswith(".svg") and not svg_parses(p):
            errors.append("SVG 无法解析: %s" % f.get("path"))
    for f in res.get("export_files", []):
        p = os.path.join(output_dir, f.get("path", ""))
        if not os.path.exists(p):
            if f.get("status") == "failed":
                warnings.append("导出失败已如实记录: %s" % f.get("path"))
            else:
                errors.append("导出文件缺失: %s" % f.get("path"))
            continue
        magic = file_magic(p)
        fmt = str(f.get("format", "")).lower()
        if fmt == "png" and magic[:8] != b"\x89PNG\r\n\x1a\n":
            errors.append("PNG 魔数不符: %s" % f.get("path"))
        if fmt == "pdf" and not magic.startswith(b"%PDF"):
            errors.append("PDF 魔数不符: %s" % f.get("path"))
    return errors, warnings


def scan_artifacts(outdir):
    svgs, pngs, pdfs = [], [], []
    if not os.path.isdir(outdir):
        return svgs, pngs, pdfs
    for fn in sorted(os.listdir(outdir)):
        p = os.path.join(outdir, fn)
        if not os.path.isfile(p):
            continue
        low = fn.lower()
        if low.endswith(".svg"):
            svgs.append({"path": fn, "kind": "svg", "layers": True,
                         "editable_text": True, "note": ""})
        elif low.endswith(".png"):
            pngs.append(p)
        elif low.endswith(".pdf"):
            pdfs.append(p)
    return svgs, pngs, pdfs


def merge_result(result_path, plan_path, report_path, workdir, outdir):
    res = load_json(result_path)
    if res is None:
        return None
    plan = load_json(plan_path) or {}
    report = load_json(report_path) or {}
    evidence, prov = [], []
    corrections = plan.get("corrections", [])
    for i, corr in enumerate(corrections):
        eid = "ev_%03d" % (i + 1)
        status = "confirmed" if corr.get("confirmed") else "inferred"
        elem = corr.get("element", "")
        orig, repl = corr.get("original", ""), corr.get("replacement", "")
        evidence.append({
            "id": eid, "claim_kind": corr.get("kind", "text"),
            "claim": "图元 %s 文本 '%s' → '%s'" % (elem, orig, repl),
            "source_ref": corr.get("source_ref") or plan.get("source", ""),
            "locator": {"element": elem,
                        "svg": plan.get("source", "")},
            "quote": orig, "status": status,
            "basis": corr.get("basis", "case_rule"),
            "maps_to": [elem], "notes": corr.get("reason", ""),
        })
        prov.append({
            "element": elem, "kind": "text", "evidence_id": eid,
            "source_ref": corr.get("source_ref") or plan.get("source", ""),
            "mapping": "text '%s' -> '%s'" % (orig, repl),
            "version": "v1", "confirmed": bool(corr.get("confirmed")),
        })
    res["evidence_map"] = evidence
    res["provenance"] = prov

    sources = []
    for fig in report.get("figures", []):
        src = fig.get("source") or fig.get("path", "")
        sources.append({"ref": fig.get("path", ""), "path": src,
                        "locator": "text-inventory",
                        "used_for": "文字勘误与中英双语排版"})
    res["sources"] = sources
    res["uncertainty"] = list(plan.get("uncertainty", [])) + list(res.get("uncertainty", []))
    res["pending_human"] = list(plan.get("pending_human", [])) + list(res.get("pending_human", []))
    res["errors"] = list(res.get("errors", []))
    res["degradations"] = list(res.get("degradations", []))

    svgs, pngs, pdfs = scan_artifacts(outdir)
    res["editable_source_files"] = svgs
    res["primary_outputs"] = [{"path": s["path"], "kind": "svg"} for s in svgs]

    export_records = load_json(os.path.join(workdir, "export_records.json"))
    if export_records and export_records.get("records"):
        res["export_files"] = export_records["records"]
    else:
        res["export_files"] = []

    failed_exports = [f for f in res.get("export_files", [])
                      if f.get("status") == "failed"]
    if evidence and not plan.get("pending_human") and not failed_exports:
        res["status"] = "complete"
    else:
        res["status"] = "partial"
    res["change_log"].append({
        "time": now_iso(), "action": "merge",
        "detail": "折叠 evidence_map %d 条、provenance %d 条，产物清单已刷新"
                  % (len(evidence), len(prov)),
    })
    save_json(result_path, res)
    return res


# --------------------------------------------------------------------------- #
# 子命令
# --------------------------------------------------------------------------- #
def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _m, _w = discover_inputs(a.input)
    summary = scan_case(case_path, task_path)
    res = make_skeleton(summary, now_iso())
    if summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或缺少 case_id",
            "impact": "无案例标识，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(a.out, "result.json")
    save_json(out_path, res)
    log(json.dumps({"ok": True, "case_id": res["case_id"],
                    "out": out_path}, ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = discover_inputs(a.input)
    summary = scan_case(case_path, task_path)
    case_obj = summary["case_obj"]

    figures, report_materials = [], []
    for m in materials:
        low = m.lower()
        ext = os.path.splitext(low)[1]
        item = {"path": m, "rel": os.path.relpath(m, a.input) if os.path.isabs(m) else m,
                "bytes": os.path.getsize(m) if os.path.exists(m) else 0}
        if ext == ".svg":
            try:
                items = svg_inventory(m)
                item["text_items"] = items
                figures.append({"path": os.path.basename(m), "source": m,
                                "kind": "svg", "text_items": items,
                                "cjk_font_available": cjk_font_status()})
            except Exception as e:
                item["error"] = str(e)
                warnings.append("SVG 解析失败 %s: %s" % (m, e))
        elif ext == ".pdf":
            text, note = extract_pdf_text(m)
            item["pdf"] = {"text": text, "note": note}
            if not text:
                item["pdf"]["no_text_layer"] = True
                warnings.append("PDF 无文本层或提取失败: %s" % m)
        report_materials.append(item)

    # 词表：case.json 显式词典 + 图中既有混排对（同源）
    glossary = seed_glossary(case_obj)
    for fig in figures:
        for it in fig.get("text_items", []):
            zh, en = bilingual_pair(it.get("text", ""))
            if zh and zh not in glossary:
                glossary[zh] = en

    source = figures[0]["source"] if figures else ""
    plan = {
        "case_id": summary["case_id"],
        "source": source,
        "figures": [{"path": f["path"], "kind": f["kind"],
                     "cjk_font_available": f.get("cjk_font_available")}
                    for f in figures],
        "corrections": seed_corrections(case_obj),
        "glossary": glossary,
        "uncertainty": [],
        "pending_human": [],
    }
    if not figures:
        plan["uncertainty"].append({
            "item": "figure", "reason": "未发现 SVG/PDF 图稿",
            "impact": "无法进行文字级勘误", "mitigation": "补足图稿后重跑 extract",
        })

    report = {"case": {"case_id": summary["case_id"],
                       "case_keys": summary["case_keys"]},
              "materials": report_materials, "figures": figures,
              "warnings": warnings}
    save_json(os.path.join(a.work, "extraction_report.json"), report)
    save_json(os.path.join(a.work, "work_plan.json"), plan)

    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        save_json(result_path, make_skeleton(summary, now_iso()))
    log(json.dumps({"ok": True, "materials": len(materials),
                    "figures": len(figures),
                    "text_items": sum(len(f.get("text_items", [])) for f in figures),
                    "glossary": len(glossary),
                    "report": os.path.join(a.work, "extraction_report.json"),
                    "plan": os.path.join(a.work, "work_plan.json")},
                   ensure_ascii=False))
    return 0


def cmd_render(a):
    plan = load_json(a.plan)
    if not plan:
        log(json.dumps({"ok": False, "error": "plan 缺失或不可解析: %s" % a.plan},
                       ensure_ascii=False))
        return 2
    src = plan.get("source")
    if not src or not os.path.exists(src):
        figs = plan.get("figures", [])
        src = figs[0].get("source") if figs and figs[0].get("source") else ""
    if not src or not os.path.exists(src):
        log(json.dumps({"ok": False, "error": "plan.source 指向的 SVG 不存在: %s" % src},
                       ensure_ascii=False))
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.svg)), exist_ok=True)
    result = apply_plan(src, plan, a.svg)
    log(json.dumps({"ok": True, "out": a.svg, "applied": len(result["applied"]),
                    "skipped": len(result["skipped"]),
                    "failed": len(result["failed"])}, ensure_ascii=False))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        log(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                       ensure_ascii=False))
        return 2
    records = export_svg(a.svg, a.out, a.work)
    save_json(os.path.join(a.work, "export_records.json"),
              {"svg": a.svg, "records": records, "time": now_iso()})
    log(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    errors, warnings = validate_result(a.result, a.output_dir)
    log(json.dumps({"ok": not errors, "errors": errors,
                    "warnings": warnings}, ensure_ascii=False))
    return 0 if not errors else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        log(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    report_path = os.path.join(a.work, "extraction_report.json")
    res = merge_result(a.result, a.plan, report_path, a.work, a.out)
    if res is None:
        return 2
    log(json.dumps({"ok": True, "status": res.get("status"),
                    "evidence": len(res.get("evidence_map", [])),
                    "provenance": len(res.get("provenance", []))}, ensure_ascii=False))
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="科研图稿文字修正与双语排版管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取文字")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", parents=[common], help="work_plan.json -> SVG")
    r.add_argument("--plan", required=True)
    r.add_argument("--svg", required=True, help="输出 SVG 路径")
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并 evidence_map/provenance")
    m.add_argument("--result", required=True)
    m.add_argument("--plan", default="")
    m.set_defaults(func=cmd_merge)
    return ap


def run(argv):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "func", None):
        ap.print_help()
        return 0
    return a.func(a)


def main(argv=None):
    sys.exit(run(sys.argv[1:] if argv is None else argv))


if __name__ == "__main__":
    main()
