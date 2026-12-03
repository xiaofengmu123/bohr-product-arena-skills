#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — AI 特征语境判别 Skill 的共享实现（仅 Python 标准库）。

职责：
- 输入发现：读取 /input/case.json、/input/task.md 与材料目录，解析 .docx 正文并
  提取"黄色高亮"候选锚点，识别候选编号清单。
- 结果骨架：前 3 分钟落盘 partial result.json + material_index.json + contract_meta.json。
- 校验：schema、候选覆盖（缺项/越界/重复）、二元判决词汇、证据可回查（quote 必须在
  材料原文中可定位）、status 诚实性、确定性内容摘要。
- 收口：seal 规范化序列化 + 证据投影 + sources 回填 + 幂等 change_log + sha256 摘要。

确定性约定：所有 JSON 统一经 canonical_bytes（sort_keys + ensure_ascii=False + 2 空格
缩进 + 尾换行）写出，相同语义内容两次运行逐字节一致；墙钟时间只写 work 目录运行日志，
不进入任何交付产物。seal 对同一内容幂等。
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import sys
import tempfile
import zipfile
from xml.etree import ElementTree

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
P_TAG = "{%s}p" % W_NS
R_TAG = "{%s}r" % W_NS
T_TAG = "{%s}t" % W_NS
TAB_TAG = "{%s}tab" % W_NS
BR_TAG = "{%s}br" % W_NS
RPR_TAG = "{%s}rPr" % W_NS
HL_TAG = "{%s}highlight" % W_NS
VAL_NS = "{%s}val" % W_NS

VERDICT_KEEP = "应保留"
VERDICT_REVISE = "应修改"
VERDICTS = {VERDICT_KEEP, VERDICT_REVISE}

# 候选编号：前缀字母 + 两位数字（C01/C02/C03/P01...），分隔符为 - _ — – : ： 之一
CAND_RE = re.compile(r"\b([A-Za-z]\d{2})[-—_–:：]\s*(\d{1,3})\b")

REQUIRED_KEYS = [
    "candidate_id",
    "verdict",
    "features",
    "contextual_function",
    "evidence",
    "handling_direction",
    "protected",
]

DEFAULT_CONTRACT_FIELDS = ["case_id", "result", "evidence", "status", "uncertainties"]


# --------------------------------------------------------------------------- #
# 基础 IO（容错读取、确定性写出）
# --------------------------------------------------------------------------- #

def read_text(path: str) -> str:
    """按 utf-8-sig/utf-8/gb18030 顺序解码，最终以 replace 兜底，绝不抛异常。"""
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def load_json_any(path):
    """返回 (obj, error)。文件不存在返回 (None, None)；解析失败返回 (None, errmsg)。"""
    if not os.path.exists(path):
        return None, None
    text = read_text(path)
    try:
        return json.loads(text), None
    except Exception as exc:  # noqa: BLE001
        return None, "JSON 解析失败: %s" % exc


def normalize_ws(s) -> str:
    """折叠所有空白为单空格并去首尾空白，用于证据 quote 的稳定匹配。"""
    return re.sub(r"\s+", " ", (s or "")).strip()


def canonical_bytes(obj) -> bytes:
    """确定性 JSON 序列化：排序键、ensure_ascii=False、2 空格缩进、尾换行。"""
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def write_json(path: str, obj) -> bytes:
    data = canonical_bytes(obj)
    with open(path, "wb") as f:
        f.write(data)
    return data


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------- #
# 输入发现
# --------------------------------------------------------------------------- #

def normalize_candidate_id(prefix: str, num: str) -> str:
    return "%s-%d" % (prefix.upper(), int(num))


def find_candidate_ids(obj) -> set:
    """递归遍历任意 JSON/字符串，收集形如 C01-1 的候选编号（规范化去重）。"""
    acc = set()
    _find_ids(obj, acc)
    return acc


def _find_ids(obj, acc):
    if isinstance(obj, str):
        for m in CAND_RE.finditer(obj):
            acc.add(normalize_candidate_id(m.group(1), m.group(2)))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                _find_ids(k, acc)
            _find_ids(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            _find_ids(v, acc)


def iter_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                yield k
            yield from iter_strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from iter_strings(v)


def scan_materials(input_dir: str):
    mats = []
    if not os.path.isdir(input_dir):
        return mats
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            p = os.path.join(root, fn)
            low = fn.lower()
            if low.endswith(".docx"):
                kind = "docx"
            elif low.endswith(".json"):
                kind = "json"
            elif low.endswith((".md", ".txt")):
                kind = "text"
            else:
                kind = "other"
            mats.append({"path": p, "name": fn, "kind": kind})
    return sorted(mats, key=lambda m: (m["path"], m["name"]))


def extract_docx(path):
    """解析 .docx：返回 {paragraphs, highlighted_spans} 或 {error}。

    正文段落按文档顺序编号（¶N）；黄色高亮 run 的文本聚为候选锚点片段
    （w:highlight w:val="yellow"/"FFFF00"）。不依赖 python-docx。
    """
    if not os.path.exists(path):
        return {"error": "文件不存在: %s" % path}
    try:
        with zipfile.ZipFile(path) as z:
            if "word/document.xml" not in z.namelist():
                return {"error": "word/document.xml 缺失（非标准 docx）"}
            xml_bytes = z.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError, OSError) as exc:
        return {"error": "docx 读取失败: %s" % exc}
    try:
        root = ElementTree.fromstring(xml_bytes)
    except ElementTree.ParseError as exc:
        return {"error": "document.xml 解析失败: %s" % exc}

    paragraphs = []
    for pi, p in enumerate(root.iter(P_TAG), start=1):
        parts = []
        spans = []
        for r in p.iter(R_TAG):
            highlight = None
            rpr = r.find(RPR_TAG)
            if rpr is not None:
                h = rpr.find(HL_TAG)
                if h is not None:
                    highlight = h.get("val") or h.get(VAL_NS)
            run_parts = []
            for child in r.iter():
                if child.tag == T_TAG:
                    run_parts.append(child.text or "")
                elif child.tag == TAB_TAG:
                    run_parts.append("\t")
                elif child.tag == BR_TAG:
                    run_parts.append("\n")
            run_text = "".join(run_parts)
            parts.append(run_text)
            if highlight and str(highlight).strip().lower() in ("yellow", "ffff00", "fff200", "ffff00ff"):
                spans.append(run_text)
        paragraphs.append({"n": pi, "text": "".join(parts), "highlighted": spans})
    return {
        "paragraphs": paragraphs,
        "highlighted_spans": [s for p in paragraphs for s in p["highlighted"]],
    }


def derive_case_id(case_data, input_dir: str, candidates) -> str:
    if isinstance(case_data, dict):
        for key in ("case_id", "caseId", "id", "case"):
            v = case_data.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
    if candidates:
        return sorted(candidates)[0].split("-")[0]
    m = re.search(r"([A-Za-z]\d{2})", os.path.basename(input_dir or "") or "")
    if m:
        return m.group(1).upper()
    return "unknown"


def discover_contract(case_data):
    fields = []
    if isinstance(case_data, dict) and isinstance(case_data.get("output_contract"), dict):
        fields = [k for k in case_data["output_contract"].keys() if isinstance(k, str)]
    return fields or list(DEFAULT_CONTRACT_FIELDS)


def collect_candidate_ids(case_data, task_text, materials, docx_results):
    ids = set()
    if case_data is not None:
        ids |= find_candidate_ids(case_data)
    ids |= find_candidate_ids(task_text)
    for m in materials:
        if m["kind"] == "json":
            d, _ = load_json_any(m["path"])
            if d is not None:
                ids |= find_candidate_ids(d)
        elif m["kind"] == "text":
            ids |= find_candidate_ids(read_text(m["path"]))
    for res in docx_results:
        for p in res.get("paragraphs", []):
            ids |= find_candidate_ids(p.get("text", ""))
    return sorted(ids)


def write_manuscript_txt(work_dir, docx_results):
    path = os.path.join(work_dir, "manuscript.txt")
    lines = []
    for res in docx_results:
        for p in res.get("paragraphs", []):
            lines.append("¶%d %s" % (p["n"], p["text"]))
            for s in p.get("highlighted", []):
                lines.append("  [高亮] %s" % s)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path


# --------------------------------------------------------------------------- #
# 骨架落盘（Step 0，前 3 分钟必做）
# --------------------------------------------------------------------------- #

def make_result_skeleton(case_id: str, candidates) -> dict:
    result = []
    for cid in candidates:
        result.append({
            "candidate_id": cid,
            "verdict": None,
            "features": "",
            "contextual_function": "",
            "evidence": {"locator": "", "quote": ""},
            "handling_direction": "",
            "protected": "",
        })
    status = "partial" if candidates else "insufficient_evidence"
    uncertainties = []
    if not candidates:
        uncertainties.append({
            "kind": "missing",
            "item": "candidates",
            "note": "未在输入中解析出候选编号清单；不得编造候选编号或判定。",
        })
    return {
        "case_id": case_id,
        "status": status,
        "result": result,
        "evidence": [],
        "uncertainties": uncertainties,
        "sources": [],
        "pending_human": [],
        "change_log": [
            {"seq": 1, "step": "init", "note": "落盘 partial 骨架，候选待逐项判别"},
        ],
    }


def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)

    case_json_path = os.path.join(input_dir, "case.json")
    task_md_path = os.path.join(input_dir, "task.md")
    case_data, case_err = load_json_any(case_json_path)
    task_text = read_text(task_md_path) if os.path.exists(task_md_path) else ""

    materials = scan_materials(input_dir)
    docx_results = []
    docx_errors = []
    for m in materials:
        if m["kind"] == "docx":
            res = extract_docx(m["path"])
            if res and "error" in res:
                docx_errors.append({"path": m["path"], "error": res["error"]})
            elif res:
                docx_results.append({"path": m["path"], **res})

    candidates = collect_candidate_ids(case_data, task_text, materials, docx_results)
    highlighted = []
    for res in docx_results:
        highlighted.extend(res.get("highlighted_spans", []))
    case_id = derive_case_id(case_data, input_dir, candidates)

    # 无候选编号但有高亮锚点：保持诚实，交由 Agent 从 case.json 补齐编号。
    if not candidates and highlighted:
        status = "insufficient_evidence"
    elif case_err and not candidates and not docx_results:
        status = "input_error"
    else:
        status = "partial" if candidates else "insufficient_evidence"

    # 可回查语料（归一化后的整块文本，供 quote 子串校验）
    corpus_parts = []
    if case_data is not None:
        for s in iter_strings(case_data):
            corpus_parts.append(s)
    if task_text:
        corpus_parts.append(task_text)
    for m in materials:
        if m["kind"] == "text":
            corpus_parts.append(read_text(m["path"]))
        elif m["kind"] == "json":
            d, _ = load_json_any(m["path"])
            if d is not None:
                for s in iter_strings(d):
                    corpus_parts.append(s)
    for res in docx_results:
        for p in res.get("paragraphs", []):
            corpus_parts.append(p.get("text", ""))
    quote_corpus = normalize_ws(" ".join(corpus_parts))

    # 建议对齐（仅当数量相等时提供，标注为启发式、需人工确认）
    alignment = []
    if candidates and len(candidates) == len(highlighted):
        alignment = [
            {"candidate_id": cid, "anchor": span}
            for cid, span in zip(sorted(candidates), highlighted)
        ]

    index = {
        "case_id": case_id,
        "candidates": sorted(candidates),
        "candidate_count": len(candidates),
        "materials": materials,
        "docx": [
            {
                "path": r["path"],
                "paragraph_count": len(r.get("paragraphs", [])),
                "highlighted_span_count": len(r.get("highlighted_spans", [])),
            }
            for r in docx_results
        ],
        "paragraphs": [p for r in docx_results for p in r.get("paragraphs", [])],
        "highlighted_spans": highlighted,
        "suggested_alignment": alignment,
        "suggested_alignment_heuristic": bool(alignment),
        "quote_corpus": quote_corpus,
        "docx_errors": docx_errors,
        "case_parse_error": case_err,
    }
    contract = {
        "case_id": case_id,
        "contract_fields": discover_contract(case_data),
        "extra_fields": ["sources", "pending_human", "change_log"],
        "candidate_schema": {
            "candidate_id": "str",
            "verdict": "应修改 | 应保留",
            "features": "str（观察到的表达特征）",
            "contextual_function": "str（语境功能）",
            "evidence": '{"locator": str, "quote": str}（可回查依据）',
            "handling_direction": "str（处理方向）",
            "protected": "str（不可损失信息 / 必须保护的内容）",
        },
    }

    skeleton = make_result_skeleton(case_id, candidates)
    if status == "input_error":
        skeleton["status"] = "input_error"
        skeleton["uncertainties"].append({
            "kind": "input_error",
            "item": "case.json",
            "note": case_err or "case.json 缺失或无法解析",
        })
    elif status == "insufficient_evidence" and not candidates:
        skeleton["status"] = "insufficient_evidence"

    write_json(os.path.join(work_dir, "material_index.json"), index)
    write_json(os.path.join(work_dir, "contract_meta.json"), contract)
    write_json(os.path.join(output_dir, "result.json"), skeleton)
    manuscript_path = write_manuscript_txt(work_dir, docx_results)

    return {
        "case_id": case_id,
        "status": skeleton["status"],
        "candidates": sorted(candidates),
        "candidate_count": len(candidates),
        "highlighted_span_count": len(highlighted),
        "materials": [{"name": m["name"], "kind": m["kind"]} for m in materials],
        "docx_errors": docx_errors,
        "case_parse_error": case_err,
        "written": {
            "result": os.path.join(output_dir, "result.json"),
            "index": os.path.join(work_dir, "material_index.json"),
            "contract": os.path.join(work_dir, "contract_meta.json"),
            "manuscript": manuscript_path,
        },
    }


# --------------------------------------------------------------------------- #
# 校验（Step 3）
# --------------------------------------------------------------------------- #

def quote_in_corpus(quote_norm: str, index_data: dict) -> bool:
    corpus = normalize_ws(index_data.get("quote_corpus") or "")
    if not corpus:
        return False
    return quote_norm in corpus


def validate_result(result_path: str, index_path: str, work_dir: str) -> dict:
    result_data, rerr = load_json_any(result_path)
    index_data, _ = load_json_any(index_path)
    index_data = index_data if isinstance(index_data, dict) else {}

    report = {
        "ok": False,
        "result_path": result_path,
        "errors": [],
        "warnings": [],
        "coverage": {"expected": [], "reported": [], "missing": [], "extra": [], "duplicate": []},
        "schema_issues": [],
        "verdict_issues": [],
        "evidence_issues": [],
        "status_honesty": "ok",
        "suggested_status": "partial",
        "content_digest": None,
    }
    if rerr:
        report["errors"].append("result.json 无法解析: " + rerr)
        return report
    if not isinstance(result_data, dict):
        report["errors"].append("result.json 顶层必须是对象")
        return report

    case_id = result_data.get("case_id")
    if not isinstance(case_id, str) or not case_id.strip():
        report["errors"].append("缺少非空 case_id")

    expected = [c for c in index_data.get("candidates", []) if isinstance(c, str)]
    report["coverage"]["expected"] = list(expected)

    result = result_data.get("result")
    if not isinstance(result, list):
        report["errors"].append("result 必须是数组")
        return report

    seen = []
    for item in result:
        if not isinstance(item, dict):
            report["schema_issues"].append("result 中存在非对象条目")
            continue
        cid = item.get("candidate_id")
        if not isinstance(cid, str) or not cid.strip():
            report["schema_issues"].append("条目缺少 candidate_id")
            continue
        seen.append(cid)
        for k in REQUIRED_KEYS:
            if k not in item:
                report["schema_issues"].append("%s 缺少字段 %s" % (cid, k))
        verdict = item.get("verdict")
        if verdict not in VERDICTS:
            report["verdict_issues"].append(
                "%s 的 verdict 必须是 应修改/应保留，当前为 %r" % (cid, verdict)
            )
        else:
            for k in ("features", "contextual_function", "handling_direction", "protected"):
                val = item.get(k)
                if not isinstance(val, str) or not normalize_ws(val):
                    report["schema_issues"].append("%s 的 %s 为空" % (cid, k))
        ev = item.get("evidence")
        if not isinstance(ev, dict):
            report["evidence_issues"].append("%s 的 evidence 非对象" % cid)
        else:
            loc = normalize_ws(ev.get("locator", ""))
            quote = normalize_ws(ev.get("quote", ""))
            if not loc:
                report["evidence_issues"].append("%s 的 evidence.locator 为空" % cid)
            if not quote:
                report["evidence_issues"].append("%s 的 evidence.quote 为空" % cid)
            elif not quote_in_corpus(quote, index_data):
                report["evidence_issues"].append(
                    "%s 的 evidence.quote 无法在材料原文中定位（疑似编造或跨源拼接）" % cid
                )

    exp_set = set(expected)
    rep_set = set(seen)
    report["coverage"]["reported"] = sorted(rep_set)
    report["coverage"]["missing"] = sorted(exp_set - rep_set)
    report["coverage"]["extra"] = sorted(rep_set - exp_set) if expected else []
    dups = sorted({c for c in rep_set if seen.count(c) > 1})
    report["coverage"]["duplicate"] = dups
    if report["coverage"]["missing"]:
        report["errors"].append("候选缺失: " + ", ".join(report["coverage"]["missing"]))
    if report["coverage"]["extra"]:
        report["errors"].append("越界候选（超出输入清单）: " + ", ".join(report["coverage"]["extra"]))
    if dups:
        report["errors"].append("候选重复: " + ", ".join(dups))

    complete = bool(
        expected
        and seen
        and not report["coverage"]["missing"]
        and not report["coverage"]["extra"]
        and not dups
        and not report["errors"]
        and not report["schema_issues"]
        and not report["verdict_issues"]
        and not report["evidence_issues"]
    )
    suggested = "complete" if complete else "partial"
    report["suggested_status"] = suggested

    declared = result_data.get("status")
    if declared == "complete" and suggested != "complete":
        report["status_honesty"] = "虚标 complete"
        report["errors"].append("status 虚标 complete，实际存在未解决项")
    report["ok"] = suggested == "complete"

    semantic = {"case_id": case_id, "result": result}
    report["content_digest"] = sha256_hex(canonical_bytes(semantic))
    return report


# --------------------------------------------------------------------------- #
# 收口 seal（Step 4，幂等、确定性）
# --------------------------------------------------------------------------- #

def seal(result_path: str, index_path: str, work_dir: str) -> dict:
    report = validate_result(result_path, index_path, work_dir)
    result_data, rerr = load_json_any(result_path)
    index_data, _ = load_json_any(index_path)
    index_data = index_data if isinstance(index_data, dict) else {}

    if rerr or not isinstance(result_data, dict):
        _write_seal(work_dir, report, None)
        return report

    # 证据投影：top-level evidence 由 result[i].evidence 派生，单一事实来源
    proj_evidence = []
    for item in result_data.get("result", []):
        if isinstance(item, dict):
            ev = item.get("evidence")
            if isinstance(ev, dict):
                proj_evidence.append({
                    "candidate_id": item.get("candidate_id"),
                    "locator": ev.get("locator", ""),
                    "quote": ev.get("quote", ""),
                })
    result_data["evidence"] = proj_evidence

    # sources 回填：来自材料索引，顺序确定性
    result_data["sources"] = [
        {"name": m.get("name"), "kind": m.get("kind"), "path": m.get("path")}
        for m in index_data.get("materials", [])
    ]

    # status 由校验结果确定，不随声明漂移
    result_data["status"] = report["suggested_status"]

    # change_log 幂等：保留 init，替换 seal 条目（同内容重跑不重复追加）
    cl = result_data.get("change_log")
    if not isinstance(cl, list):
        cl = []
    kept = [e for e in cl if isinstance(e, dict) and e.get("step") != "seal"]
    kept = sorted(kept, key=lambda e: (e.get("seq", 0), json.dumps(e, ensure_ascii=False, sort_keys=True)))
    for i, e in enumerate(kept, start=1):
        e["seq"] = i
    kept.append({
        "seq": len(kept) + 1,
        "step": "seal",
        "note": report["suggested_status"],
    })
    result_data["change_log"] = kept

    data = write_json(result_path, result_data)
    sealed_digest = sha256_hex(data)
    _write_seal(work_dir, report, sealed_digest)

    report["final_status"] = result_data["status"]
    report["sealed_digest"] = sealed_digest
    return report


def _write_seal(work_dir: str, report: dict, sealed_digest):
    os.makedirs(work_dir, exist_ok=True)
    write_json(os.path.join(work_dir, "seal.json"), {
        "ok": report.get("ok"),
        "suggested_status": report.get("suggested_status"),
        "content_digest": report.get("content_digest"),
        "sealed_digest": sealed_digest,
        "errors": report.get("errors", []),
        "evidence_issues": report.get("evidence_issues", []),
        "verdict_issues": report.get("verdict_issues", []),
    })


# --------------------------------------------------------------------------- #
# 最小夹具自检（selftest.py 复用）
# --------------------------------------------------------------------------- #

def _make_minimal_docx(path: str, paragraphs):
    """生成仅含必要部件的最小 .docx，供自检夹具使用。"""
    ns = W_NS
    body = []
    for text, highlight in paragraphs:
        if highlight:
            body.append(
                '<w:p><w:r><w:rPr><w:highlight w:val="yellow"/></w:rPr>'
                '<w:t xml:space="preserve">%s</w:t></w:r></w:p>' % html.escape(text, quote=False)
            )
        else:
            body.append(
                '<w:p><w:r><w:t xml:space="preserve">%s</w:t></w:r></w:p>' % html.escape(text, quote=False)
            )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="%s"><w:body>%s</w:body></w:document>' % (ns, "".join(body))
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        '</Relationships>'
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", document)


def selfcheck() -> dict:
    tmp = tempfile.mkdtemp(prefix="aiw_selftest_")
    steps = []
    ok = True

    # 1) 空输入目录：合法降级，不抛异常
    in_empty = os.path.join(tmp, "empty")
    out_empty = os.path.join(tmp, "out_empty")
    work_empty = os.path.join(tmp, "work_empty")
    os.makedirs(in_empty)
    try:
        bootstrap_result(in_empty, out_empty, work_empty)
        r, _ = load_json_any(os.path.join(out_empty, "result.json"))
        s = (r or {}).get("status")
        steps.append({"test": "empty_input", "status": s})
        ok = ok and s in ("insufficient_evidence", "input_error")
    except Exception as exc:  # noqa: BLE001
        steps.append({"test": "empty_input", "status": "EXC", "error": str(exc)})
        ok = False

    # 2) 坏 JSON：不崩溃，写合法结果
    in_bad = os.path.join(tmp, "bad")
    out_bad = os.path.join(tmp, "out_bad")
    work_bad = os.path.join(tmp, "work_bad")
    os.makedirs(in_bad)
    with open(os.path.join(in_bad, "case.json"), "w", encoding="utf-8") as f:
        f.write("{ this is not json")
    try:
        bootstrap_result(in_bad, out_bad, work_bad)
        r, _ = load_json_any(os.path.join(out_bad, "result.json"))
        s = (r or {}).get("status")
        steps.append({"test": "bad_json", "status": s})
        ok = ok and isinstance(r, dict) and s in ("input_error", "insufficient_evidence", "partial")
    except Exception as exc:  # noqa: BLE001
        steps.append({"test": "bad_json", "status": "EXC", "error": str(exc)})
        ok = False

    # 3) 完整夹具：init → 手工填充 → seal，且 seal 幂等（两次字节一致）
    in_f = os.path.join(tmp, "fix")
    out_f = os.path.join(tmp, "out_fix")
    work_f = os.path.join(tmp, "work_fix")
    os.makedirs(in_f)
    case = {
        "case_id": "C01",
        "task": "自检夹具：语境判别",
        "candidates": [
            {"candidate_id": "C01-1", "anchor": "值得注意的是"},
            {"candidate_id": "C01-2", "anchor": "此外"},
        ],
    }
    with open(os.path.join(in_f, "case.json"), "w", encoding="utf-8") as f:
        f.write(json.dumps(case, ensure_ascii=False))
    _make_minimal_docx(os.path.join(in_f, "C01_固定案例.docx"), [
        ("方法部分：本研究采用随机对照设计。", False),
        ("值得注意的是，样本量较小。", True),
        ("此外，结论需谨慎解释。", True),
    ])
    try:
        bootstrap_result(in_f, out_f, work_f)
        res_path = os.path.join(out_f, "result.json")
        r, _ = load_json_any(res_path)
        found = [i["candidate_id"] for i in r.get("result", [])]
        steps.append({"test": "fixture_init", "status": r.get("status"), "candidates": found})
        ok = ok and found == ["C01-1", "C01-2"]

        # 手工填充两个候选
        fills = {
            "C01-1": {
                "verdict": VERDICT_REVISE,
                "features": "强调语「值得注意的是」",
                "contextual_function": "无信息强调，不承担定义或条件",
                "evidence": {"locator": "docx ¶2", "quote": "值得注意的是，样本量较小。"},
                "handling_direction": "仅删强调语，保留样本量小的客观陈述",
                "protected": "样本量较小的实证事实",
            },
            "C01-2": {
                "verdict": VERDICT_KEEP,
                "features": "递进连接词「此外」",
                "contextual_function": "承接上句补充解释，维持论证顺序",
                "evidence": {"locator": "docx ¶3", "quote": "此外，结论需谨慎解释。"},
                "handling_direction": "保留，不删连接词",
                "protected": "结论边界：谨慎解释",
            },
        }
        for item in r["result"]:
            item.update(fills[item["candidate_id"]])
        write_json(res_path, r)

        idx = os.path.join(work_f, "material_index.json")
        rep1 = seal(res_path, idx, work_f)
        b1 = read_text(res_path)
        rep2 = seal(res_path, idx, work_f)
        b2 = read_text(res_path)
        steps.append({
            "test": "fixture_seal",
            "status": rep1.get("final_status"),
            "ok": rep1.get("ok"),
            "digest": rep1.get("content_digest"),
            "idempotent": b1 == b2,
        })
        ok = ok and rep1.get("ok") is True and b1 == b2 and rep1.get("final_status") == "complete"
    except Exception as exc:  # noqa: BLE001
        steps.append({"test": "fixture", "status": "EXC", "error": str(exc)})
        ok = False

    return {"ok": ok, "steps": steps}


if __name__ == "__main__":
    rep = selfcheck()
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    sys.exit(0 if rep.get("ok") else 1)
