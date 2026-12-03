#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""academic-slides-lite 单文件编排器（纯标准库）。

一个文件承载全部确定性逻辑：输入发现 / 契约回填 / 证据逐字定位 / pptx 结构检查 /
导出魔数检查 / 状态推导；语义判断由 Agent 按 SKILL.md 完成。任何阶段异常都保留
已落盘部分结果，重复运行幂等。

阶段：init / extract / plan / evidence / validate / finalize / quote / all。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from xml.etree import ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

MAX_FILE_BYTES = 2 * 1024 * 1024          # 单文件上限：跳过超限并记录
DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"

# 规范三契约字段骨架；若 case.json 自带 output_contract，以其键为准并补这些字段。
CANONICAL = {
    "presentation": {
        "pptx_path": None, "pdf_path": None, "png_paths": [],
        "slide_count": None, "page_plan": [],
    },
    "evidence_map": {"schema": "evidence-map/v2", "pages": []},
    "render_record": {
        "source_files": [], "template_file": None, "layouts_used": [],
        "fonts": [], "exports": [], "integrity": None, "media": [],
        "checks": [],
    },
}

MATERIAL_EXT = {
    ".pdf": "pdf", ".pptx": "template", ".potx": "template", ".pot": "template",
    ".docx": "document", ".png": "image", ".jpg": "image", ".jpeg": "image",
    ".svg": "image", ".tiff": "image", ".tif": "image", ".md": "text",
    ".txt": "text", ".csv": "data", ".json": "data",
}


# --------------------------------------------------------------------------- #
# 稳健 IO
# --------------------------------------------------------------------------- #
def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z"


def read_text(path):
    """返回 (text, err)。utf-8-sig 优先，latin-1 兜底；超限/缺失返回 None。"""
    if not path or not os.path.isfile(path):
        return None, "missing"
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return None, str(e)
    if size > MAX_FILE_BYTES:
        return None, "too_large(%d)" % size
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        return None, str(e)
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return data.decode(enc), None
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", "replace"), "fallback_latin1"


def read_json(path):
    """返回 (obj_or_None, err)。坏 JSON 不崩溃。"""
    text, err = read_text(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except Exception as e:  # noqa: BLE001
        return None, "bad_json:%s" % e


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def sha256(path):
    if not path or not os.path.isfile(path):
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def deepcopy_json(obj):
    return json.loads(json.dumps(obj))


# --------------------------------------------------------------------------- #
# 输入发现
# --------------------------------------------------------------------------- #
def discover_input(input_dir):
    inv = {"case_json": None, "task_md": None, "materials": [], "template": None}
    if not os.path.isdir(input_dir):
        return inv
    for root, _dirs, files in os.walk(input_dir):
        if os.path.abspath(root).startswith(os.path.abspath(
                os.path.join(input_dir, "work"))):
            continue
        for f in files:
            p = os.path.join(root, f)
            rel = os.path.relpath(p, input_dir)
            low = f.lower()
            if low == "case.json":
                inv["case_json"] = p
                continue
            if low == "task.md":
                inv["task_md"] = p
                continue
            ext = os.path.splitext(low)[1]
            if ext not in MATERIAL_EXT:
                continue
            try:
                size = os.path.getsize(p)
            except OSError:
                size = None
            item = {"rel": rel, "path": p, "kind": MATERIAL_EXT[ext],
                    "size_bytes": size}
            inv["materials"].append(item)
            if MATERIAL_EXT[ext] == "template" and (
                    inv["template"] is None or "template" in low or ".pot" in low):
                inv["template"] = p
    inv["materials"].sort(key=lambda m: m["rel"])
    return inv


def extract_case_id(inv):
    if inv.get("case_json"):
        obj, _ = read_json(inv["case_json"])
        if isinstance(obj, dict):
            for k in ("case_id", "id", "armiId"):
                if obj.get(k):
                    return str(obj[k])
    if inv.get("task_md"):
        text, _ = read_text(inv["task_md"])
        if text:
            m = re.search(r"challenge[_ -]?id[:：]\s*[`\"']?([A-Za-z0-9._-]+)", text)
            if m:
                return m.group(1)
    return "unknown_case"


# --------------------------------------------------------------------------- #
# 证据逐字定位
# --------------------------------------------------------------------------- #
def normalize_ws(s):
    return re.sub(r"\s+", " ", s or "").strip()


def _needle_regex(needle):
    parts = re.split(r"(\s+)", normalize_ws(needle))
    pat = "".join(r"\s+" if p.strip() == "" else re.escape(p) for p in parts)
    return re.compile(pat, re.IGNORECASE)


def _tokens(s):
    return set(re.findall(r"[A-Za-z0-9_\u4e00-\u9fff]+", s.lower()))


def _line_span(text, start, end):
    line_start = text.count("\n", 0, start) + 1
    line_end = text.count("\n", 0, end) + 1
    return line_start, line_end


def _page(text, start):
    return text.count("\f", 0, start) + 1


def locate_quote(text, needle):
    """定位 claim 在材料原文中的逐字片段。

    返回 dict（locator/quote/verbatim/confidence/matcher/score），未命中返回 None。
    精确匹配容忍换行与多余空白；精确失败后退到句级词元重叠（阈值 0.5）。
    """
    if not text or not needle or not normalize_ws(needle):
        return None
    pat = _needle_regex(needle)
    m = pat.search(text)
    if m:
        s, e = m.start(), m.end()
        ls, le = _line_span(text, s, e)
        return {
            "locator": {"source": None, "page": _page(text, s),
                        "line_start": ls, "line_end": le},
            "quote": text[s:e], "verbatim": True, "confidence": "exact",
            "matcher": "flexible_whitespace", "score": 1.0,
        }
    nt = _tokens(needle)
    best, best_span = 0.0, None
    for sm in re.finditer(r"[^.!?\n]+[.!?]?", text):
        seg = sm.group().strip()
        if not seg:
            continue
        sc = len(_tokens(seg) & nt) / max(1, len(nt))
        if sc > best:
            best, best_span = sc, (sm.start(), sm.end())
    if best_span and best >= 0.5:
        s, e = best_span
        ls, le = _line_span(text, s, e)
        return {
            "locator": {"source": None, "page": _page(text, s),
                        "line_start": ls, "line_end": le},
            "quote": text[s:e].strip(), "verbatim": True, "confidence": "fuzzy",
            "matcher": "sentence_overlap", "score": round(best, 3),
        }
    return None


def resolve_source(source, work_dir, input_dir):
    if not source:
        return None
    if os.path.isabs(source) and os.path.isfile(source):
        return source
    for base in (work_dir, input_dir):
        cand = os.path.join(base, source)
        if os.path.isfile(cand):
            return cand
    return None


# --------------------------------------------------------------------------- #
# pptx 结构检查（证明母版/版式继承关系可查）
# --------------------------------------------------------------------------- #
def _rels(z, rels_file):
    try:
        root = ET.fromstring(z.read(rels_file).decode("utf-8", "replace"))
    except (KeyError, ET.ParseError):
        return {}
    out = {}
    for rel in root:
        typ = rel.get("Type", "")
        tgt = rel.get("Target", "")
        if typ and tgt:
            out[typ] = tgt
    return out


def _resolve(base_dir, target):
    if target.startswith("/"):
        return target.lstrip("/")
    parts = base_dir.split("/") + target.split("/")
    out = []
    for p in parts:
        if p in ("", "."):
            continue
        if p == "..":
            if out:
                out.pop()
        else:
            out.append(p)
    return "/".join(out)


def _layout_name(z, layout_target):
    try:
        xml = z.read(layout_target).decode("utf-8", "replace")
    except KeyError:
        return None
    m = re.search(r'<p:cSld[^>]*\bname="([^"]+)"', xml)
    return m.group(1) if m else None


def inspect_pptx(path):
    """读取 pptx 的 zip 结构，返回 slide 数、母版/版式、每页版式继承、备注、媒体。"""
    out = {"zip_ok": False, "slide_count": 0, "masters": [], "layouts": [],
           "notes_slides": [], "media": [], "slide_layout_map": {}, "error": None}
    if not path or not os.path.isfile(path):
        out["error"] = "missing"
        return out
    try:
        z = zipfile.ZipFile(path)
    except Exception as e:  # noqa: BLE001
        out["error"] = "not_a_zip:%s" % e
        return out
    names = set(z.namelist())
    slides = sorted(
        [n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)],
        key=lambda n: int(re.search(r"slide(\d+)\.xml", n).group(1)))
    masters, layouts, notes = set(), set(), []
    slide_layout_map = {}
    for n in slides:
        num = int(re.search(r"slide(\d+)\.xml", n).group(1))
        rels = _rels(z, "ppt/slides/_rels/slide%d.xml.rels" % num)
        layout_target = master_target = None
        for typ, tgt in rels.items():
            if typ.endswith("/slideLayout"):
                layout_target = _resolve("ppt/slides", tgt)
        if layout_target:
            layouts.add(layout_target)
            lname = _layout_name(z, layout_target)
            leaf = layout_target.rsplit("/", 1)[1]
            ldir = layout_target.rsplit("/", 1)[0]
            lrels = _rels(z, "%s/_rels/%s.rels" % (ldir, leaf))
            for typ, tgt in lrels.items():
                if typ.endswith("/slideMaster"):
                    master_target = _resolve(ldir, tgt)
            if master_target:
                masters.add(master_target)
            slide_layout_map[str(num)] = {
                "layout": layout_target, "layout_name": lname,
                "master": master_target}
        if "ppt/notesSlides/notesSlide%d.xml" % num in names:
            notes.append(num)
    media = sorted([n for n in names if n.startswith("ppt/media/")])
    out.update({"zip_ok": True, "slide_count": len(slides),
                "masters": sorted(masters), "layouts": sorted(layouts),
                "notes_slides": notes, "media": media,
                "slide_layout_map": slide_layout_map, "error": None})
    return out


def overflow_heuristic(pptx_path):
    """文本框溢出粗筛：静态启发式，不代替渲染核对。"""
    hits = []
    if not pptx_path or not os.path.isfile(pptx_path):
        return {"name": "overflow_heuristic", "auto": True, "result": "error",
                "detail": "pptx 缺失，无法启发式检查", "hits": []}
    try:
        with zipfile.ZipFile(pptx_path) as z:
            for name in z.namelist():
                m = re.match(r"ppt/slides/slide(\d+)\.xml$", name)
                if not m:
                    continue
                xml = z.read(name).decode("utf-8", "replace")
                for frame in re.findall(r"<a:txBody>.*?</a:txBody>", xml, re.S):
                    text = "".join(re.findall(r"<a:t>(.*?)</a:t>", frame, re.S))
                    sizes = [int(s) for s in re.findall(r'sz="(\d+)"', frame)]
                    min_pt = (min(sizes) / 100.0) if sizes else None
                    chars = len(text)
                    if chars > 400 or (min_pt is not None and min_pt < 9 and chars > 60):
                        hits.append({"slide": int(m.group(1)), "chars": chars,
                                     "min_font_pt": min_pt,
                                     "sample": text[:60]})
    except Exception as e:  # noqa: BLE001
        return {"name": "overflow_heuristic", "auto": True, "result": "error",
                "detail": str(e), "hits": []}
    return {"name": "overflow_heuristic", "auto": True,
            "result": "warn" if hits else "pass",
            "detail": "字符数>400 或 字号<9pt 且 字符数>60 标记；静态估算，不代替渲染",
            "hits": hits}


def magic(path, kind):
    if not path or not os.path.isfile(path):
        return False
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return False
    if kind == "pdf":
        return head.startswith(b"%PDF-")
    if kind == "png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    return False


# --------------------------------------------------------------------------- #
# 结果合并与状态
# --------------------------------------------------------------------------- #
def merge_skeleton(result, contract):
    for key in contract:
        if key not in result:
            result[key] = None
    for key, skel in CANONICAL.items():
        cur = result.get(key)
        if cur is None:
            result[key] = deepcopy_json(skel)
        elif isinstance(cur, dict):
            for sub, default in skel.items():
                cur.setdefault(sub, deepcopy_json(default))


def add_unique(result, list_key, item):
    items = result.setdefault(list_key, [])
    if item not in items:
        items.append(item)
    return items


def log_change(result, phase, detail, status=None):
    items = result.setdefault("change_log", [])
    entry = {"at": now_iso(), "phase": phase, "detail": detail}
    if status:
        entry["status"] = status
    if items and items[-1].get("phase") == phase and items[-1].get("detail") == detail:
        return
    items.append(entry)


def touch_runtime(result, phase):
    rt = result.setdefault("runtime", {})
    rt.setdefault("started_at", now_iso())
    order = rt.setdefault("phase_order", [])
    if phase not in order:
        order.append(phase)


def derive_status(result):
    sources = result.get("sources") or []
    materials = [s for s in sources if s.get("kind") not in ("data", "markdown")]
    if not materials:
        return "insufficient_evidence"
    pres = result.get("presentation") or {}
    evm = result.get("evidence_map") or {}
    pptx = pres.get("pptx_path")
    pdf = pres.get("pdf_path")
    pages = evm.get("pages") or []
    if pptx and os.path.isfile(pptx) and pages and pdf and os.path.isfile(pdf):
        return "ok"
    return "partial"


# --------------------------------------------------------------------------- #
# 阶段实现
# --------------------------------------------------------------------------- #
def _load_result(output):
    obj, _ = read_json(os.path.join(output, "result.json"))
    return obj if isinstance(obj, dict) else {}


def _save_result(output, result):
    write_json(os.path.join(output, "result.json"), result)


def _mark_state(work, phase):
    st, _ = read_json(os.path.join(work, "state.json"))
    st = st if isinstance(st, dict) else {}
    st.setdefault("phases", {})[phase] = now_iso()
    write_json(os.path.join(work, "state.json"), st)


def phase_init(args):
    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.output, exist_ok=True)
    result = _load_result(args.output)
    inv = discover_input(args.input)
    case_id = extract_case_id(inv)

    result.setdefault("case_id", case_id)
    result.setdefault("status", "in_progress")
    touch_runtime(result, "init")

    contract = {}
    if inv.get("case_json"):
        case_obj, cerr = read_json(inv["case_json"])
        if isinstance(case_obj, dict) and isinstance(case_obj.get("output_contract"), dict):
            contract = case_obj["output_contract"]
        elif isinstance(case_obj, dict):
            pass  # 无 output_contract：用规范契约
        else:
            add_unique(result, "errors", {"code": "bad_case_json",
                                          "detail": "%s: %s" % (inv["case_json"], cerr or "无法解析")})
            add_unique(result, "degradations", {"code": "bad_case_json",
                                                "detail": "沿用规范契约继续处理"})
    if not contract:
        contract = deepcopy_json(CANONICAL)
    merge_skeleton(result, contract)

    sources = []
    if inv.get("case_json"):
        sources.append({"rel": "case.json", "path": inv["case_json"], "kind": "data"})
    if inv.get("task_md"):
        sources.append({"rel": "task.md", "path": inv["task_md"], "kind": "markdown"})
    sources += [{"rel": m["rel"], "path": m["path"], "kind": m["kind"],
                 "size_bytes": m["size_bytes"]} for m in inv["materials"]]
    result["sources"] = sources

    for k in ("uncertainty", "pending_human", "errors", "degradations",
              "change_log"):
        result.setdefault(k, [])

    if not [s for s in sources if s["kind"] not in ("data", "markdown")]:
        add_unique(result, "uncertainty",
                   {"code": "no_material", "detail": "未发现可读论文/材料文件"})
        result["status"] = "insufficient_evidence"

    rec = result["render_record"]
    for m in inv["materials"]:
        entry = {"rel": m["rel"], "path": m["path"], "kind": m["kind"],
                 "size_bytes": m["size_bytes"], "sha256": sha256(m["path"])}
        if entry not in rec.get("source_files", []):
            rec.setdefault("source_files", []).append(entry)
    rec["template_file"] = rec.get("template_file") or inv.get("template")

    write_json(os.path.join(args.work, "input_inventory.json"), inv)
    log_change(result, "init", "落盘 partial 结果骨架与输入清点")
    _mark_state(args.work, "init")
    result["status"] = derive_status(result)
    _save_result(args.output, result)
    return result


def phase_extract(args):
    result = _load_result(args.output)
    touch_runtime(result, "extract")
    extracted = os.path.join(args.work, "extracted")
    os.makedirs(extracted, exist_ok=True)
    index = []
    pdftotext = shutil.which("pdftotext")
    inv, _ = read_json(os.path.join(args.work, "input_inventory.json"))
    inv = inv if isinstance(inv, dict) else discover_input(args.input)
    for m in inv.get("materials", []):
        if m.get("kind") != "pdf":
            continue
        src, dst = m["path"], os.path.join(extracted,
                                           os.path.splitext(os.path.basename(m["rel"]))[0] + ".txt")
        if os.path.isfile(dst):
            index.append({"source": m["rel"], "txt": dst, "cached": True})
            continue
        if not pdftotext:
            add_unique(result, "degradations",
                       {"code": "no_pdftotext", "detail": "pdftotext 不可用，PDF 待 Agent 用 pdf-text-tool 提取"})
            index.append({"source": m["rel"], "txt": None, "cached": False})
            continue
        try:
            subprocess.run([pdftotext, "-layout", src, dst], check=True,
                           timeout=120, capture_output=True)
            index.append({"source": m["rel"], "txt": dst, "cached": False})
        except Exception as e:  # noqa: BLE001
            add_unique(result, "degradations",
                       {"code": "pdf_extract_failed", "detail": "%s: %s" % (m["rel"], e)})
            index.append({"source": m["rel"], "txt": None, "cached": False})
    # 纯文本材料直接缓存
    for m in inv.get("materials", []):
        if m.get("kind") in ("text", "data"):
            dst = os.path.join(extracted, os.path.basename(m["rel"]))
            text, err = read_text(m["path"])
            if err is None:
                try:
                    with open(dst, "w", encoding="utf-8") as f:
                        f.write(text)
                    index.append({"source": m["rel"], "txt": dst, "cached": False})
                except OSError as e:
                    add_unique(result, "degradations",
                               {"code": "text_copy_failed", "detail": str(e)})
    write_json(os.path.join(args.work, "extract_index.json"), index)
    log_change(result, "extract", "提取文本并缓存到 work/extracted")
    _mark_state(args.work, "extract")
    _save_result(args.output, result)
    return result


def phase_plan(args):
    result = _load_result(args.output)
    touch_runtime(result, "plan")
    plan_path = os.path.join(args.work, "page_plan.json")
    plan, _ = read_json(plan_path)
    if not isinstance(plan, list):
        plan = []
        write_json(plan_path, plan)
        add_unique(result, "uncertainty",
                   {"code": "no_page_plan", "detail": "page_plan.json 已建骨架，页级主张待 Agent 填写"})
    pres = result["presentation"]
    if not pres.get("page_plan") and plan:
        pres["page_plan"] = plan
    log_change(result, "plan", "确保 page_plan.json 骨架存在")
    _mark_state(args.work, "plan")
    _save_result(args.output, result)
    return result


def _verify_claim(claim, work_dir, input_dir):
    """对一条 claim 的每条 evidence 重新做逐字定位，返回 (status, notes)。"""
    statuses = set()
    for ev in claim.get("evidence") or []:
        loc = ev.get("locator") or {}
        src = resolve_source(loc.get("source"), work_dir, input_dir)
        text, _ = read_text(src)
        quote = ev.get("quote")
        if text is None:
            ev["confidence"] = "unverified"
            statuses.add("pending_human")
            continue
        hit = locate_quote(text, quote) if quote else None
        if hit and hit["confidence"] == "exact":
            ev["confidence"] = "exact"
            ev["score"] = 1.0
            statuses.add("verified")
        elif hit and hit["confidence"] == "fuzzy":
            ev["confidence"] = "fuzzy"
            ev["score"] = hit["score"]
            statuses.add("partial")
        else:
            ev["confidence"] = "unverified"
            statuses.add("pending_human")
    if "verified" in statuses:
        return "verified", None
    if "partial" in statuses:
        return "partial", "只有模糊匹配，需人工复核 quote"
    if "pending_human" in statuses:
        return "pending_human", "未定位到可核对片段，不编造 quote"
    return "pending_human", "无 evidence"


def phase_evidence(args):
    result = _load_result(args.output)
    touch_runtime(result, "evidence")
    em_path = os.path.join(args.work, "evidence_map.json")
    em, err = read_json(em_path)
    if not isinstance(em, dict) or not isinstance(em.get("pages"), list):
        add_unique(result, "uncertainty",
                   {"code": "no_evidence_map",
                    "detail": "work/evidence_map.json 未生成（err=%s），待 Agent 填写" % err})
        log_change(result, "evidence", "evidence_map.json 缺失，跳过合并")
        _mark_state(args.work, "evidence")
        _save_result(args.output, result)
        return result
    summary = {"pages": 0, "claims_total": 0, "verified": 0, "partial": 0,
               "source_conflict": 0, "pending_human": 0}
    for page in em["pages"]:
        summary["pages"] += 1
        for claim in page.get("claims") or []:
            summary["claims_total"] += 1
            status, notes = _verify_claim(claim, args.work, args.input)
            if notes:
                claim.setdefault("notes", notes)
            if status == "verified":
                summary["verified"] += 1
            elif status == "partial":
                summary["partial"] += 1
            else:
                summary["pending_human"] += 1
            claim["status"] = status
    em["schema"] = em.get("schema") or "evidence-map/v2"
    em.setdefault("pending_human", [])
    em["summary"] = summary
    result["evidence_map"] = em
    log_change(result, "evidence", "合并并逐字复核 evidence_map")
    _mark_state(args.work, "evidence")
    _save_result(args.output, result)
    return result


def phase_validate(args):
    result = _load_result(args.output)
    touch_runtime(result, "validate")
    pres = result["presentation"]
    rec = result["render_record"]

    pptx = args.pptx or pres.get("pptx_path")
    if pptx and os.path.isfile(pptx):
        pres["pptx_path"] = pptx
    insp = inspect_pptx(pres.get("pptx_path"))
    rec["integrity"] = insp
    if insp.get("slide_count"):
        pres["slide_count"] = insp["slide_count"]

    checks = [overflow_heuristic(pres.get("pptx_path"))]
    pdf = args.pdf or pres.get("pdf_path")
    if pdf:
        pres["pdf_path"] = pdf
    ok = magic(pres.get("pdf_path"), "pdf")
    checks.append({"name": "pdf_magic", "auto": True,
                   "result": "pass" if ok else "warn",
                   "detail": "PDF 魔数 %PDF- 检查", "path": pres.get("pdf_path")})
    if ok:
        rec.setdefault("exports", []).append(
            {"path": pres["pdf_path"], "format": "pdf", "ok": True})
    pngs = args.png or pres.get("png_paths") or []
    if pngs:
        pres["png_paths"] = pngs
    for p in pngs:
        mok = magic(p, "png")
        checks.append({"name": "png_magic", "auto": True,
                       "result": "pass" if mok else "warn",
                       "detail": "PNG 魔数检查", "path": p})
        if mok:
            rec.setdefault("exports", []).append(
                {"path": p, "format": "png", "ok": True})
    # 去重 exports
    seen, exports = set(), []
    for e in rec.get("exports", []):
        k = (e.get("path"), e.get("format"))
        if k not in seen:
            seen.add(k)
            exports.append(e)
    rec["exports"] = exports
    rec["checks"] = checks
    rec["media"] = rec.get("media") or insp.get("media") or []
    log_change(result, "validate", "pptx 结构与导出魔数检查")
    _mark_state(args.work, "validate")
    _save_result(args.output, result)
    return result


def phase_finalize(args):
    result = _load_result(args.output)
    touch_runtime(result, "finalize")
    result["status"] = derive_status(result)
    result.setdefault("runtime", {})["finished_at"] = now_iso()
    log_change(result, "finalize", "收口 status=%s" % result["status"])
    _mark_state(args.work, "finalize")
    _save_result(args.output, result)
    return result


def phase_quote(args):
    if not args.text_file or not args.needle:
        print("{}", file=sys.stderr)
        return None
    text, err = read_text(args.text_file)
    if err:
        print(json.dumps({"error": err}, ensure_ascii=False))
        return None
    hit = locate_quote(text, args.needle)
    if hit:
        hit["locator"]["source"] = args.text_file
    print(json.dumps(hit, ensure_ascii=False, indent=2))
    return hit


PHASES = {
    "init": phase_init, "extract": phase_extract, "plan": phase_plan,
    "evidence": phase_evidence, "validate": phase_validate,
    "finalize": phase_finalize,
}
ALL_PHASES = ["init", "extract", "plan", "evidence", "validate", "finalize"]


def build_argparser():
    p = argparse.ArgumentParser(
        description="academic-slides-lite 确定性编排器（纯标准库）")
    p.add_argument("--phase", default="all",
                   help="init/extract/plan/evidence/validate/finalize/quote/all")
    p.add_argument("--input", default=DEFAULT_INPUT)
    p.add_argument("--output", default=DEFAULT_OUTPUT)
    p.add_argument("--work", default=DEFAULT_WORK)
    p.add_argument("--pptx", default=None)
    p.add_argument("--pdf", default=None)
    p.add_argument("--png", nargs="*", default=None)
    p.add_argument("--text-file", default=None)
    p.add_argument("--needle", default=None)
    return p


def main(argv=None):
    args = build_argparser().parse_args(argv)
    if args.phase == "quote":
        return 0 if phase_quote(args) is not None else 1
    if args.phase == "all":
        seq = ALL_PHASES
    elif args.phase not in PHASES:
        print("unknown phase: %s" % args.phase, file=sys.stderr)
        return 2
    else:
        seq = [args.phase]
    exit_code = 0
    for phase in seq:
        try:
            PHASES[phase](args)
        except Exception as e:  # noqa: BLE001 —— 任何失败都尽力落盘
            result = _load_result(args.output)
            result.setdefault("errors", []).append(
                {"code": "phase_failed", "phase": phase, "detail": str(e)})
            touch_runtime(result, phase)
            result["status"] = derive_status(result)
            _save_result(args.output, result)
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
