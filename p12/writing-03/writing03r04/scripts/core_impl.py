#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研写作·保真改写 Skill 的共享实现（纯标准库）。

职责：
  1. 输入发现与容错读取（utf-8-sig / utf-8 / gbk / latin-1 回退，超限跳过）
  2. DOCX 段落与目标段（E01—E08）解析（zipfile + ElementTree，识别黄色高亮）
  3. 保护点抽取（数字+单位 / 引文 / 引号术语 / 论断强度词）
  4. 结果骨架落盘（partial）、保护点核对、一致性检查、报告合并、最小自检

设计原则：
  - 只做确定性抽取与核对，不生成科研内容，不凭命中词下语义结论；
  - 所有中间产物可被 json.load 读取；任何异常都不留半截 result.json。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import time
import zipfile
import xml.etree.ElementTree as ET

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# 目标段编号：E01—E08（固定案例）/ E01—E09（公开开发案例）
TARGET_PATTERN = re.compile(r"\b(E0[1-9]|E1[0-2])\b", re.IGNORECASE)

# 数字 + 常见单位（"可精确比对"的一类锁定文本）
NUM_UNIT_RE = re.compile(
    r"-?\d+(?:[.,]\d+)*(?:\s*(?:%|kg|g|mg|μg|ug|mm|cm|m|km|mL|ml|L|s|min|h|d|yr|yrs|years|°C|℃|±))?",
    re.IGNORECASE,
)
# 统计记号 n=... / p<0.05 之类
STAT_RE = re.compile(r"\b(?:n|N|p|P)\s*(?:=|≤|≥|<|>)\s*-?\d+(?:[.,]\d+)*", re.IGNORECASE)
# 引文：数字角标 [1,2] 或 (作者, 年份) / (作者等, 年份)
CITATION_RE = re.compile(
    r"\[[0-9][0-9,\-–\s]*\]|\([^()]{0,80}?(?:19|20)\d{2}[a-z]?(?:[;,][^()]{0,40})?\)",
    re.IGNORECASE,
)
# 引号括住的术语 / 定义
QUOTED_RE = re.compile(
    r"[\u201c\u201d\"\u300c\u300d][^\u201c\u201d\"\u300c\u300d]{1,60}[\u201c\u201d\"\u300c\u300d]"
)

# 论断强度词：弱（待验证/计划/初步/可能…）与强（证实/证明/表明…）
STRENGTH_WEAK = [
    "待验证", "待检验", "待冻结", "待确认", "拟", "计划", "初步", "可能", "有望",
    "假设", "尚待", "预期", "尚未", "推测", "或可", "候选", "待开展", "未开展",
    "proposed", "planned", "to be validated", "preliminary", "suggest",
    "indicate", "may", "might", "could", "hypothes", "not yet", "expected",
    "potentially", "candidate", "remains to",
]
STRENGTH_STRONG = [
    "证实", "证明", "确立", "表明", "显示", "发现", "得出", "确认",
    "demonstrat", "confirm", "establish", "show", "prove", "found", "revealed",
]

# 待人工复核 / 缺口标记（供 check 覆盖性核对）
PENDING_MARK_RE = re.compile(
    r"\[(?:待确认|缺失|冲突待确认|无法解析|无法定位|待核|原样保留)\]"
)

MAX_FILE_BYTES = 4 * 1024 * 1024


def now_ts() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------------------------------------------------------------------------
# 容错 IO
# ---------------------------------------------------------------------------
def read_text(path, max_bytes=MAX_FILE_BYTES):
    """读文本：多编码回退。返回 (text, err)；text 为 None 表示失败。"""
    if not path or not os.path.isfile(path):
        return None, "missing"
    try:
        if os.path.getsize(path) > max_bytes:
            return None, "too_large"
    except OSError as e:
        return None, "os_error:%s" % e
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read(), "ok"
        except (UnicodeDecodeError, UnicodeError):
            continue
        except OSError as e:
            return None, "os_error:%s" % e
    return None, "undecodable"


def load_json(path):
    txt, err = read_text(path)
    if txt is None:
        return None, err
    try:
        return json.loads(txt), "ok"
    except Exception as e:  # noqa: BLE001
        return None, "bad_json:%s" % e


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def _dedupe(items):
    seen = []
    for x in items:
        if x not in seen:
            seen.append(x)
    return seen


def _norm_stat(s):
    """折叠空白，用于统计表达式 n=120 / p<0.05 的归一化比对。"""
    return re.sub(r"\s+", "", s or "")


# ---------------------------------------------------------------------------
# DOCX 解析（纯标准库）
# ---------------------------------------------------------------------------
def read_docx_paragraphs(path):
    """解析 docx，返回 (paragraphs, err)。每段含 text/highlighted/has_highlight。"""
    if not path or not os.path.isfile(path):
        return None, "missing"
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            doc = None
            for n in names:
                if n == "word/document.xml" or n.endswith("/document.xml"):
                    doc = n
                    break
            if doc is None:
                return None, "no_document_xml"
            xml = z.read(doc)
    except (zipfile.BadZipFile, OSError) as e:
        return None, "bad_zip:%s" % e
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        return None, "bad_xml:%s" % e

    paragraphs = []
    for p in root.iter(W_NS + "p"):
        runs_text = []
        hl_runs = []
        for r in p.findall(".//" + W_NS + "r"):
            txt = "".join(t.text or "" for t in r.findall(".//" + W_NS + "t"))
            if not txt:
                continue
            runs_text.append(txt)
            hl_val = None
            rPr = r.find(W_NS + "rPr")
            if rPr is not None:
                hl = rPr.find(W_NS + "highlight")
                if hl is not None:
                    hl_val = hl.get(W_NS + "val")
            if hl_val and hl_val.lower() not in ("none", "auto"):
                hl_runs.append(txt)
        text = "".join(runs_text)
        if text.strip():
            paragraphs.append({
                "text": text,
                "highlighted": "".join(hl_runs),
                "has_highlight": bool(hl_runs),
            })
    return paragraphs, "ok"


def extract_targets(paragraphs):
    """把段落按 E0X 目标段切分。返回 (targets, order)。"""
    targets = {}
    order = []
    current = None
    for p in paragraphs:
        m = TARGET_PATTERN.search(p["text"])
        if m:
            current = m.group(1).upper()
            if current not in targets:
                targets[current] = {
                    "id": current,
                    "paragraphs": [],
                    "has_highlight": False,
                    "highlighted": [],
                }
                order.append(current)
        if current is not None:
            t = targets[current]
            t["paragraphs"].append(p)
            if p["has_highlight"]:
                t["has_highlight"] = True
                t["highlighted"].append(p["highlighted"])
    for tid in order:
        t = targets[tid]
        t["text"] = "\n".join(x["text"] for x in t["paragraphs"]).strip()
        t["highlighted_text"] = " ".join(x for x in t["highlighted"] if x).strip()
        t["n_paragraphs"] = len(t["paragraphs"])
    return targets, order


# ---------------------------------------------------------------------------
# 保护点抽取（freeze 阶段：改写前冻结）
# ---------------------------------------------------------------------------
def extract_protection_points(text):
    """抽取锁定事实：数字/统计式/引文/引号术语/论断强度词。返回结构化 dict。"""
    if not text:
        return {"numbers": [], "stats": [], "citations": [], "quoted_terms": [],
                "strength": {"weak": [], "strong": []}}
    # 1. 引文与统计式从原文抽取
    citations = [m.group(0).strip() for m in CITATION_RE.finditer(text)]
    stats = [_norm_stat(m.group(0)) for m in STAT_RE.finditer(text)]
    # 2. 清理：去掉引文与目标段编号（E0X），避免把 E01/[1] 中的数字当锁定事实
    clean = CITATION_RE.sub(" ", text)
    clean = TARGET_PATTERN.sub(" ", clean)
    numbers = [m.group(0).strip() for m in NUM_UNIT_RE.finditer(clean)]
    quoted = [m.group(0).strip() for m in QUOTED_RE.finditer(text)]
    low = text.lower()
    weak = [w for w in STRENGTH_WEAK if w.lower() in low]
    strong = [w for w in STRENGTH_STRONG if w.lower() in low]
    return {
        "numbers": _dedupe(numbers),
        "stats": _dedupe(stats),
        "citations": _dedupe(citations),
        "quoted_terms": _dedupe(quoted),
        "strength": {"weak": _dedupe(weak), "strong": _dedupe(strong)},
    }


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------
def scan_input(input_dir):
    found = {"case_json": None, "task_md": None, "docx": [], "other": []}
    if not os.path.isdir(input_dir):
        return found
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            fp = os.path.join(root, fn)
            low = fn.lower()
            if fn == "case.json":
                found["case_json"] = fp
            elif fn == "task.md":
                found["task_md"] = fp
            elif low.endswith(".docx"):
                found["docx"].append(fp)
            elif low.endswith((".md", ".txt", ".json", ".pdf", ".csv")):
                found["other"].append(fp)
    return found


# ---------------------------------------------------------------------------
# Step 0：骨架落盘（前 3 分钟必做）
# ---------------------------------------------------------------------------
def bootstrap_result(input_dir, output_dir, work_dir):
    ts = now_ts()
    for d in (output_dir, work_dir):
        os.makedirs(d, exist_ok=True)

    found = scan_input(input_dir)
    case = None
    case_err = None
    case_id = None
    output_contract = None
    if found["case_json"]:
        case, case_err = load_json(found["case_json"])
        if isinstance(case, dict):
            case_id = case.get("case_id") or case.get("id")
            output_contract = case.get("output_contract")

    if not case_id and found["docx"]:
        base = os.path.basename(found["docx"][0])
        m = re.search(r"(C0[1-9]|P0[1-9])", base, re.IGNORECASE)
        if m:
            case_id = m.group(1).upper()
    if not case_id:
        case_id = "unknown"

    materials = []
    targets = {}
    errors = []
    for dp in found["docx"]:
        paras, err = read_docx_paragraphs(dp)
        if err != "ok":
            errors.append({"file": dp, "error": err})
            materials.append({"file": dp, "status": "unparseable", "error": err, "paragraphs": 0})
            continue
        tgt, order = extract_targets(paras)
        for tid in order:
            t = dict(tgt[tid])
            t["locator"] = "%s::%s" % (os.path.basename(dp), tid)
            t["protection_points"] = extract_protection_points(t.get("text", ""))
            targets[tid] = t
        materials.append({
            "file": dp,
            "status": "parsed",
            "paragraphs": len(paras),
            "targets": order,
        })

    material_index = {
        "case_id": case_id,
        "created_at": ts,
        "materials": materials,
        "targets": targets,
        "errors": errors,
        "case_json": found["case_json"],
        "task_md": found["task_md"],
    }
    save_json(os.path.join(work_dir, "material_index.json"), material_index)

    contract_meta = {
        "case_id": case_id,
        "output_contract": output_contract if output_contract is not None else None,
        "contract_default": ["case_id", "result", "evidence", "status", "uncertainties"],
        "docx_files": found["docx"],
        "errors": errors,
    }
    save_json(os.path.join(work_dir, "contract_meta.json"), contract_meta)

    # 状态判定：无任何材料 -> insufficient_evidence；case.json 坏 -> input_error
    if case is None and found["case_json"]:
        status = "input_error"
    elif not found["docx"] and not found["case_json"] and not found["task_md"]:
        status = "insufficient_evidence"
    else:
        status = "partial"

    result = {
        "case_id": case_id,
        "status": status,
        "result": {"deliverable": None, "passages": {}},
        "evidence": [],
        "sources": [],
        "uncertainties": [],
        "uncertainty": {
            "unreported": [],
            "conflicts": [],
            "permissions": [],
            "scope_limits": [],
        },
        "pending_human": [],
        "change_log": [{"ts": ts, "step": "init", "note": "bootstrap skeleton; status=%s" % status}],
        "degradations": [],
        "errors": [{"file": e["file"], "error": e["error"]} for e in errors],
        "runtime": {"started_at": ts, "seconds_budget": 900, "request_budget": 64},
    }
    save_json(os.path.join(output_dir, "result.json"), result)
    return result


# ---------------------------------------------------------------------------
# Step 3a：保护点核对（确定性程序，只报可定位事实）
# ---------------------------------------------------------------------------
def validate_evidence(draft_path, index_path, work_dir):
    report = {"ts": now_ts(), "passages": {}, "issues": []}
    draft, derr = load_json(draft_path)
    index, ierr = load_json(index_path)
    if draft is None or not isinstance(draft, dict):
        report["fatal"] = "draft_unreadable:%s" % derr
        return report
    if index is None or not isinstance(index, dict):
        report["fatal"] = "index_unreadable:%s" % ierr
        return report

    targets = index.get("targets", {})
    result = draft.get("result") if isinstance(draft.get("result"), dict) else {}
    passages = result.get("passages", {})

    for tid in sorted(targets):
        t = targets[tid]
        pp = t.get("protection_points") or {}
        entry = passages.get(tid)
        replacement = entry.get("replacement") or "" if isinstance(entry, dict) else ""
        rep_pp = extract_protection_points(replacement)
        replacement_norm = _norm_stat(replacement)
        missing = {
            "numbers": [x for x in pp.get("numbers", []) if x not in replacement],
            "stats": [x for x in pp.get("stats", []) if x not in replacement_norm],
            "citations": [x for x in pp.get("citations", []) if x not in replacement],
            "quoted_terms": [x for x in pp.get("quoted_terms", []) if x not in replacement],
        }
        new_strong = [
            w for w in rep_pp["strength"]["strong"]
            if w not in pp.get("strength", {}).get("strong", [])
        ]
        report["passages"][tid] = {
            "missing_protection_points": missing,
            "new_strong_markers": new_strong,
            "original_strong": pp.get("strength", {}).get("strong", []),
            "replacement_strong": rep_pp["strength"]["strong"],
        }
        for kind, values in missing.items():
            for v in values:
                report["issues"].append({
                    "passage": tid, "type": "missing_%s" % kind,
                    "value": v, "severity": "error",
                })
        for w in new_strong:
            report["issues"].append({
                "passage": tid, "type": "new_strong_claim",
                "value": w, "severity": "warning",
            })

    report["n_issues"] = len(report["issues"])
    report["ok"] = not any(i["severity"] == "error" for i in report["issues"])
    save_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


# ---------------------------------------------------------------------------
# Step 3b：一致性检查（目标段齐全 / 核对表 / 待核标记覆盖 / 外层字段）
# ---------------------------------------------------------------------------
def check_consistency(draft_path, index_path, work_dir, result_path=None):
    report = {"ts": now_ts(), "checks": {}, "issues": []}
    draft, derr = load_json(draft_path)
    index, ierr = load_json(index_path)
    if draft is None or not isinstance(draft, dict):
        report["fatal"] = "draft_unreadable:%s" % derr
        return report
    if index is None or not isinstance(index, dict):
        report["fatal"] = "index_unreadable:%s" % ierr
        return report

    targets = index.get("targets", {})
    result = draft.get("result") if isinstance(draft.get("result"), dict) else {}
    passages = result.get("passages", {})

    missing_targets = [
        t for t in sorted(targets)
        if t not in passages or not (
            isinstance(passages[t], dict)
            and (passages[t].get("replacement") or "").strip()
        )
    ]
    report["checks"]["targets_complete"] = len(missing_targets) == 0
    for t in missing_targets:
        report["issues"].append({"type": "missing_target", "passage": t, "severity": "error"})

    for tid, entry in sorted(passages.items()):
        if isinstance(entry, dict) and not entry.get("fidelity_checklist"):
            report["issues"].append({
                "type": "missing_fidelity_checklist", "passage": tid, "severity": "warning",
            })

    all_text = json.dumps(draft, ensure_ascii=False)
    pending_marks = sorted(set(PENDING_MARK_RE.findall(all_text)))
    unc_pool = json.dumps(
        (draft.get("uncertainties") or []) + [draft.get("uncertainty") or {}],
        ensure_ascii=False,
    )
    uncovered = [m for m in pending_marks if m not in unc_pool]
    report["checks"]["pending_covered"] = len(uncovered) == 0
    for m in uncovered:
        report["issues"].append({
            "type": "pending_mark_not_covered", "value": m, "severity": "warning",
        })

    required = ["case_id", "status", "result", "evidence", "uncertainties"]
    missing_fields = [k for k in required if k not in draft]
    report["checks"]["outer_fields"] = len(missing_fields) == 0
    for k in missing_fields:
        report["issues"].append({"type": "missing_outer_field", "value": k, "severity": "error"})

    report["n_issues"] = len(report["issues"])
    report["ok"] = not any(i["severity"] == "error" for i in report["issues"])
    save_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# ---------------------------------------------------------------------------
# Step 4：合并报告，回填 uncertainties / change_log / status
# ---------------------------------------------------------------------------
def merge_reports(result_path, work_dir):
    result, rerr = load_json(result_path)
    if result is None or not isinstance(result, dict):
        return {"ok": False, "error": "result_unreadable:%s" % rerr}

    ev_data, _ = load_json(os.path.join(work_dir, "evidence_report.json"))
    chk_data, _ = load_json(os.path.join(work_dir, "check_report.json"))
    ev = ev_data if isinstance(ev_data, dict) else {}
    chk = chk_data if isinstance(chk_data, dict) else {}

    uncertainties = list(result.get("uncertainties") or [])
    seen_unc = set()
    for u in uncertainties:
        seen_unc.add(json.dumps(u, ensure_ascii=False, sort_keys=True))
    for issue in (ev.get("issues") or []) + (chk.get("issues") or []):
        if issue.get("severity") == "error":
            item = {"source": "evidence/check", "issue": issue, "status": "unresolved"}
            key = json.dumps(item, ensure_ascii=False, sort_keys=True)
            if key not in seen_unc:
                uncertainties.append(item)
                seen_unc.add(key)
    result["uncertainties"] = uncertainties

    result["_reports"] = {
        "evidence": {"ok": bool(ev.get("ok")), "n_issues": ev.get("n_issues", 0)},
        "check": {"ok": bool(chk.get("ok")), "n_issues": chk.get("n_issues", 0)},
    }
    result["change_log"] = list(result.get("change_log") or [])
    result["change_log"].append({
        "ts": now_ts(), "step": "merge",
        "note": "evidence_ok=%s check_ok=%s" % (ev.get("ok"), chk.get("ok")),
    })

    deliverable = None
    if isinstance(result.get("result"), dict):
        deliverable = result["result"].get("deliverable")
    if ev.get("ok") and chk.get("ok") and bool(deliverable) and result.get("status") == "partial":
        result["status"] = "complete"

    save_json(result_path, result)
    return result


# ---------------------------------------------------------------------------
# 最小夹具自检
# ---------------------------------------------------------------------------
def _write_minimal_docx(path):
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = [
        '<w:p><w:r><w:t>E01 </w:t></w:r>'
        '<w:r><w:rPr><w:highlight w:val="yellow"/></w:rPr>'
        '<w:t>本研究拟验证风机叶片检测方案的可行性。</w:t></w:r></w:p>',
        '<w:p><w:r><w:t>E02 样本量 n = 120，检测精度 ±0.5 mm，见 [1]。</w:t></w:r></w:p>',
    ]
    xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="%s"><w:body>%s</w:body></w:document>' % (ns, "".join(body)))
    ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" '
          'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
          '</Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", xml)


def _completed_draft(case_id, targets):
    draft = {
        "case_id": case_id,
        "status": "partial",
        "result": {"deliverable": "rewritten.md", "passages": {}},
        "evidence": [],
        "sources": [],
        "uncertainties": [],
        "uncertainty": {"unreported": [], "conflicts": [], "permissions": [], "scope_limits": []},
        "pending_human": [],
        "change_log": [],
        "degradations": [],
        "errors": [],
    }
    for tid, t in targets.items():
        draft["result"]["passages"][tid] = {
            "target": tid,
            "status": "rewritten",
            "original": t["text"],
            "replacement": t["text"],  # 原样保留 => 保护点全部存活
            "fidelity_checklist": [{
                "dimension": "R1", "item": "事实", "status": "preserved",
                "original": (t["text"] or "")[:40],
                "replacement": (t["text"] or "")[:40],
            }],
        }
    return draft


def selfcheck():
    rep = {"ts": now_ts(), "steps": []}
    tmp = tempfile.mkdtemp(prefix="skill_selfcheck_")
    try:
        # (1) 空目录 -> insufficient_evidence
        empty_in = os.path.join(tmp, "empty_in")
        os.makedirs(empty_in)
        r0 = bootstrap_result(empty_in, os.path.join(tmp, "o0"), os.path.join(tmp, "w0"))
        rep["steps"].append({"step": "empty_dir", "ok": r0.get("status") == "insufficient_evidence"})

        # (2) 坏 JSON -> input_error
        bad_in = os.path.join(tmp, "bad_in")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as f:
            f.write("{not-valid-json")
        r1 = bootstrap_result(bad_in, os.path.join(tmp, "o1"), os.path.join(tmp, "w1"))
        rep["steps"].append({"step": "bad_json", "ok": r1.get("status") == "input_error"})

        # (3) 完整夹具：init -> evidence -> check -> merge
        in_dir = os.path.join(tmp, "input")
        os.makedirs(in_dir)
        with open(os.path.join(in_dir, "case.json"), "w", encoding="utf-8") as f:
            json.dump({"id": "C01", "output_contract": {"deliverable": "string"}}, f, ensure_ascii=False)
        _write_minimal_docx(os.path.join(in_dir, "C01.docx"))

        out_dir = os.path.join(tmp, "output")
        work_dir = os.path.join(tmp, "work")
        r2 = bootstrap_result(in_dir, out_dir, work_dir)
        rep["steps"].append({
            "step": "bootstrap", "ok": r2.get("case_id") == "C01" and r2.get("status") == "partial",
        })

        index, _ = load_json(os.path.join(work_dir, "material_index.json"))
        draft = _completed_draft("C01", index.get("targets", {}))
        save_json(os.path.join(out_dir, "result.json"), draft)

        ev = validate_evidence(
            os.path.join(out_dir, "result.json"),
            os.path.join(work_dir, "material_index.json"), work_dir,
        )
        rep["steps"].append({"step": "evidence_happy_path", "ok": ev.get("ok") is True})

        chk = check_consistency(
            os.path.join(out_dir, "result.json"),
            os.path.join(work_dir, "material_index.json"), work_dir,
        )
        rep["steps"].append({"step": "check_happy_path", "ok": chk.get("ok") is True})

        merged = merge_reports(os.path.join(out_dir, "result.json"), work_dir)
        rep["steps"].append({"step": "merge_upgrade", "ok": merged.get("status") == "complete"})

        final, _ = load_json(os.path.join(out_dir, "result.json"))
        rep["steps"].append({
            "step": "final_json_valid",
            "ok": isinstance(final, dict) and final.get("case_id") == "C01"
                  and "status" in final and "uncertainties" in final,
        })
    except Exception as e:  # noqa: BLE001
        rep["steps"].append({"step": "exception", "ok": False, "error": repr(e)})

    rep["ok"] = bool(rep["steps"]) and all(s.get("ok") for s in rep["steps"])
    return rep
