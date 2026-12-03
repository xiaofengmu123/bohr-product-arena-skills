#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 讨论起草 Skill 的共享实现（仅 Python 标准库）。

职责边界：
- 不生成科研内容；只做骨架落盘、候选扫描、一致性校验、报告合并。
- 输入发现与容错解码（utf-8-sig → utf-8 → latin-1）。
- 前 3 分钟 hard gate：落盘 result.json 骨架 + claim_map / materials_index / budget。
- 防御性表达候选扫描（建议性，不自动删改正文）。
- 提纲来源状态识别辅助（observed / unverified / future / limitation）。
- 讨论正文校验：清洁正文（无 [S:]/[C:] 内联标记、无来源表/自评表）、字数范围、
  契约完整性、溯源覆盖、提纲待核实问题泄漏检测。
"""
from __future__ import annotations

import datetime
import json
import os
import re
import sys

SIZE_CAP = 2 * 1024 * 1024
TEXT_EXT = {".md", ".txt", ".csv", ".json", ".jsonl", ".tex", ".tsv", ".log", ".yaml", ".yml", ".xml"}
IMG_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".tif", ".tiff", ".bmp"}
FIXED_KEYS = {"case_id", "status", "sources", "uncertainty", "pending_human",
              "change_log", "errors", "degradations", "runtime"}
MARKER_RE = re.compile(r"\[[SC]:[^\]]*\]")
PLACEHOLDER_RE = re.compile(r"\[(?:待确认|缺失|冲突待确认|无法解析|待核)\]")
SOURCE_TABLE_RE = re.compile(
    r"^#+\s*(?:来源表|自评表|证据表|溯源表|来源清单|事实溯源|claim\s*map|sources?\b)",
    re.IGNORECASE | re.MULTILINE)
_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_TOKEN = re.compile(r"[A-Za-z0-9]+(?:[.=:/'-][A-Za-z0-9]+)*")


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path: str):
    """容错读文本；超限/失败返回 (None, reason)。"""
    if not os.path.exists(path):
        return None, "missing"
    try:
        if os.path.getsize(path) > SIZE_CAP:
            return None, "size_exceeded"
    except OSError:
        pass
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read(), enc
        except (UnicodeDecodeError, UnicodeError):
            continue
        except OSError as e:
            return None, "os_error:%s" % e
    return None, "decode_failed"


def read_json(path: str, default=None):
    if not os.path.exists(path):
        return default, "missing"
    text, enc = read_text(path)
    if text is None:
        return default, enc
    try:
        return json.loads(text), "ok"
    except (json.JSONDecodeError, ValueError):
        return default, "bad_json"


def write_json(path: str, obj) -> None:
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def discover_materials(input_dir: str):
    materials = []
    skip = {"case.json", "task.md"}
    if not os.path.isdir(input_dir):
        return materials
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in sorted(files):
            if fn in skip or fn.startswith("."):
                continue
            p = os.path.join(root, fn)
            rel = os.path.relpath(p, input_dir).replace("\\", "/")
            ext = os.path.splitext(fn)[1].lower()
            if ext in TEXT_EXT:
                kind = "text"
            elif ext in IMG_EXT:
                kind = "image"
            elif ext == ".pdf":
                kind = "pdf"
            elif ext in {".docx", ".doc", ".pptx", ".xlsx"}:
                kind = "office"
            else:
                kind = "other"
            try:
                size = os.path.getsize(p)
            except OSError:
                size = 0
            materials.append({
                "material_id": "M%d" % (len(materials) + 1),
                "path": p, "rel_path": rel, "kind": kind, "size": size,
            })
    return materials


def extract_case_id(case, filename=None):
    if isinstance(case, dict):
        for k in ("case_id", "caseId", "id"):
            v = case.get(k)
            if v not in (None, ""):
                return str(v)
    if filename:
        return os.path.splitext(os.path.basename(filename))[0]
    return "unknown_case"


def default_contract():
    return {
        "deliverable": {"path": "discussion.md", "format": "markdown",
                        "title": None, "word_count": None, "style": None},
        "fact_source_map": {"path": "claim_map.json", "format": "json", "claims": []},
        "version_limits": {"diff": [], "pending_human": [], "gaps": [], "anomalies": []},
    }


def extract_contract(case):
    if isinstance(case, dict):
        for k in ("output_contract", "outputContract", "contract",
                  "result_schema", "output_schema"):
            v = case.get(k)
            if isinstance(v, dict) and v:
                return dict(v)
    return default_contract()


def _coerce_range(v):
    """把 list/dict/str 统一成 (lo, hi)；无法解析返回 None。"""
    if isinstance(v, (list, tuple)) and len(v) >= 2:
        try:
            lo, hi = int(v[0]), int(v[1])
            return (min(lo, hi), max(lo, hi))
        except (ValueError, TypeError):
            return None
    if isinstance(v, dict):
        lo = v.get("min", v.get("lo", v.get("lower", v.get("from"))))
        hi = v.get("max", v.get("hi", v.get("upper", v.get("to"))))
        try:
            return (int(lo), int(hi)) if lo is not None and hi is not None else None
        except (ValueError, TypeError):
            return None
    if isinstance(v, str):
        m = re.search(r"(\d{2,5})\s*[-~—–至到]+\s*(\d{2,5})", v)
        if m:
            return (int(m.group(1)), int(m.group(2)))
        m2 = re.search(r"[≤<]\s*(\d{2,5})", v)
        if m2:
            return (0, int(m2.group(1)))
    return None


def _lookup_requirements(case):
    """在 case.json 嵌套结构中直接查找 word_range / 字数 / 文体 / style。"""
    out = {"word_range": None, "style": None}

    def walk(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if isinstance(k, str):
                    kl = k.lower()
                    is_range_key = ("word" in kl and any(t in kl for t in
                                    ("range", "count", "limit", "min", "max"))) or "字数" in k
                    if is_range_key and out["word_range"] is None:
                        out["word_range"] = _coerce_range(v)
                    if (kl in ("style", "genre", "tone") or k in ("文体", "风格")) \
                            and out["style"] is None and isinstance(v, str) and v.strip():
                        out["style"] = v.strip()
                walk(v)
        elif isinstance(node, list):
            for x in node:
                walk(x)

    walk(case)
    return out


def find_requirements(case, task_text=None):
    req = {"word_range": None, "style": None}
    if isinstance(case, dict):
        req = _lookup_requirements(case)
    parts = []
    if isinstance(case, dict):
        parts.append(json.dumps(case, ensure_ascii=False))
    if task_text:
        parts.append(task_text)
    combined = "\n".join(parts)
    if req["word_range"] is None:
        m = re.search(r"(?:字数|word[ _-]?count|范围)[^0-9]{0,20}(\d{2,5})\s*(?:[-~—–至到]|word|字)\s*(\d{2,5})",
                      combined, re.IGNORECASE)
        if m:
            req["word_range"] = (int(m.group(1)), int(m.group(2)))
        else:
            m2 = re.search(r"(\d{2,5})\s*[-~—–至]\s*(\d{2,5})\s*(?:字|词|word)", combined)
            if m2:
                req["word_range"] = (int(m2.group(1)), int(m2.group(2)))
    if req["style"] is None:
        m3 = re.search(r"(?:文体|风格|style)\s*[为是：:]\s*([^\n，。,；;]{2,40})", combined)
        if m3:
            req["style"] = m3.group(1).strip()
        else:
            m3 = re.search(r"(?:文体|风格|style)[:：]?\s*([^\n，。,；;]{2,40})", combined)
            if m3:
                req["style"] = re.sub(r"^[为是]", "", m3.group(1)).strip()
    return req


# --------------------------------------------------------------------------
# 防御性表达候选规则（建议性扫描：只报候选，交由 Agent 判定，绝不自动删改正文）
# --------------------------------------------------------------------------
DEFENSIVE_RULES = [
    {
        "id": "disclaimer",
        "label": "免责声明（否认未提出的更强主张）",
        "patterns": [
            r"本文并不(?:声称|试图|主张)",
            r"本文无意",
            r"我们并不(?:认为|试图|声称|主张)",
            r"这并不(?:意味着|是说|表示)",
            r"不应被理解为",
            r"并非(?:论证|主张|证明)",
            r"不是为了(?:证明|说明|主张|论证)",
            r"不构成对.{0,12}的(?:否定|替代|全面评价)",
        ],
        "advice": "主张已准确限定范围且无额外澄清作用时，改写为正向范围说明或删除；真实概念区分保留。",
        "disposition": "rewrite_positive",
    },
    {
        "id": "stacked_hedging",
        "label": "叠加保留措辞",
        "patterns": [
            r"(?:可能|或许|也许|大概|在一定程度上|较为)[^，。；\n]{0,14}(?:可能|或许|也许|大概|在一定程度上)",
        ],
        "advice": "合并重复的同一层不确定性；若不确定性真实，写明其来源，而非堆叠模糊词。",
        "disposition": "merge_hedging",
    },
    {
        "id": "vague_self_eval",
        "label": "笼统自我评价",
        "patterns": [
            r"仅供参考",
            r"仍(?:有|存在)(?:一定|诸多)?(?:不足|局限|欠缺)",
            r"存在(?:一定|诸多)?(?:不足|局限|欠缺)",
            r"有待(?:进一步)?(?:完善|改进|提高|深入研究|验证)",
            r"探索性(?:研究|工作|分析)?(?:的)?",
            r"初步(?:结果|结论|证据|发现)",
        ],
        "advice": "不替作者补写缺陷；若承载具体边界则写明（样本/设计/测量/统计），否则删除。",
        "disposition": "specify_or_delete",
    },
    {
        "id": "negative_frame",
        "label": "负向框架",
        "patterns": [
            r"遗憾的是",
            r"令人失望的是",
            r"不足的是",
        ],
        "advice": "把负向框架改为中性边界陈述；阴性结果按发现如实写，不用情绪词。",
        "disposition": "neutral_frame",
    },
    {
        "id": "not_but",
        "label": "无论证功能的“不是 X 而是 Y”",
        "patterns": [
            r"不是[^，。；\n]{0,24}而是",
            r"与其说[^，。；\n]{0,24}不如说",
            r"并非[^，。；\n]{0,24}而是",
            r"与其[^，。；\n]{0,20}不如",
        ],
        "advice": "对比本身不是论证的一部分时改为直接陈述；真实概念区分/审稿质疑回应保留。",
        "disposition": "direct_statement",
    },
    {
        "id": "redundant_transition",
        "label": "冗余转折强调",
        "patterns": [
            r"(?:然而|但是|不过)[，,]?(?:值得注意|需要说明|需要指出|应当指出)",
            r"值得注意的是",
            r"需要(?:澄清|说明)的是",
            r"应当(?:指出|强调)的是",
        ],
        "advice": "转折/强调不承载信息时删除；确需提示新信息时保留。",
        "disposition": "delete_or_keep",
    },
]

# 必要限定（承载真实边界/证据/阴性结果，不得误删；用于提示保留，降低误报）
PRESERVE_PATTERNS = [
    r"(?:本研究|本项研究|该研究|本文)(?:只|仅)?(?:纳入|分析|检验|比较|测量|观察|报告)",
    r"(?:在|于)[^，。；\n]{0,20}(?:条件下|人群中|队列中|数据集中|范围内|设置下)",
    r"(?:结果)?(?:提示|初步表明|表明|显示|观察到|发现)",
    r"(?:相关|关联)(?:而非因果|而非因果性)?",
    r"(?:未(?:见|发现|达到|观察到)|差异无统计学意义|未见显著)",
    r"(?:样本量|样本规模|n\s*=\s*\d+)",
    r"(?:单中心|回顾性|观察性|横断面|次分析|事后分析)",
]

OUTLINE_RULES = [
    ("unverified",
     [r"待核实", r"待确认", r"需核实", r"需确认", r"是否", r"会不会",
      r"能否", r"尚不清楚", r"尚不明确", r"未知", r"有待(?:确认|核实)"]),
    ("future",
     [r"未来", r"建议", r"下一步", r"后续", r"进一步研究", r"尚需",
      r"值得(?:进一步)?(?:研究|探讨|检验)", r"下一步工作", r"未来工作"]),
    ("limitation",
     [r"局限", r"限制", r"不足", r"未能", r"未发现", r"未达到",
      r"未观察到", r"仅(?:有|在)", r"只有"]),
    ("observed",
     [r"记录(?:显示|表明)?", r"结果(?:显示|表明)?", r"观察到", r"显示",
      r"表明", r"数据(?:显示)?", r"测量", r"检验", r"分析(?:显示|表明)?"]),
]


def scan_defensive(text: str):
    if not text:
        return []
    hits, seen = [], set()
    for rule in DEFENSIVE_RULES:
        for pat in rule["patterns"]:
            for m in re.finditer(pat, text):
                key = (rule["id"], m.start())
                if key in seen:
                    continue
                seen.add(key)
                s, e = max(0, m.start() - 24), min(len(text), m.end() + 24)
                hits.append({
                    "rule": rule["id"], "label": rule["label"],
                    "quote": m.group(0), "context": text[s:e].replace("\n", " "),
                    "position": m.start(), "advice": rule["advice"],
                    "disposition": rule["disposition"],
                })
    hits.sort(key=lambda h: h["position"])
    return hits


def scan_outline(text: str):
    if not text:
        return []
    items = []
    for line in re.split(r"[\n。；;]", text):
        line = line.strip()
        if not line:
            continue
        matched = []
        for status, pats in OUTLINE_RULES:
            if any(re.search(p, line) for p in pats):
                matched.append(status)
        if matched:
            items.append({"text": line[:120], "status": matched, "matched": matched[0]})
    return items


def count_words(text: str):
    if not text:
        return 0
    return len(_CJK.findall(text)) + len(_TOKEN.findall(text))


# --------------------------------------------------------------------------
# 骨架落盘
# --------------------------------------------------------------------------
def _empty_contract_value(key: str):
    if key in ("deliverable",):
        return {"path": None, "format": None, "title": None, "word_count": None, "style": None}
    if key in ("fact_source_map", "source_map", "evidence_map", "sources_map"):
        return {"path": None, "format": None, "claims": []}
    if key in ("version_limits", "version_boundary"):
        return {"diff": [], "pending_human": [], "gaps": [], "anomalies": []}
    return None


def bootstrap_result(input_dir: str, output_dir: str, work_dir: str):
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    started = now_iso()
    rep = {"input": input_dir, "output": output_dir, "work": work_dir,
           "started_at": started, "degradations": []}

    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    case, case_status = read_json(case_path, None)
    task_text, task_enc = read_text(task_path) if os.path.exists(task_path) else (None, "missing")

    case_id = extract_case_id(case, "case.json")
    contract = extract_contract(case)
    materials = discover_materials(input_dir)
    req = find_requirements(case, task_text)

    if task_enc not in (None, "ok", "utf-8-sig", "utf-8"):
        rep["degradations"].append("task.md 编码回退：%s" % task_enc)

    if case is None or case_status != "ok":
        status = "input_error"
    elif not materials:
        status = "insufficient_evidence"
    else:
        status = "partial"
    if case is None and case_status == "missing":
        rep["degradations"].append("case.json 缺失")

    result = {"case_id": case_id, "status": status}
    for k in contract:
        result[k] = _empty_contract_value(k)
    result.update({
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [{
            "ts": started, "step": "init", "status": status,
            "note": "骨架落盘（前 3 分钟 hard gate）：先写合法 partial，之后只做增量改进",
        }],
        "errors": [],
        "degradations": rep["degradations"],
        "runtime": {
            "started_at": started, "budget_s": 900, "budget_requests": 64,
            "elapsed_s": 0, "requests_used": 0, "phase": "step0_skeleton",
        },
    })
    write_json(os.path.join(output_dir, "result.json"), result)
    write_json(os.path.join(work_dir, "contract_meta.json"), {
        "case_id": case_id, "contract_keys": list(contract.keys()),
        "input_status": case_status, "task_status": task_enc,
    })
    write_json(os.path.join(work_dir, "claim_map.json"), {
        "case_id": case_id, "version": 1, "updated_at": started,
        "claims": [], "conflicts": [], "gaps": [],
    })
    write_json(os.path.join(work_dir, "materials_index.json"), {
        "case_id": case_id, "materials": materials, "requirements": req,
    })
    write_json(os.path.join(work_dir, "budget.json"), {
        "started_at": started, "budget_s": 900, "budget_requests": 64,
        "phases": [
            {"id": "step0_skeleton", "deadline_s": 120, "requests": 8,
             "gate": "result.json(partial) + claim_map 骨架 + materials_index 落盘"},
            {"id": "step1_evidence", "deadline_s": 420, "requests": 20,
             "gate": "claim_map 填实：每条 fact/limitation 含 locator + 逐字 quote"},
            {"id": "step2_classify", "deadline_s": 600, "requests": 15,
             "gate": "提纲三层分类完成，scan_report.json 产出防御候选"},
            {"id": "step3_draft", "deadline_s": 780, "requests": 15,
             "gate": "discussion.md 首版成稿（清洁正文、字数范围内）"},
            {"id": "step4_close", "deadline_s": 900, "requests": 6,
             "gate": "check + merge + selfcheck 通过，status 提升"},
        ],
    })
    rep.update({"case_id": case_id, "status": status, "materials": materials,
                "contract_keys": list(contract.keys()), "requirements": req})
    return rep


# --------------------------------------------------------------------------
# 扫描 / 校验 / 合并
# --------------------------------------------------------------------------
def run_scan(input_dir: str, work_dir: str, direct_text=None):
    os.makedirs(work_dir, exist_ok=True)
    if direct_text is not None:
        text, materials = direct_text, []
    else:
        chunks = []
        materials = discover_materials(input_dir)
        for m in materials:
            if m["kind"] == "text":
                t, _ = read_text(m["path"])
                if t:
                    chunks.append(t[:20000])
        text = "\n".join(chunks)
    report = {
        "defensive_candidates": scan_defensive(text),
        "outline_items": scan_outline(text),
        "scanned_chars": len(text),
        "materials_scanned": len([m for m in materials if m["kind"] == "text"]),
    }
    write_json(os.path.join(work_dir, "scan_report.json"), report)
    return report


def validate_claim_map(claim_map):
    claims = claim_map.get("claims", []) if isinstance(claim_map, dict) else []
    rep = {"verified": [], "missing_trace": [], "total": len(claims)}
    for c in claims:
        cid = c.get("claim_id", "?")
        kind = c.get("kind")
        loc = c.get("locator") or {}
        quote = (c.get("quote") or "").strip()
        has_loc = bool(loc and (loc.get("file") or loc.get("span") or loc.get("section")))
        # fact / limitation 必须可回溯（locator + 逐字 quote）
        if kind in ("fact", "limitation") and (not has_loc or not quote):
            rep["missing_trace"].append({
                "claim_id": cid, "kind": kind,
                "has_locator": has_loc, "quote_len": len(quote),
            })
        else:
            rep["verified"].append({"claim_id": cid, "kind": kind})
    return rep


def _check_outline_leak(draft_text, claim_map):
    warnings = []
    if not isinstance(claim_map, dict) or not draft_text:
        return warnings
    for c in claim_map.get("claims", []):
        if c.get("kind") == "unverified":
            q = (c.get("quote") or "").strip()
            if q and len(q) >= 2 and q in draft_text:
                warnings.append({
                    "code": "unverified_in_body", "claim_id": c.get("claim_id"),
                    "msg": "提纲待核实问题以缺陷口吻进入正文：%s" % q[:48],
                })
    return warnings


def check_manuscript(draft_path, claim_map, result_path, work_dir, req=None):
    req = req or {"word_range": None, "style": None}
    rep = {
        "draft": draft_path, "exists": False, "clean_prose": True,
        "issues": [], "warnings": [], "word_count": None,
        "word_range": req.get("word_range"), "style": req.get("style"),
        "defensive_candidates": [], "contract": {}, "claim_trace": {},
    }
    draft_text = None
    if os.path.exists(draft_path):
        t, _ = read_text(draft_path)
        if t is not None:
            draft_text = t
            rep["exists"] = True
            rep["word_count"] = count_words(t)
    else:
        rep["issues"].append({"code": "no_draft", "severity": "error",
                              "msg": "讨论正文未产出"})

    if draft_text:
        # 1) 清洁正文：本任务正文不另附来源标记 / 来源表 / 自评表
        if MARKER_RE.search(draft_text):
            rep["clean_prose"] = False
            rep["issues"].append({"code": "inline_marker", "severity": "error",
                                  "msg": "正文出现 [S:]/[C:] 内联溯源标记，应移入 result.json.sources"})
        if SOURCE_TABLE_RE.search(draft_text):
            rep["clean_prose"] = False
            rep["issues"].append({"code": "source_table", "severity": "error",
                                  "msg": "正文出现来源表/自评表章节，本任务要求正文不附来源表"})
        if PLACEHOLDER_RE.search(draft_text):
            rep["warnings"].append({"code": "placeholder", "severity": "warning",
                                    "msg": "正文含占位标记，缺口应记入 result.json.uncertainty 而非正文占位"})
        # 2) 字数范围
        wc = rep["word_count"]
        lo, hi = (req.get("word_range") or (None, None))
        if wc is not None and lo is not None and hi is not None:
            if wc < lo or wc > hi:
                rep["issues"].append({"code": "word_range", "severity": "error",
                                      "msg": "字数 %d 超出范围 [%d, %d]" % (wc, lo, hi)})
            else:
                rep["warnings"].append({"code": "word_range", "severity": "info",
                                        "msg": "字数 %d 在范围 [%d, %d] 内" % (wc, lo, hi)})
        # 3) 防御性表达候选（建议性）
        rep["defensive_candidates"] = scan_defensive(draft_text)
        # 4) 提纲待核实问题泄漏
        rep["warnings"].extend(_check_outline_leak(draft_text, claim_map))

    # 5) claim 溯源
    rep["claim_trace"] = validate_claim_map(claim_map)

    # 6) result.json 契约完整性
    contract = {}
    if result_path and os.path.exists(result_path):
        r, st = read_json(result_path, None)
        if isinstance(r, dict):
            missing = [k for k in ("case_id", "status", "sources", "uncertainty", "change_log")
                       if k not in r]
            if missing:
                rep["issues"].append({"code": "contract_missing", "severity": "error",
                                      "msg": "result.json 缺少字段：%s" % ", ".join(missing)})
            # 契约键：来自 contract_meta
            meta, _ = read_json(os.path.join(work_dir, "contract_meta.json"), {})
            ckeys = meta.get("contract_keys", []) if isinstance(meta, dict) else []
            nulls = [k for k in ckeys if r.get(k) is None]
            contract = {"keys": ckeys, "null_or_unfilled": nulls, "status": r.get("status")}
            if nulls:
                rep["warnings"].append({"code": "contract_unfilled", "severity": "warning",
                                        "msg": "output_contract 字段未填：%s" % ", ".join(nulls)})
    rep["contract"] = contract
    return rep


def _build_deliverable(output_dir):
    path = "discussion.md"
    full = os.path.join(output_dir, path)
    wc = None
    if os.path.exists(full):
        t, _ = read_text(full)
        if t is not None:
            wc = count_words(t)
    return {"path": path, "format": "markdown", "title": None,
            "word_count": wc, "style": None}


def _build_fact_map(work_dir, claims):
    return {"path": "claim_map.json", "format": "json", "claims": len(claims)}


def _build_version_limits(result):
    def _map(u):
        return {"what": u.get("what"), "status": u.get("status")} if isinstance(u, dict) else u
    unc = [_map(u) for u in result.get("uncertainty", [])]
    return {
        "diff": [],
        "pending_human": [u for u in unc if u.get("status") == "unverified"],
        "gaps": [u for u in unc if u.get("status") in ("missing", "conflict")],
        "anomalies": [u for u in unc if u.get("status") not in
                      ("missing", "conflict", "unverified")],
    }


def merge_reports(result_path, work_dir):
    result, st = read_json(result_path, {})
    if not isinstance(result, dict):
        result = {"case_id": "unknown_case"}
    check, _ = read_json(os.path.join(work_dir, "check_report.json"), {})
    scan, _ = read_json(os.path.join(work_dir, "scan_report.json"), {})
    claims, _ = read_json(os.path.join(work_dir, "claim_map.json"), {})
    meta, _ = read_json(os.path.join(work_dir, "contract_meta.json"), {})
    budget, _ = read_json(os.path.join(work_dir, "budget.json"), {})
    output_dir = os.path.dirname(os.path.abspath(result_path))

    if isinstance(claims, dict):
        cl = claims.get("claims", [])
        result["sources"] = [{
            "claim_id": c.get("claim_id"), "kind": c.get("kind"),
            "locator": c.get("locator"), "quote": c.get("quote"),
            "strength": c.get("strength"), "disposition": c.get("disposition"),
        } for c in cl]

    result["uncertainty"] = []
    if isinstance(claims, dict):
        for g in claims.get("gaps", []):
            result["uncertainty"].append({"what": g, "status": "missing", "evidence": "claim_map.gaps"})
        for c in claims.get("claims", []):
            if c.get("kind") in ("unverified",) or c.get("status") == "conflict":
                result["uncertainty"].append({
                    "what": c.get("statement") or c.get("quote") or c.get("claim_id"),
                    "status": "unverified" if c.get("kind") == "unverified" else "conflict",
                    "evidence": "claim_map.%s" % c.get("claim_id"),
                })
    if isinstance(check, dict):
        for i in check.get("issues", []):
            result["uncertainty"].append({"what": i.get("msg"), "status": i.get("code"),
                                          "evidence": "check_report"})

    # 回填 output_contract 字段
    ckeys = meta.get("contract_keys", []) if isinstance(meta, dict) else []
    claims_list = claims.get("claims", []) if isinstance(claims, dict) else []
    for k in ckeys:
        if k == "deliverable":
            result[k] = _build_deliverable(output_dir)
        elif k in ("fact_source_map", "source_map", "evidence_map", "sources_map"):
            result[k] = _build_fact_map(work_dir, claims_list)
        elif k in ("version_limits", "version_boundary"):
            result[k] = _build_version_limits(result)

    # status 提升：仅在无阻断错误且正文已产出时提升为 complete
    draft_exists = (isinstance(check, dict) and check.get("exists")) or \
                   os.path.exists(os.path.join(output_dir, "discussion.md"))
    errors = [i for i in (check.get("issues", []) if isinstance(check, dict) else [])
              if i.get("severity") == "error"]
    missing_trace = (check.get("claim_trace", {}).get("missing_trace") or []) if isinstance(check, dict) else []
    cur = result.get("status")
    if cur in ("input_error", "insufficient_evidence", "failed"):
        new_status = cur
    elif draft_exists and not errors and not missing_trace:
        new_status = "complete"
    else:
        new_status = "partial"
    result["status"] = new_status

    # change_log 追加
    elapsed = None
    if isinstance(budget, dict):
        try:
            start = datetime.datetime.strptime(budget.get("started_at", ""),
                                               "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
            elapsed = int((datetime.datetime.now(datetime.timezone.utc) - start).total_seconds())
        except (ValueError, TypeError):
            elapsed = None
    result.setdefault("change_log", []).append({
        "ts": now_iso(), "step": "merge", "status": new_status,
        "note": "合并 check/scan 报告；draft_exists=%s；errors=%d；missing_trace=%d" %
                (draft_exists, len(errors), len(missing_trace)),
    })
    if isinstance(result.get("runtime"), dict):
        result["runtime"]["elapsed_s"] = elapsed
        result["runtime"]["phase"] = "step4_close"

    write_json(result_path, result)
    return {"status": new_status, "elapsed_s": elapsed,
            "errors": len(errors), "missing_trace": len(missing_trace),
            "draft_exists": bool(draft_exists)}


def run_merge(result_path, work_dir):
    return merge_reports(result_path, work_dir)


def run_check(draft_path, index_path, result_path, work_dir):
    os.makedirs(work_dir, exist_ok=True)
    req = {"word_range": None, "style": None}
    mi, _ = read_json(os.path.join(work_dir, "materials_index.json"), {})
    if isinstance(mi, dict):
        req = mi.get("requirements") or req
    claim_map = {}
    if index_path:
        claim_map, _ = read_json(index_path, {})
        if not isinstance(claim_map, dict):
            claim_map = {}
    rep = check_manuscript(draft_path, claim_map, result_path, work_dir, req)
    write_json(os.path.join(work_dir, "check_report.json"), rep)
    return rep


def selfcheck():
    """最小自检：规则可编译、默认契约合法、词数统计可用。"""
    ok = True
    problems = []
    try:
        for rule in DEFENSIVE_RULES:
            for p in rule["patterns"]:
                re.compile(p)
        for p in PRESERVE_PATTERNS:
            re.compile(p)
        for _, pats in OUTLINE_RULES:
            for p in pats:
                re.compile(p)
    except re.error as e:
        ok = False
        problems.append("regex_error:%s" % e)
    d = default_contract()
    if not (set(d) >= {"deliverable", "fact_source_map", "version_limits"}):
        ok = False
        problems.append("default_contract_keys_missing")
    if count_words("样本量 n=30") != 4:
        ok = False
        problems.append("count_words_regression")
    hits = scan_defensive("本文并不声称适用于所有人群。")
    if not hits or hits[0]["rule"] != "disclaimer":
        ok = False
        problems.append("scan_defensive_regression")
    return {"ok": ok, "problems": problems,
            "rules": len(DEFENSIVE_RULES), "preserve_patterns": len(PRESERVE_PATTERNS)}
