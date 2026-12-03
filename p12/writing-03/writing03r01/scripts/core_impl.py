#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 保真改写 Skill 的共享实现（纯标准库）。

被 scripts/main.py 与 scripts/selftest.py 复用。本模块不生成科研内容，只做：
  - 输入发现与容错读取（BOM/坏编码/坏 JSON/空目录）
  - result.json 骨架落盘（先写 partial，再增量）
  - .docx 真实解析（编号 E0X + 黄色高亮 span → locator + 逐字 quote）
  - 证据溯源校验（[S:claim_id] ↔ material_index 的 locator + quote）
  - 一致性检查（E01—E08 齐备 / 数字保留 / 引文保留 / 核对表对齐）
  - 报告合并与最小夹具自检
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import shutil
import sys
import zipfile
import xml.etree.ElementTree as ET

# --------------------------------------------------------------------------
# 常量
# --------------------------------------------------------------------------
W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
S_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"

STATUS_VALUES = ("complete", "partial", "insufficient_evidence", "input_error", "failed")
DEFAULT_CONTRACT = ("deliverable", "evidence_map", "version_limits")

# 编号标记：E01—E99；公开案例可到 E09。
MARKER_RE = re.compile(r"\bE(?:0[1-9]|[1-9][0-9])\b")
# 数字（含小数/千分位），不匹配前后粘连的字母数字。
NUMBER_RE = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)+(?![\w.])|(?<![\w.])\d+(?![\w.])")
# 引文：方括号式 [1] [1,2] [3-5] 或 作者-年份式。
CITATION_RE = re.compile(
    r"\[[0-9]+(?:\s*[,，\-–]\s*[0-9]+)*\]"
    r"|\([A-Z][A-Za-z\-\u00C0-\u017F]+(?:\s+et\s+al\.?)?(?:,\s*\d{4})\)"
    r"|[A-Z][A-Za-z\-\u00C0-\u017F]+(?:\s+et\s+al\.?)?\s*\(?\d{4}\)?"
)
PENDING_MARK_RE = re.compile(r"\[(?:待确认|缺失|待复核|冲突待确认|无法解析|待核)\]")


# --------------------------------------------------------------------------
# 基础 IO（容错）
# --------------------------------------------------------------------------
def now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def read_text_utf8(path: str, max_bytes: int = 2 * 1024 * 1024) -> str:
    """按 utf-8-sig → utf-8 → gb18030 → latin-1 依次尝试，读失败返回空串。"""
    try:
        size = os.path.getsize(path)
    except OSError:
        return ""
    if size > max_bytes:
        return "[文件超过 2MB，跳过]"
    data = b""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return ""
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("latin-1", errors="replace")


def read_json_safe(path: str):
    """读 JSON；坏 JSON/坏编码返回 None，不抛异常。"""
    txt = read_text_utf8(path)
    if not txt:
        return None
    try:
        return json.loads(txt)
    except (json.JSONDecodeError, ValueError, TypeError):
        return None


def write_json_atomic(path: str, obj) -> bool:
    """先写临时文件再替换，避免中途异常留下半截文件。"""
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def _safe_name(s: str) -> str:
    s = (s or "case").strip()
    s = re.sub(r"[^0-9A-Za-z_\-]+", "_", s)
    return s[:64] or "case"


# --------------------------------------------------------------------------
# 输入发现
# --------------------------------------------------------------------------
def discover_inputs(input_dir: str) -> dict:
    """扫描输入目录，返回 case.json / task.md / docx / 其它材料的路径列表。"""
    out = {"case_json": None, "task_md": None, "docx": [], "others": [], "errors": []}
    if not input_dir or not os.path.isdir(input_dir):
        out["errors"].append("input dir missing: %s" % input_dir)
        return out
    try:
        names = sorted(os.listdir(input_dir))
    except OSError as e:
        out["errors"].append(str(e))
        return out
    for name in names:
        full = os.path.join(input_dir, name)
        if os.path.isdir(full):
            continue
        low = name.lower()
        if low == "case.json":
            out["case_json"] = full
        elif low in ("task.md", "task-instruction.txt", "task_instruction.txt"):
            out["task_md"] = full
        elif low.endswith(".docx"):
            out["docx"].append(full)
        else:
            out["others"].append(full)
    # 材料子目录
    for sub in ("materials", "material", "cases", "case"):
        subdir = os.path.join(input_dir, sub)
        if os.path.isdir(subdir):
            try:
                for name in sorted(os.listdir(subdir)):
                    full = os.path.join(subdir, name)
                    if os.path.isfile(full) and name.lower().endswith(".docx"):
                        if full not in out["docx"]:
                            out["docx"].append(full)
            except OSError as e:
                out["errors"].append(str(e))
    return out


def resolve_case_id(case_obj, task_text: str, input_dir: str) -> str:
    if isinstance(case_obj, dict):
        for key in ("id", "case_id", "caseId", "case"):
            v = case_obj.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
            if isinstance(v, (int, float)):
                return str(v)
    m = re.search(r"\b(C0[0-9])\b", task_text or "")
    if m:
        return m.group(1)
    for f in sorted(os.listdir(input_dir or ".")):
        m = re.match(r"(C0[0-9])", f)
        if m:
            return m.group(1)
    return _safe_name(os.path.basename(os.path.normpath(input_dir)))


# --------------------------------------------------------------------------
# Step 0：骨架落盘
# --------------------------------------------------------------------------
def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    """读输入并写 material_index.json / contract_meta.json / result.json 骨架。

    任何异常都尽量留下合法 result.json（status 诚实），不让进程崩溃。
    """
    out_dir = output_dir or "/app/output"
    work_dir = work_dir or "/app/work"
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    report = {"ok": False, "errors": [], "degradations": [], "files": {}}
    inputs = discover_inputs(input_dir)
    report["errors"].extend(inputs["errors"])

    case_obj = None
    task_text = ""
    if inputs["case_json"]:
        case_obj = read_json_safe(inputs["case_json"])
        if case_obj is None:
            report["errors"].append("case.json 不可解析")
    if inputs["task_md"]:
        task_text = read_text_utf8(inputs["task_md"])
    if not task_text and case_obj is None:
        report["degradations"].append("无 case.json 且无 task.md")
    if not task_text and isinstance(case_obj, dict):
        task_text = str(case_obj.get("content") or case_obj.get("task") or "")

    case_id = resolve_case_id(case_obj, task_text, input_dir)
    contract = (case_obj or {}).get("output_contract") if isinstance(case_obj, dict) else None
    if not isinstance(contract, dict) or not contract:
        contract = {k: None for k in DEFAULT_CONTRACT}

    status = "partial"
    if not inputs["case_json"] and not inputs["task_md"] and not inputs["docx"]:
        status = "insufficient_evidence"

    result = {
        "case_id": case_id,
        "status": status,
        "status_message": "骨架已落盘，等待逐段改写",
        "result": {
            "replacement_doc": os.path.join(out_dir, "replacement.md"),
            "passages": [],
        },
        "evidence": [],
        "sources": [],
        "uncertainties": [],
        "pending_human": [],
        "change_log": [
            {"ts": now_iso(), "step": "init", "note": "落盘 result.json 骨架（partial）"}
        ],
    }
    # output_contract 全字段原样回填：缺失值给 null/[]，不改名不删未知键。
    for key, val in contract.items():
        result.setdefault(key, val if val is not None else [])

    material_index = {
        "case_id": case_id,
        "inputs": {k: v for k, v in inputs.items() if k != "errors"},
        "targets": [],
        "claims": [],
        "citations": [],
        "conflicts": [],
        "gaps": [],
        "errors": inputs["errors"],
    }
    contract_meta = {"case_id": case_id, "output_contract": contract, "status": status}

    ok = True
    if not write_json_atomic(os.path.join(out_dir, "result.json"), result):
        ok = False
        report["errors"].append("写 result.json 失败")
    if not write_json_atomic(os.path.join(work_dir, "material_index.json"), material_index):
        ok = False
        report["errors"].append("写 material_index.json 失败")
    if not write_json_atomic(os.path.join(work_dir, "contract_meta.json"), contract_meta):
        ok = False
        report["errors"].append("写 contract_meta.json 失败")

    report["ok"] = ok
    report["case_id"] = case_id
    report["status"] = status
    report["files"] = {
        "result_json": os.path.join(out_dir, "result.json"),
        "material_index": os.path.join(work_dir, "material_index.json"),
        "contract_meta": os.path.join(work_dir, "contract_meta.json"),
    }
    return report


# --------------------------------------------------------------------------
# Step 1：.docx 解析
# --------------------------------------------------------------------------
def _q(tag: str) -> str:
    return W_NS + tag


_YELLOW_FILLS = ("ffff00", "ffff99", "ffff66", "fff200", "ff0", "ffffcc", "fde9d9")


def _run_highlighted(run) -> bool:
    rpr = run.find(_q("rPr"))
    if rpr is None:
        return False
    hl = rpr.find(_q("highlight"))
    if hl is not None:
        val = (hl.get(_q("val")) or "").strip().lower()
        if val in ("yellow", "1", "ffff00"):
            return True
    shd = rpr.find(_q("shd"))
    if shd is not None:
        fill = (shd.get(_q("fill")) or "").strip().lower()
        if fill in _YELLOW_FILLS:
            return True
    return False


def _collect_runs(elem, out):
    """按文档顺序收集 (text, is_highlighted) 片段，覆盖 run/hyperlink/sdt/ins 等嵌套。"""
    for child in elem:
        tag = child.tag
        if tag == _q("r"):
            text = "".join((t.text or "") for t in child.findall(_q("t")))
            out.append((text, _run_highlighted(child)))
        elif tag in (_q("tab"),):
            out.append(("\t", False))
        elif tag in (_q("br"), _q("cr")):
            out.append(("\n", False))
        elif tag in (_q("hyperlink"), _q("smartTag"), _q("ins"), _q("del"),
                     _q("moveFrom"), _q("moveTo"), _q("fldSimple"), _q("sdt"),
                     _q("sdtContent"), _q("altChunk"), _q("customXml")):
            _collect_runs(child, out)
        # pPr / rPr / bookmark / proofErr 等不递归，忽略。


def parse_docx(path: str) -> dict:
    """解析 .docx 正文：段落文本 + 黄色高亮 span + E0X 编号定位。"""
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            target = "word/document.xml"
            if target not in names:
                target = next((n for n in names if n.endswith("/document.xml")), target)
            xml = z.read(target)
    except (OSError, zipfile.BadZipFile, KeyError) as e:
        return {"ok": False, "error": "docx 解析失败: %s" % e, "paragraphs": [], "targets": []}

    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        return {"ok": False, "error": "document.xml 解析失败: %s" % e, "paragraphs": [], "targets": []}

    paragraphs = []
    markers = []  # {id, paragraph, char}
    body = root.find(_q("body"))
    children = list(body) if body is not None else []
    for pi, p in enumerate(children):
        if p.tag != _q("p"):
            continue
        chunks = []
        _collect_runs(p, chunks)
        text = ""
        spans = []
        for txt, hl in chunks:
            start = len(text)
            text += txt
            if hl and txt.strip():
                spans.append({"start": start, "end": len(text), "text": txt})
        paragraphs.append({"index": pi, "text": text, "highlights": spans})
        for m in MARKER_RE.finditer(text):
            markers.append({"id": m.group(0), "paragraph": pi, "char": m.start()})

    targets = _pair_targets(paragraphs, markers)
    return {
        "ok": True,
        "source": os.path.basename(path),
        "paragraph_count": len(paragraphs),
        "paragraphs": paragraphs,
        "markers": markers,
        "targets": targets,
    }


def _pair_targets(paragraphs: list, markers: list) -> list:
    """把 E0X 编号与黄色高亮 span 配对，产出 target 记录。

    规则：优先同段高亮；无高亮则取同段文本；仍无则取相邻段高亮/文本。
    若完全没有编号但有高亮，则按顺序命名 E01..E0N。
    """
    targets = []

    def _span_text(p_idx):
        if not (0 <= p_idx < len(paragraphs)):
            return ""
        spans = [s for s in paragraphs[p_idx]["highlights"] if s["text"].strip()]
        return "".join(s["text"] for s in spans) if spans else paragraphs[p_idx]["text"].strip()

    if markers:
        used = set()
        for m in markers:
            pid = m["paragraph"]
            text = _span_text(pid)
            if not text:
                for off in (1, -1, 2, -2):
                    np = pid + off
                    text = _span_text(np)
                    if text:
                        pid = np
                        break
            # 取该段高亮 span 作为精确定位
            spans = [s for s in paragraphs[pid]["highlights"] if s["text"].strip()] \
                if 0 <= pid < len(paragraphs) else []
            targets.append({
                "id": m["id"],
                "paragraph_index": pid,
                "marker_paragraph": m["paragraph"],
                "char_spans": spans,
                "original": text,
                "source": "",
            })
            used.add(m["id"])
        # 有高亮但没编号的段，补编号
        seen_ids = used
        hi = []
        for pi, p in enumerate(paragraphs):
            for s in p["highlights"]:
                if s["text"].strip():
                    hi.append((pi, s))
        n = 1
        for pi, s in hi:
            eid = "E%02d" % n
            if eid in seen_ids:
                n += 1
                continue
            targets.append({
                "id": eid,
                "paragraph_index": pi,
                "marker_paragraph": pi,
                "char_spans": [s],
                "original": s["text"],
                "source": "",
            })
            seen_ids.add(eid)
            n += 1
    else:
        # 无编号：按高亮顺序命名
        n = 1
        for pi, p in enumerate(paragraphs):
            for s in p["highlights"]:
                if s["text"].strip():
                    targets.append({
                        "id": "E%02d" % n,
                        "paragraph_index": pi,
                        "marker_paragraph": pi,
                        "char_spans": [s],
                        "original": s["text"],
                        "source": "",
                    })
                    n += 1
    # 去重 id（保留首个）
    dedup, seen = [], set()
    for t in targets:
        if t["id"] not in seen:
            dedup.append(t)
            seen.add(t["id"])
    return sorted(dedup, key=lambda t: t["id"])


def extract_all(input_dir: str, work_dir: str) -> dict:
    """解析全部 .docx，写回 material_index.json 的 targets/claims。"""
    work_dir = work_dir or "/app/work"
    os.makedirs(work_dir, exist_ok=True)
    inputs = discover_inputs(input_dir)
    idx_path = os.path.join(work_dir, "material_index.json")
    idx = read_json_safe(idx_path)
    if not isinstance(idx, dict):
        idx = {"case_id": "", "inputs": {}, "targets": [], "claims": [], "citations": [],
               "conflicts": [], "gaps": [], "errors": []}

    targets, claims, errors, gaps = [], [], [], []
    for path in inputs["docx"]:
        parsed = parse_docx(path)
        if not parsed.get("ok"):
            errors.append(parsed.get("error", "docx 解析失败"))
            gaps.append({"source": os.path.basename(path), "note": "docx 无法解析"})
            continue
        for t in parsed["targets"]:
            t["source"] = os.path.basename(path)
            targets.append(t)
            locator = {
                "source": os.path.basename(path),
                "paragraph": t.get("paragraph_index"),
                "char_spans": t.get("char_spans"),
            }
            claims.append({
                "claim_id": "%s-%s-raw" % (idx.get("case_id", "case"), t["id"]),
                "kind": "passage",
                "locator": locator,
                "quote": t["original"],
                "note": "编号段原文（保真改写的输入）",
            })
        if not parsed["targets"]:
            gaps.append({"source": os.path.basename(path), "note": "未定位到编号或高亮段落"})
    if not inputs["docx"]:
        gaps.append({"source": "", "note": "未发现 .docx 材料"})

    idx["inputs"] = {k: v for k, v in inputs.items() if k != "errors"}
    idx["targets"] = targets
    idx["claims"] = claims
    idx["errors"] = errors
    idx["gaps"] = gaps
    if not idx.get("case_id"):
        idx["case_id"] = _safe_name(os.path.basename(os.path.normpath(input_dir)))

    write_json_atomic(idx_path, idx)
    return {"ok": True, "docx_count": len(inputs["docx"]), "targets": len(targets),
            "claims": len(claims), "errors": errors, "gaps": gaps,
            "files": {"material_index": idx_path}}


# --------------------------------------------------------------------------
# Step 3：证据校验
# --------------------------------------------------------------------------
def _load_index(work_dir: str) -> dict:
    idx = read_json_safe(os.path.join(work_dir, "material_index.json"))
    return idx if isinstance(idx, dict) else {}


def _locator_present(locator) -> bool:
    return locator is not None and locator != "" and locator != {}


def validate_evidence(draft_path: str, index_path: str, work_dir: str, result_path: str = None) -> dict:
    """校验稿件中 [S:claim_id] 标记与证据库（material_index + result.json evidence）的 locator + quote。"""
    work_dir = work_dir or "/app/work"
    draft = read_text_utf8(draft_path) if draft_path else ""
    idx = read_json_safe(index_path) if index_path else {}
    if not isinstance(idx, dict):
        idx = {}
    claims = {}
    for c in idx.get("claims", []):
        if isinstance(c, dict) and c.get("claim_id"):
            claims[c["claim_id"]] = c
    # result.json 的细粒度 evidence 也纳入可回溯库
    if result_path:
        result = read_json_safe(result_path)
        if isinstance(result, dict):
            for e in result.get("evidence", []):
                if isinstance(e, dict) and e.get("claim_id"):
                    claims[e["claim_id"]] = e
            for p in result.get("result", {}).get("passages", []):
                if isinstance(p, dict):
                    for e in p.get("evidence", []):
                        if isinstance(e, dict) and e.get("claim_id"):
                            claims.setdefault(e["claim_id"], e)
    used = set(re.findall(r"\[S:([A-Za-z0-9_\-]+)\]", draft or ""))
    report = {
        "used_markers": sorted(used),
        "dangling": [],
        "missing_quote": [],
        "missing_locator": [],
        "ok": False,
    }
    for cid in sorted(used):
        claim = claims.get(cid)
        if claim is None:
            report["dangling"].append(cid)
            continue
        if not str(claim.get("quote", "")).strip():
            report["missing_quote"].append(cid)
        if not _locator_present(claim.get("locator")):
            report["missing_locator"].append(cid)
    report["ok"] = not (report["dangling"] or report["missing_quote"] or report["missing_locator"])
    rep_path = os.path.join(work_dir, "evidence_report.json")
    write_json_atomic(rep_path, report)
    report["files"] = {"report": rep_path}
    return report


def _tokens(text: str):
    return [m.group(0) for m in NUMBER_RE.finditer(text or "")]


def _cites(text: str):
    return [m.group(0) for m in CITATION_RE.finditer(text or "")]


def check_consistency(draft_path: str, index_path: str, work_dir: str, result_path: str = None) -> dict:
    """三查：八段齐备 / 数字保留 / 引文保留；并核对 result.json 契约。"""
    work_dir = work_dir or "/app/work"
    idx = read_json_safe(index_path) if index_path else {}
    if not isinstance(idx, dict):
        idx = {}
    result = read_json_safe(result_path) if result_path else None
    if not isinstance(result, dict):
        result = {}

    report = {"ok": False, "errors": [], "warnings": [], "checks": {}}

    # 1) result.json 契约
    if not result:
        report["errors"].append("result.json 不存在或不可解析")
    else:
        if not result.get("case_id"):
            report["errors"].append("缺 case_id")
        if result.get("status") not in STATUS_VALUES:
            report["errors"].append("status 取值非法")
        for k in ("result", "evidence", "uncertainties", "change_log"):
            if k not in result:
                report["errors"].append("缺固定字段 %s" % k)

    # 2) 段落齐备
    passages = result.get("result", {}).get("passages", []) if isinstance(result, dict) else []
    expected_ids = sorted({t.get("id") for t in idx.get("targets", []) if t.get("id")})
    got_ids = sorted({p.get("id") for p in passages if isinstance(p, dict) and p.get("id")})
    missing_ids = [e for e in expected_ids if e not in got_ids]
    if not expected_ids:
        report["warnings"].append("material_index 无 target，无法核对段落齐备")
    if missing_ids:
        report["errors"].append("缺段落: %s" % ", ".join(missing_ids))
    report["checks"]["passage_ids"] = {"expected": expected_ids, "got": got_ids, "missing": missing_ids}

    # 3) 数字保留 + 4) 引文保留（逐段）
    for p in passages:
        if not isinstance(p, dict):
            continue
        pid = p.get("id", "?")
        original = p.get("original") or ""
        revised = p.get("revised") or ""
        for num in _tokens(original):
            if num not in revised:
                report["warnings"].append(
                    "%s 原稿数字 %s 未在替换稿中出现（需在核对表说明删除理由或补回）" % (pid, num))
        for c in _cites(original):
            if c not in revised:
                report["errors"].append("%s 引文 %s 在替换稿中缺失（引文不得删除或移位）" % (pid, c))

    # 5) 稿件标记覆盖
    draft = read_text_utf8(draft_path) if draft_path else ""
    used = set(re.findall(r"\[S:([A-Za-z0-9_\-]+)\]", draft or ""))
    report["checks"]["source_markers"] = sorted(used)

    report["ok"] = not report["errors"]
    rep_path = os.path.join(work_dir, "check_report.json")
    write_json_atomic(rep_path, report)
    report["files"] = {"report": rep_path}
    return report


# --------------------------------------------------------------------------
# Step 4：合并
# --------------------------------------------------------------------------
def merge_reports(result_path: str, work_dir: str) -> dict:
    """把 evidence/check 报告合并回 result.json，回填 sources/uncertainties/version_limits。"""
    work_dir = work_dir or "/app/work"
    result = read_json_safe(result_path)
    if not isinstance(result, dict):
        result = {}
    ev = read_json_safe(os.path.join(work_dir, "evidence_report.json"))
    chk = read_json_safe(os.path.join(work_dir, "check_report.json"))
    idx = _load_index(work_dir)

    if isinstance(result, dict):
        result.setdefault("sources", [])
        result.setdefault("uncertainties", [])
        result.setdefault("pending_human", [])
        result.setdefault("version_limits", {"model": "unknown", "seed": "unknown", "timeout_s": 900,
                                             "max_requests": 64})

        # 证据/检查报告摘要并入 change_log
        notes = []
        if isinstance(ev, dict) and not ev.get("ok"):
            notes.append("evidence 校验未通过: %s" % json.dumps(ev, ensure_ascii=False)[:500])
        if isinstance(chk, dict) and not chk.get("ok"):
            notes.append("check 校验未通过: %s" % json.dumps(chk, ensure_ascii=False)[:500])
        if notes:
            result.setdefault("change_log", []).append(
                {"ts": now_iso(), "step": "merge", "note": "；".join(notes)})

        # 缺口/冲突/待核标记回填 uncertainties
        gaps = idx.get("gaps", []) if isinstance(idx, dict) else []
        if gaps:
            result.setdefault("uncertainties", [])
            for g in gaps:
                if isinstance(g, dict):
                    result["uncertainties"].append(
                        {"type": "gap", "source": g.get("source", ""), "note": g.get("note", "")})
        # 自动提升状态（仅当无硬错误、段落齐备、replacement.md 存在且 status 尚未失败）
        passages = result.get("result", {}).get("passages", []) if isinstance(result.get("result"), dict) else []
        replacement = result.get("result", {}).get("replacement_doc", "") if isinstance(result.get("result"), dict) else ""
        hard_fail = False
        if isinstance(chk, dict):
            hard_fail = bool(chk.get("errors"))
        if isinstance(ev, dict):
            hard_fail = hard_fail or bool(ev.get("dangling")) or bool(ev.get("missing_quote"))
        if not hard_fail and passages and os.path.isfile(replacement or ""):
            if result.get("status") not in ("failed", "input_error", "insufficient_evidence"):
                result["status"] = "complete"
                result["status_message"] = "逐段替换稿与核对表齐备，证据与一致性校验通过"
                result.setdefault("change_log", []).append(
                    {"ts": now_iso(), "step": "merge", "note": "状态提升为 complete"})

    write_json_atomic(result_path, result)
    return {"ok": True, "status": result.get("status") if isinstance(result, dict) else "failed",
            "files": {"result_json": result_path}}


# --------------------------------------------------------------------------
# 自检
# --------------------------------------------------------------------------
def _build_fixture_docx(path: str, targets: list) -> None:
    """构造最小合法 docx（含黄色高亮 + E0X 编号），用于自检。"""
    runs = []
    for pid, t in enumerate(targets, start=1):
        eid = "E%02d" % pid
        runs.append('<w:p><w:r><w:t>%s </w:t></w:r>'
                    '<w:r><w:rPr><w:highlight w:val="yellow"/></w:rPr><w:t>%s</w:t></w:r></w:p>'
                    % (eid, t.replace("&", "&amp;").replace("<", "&lt;")))
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body>%s</w:body></w:document>' % "".join(runs)
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/_rels/document.xml.rels",
                   '<?xml version="1.0" encoding="UTF-8"?><Relationships '
                   'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>')
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8"?><Types '
                   'xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" '
                   'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   '</Types>')


def selfcheck() -> dict:
    """最小夹具全流程自检：空目录 / 坏 JSON / 正常 docx。"""
    import tempfile
    base = tempfile.mkdtemp(prefix="fidelity_selftest_")
    checks = {}

    def _run(name, input_dir):
        out = os.path.join(base, name, "output")
        work = os.path.join(base, name, "work")
        os.makedirs(input_dir, exist_ok=True)
        rep = bootstrap_result(input_dir, out, work)
        result = read_json_safe(os.path.join(out, "result.json"))
        return rep, result

    # 1) 空目录
    empty = os.path.join(base, "empty")
    _, r1 = _run("empty", empty)
    checks["empty_dir"] = bool(r1 and r1.get("case_id") and r1.get("status") in STATUS_VALUES)

    # 2) 坏 JSON
    bad = os.path.join(base, "bad")
    os.makedirs(bad, exist_ok=True)
    with open(os.path.join(bad, "case.json"), "w", encoding="utf-8") as f:
        f.write("{not json")
    _, r2 = _run("bad", bad)
    checks["bad_json"] = bool(r2 and isinstance(r2, dict))

    # 3) 正常 docx + 全流程
    good = os.path.join(base, "good")
    os.makedirs(good, exist_ok=True)
    docx = os.path.join(good, "C01_fixed.docx")
    _build_fixture_docx(docx, ["风速 3 m/s 的检测方案", "作者 (2020) 报告了结果"])
    with open(os.path.join(good, "case.json"), "w", encoding="utf-8") as f:
        json.dump({"id": "C01", "output_contract": {"deliverable": None, "evidence_map": None}}, f)
    out, work = os.path.join(base, "good", "output"), os.path.join(base, "good", "work")
    bootstrap_result(good, out, work)
    ext = extract_all(good, work)
    idx = _load_index(work)
    checks["extract_targets"] = bool(ext.get("targets") >= 1 and idx.get("targets"))

    # 写替换稿 + result.passages 用于 check
    replacement = os.path.join(out, "replacement.md")
    passages = []
    for t in idx.get("targets", []):
        cid = "C01-%s-f1" % t["id"]
        passages.append({
            "id": t["id"],
            "original": t["original"],
            "revised": t["original"],  # 自检不做语义改写，仅校验结构
            "change_summary": "自检夹具：原文保留",
            "fidelity": {"preserved": True, "citations": _cites(t["original"]), "risks": []},
            "evidence": [{"claim_id": cid, "kind": "passage",
                          "locator": {"source": "C01_fixed.docx", "paragraph": t.get("paragraph_index")},
                          "quote": t["original"], "preserved": True, "note": ""}],
        })
        with open(replacement, "a", encoding="utf-8") as f:
            f.write("## %s\n原文: %s\n替换稿: %s [S:%s]\n\n" % (t["id"], t["original"], t["original"], cid))
    result = read_json_safe(os.path.join(out, "result.json"))
    result["result"]["passages"] = passages
    write_json_atomic(os.path.join(out, "result.json"), result)
    ev = validate_evidence(replacement, os.path.join(work, "material_index.json"), work,
                           result_path=os.path.join(out, "result.json"))
    chk = check_consistency(replacement, os.path.join(work, "material_index.json"), work,
                            result_path=os.path.join(out, "result.json"))
    merge_reports(os.path.join(out, "result.json"), work)
    final = read_json_safe(os.path.join(out, "result.json"))
    checks["evidence_ok"] = bool(ev.get("ok"))
    checks["check_ok"] = bool(chk.get("ok"))
    checks["merge_complete"] = bool(final and final.get("status") == "complete")

    shutil.rmtree(base, ignore_errors=True)
    ok = all(checks.values())
    return {"ok": ok, "checks": checks}
