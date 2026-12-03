#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 保真改写 Skill 的共享实现（纯 Python 标准库）。

本模块只做三件事，不做科研内容生成：
1. 输入发现与 .docx 解析：定位 E01—E08 编号段落与黄色高亮表达；
2. 保护点抽取：数值、单位、样本量、引文、论断强度词、否定/计划状态词；
3. 保真审计：逐段核对替换稿是否存在、是否锁定范围、是否保住数字与引文、
   是否出现论断升级（计划写成已完成、描述写成因果）。

结果骨架 / 审计报告合并 / 最小自检也在此实现，供 main.py 与 selftest.py 复用。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import tempfile
import unicodedata
import zipfile
from xml.etree import ElementTree as ET

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

# ---- 输出契约 ----------------------------------------------------------------
# 题面统一字段（common/output-requirements.md 与 task.md 二节）。
DEFAULT_CONTRACT = ["case_id", "result", "evidence", "status", "uncertainties"]
# 本 Skill 固定附加字段，用于可复核与改动留痕。
FIXED_FIELDS = [
    "sources",
    "uncertainty",
    "pending_human",
    "change_log",
    "deliverable",
    "fact_source_map",
    "version_limits",
]
STATUS_SET = ["complete", "partial", "insufficient_evidence", "input_error", "failed"]

# ---- 正则与词表（保真保护的判定依据）----------------------------------------
_CIT_BRACKET = re.compile(r"\[\s*\d+(?:\s*[-,，－–]\s*\d+)*\s*\]")
_CIT_PAREN = re.compile(r"\([^()\n]{0,120}?(?:19|20)\d{2}[a-z]?\)")
_PCT = re.compile(r"(?<![\dA-Za-z_.])(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*(%|‰)")
_N_EQ = re.compile(r"\b[nN]\s*=\s*(\d+(?:\.\d+)?)")
_NUM_UNIT = re.compile(
    r"(?<![\dA-Za-z_.])(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*"
    r"(%|‰|°C|℃|µm|μm|nm|mm|cm|km|m|kg|mg|µg|μg|g|ms|min|h|d|yr|a|s|"
    r"Hz|kHz|MHz|GHz|Pa|kPa|MPa|GPa|kW|MW|GW|W|kJ|MJ|J|mol|mmol|µmol|μmol|"
    r"mL|µL|μL|L|N|rpm|dB|m/s|cm/s|km/h|mg/L|µg/L|μg/L)(?![\dA-Za-z_])"
)
_PASSAGE_TOKEN = re.compile(r"(?P<id>E0[1-9]|E1[0-9])(?![－–—\-]\s*E\d)")


def _find_passage_id(text: str):
    """取段落中第一个编号标记；排除“E01—E08”“E01 至 E08”等范围写法。"""
    for m in _PASSAGE_TOKEN.finditer(text or ""):
        return m.group("id")
    return None

# 拔高/套话词：改写应删除，改写稿里“新增出现”是回归信号。
BOOST_WORDS = [
    "显著地", "极其", "至关重要", "重大突破", "突破性", "颠覆", "史无前例", "前所未有",
    "极大地", "显著提升", "有望", "值得注意的是", "需要指出的是", "值得一提的是",
    "众所周知", "不难发现", "不难看出", "毫无疑问", "总而言之", "综上所述",
    "groundbreaking", "revolutionary", "remarkably", "It is worth noting that",
]
# 强度限定词：保留（删除即改变论断力度，属保真风险）。
HEDGE_WORDS = [
    "可能", "或许", "初步", "建议", "有待", "尚未", "拟", "将", "计划", "待", "预计",
    "部分", "某些条件下", "目前", "至今", "may", "might", "could", "preliminary",
    "suggest", "propose", "to be", "pending", "hypothesized", "prospective",
]
# 已完成/因果升级词：原文没有而改写稿新增时，属“把方案写成已完成 / 描述写成因果”信号。
COMPLETED_WORDS = ["证实", "证明", "显示", "表明", "发现", "观察到", "确立", "揭示",
                   "证实了", "demonstrated", "showed", "found", "observed", "confirmed"]
CAUSAL_WORDS = ["导致", "因果", "引起", "造成", "促进", "决定", "caused", "led to", "drives"]

# ---- 小工具 ------------------------------------------------------------------
def now_ts() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _local(tag: str) -> str:
    return tag.split("}")[-1] if "}" in tag else tag


def read_text(path: str):
    """按 utf-8-sig / utf-8 / gb18030 顺序容错读取文本；失败返回 None。"""
    if not path or not os.path.isfile(path):
        return None
    data = None
    with open(path, "rb") as f:
        data = f.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def read_json_robust(path: str):
    """读取 JSON，容忍 BOM / 坏编码 / 坏 JSON。返回 (obj, error)。"""
    if not path or not os.path.isfile(path):
        return None, "missing_file"
    raw = read_text(path)
    if raw is None:
        return None, "unreadable"
    try:
        return json.loads(raw), None
    except (ValueError, TypeError) as e:
        return None, "bad_json: %s" % e


def write_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def sha256_file(path: str) -> str:
    if not os.path.isfile(path):
        return "unknown"
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _norm(text: str) -> str:
    return (text or "").replace("\r\n", "\n").replace("\r", "\n")


# ---- 输入发现 ----------------------------------------------------------------
def discover_input(input_dir: str) -> dict:
    """递归扫描 /input，识别 case.json、task.md、docx、其他说明文本。"""
    manifest = {
        "input_dir": input_dir,
        "case_json": None,
        "case_json_error": None,
        "task_md": None,
        "docx": [],
        "other": [],
        "case_id": None,
    }
    if not os.path.isdir(input_dir):
        return manifest
    for root, _dirs, files in os.walk(input_dir):
        for name in sorted(files):
            full = os.path.join(root, name)
            low = name.lower()
            if low == "case.json":
                obj, err = read_json_robust(full)
                manifest["case_json"] = full
                manifest["case_json_error"] = err
                if err is None and isinstance(obj, dict):
                    manifest["case_id"] = obj.get("id") or obj.get("case_id")
            elif low == "task.md":
                manifest["task_md"] = full
            elif low.endswith(".docx") and not name.startswith("~$"):
                manifest["docx"].append(full)
            elif low.endswith((".md", ".txt", ".json", ".yaml", ".yml")):
                manifest["other"].append(full)
    if not manifest["case_id"]:
        base = os.path.basename(os.path.normpath(input_dir)) or "unknown"
        manifest["case_id"] = base
    return manifest


# ---- .docx 解析 --------------------------------------------------------------
def _run_text(r) -> str:
    parts = []
    for el in r.iter():
        ln = _local(el.tag)
        if ln == "t":
            parts.append(el.text or "")
        elif ln in ("tab",):
            parts.append("\t")
        elif ln in ("br", "cr"):
            parts.append("\n")
    return "".join(parts)


def _run_highlight(r) -> bool:
    rpr = None
    for c in r:
        if _local(c.tag) == "rPr":
            rpr = c
            break
    if rpr is None:
        return False
    for c in rpr:
        ln = _local(c.tag)
        if ln == "highlight":
            v = c.get("{%s}val" % W_NS)
            if v and v.lower() in ("yellow", "ffff00"):
                return True
        if ln == "shd":
            fill = (c.get("{%s}fill" % W_NS) or "").lower()
            if fill in ("ffff00", "yellow"):
                return True
    return False


def _collect_highlight_spans(runs):
    spans, cur, offset = [], None, 0
    for r in runs:
        t = r["text"]
        if r["highlight"] and t.strip():
            if cur is None:
                cur = {"text": t, "start": offset}
            else:
                cur["text"] += t
        else:
            if cur is not None:
                cur["end"] = offset
                spans.append(cur)
                cur = None
        offset += len(t)
    if cur is not None:
        cur["end"] = offset
        spans.append(cur)
    return spans


def parse_docx(path: str) -> dict:
    """解析 .docx 正文为段落列表；失败返回 {error, paragraphs: []}。"""
    result = {"path": path, "paragraphs": [], "error": None}
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            doc_name = "word/document.xml"
            if doc_name not in names:
                cands = [n for n in names if n.endswith("document.xml")]
                if not cands:
                    result["error"] = "no document.xml in docx"
                    return result
                doc_name = cands[0]
            xml = z.read(doc_name)
    except (zipfile.BadZipFile, OSError) as e:
        result["error"] = "unzip_failed: %s" % e
        return result
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        result["error"] = "xml_parse_failed: %s" % e
        return result
    body = None
    for el in root.iter():
        if _local(el.tag) == "body":
            body = el
            break
    if body is None:
        result["error"] = "no body element"
        return result
    idx = 0
    for p in body:
        if _local(p.tag) != "p":
            continue
        runs = []
        for r in p.iter():
            if _local(r.tag) == "r":
                runs.append({"text": _run_text(r), "highlight": _run_highlight(r)})
        text = "".join(r["text"] for r in runs)
        result["paragraphs"].append({
            "index": idx,
            "text": text,
            "runs": runs,
            "highlight_spans": _collect_highlight_spans(runs),
        })
        idx += 1
    return result


def extract_passages(paragraphs) -> list:
    """从正文段落中识别 E01—E08 目标段，并附带只读上下文。"""
    targets = []
    para_ids = []
    for p in paragraphs:
        pid = _find_passage_id(p.get("text", ""))
        if pid:
            para_ids.append((p["index"], pid))
    order = [pid for _, pid in para_ids]
    seen = set()
    for p in paragraphs:
        pid = _find_passage_id(p.get("text", ""))
        if not pid or pid in seen:
            continue
        seen.add(pid)
        i = p["index"]
        before, after = [], []
        for q in paragraphs:
            if q["index"] == i:
                continue
            if not _find_passage_id(q.get("text", "")):
                if q["index"] < i:
                    before.append(q["text"])
                else:
                    after.append(q["text"])
        targets.append({
            "id": pid,
            "para_index": i,
            "text": p["text"],
            "highlight_spans": p.get("highlight_spans", []),
            "context_before": before[-2:],
            "context_after": after[:2],
            "protection_points": extract_protection_points(p["text"]),
            "order": order.index(pid) if pid in order else None,
        })
    targets.sort(key=lambda t: t["para_index"])
    return targets


# ---- 保护点抽取 --------------------------------------------------------------
def _pt(ptype, quote, start, end, **kw):
    d = {"type": ptype, "quote": quote, "char_start": start, "char_end": end}
    d.update(kw)
    return d


def extract_protection_points(text: str) -> list:
    """抽取需保真的关键片段（locator=char span + 逐字 quote）。"""
    text = _norm(text)
    pts, cit_spans = [], []

    for m in _CIT_BRACKET.finditer(text):
        cit_spans.append((m.start(), m.end()))
        pts.append(_pt("citation", m.group(0), m.start(), m.end()))
    for m in _CIT_PAREN.finditer(text):
        cit_spans.append((m.start(), m.end()))
        pts.append(_pt("citation", m.group(0), m.start(), m.end()))

    def inside(s, e):
        return any(s >= cs and e <= ce for cs, ce in cit_spans)

    for m in _PCT.finditer(text):
        if not inside(m.start(), m.end()):
            pts.append(_pt("percentage", m.group(1), m.start(), m.end(), unit=m.group(2)))
    for m in _N_EQ.finditer(text):
        if not inside(m.start(), m.end()):
            pts.append(_pt("sample_size", m.group(1), m.start(), m.end()))
    for m in _NUM_UNIT.finditer(text):
        if not inside(m.start(), m.end()):
            pts.append(_pt("number", m.group(1), m.start(), m.end(), unit=m.group(2)))

    for w in HEDGE_WORDS:
        for m in re.finditer(re.escape(w), text):
            pts.append(_pt("claim_strength", w, m.start(), m.end()))
    for w in BOOST_WORDS:
        for m in re.finditer(re.escape(w), text):
            pts.append(_pt("boost_filler", w, m.start(), m.end()))

    seen, out = set(), []
    for p in pts:
        key = (p["type"], p["quote"])
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


# ---- 改写稿解析 --------------------------------------------------------------
def _extract_field(block: str, label: str):
    m = re.search(r"^\s*[-*]\s*\*\*[^*]*" + re.escape(label) + r"[^*]*\*\*\s*[:：]\s*(.*)$",
                  block, flags=re.M)
    if not m:
        return None
    lines = [m.group(1)]
    rest = block[m.end():]
    for line in rest.splitlines():
        if re.match(r"^\s*[-*]\s*\*\*", line) or re.match(r"^##\s", line):
            break
        if line.strip() == "":
            continue
        lines.append(line.rstrip())
    return "\n".join(lines).strip()


def _extract_checklist(block: str) -> dict:
    items = {}
    m = re.search(r"保真核对", block)
    if not m:
        return items
    for line in block[m.end():].splitlines():
        mm = re.match(r"^\s*[-*]\s*\*\*([^*]+)\*\*\s*[:：]\s*(.*)$", line)
        if mm:
            items[mm.group(1).strip()] = mm.group(2).strip()
    return items


def parse_draft(path: str) -> dict:
    """解析 rewrite.md 的 E0X 区块，返回 {id: {original,replacement,summary,checklist,status}}。"""
    raw = read_text(path)
    if raw is None:
        return {}
    text = _norm(raw)
    parts = re.split(r"^##\s+([A-Za-z]?\d+)\s*$", text, flags=re.M)
    out = {}
    for i in range(1, len(parts), 2):
        pid = parts[i].upper()
        block = parts[i + 1] if i + 1 < len(parts) else ""
        rep = _extract_field(block, "改写后")
        if rep is None:
            rep = _extract_field(block, "替换稿")
        out[pid] = {
            "original": _extract_field(block, "原文"),
            "replacement": rep,
            "summary": _extract_field(block, "改写要点"),
            "checklist": _extract_checklist(block),
            "status": _extract_checklist(block).get("状态", ""),
        }
    return out


# ---- 保真审计 ----------------------------------------------------------------
def audit_fidelity(index: dict, draft_path: str) -> dict:
    """核对改写稿与材料索引：目标齐全、数字/引文/强度词、锁定范围。"""
    targets = index.get("targets", [])
    draft = parse_draft(draft_path)
    report = {"targets": [], "issues": [], "warnings": [], "pass": True}
    expected = [t["id"] for t in targets]

    for t in targets:
        pid = t["id"]
        d = draft.get(pid)
        entry = {"id": pid, "ok": True, "errors": [], "warnings": []}
        if d is None:
            entry["ok"] = False
            entry["errors"].append("missing_section")
            report["issues"].append("%s: 缺少目标段区块" % pid)
            report["pass"] = False
            report["targets"].append(entry)
            continue
        rep = d.get("replacement") or ""
        if not rep.strip():
            entry["ok"] = False
            entry["errors"].append("empty_replacement")
            report["issues"].append("%s: 替换稿为空" % pid)
            report["pass"] = False
        # 数字 / 样本量 / 引文逐字保留
        for pp in t.get("protection_points", []):
            q = pp.get("quote")
            if pp.get("type") in ("number", "percentage", "sample_size", "citation") and q:
                if q not in rep:
                    entry["ok"] = False
                    entry["errors"].append("missing_protection:%s:%s" % (pp["type"], q))
                    report["issues"].append(
                        "%s: 缺失保护点 %s=%s" % (pid, pp["type"], q))
        # 强度词保留
        for pp in t.get("protection_points", []):
            q = pp.get("quote")
            if pp.get("type") == "claim_strength" and q and q not in rep:
                entry["warnings"].append("hedge_removed:%s" % q)
                report["warnings"].append("%s: 强度限定词缺失 %s（可能改变论断力度）" % (pid, q))
        # 论断升级信号（原文无、改写新增）
        original = t.get("text", "")
        for w in COMPLETED_WORDS:
            if w in rep and w not in original:
                entry["warnings"].append("plan_to_completed_suspect:%s" % w)
                report["warnings"].append("%s: 疑似把计划/方案写成已完成（新增“%s”）" % (pid, w))
        for w in CAUSAL_WORDS:
            if w in rep and w not in original:
                entry["warnings"].append("causal_escalation_suspect:%s" % w)
                report["warnings"].append("%s: 疑似描述性关系升级为因果（新增“%s”）" % (pid, w))
        # 拔高词回归
        for w in BOOST_WORDS:
            if w in rep and w not in original:
                entry["warnings"].append("boost_added:%s" % w)
                report["warnings"].append("%s: 新增拔高词“%s”，可能削弱去 AI 味" % (pid, w))
        report["targets"].append(entry)

    extra = [k for k in draft if k not in expected]
    if extra:
        report["warnings"].append("extra_sections: %s" % ", ".join(extra))
    missing = [e for e in expected if e not in draft]
    if missing:
        report["issues"].append("missing_target_sections: %s" % ", ".join(missing))
        report["pass"] = False

    report["pass"] = report["pass"] and not report["issues"]
    return report


# ---- 骨架落盘 ----------------------------------------------------------------
def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    """Step 0：先落盘一版合法 partial 骨架 + 材料索引，绝不中途崩溃。"""
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    manifest = discover_input(input_dir)
    case_id = manifest["case_id"] or "unknown"

    contract = DEFAULT_CONTRACT[:]
    case_obj = None
    if manifest.get("case_json"):
        case_obj, err = read_json_robust(manifest["case_json"])
        if case_obj and isinstance(case_obj, dict) and case_obj.get("output_contract"):
            contract = list(case_obj["output_contract"])

    result = {"case_id": case_id, "status": "partial"}
    for key in contract:
        result.setdefault(key, None)
    for key in FIXED_FIELDS:
        result.setdefault(key, None if key in ("deliverable", "fact_source_map", "version_limits") else [])
    result["deliverable"] = "rewrite.md"
    result["version_limits"] = {
        "skill": "faithful-rewrite 2.0.0",
        "scope": "仅编辑编号段 E01—E08，未编号段落只读",
        "claim_strength": "不把计划/方案/示例写成已完成，不把描述性关系写成因果",
    }
    result["result"] = {"targets": []}
    result["change_log"] = [{"ts": now_ts(), "step": "init", "note": "落盘 partial 骨架"}]

    targets, materials, errors, gaps = [], [], [], []
    for path in manifest["docx"]:
        parsed = parse_docx(path)
        mrec = {"path": path, "sha256": sha256_file(path),
                "paragraph_count": len(parsed.get("paragraphs", [])), "error": parsed.get("error")}
        materials.append(mrec)
        if parsed.get("error"):
            errors.append("%s: %s" % (path, parsed["error"]))
            gaps.append({"material": path, "issue": "docx 解析失败", "detail": parsed["error"]})
            continue
        passages = extract_passages(parsed["paragraphs"])
        for p in passages:
            p["material"] = path
        targets.extend(passages)

    if manifest.get("case_json_error"):
        errors.append("case.json: %s" % manifest["case_json_error"])

    index = {
        "case_id": case_id,
        "generated_at": now_ts(),
        "manifest": {k: v for k, v in manifest.items() if k != "docx"},
        "materials": materials,
        "targets": targets,
        "conflicts": [],
        "gaps": gaps,
        "errors": errors,
    }
    write_json(os.path.join(work_dir, "material_index.json"), index)
    write_json(os.path.join(work_dir, "contract_meta.json"),
               {"case_id": case_id, "contract": contract, "fixed_fields": FIXED_FIELDS,
                "generated_at": now_ts()})

    result["result"]["targets"] = [{"id": t["id"], "status": "pending",
                                    "para_index": t.get("para_index")} for t in targets]
    result["sources"] = [{"path": m["path"], "sha256": m["sha256"]} for m in materials]
    result["evidence"] = [{"type": "targets_discovered", "count": len(targets)}]
    result["uncertainties"] = list(gaps)
    result["uncertainty"] = list(gaps)

    if not targets:
        if manifest["docx"] and materials and any(m.get("error") for m in materials):
            result["status"] = "insufficient_evidence"
        elif manifest.get("case_json_error"):
            result["status"] = "input_error"
        elif not manifest["docx"]:
            result["status"] = "insufficient_evidence"
        result["change_log"].append({"ts": now_ts(), "step": "init",
                                     "note": "无可用目标段，状态=%s" % result["status"]})
    else:
        result["change_log"].append({"ts": now_ts(), "step": "init",
                                     "note": "发现 %d 个目标段" % len(targets)})
    write_json(os.path.join(output_dir, "result.json"), result)
    return result


# ---- 合并审计报告 ------------------------------------------------------------
def merge_reports(result_path: str, work_dir: str) -> dict:
    """把 audit 报告合并回 result.json，诚实回填 status / uncertainties / pending_human。"""
    result, err = read_json_robust(result_path)
    if result is None or not isinstance(result, dict):
        return {"ok": False, "error": "result.json 不可读: %s" % err}
    report, rerr = read_json_robust(os.path.join(work_dir, "audit_report.json"))
    if report is None:
        return {"ok": False, "error": "audit_report.json 不可读: %s" % rerr}

    result.setdefault("uncertainties", [])
    result.setdefault("uncertainty", [])
    result.setdefault("pending_human", [])
    result.setdefault("change_log", [])

    issues = report.get("issues", [])
    warnings = report.get("warnings", [])
    result["uncertainties"] = [{"type": "audit_warning", "detail": w} for w in warnings]
    result["uncertainty"] = list(result["uncertainties"])
    result["pending_human"] = [
        {"item": w, "needs": "确认是否等义改写或需回退"}
        for w in (issues + warnings)
    ]

    deliverable = os.path.join(os.path.dirname(result_path), (result.get("deliverable") or "rewrite.md"))
    deliverable_ok = os.path.isfile(deliverable) and os.path.getsize(deliverable) > 0
    n_targets = len((result.get("result") or {}).get("targets", []))
    done = sum(1 for t in report.get("targets", []) if t.get("ok"))

    if report.get("pass") and deliverable_ok and n_targets > 0 and done == n_targets:
        result["status"] = "complete"
    else:
        result["status"] = "partial"
    result["change_log"].append({
        "ts": now_ts(), "step": "merge",
        "note": "audit pass=%s, targets done=%d/%d, deliverable_ok=%s, status=%s"
                % (report.get("pass"), done, n_targets, deliverable_ok, result["status"]),
    })
    result["sources"] = result.get("sources") or []
    write_json(result_path, result)
    return {"ok": True, "status": result["status"], "issues": len(issues),
            "warnings": len(warnings), "targets_done": "%d/%d" % (done, n_targets)}


# ---- 最小自检 ----------------------------------------------------------------
def _minimal_docx(dirpath: str) -> str:
    content_types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                     '<Default Extension="xml" ContentType="application/xml"/>'
                     '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                     '</Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '</Relationships>')
    paras = (
        '<w:p><w:r><w:t>引言（未编号，只读）：本研究评估 128 例样本。</w:t></w:r></w:p>'
        '<w:p><w:r><w:rPr><w:highlight w:val="yellow"/></w:rPr><w:t>值得注意的是，</w:t></w:r>'
        '<w:r><w:t>E01 该方案拟验证 3 项指标，灵敏度为 92.3%，尚待冻结验收。</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>E02 建议在 12 个月内完成基线，n = 64，可能受季节影响。</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>E03 与文献 [12] 的结论相关，但不能据此推断因果。</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>E04 结果表明温度每升高 1 ℃，降解率上升约 2.5%。</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>E05 该假设有待进一步验证，尚未形成结论。</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>E06 研究对象为 6 个处理组与 1 个对照。</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>E07 初步观察提示相关性，但不代表方向。</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>E08 结论仅适用于本研究条件，不外推。</w:t></w:r></w:p>'
    )
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           '<w:body>' + paras + '</w:body></w:document>')
    path = os.path.join(dirpath, "fixture.docx")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
    return path


def _minimal_draft(path: str, targets: list) -> None:
    lines = ["# 保真改写稿（自检夹具）", ""]
    for t in targets:
        pid = t["id"]
        original = t["text"]
        lines += ["## %s" % pid, "",
                  "- **原文（锁定，只读）**：%s" % original, "",
                  "- **改写后（可直接替换）**：%s" % original, "",
                  "- **改写要点**：保留全部事实与论断力度，仅压缩套话。", "",
                  "- **保真核对**：", "",
                  "  - **事实与数值**：全部保留", "",
                  "  - **引文与归属**：全部保留", "",
                  "  - **论断强度**：未升级", "",
                  "  - **范围/例外**：未外推", "",
                  "  - **状态**：complete", ""]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def selfcheck() -> dict:
    """最小夹具全流程自检；ok=True 表示通过。"""
    results = {"ok": True, "checks": []}
    tmp = tempfile.mkdtemp(prefix="faithful_rewrite_selftest_")
    try:
        # 1) 空输入目录 -> insufficient_evidence，不抛异常
        empty_in = os.path.join(tmp, "empty_in")
        os.makedirs(empty_in)
        r = bootstrap_result(empty_in, os.path.join(tmp, "o1"), os.path.join(tmp, "w1"))
        results["checks"].append({"name": "empty_input_status", "ok": r["status"] == "insufficient_evidence"})

        # 2) 坏 JSON -> input_error，不抛异常
        bad_in = os.path.join(tmp, "bad_in")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ not json")
        r = bootstrap_result(bad_in, os.path.join(tmp, "o2"), os.path.join(tmp, "w2"))
        results["checks"].append({"name": "bad_json_status", "ok": r["status"] in ("input_error", "insufficient_evidence")})

        # 3) 正常夹具 -> 目标齐全 + 审计通过
        in_dir = os.path.join(tmp, "in")
        os.makedirs(in_dir)
        with open(os.path.join(in_dir, "case.json"), "w", encoding="utf-8") as f:
            json.dump({"id": "C99", "output_contract": DEFAULT_CONTRACT}, f)
        _minimal_docx(in_dir)
        out_dir, work_dir = os.path.join(tmp, "out"), os.path.join(tmp, "work")
        r = bootstrap_result(in_dir, out_dir, work_dir)
        index = read_json_robust(os.path.join(work_dir, "material_index.json"))[0]
        targets = index["targets"]
        draft = os.path.join(out_dir, "rewrite.md")
        _minimal_draft(draft, targets)
        report = audit_fidelity(index, draft)
        results["checks"].append({"name": "targets_discovered", "ok": len(targets) >= 8,
                                  "detail": len(targets)})
        results["checks"].append({"name": "audit_pass", "ok": report.get("pass") is True,
                                  "detail": len(report.get("issues", []))})
        write_json(os.path.join(work_dir, "audit_report.json"), report)
        mr = merge_reports(os.path.join(out_dir, "result.json"), work_dir)
        results["checks"].append({"name": "merge_complete", "ok": mr.get("status") == "complete"})

        # 4) 篡改数字应被审计拦截（其余段保持完整，仅 E01 改动数值）
        lines = ["# 保真改写稿（篡改夹具）", ""]
        for t in targets:
            pid = t["id"]
            rep = t["text"]
            if pid == "E01":
                rep = "该方案拟验证 99 项指标，灵敏度为 12.3%，尚待冻结验收。"
            lines += ["## %s" % pid, "",
                      "- **原文（锁定，只读）**：%s" % t["text"], "",
                      "- **改写后（可直接替换）**：%s" % rep, "",
                      "- **保真核对**：", "",
                      "  - **状态**：complete", ""]
        with open(draft, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        report2 = audit_fidelity(index, draft)
        results["checks"].append({"name": "number_tamper_detected", "ok": report2.get("pass") is False,
                                  "detail": len(report2.get("issues", []))})
    except Exception as e:  # noqa: BLE001
        results["ok"] = False
        results["checks"].append({"name": "unexpected_exception", "ok": False, "detail": repr(e)})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    results["ok"] = all(c.get("ok", True) for c in results["checks"])
    return results


if __name__ == "__main__":
    print(json.dumps(selfcheck(), ensure_ascii=False, indent=2))
