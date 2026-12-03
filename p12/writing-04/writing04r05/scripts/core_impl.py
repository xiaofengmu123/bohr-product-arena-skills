#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研写作语境判别 Skill 的共享实现（纯标准库）。

职责：
- 输入发现：定位 /input 下的 case.json / task.md / Word 原稿（.docx）
- Word 锚点解析：zipfile + ElementTree 直读 document.xml，抽取段落文本与
  黄色高亮 run（候选锚点），并生成逐字符 locator 与逐字 quote
- 骨架落盘：init 时先写合法 result.json（全部候选已列出、verdict 待填）
- 证据校验：evidence 子命令逐条核 locator + 逐字 quote 是否命中材料
- 一致性检查：check 子命令核候选覆盖（无缺/无增/无重）、二元判定、六字段齐全
- 收口合并：merge 子命令回填 sources / uncertainty / change_log / runtime

本文件不生成科研内容：判定由模型在 Step 2 完成，脚本只落骨架、做校验与自检。
"""
from __future__ import annotations

import datetime
import json
import os
import zipfile
import xml.etree.ElementTree as ET

# ---------------------------------------------------------------- 常量
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
VERDICTS = ("应修改", "应保留")
CAND_KEYWORDS = (
    "candidates", "candidate_list", "candidateList", "candidate_items",
    "candidateItems", "items", "anchors",
)
ID_KEYS = ("candidate_id", "candidateId", "candidate", "id", "no", "index", "num")
CONTRACT_FIELDS = ("case_id", "result", "evidence", "status", "uncertainties")
SENT_END = set("。！？!?；;")
PLACEHOLDER_MARKERS = ("[待确认]", "[缺失]", "[冲突待确认]", "[无法解析]", "[待核]")
MAX_DEPTH = 6
MAX_STR_LEN = 8000


# ---------------------------------------------------------------- 基础工具
def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json(path):
    """安全读取 JSON：utf-8-sig 优先，失败回退 gb18030；返回 (obj, err)。"""
    if not path or not os.path.isfile(path):
        return None, "file_not_found"
    for enc in ("utf-8-sig", "gb18030"):
        try:
            with open(path, "r", encoding=enc) as f:
                return json.load(f), None
        except UnicodeDecodeError:
            continue
        except json.JSONDecodeError as e:
            return None, "json_decode_error: %s" % e
        except Exception as e:  # noqa: BLE001
            return None, "%s: %s" % (type(e).__name__, e)
    return None, "encoding_error"


def write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def _truncate(value, limit=MAX_STR_LEN):
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + "…[截断]"
    return value


def _sanitize(node, depth=0):
    """把 case.json 转成可落盘的索引副本：截断超长字符串，避免超大 binary。"""
    if depth > 8:
        return "…[深度截断]"
    if isinstance(node, str):
        return _truncate(node)
    if isinstance(node, (int, float, bool)) or node is None:
        return node
    if isinstance(node, list):
        return [_sanitize(x, depth + 1) for x in node[:200]]
    if isinstance(node, dict):
        return {str(k): _sanitize(v, depth + 1) for k, v in list(node.items())[:200]}
    return str(node)[:MAX_STR_LEN]


# ---------------------------------------------------------------- 输入发现
def _find_first(root_dir, names, max_depth=3):
    if not root_dir or not os.path.isdir(root_dir):
        return None
    for n in names:
        p = os.path.join(root_dir, n)
        if os.path.isfile(p):
            return p
    for cur, dirs, files in os.walk(root_dir):
        depth = cur[len(root_dir):].count(os.sep)
        if depth >= max_depth:
            dirs[:] = []
            continue
        for n in names:
            p = os.path.join(cur, n)
            if os.path.isfile(p):
                return p
    return None


def find_case_json(input_dir):
    return _find_first(input_dir, ("case.json", "input.json", "input.jsonl"))


def find_task_md(input_dir):
    return _find_first(input_dir, ("task.md", "task-instruction.txt"))


def _walk_strings(node, depth=0):
    if depth > MAX_DEPTH or node is None:
        return
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from _walk_strings(v, depth + 1)
    elif isinstance(node, list):
        for it in node:
            yield from _walk_strings(it, depth + 1)


def _resolve_path(candidate, input_dir):
    if not candidate or not isinstance(candidate, str):
        return None
    if os.path.isabs(candidate) and os.path.isfile(candidate):
        return candidate
    joined = os.path.join(input_dir, candidate)
    if os.path.isfile(joined):
        return joined
    return None


def discover_docx(case_obj, input_dir):
    """从 case.json 显式路径 / 字符串值 / input 目录扫描发现 .docx。"""
    if isinstance(case_obj, dict):
        for key in ("docx", "document", "word", "manuscript", "source_file",
                    "source", "file", "path", "attachment"):
            v = case_obj.get(key)
            if isinstance(v, str):
                p = _resolve_path(v, input_dir)
                if p:
                    return p
        for v in _walk_strings(case_obj):
            if isinstance(v, str) and v.lower().endswith(".docx"):
                p = _resolve_path(v, input_dir)
                if p:
                    return p
    for cur, _dirs, files in os.walk(input_dir):
        for f in files:
            if f.lower().endswith(".docx"):
                return os.path.join(cur, f)
    return None


def discover_case_id(case_obj, fallback):
    if isinstance(case_obj, dict):
        for key in ("case_id", "caseId", "id", "name", "title"):
            v = case_obj.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
    return fallback


# ---------------------------------------------------------------- 候选清单发现
def _parse_candidate_list(lst):
    out = []
    if not isinstance(lst, list):
        return out
    for it in lst:
        if isinstance(it, str):
            if it.strip():
                out.append({"id": it.strip()})
            continue
        if isinstance(it, (int, float)):
            out.append({"id": str(it)})
            continue
        if not isinstance(it, dict):
            continue
        cid = None
        for k in ID_KEYS:
            v = it.get(k)
            if isinstance(v, (str, int, float)) and str(v).strip():
                cid = str(v).strip()
                break
        if cid is None:
            continue
        rec = {"id": cid}
        for k, v in it.items():
            if k in ID_KEYS:
                continue
            rec[k] = _sanitize(v)
        out.append(rec)
    return out


def _looks_like_candidates(v):
    if not isinstance(v, list) or not v:
        return False
    if all(isinstance(it, str) for it in v):
        return False  # 纯字符串列表不当作候选，避免误收 token 列表
    return all(
        isinstance(it, dict) and any(k in it for k in ID_KEYS) for it in v
    )


def discover_candidates(case_obj):
    found = []

    def scan(node, depth):
        if depth > MAX_DEPTH or node is None or found:
            return
        if isinstance(node, dict):
            for key in CAND_KEYWORDS:
                v = node.get(key)
                parsed = _parse_candidate_list(v)
                if parsed:
                    found.extend(parsed)
                    return
            for v in node.values():
                if _looks_like_candidates(v):
                    parsed = _parse_candidate_list(v)
                    if parsed:
                        found.extend(parsed)
                        return
            for v in node.values():
                scan(v, depth + 1)
        elif isinstance(node, list):
            for it in node:
                scan(it, depth + 1)

    scan(case_obj, 0)
    seen, out = set(), []
    for c in found:
        if c["id"] not in seen:
            seen.add(c["id"])
            out.append(c)
    return out


# ---------------------------------------------------------------- Word 解析
def _q(tag):
    return "{%s}%s" % (W_NS, tag)


def parse_docx(path):
    """解析 .docx 段落与高亮锚点；返回 {'paragraphs':..., 'highlights':...}。

    locator 形如 p<段落号>[<start>:<end>]，start/end 为该段落拼接文本内的字符区间。
    仅支持 w:highlight 直接标在 run 属性上的情况；其他高亮方式（样式/修订/批注）
    不在本解析器覆盖范围，由降级策略如实标注。
    """
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        doc_name = "word/document.xml"
        if doc_name not in names:
            alts = [n for n in names if n.lower().replace("\\", "/").endswith("word/document.xml")]
            if not alts:
                raise ValueError("document.xml not found in docx archive")
            doc_name = alts[0]
        xml_bytes = z.read(doc_name)
    root = ET.fromstring(xml_bytes)
    paragraphs, highlights = [], []
    for p_idx, p in enumerate(root.iter(_q("p"))):
        runs = []
        pos = 0
        for r in p.iter(_q("r")):
            t_texts = []
            for t in r.iter(_q("t")):
                t_texts.append(t.text or "")
            run_text = "".join(t_texts)
            highlight = None
            rpr = r.find(_q("rPr"))
            if rpr is not None:
                hl = rpr.find(_q("highlight"))
                if hl is not None:
                    highlight = hl.get(_q("val"))
            if run_text:
                end = pos + len(run_text)
                if highlight is not None:
                    highlights.append({"locator": None, "para": p_idx,
                                       "start": pos, "end": end, "text": run_text,
                                       "highlight": highlight})
                pos = end
            runs.append(run_text)
        full_text = "".join(runs)
        paragraphs.append({"index": p_idx, "text": full_text})
        for h in highlights:
            if h["para"] == p_idx:
                h["text"] = full_text[h["start"]:h["end"]]
                h["locator"] = "p%d[%d:%d]" % (p_idx, h["start"], h["end"])
    return {"paragraphs": paragraphs, "highlights": highlights}


def _extract_sentence(text, start, end):
    if not text:
        return None
    s = start
    while s > 0 and text[s - 1] not in SENT_END and start - s < 240:
        s -= 1
    e = end
    while e < len(text) and text[e] not in SENT_END and e - end < 400:
        e += 1
    if e < len(text):
        e += 1
    return text[s:e].strip()


def _extract_context(paragraphs, p_idx):
    parts = []
    for i in (p_idx - 1, p_idx, p_idx + 1):
        if 0 <= i < len(paragraphs):
            t = (paragraphs[i].get("text") or "").strip()
            if t:
                parts.append("[p%d] %s" % (i, t))
    return "\n".join(parts)


def align_candidates(cands, highlights, paragraphs):
    """按顺序把候选 ID 与高亮锚点对齐，产出 locator + quote + 句 + 上下文。"""
    out = []
    for i, c in enumerate(cands):
        rec = {"candidate_id": c["id"], "highlight": None, "locator": None,
               "quote": None, "sentence": None, "context": None}
        if i < len(highlights):
            h = highlights[i]
            rec["highlight"] = h["highlight"]
            rec["locator"] = h["locator"]
            rec["quote"] = h["text"]
            if 0 <= h["para"] < len(paragraphs):
                ptext = paragraphs[h["para"]]["text"]
                rec["sentence"] = _extract_sentence(ptext, h["start"], h["end"])
                rec["context"] = _extract_context(paragraphs, h["para"])
        out.append(rec)
    return out


# ---------------------------------------------------------------- 骨架落盘
def _new_report():
    return {
        "case_id": None,
        "result": None,
        "evidence": [],
        "status": "insufficient_evidence",
        "status_reason": None,
        "uncertainties": [],
        "sources": [],
        "uncertainty": {},
        "pending_human": [],
        "change_log": [],
        "errors": [],
        "degradations": [],
        "runtime": {"started_at": now_iso(), "finished_at": None, "seconds": None},
    }


def _finish(report):
    report["runtime"]["finished_at"] = now_iso()
    try:
        started = datetime.datetime.strptime(report["runtime"]["started_at"],
                                             "%Y-%m-%dT%H:%M:%SZ")
        report["runtime"]["seconds"] = max(
            0, int((datetime.datetime.now(datetime.timezone.utc)
                    - started.replace(tzinfo=datetime.timezone.utc)).total_seconds()))
    except Exception:  # noqa: BLE001
        report["runtime"]["seconds"] = None
    return report


def bootstrap_result(input_dir, output_dir, work_dir):
    """Step 0：先落盘合法骨架；任何输入异常都不崩溃，写诚实 status。"""
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    report = _new_report()
    result_path = os.path.join(output_dir, "result.json")
    index_path = os.path.join(work_dir, "material_index.json")
    meta_path = os.path.join(work_dir, "contract_meta.json")

    def commit(status, note):
        report["status"] = status
        report["status_reason"] = note
        report["change_log"].append({"ts": now_iso(), "step": "init", "note": note})
        _finish(report)
        write_json(result_path, report)
        return report

    if not os.path.isdir(input_dir):
        write_json(index_path, {"case_id": None, "candidates": [], "error": "input_dir_missing"})
        write_json(meta_path, {"output_contract": list(CONTRACT_FIELDS), "status": "input_error"})
        return commit("input_error", "input_dir_missing: %s" % input_dir)

    case_path = find_case_json(input_dir)
    if case_path is None:
        write_json(index_path, {"case_id": None, "candidates": [], "error": "case_json_missing"})
        write_json(meta_path, {"output_contract": list(CONTRACT_FIELDS), "status": "insufficient_evidence"})
        return commit("insufficient_evidence", "no case.json/input.json found under %s" % input_dir)

    case_obj, err = read_json(case_path)
    if err is not None:
        report["errors"].append("read_case_json: %s" % err)
        write_json(index_path, {"case_id": None, "candidates": [], "error": err})
        write_json(meta_path, {"output_contract": list(CONTRACT_FIELDS), "status": "input_error"})
        return commit("input_error", "case json unreadable: %s" % err)
    if not isinstance(case_obj, dict):
        write_json(index_path, {"case_id": None, "candidates": [], "error": "case_not_object"})
        write_json(meta_path, {"output_contract": list(CONTRACT_FIELDS), "status": "input_error"})
        return commit("input_error", "case json root is not an object")

    case_id = discover_case_id(case_obj, os.path.splitext(os.path.basename(case_path))[0])
    report["case_id"] = case_id
    cands = discover_candidates(case_obj)
    docx_path = discover_docx(case_obj, input_dir)
    paragraphs, highlights = [], []

    if docx_path:
        try:
            parsed = parse_docx(docx_path)
            paragraphs = parsed["paragraphs"]
            highlights = parsed["highlights"]
        except Exception as e:  # noqa: BLE001
            report["degradations"].append("docx_parse_failed: %s" % e)

    synthesized = False
    if not cands and highlights:
        cands = [{"id": "%s-%d" % (case_id, i + 1), "synthesized_from_highlight": True}
                 for i in range(len(highlights))]
        synthesized = True
        report["degradations"].append(
            "candidate list not found in case.json; synthesized %d ids from docx highlights" % len(cands))

    alignment = align_candidates(cands, highlights, paragraphs)
    gaps, conflicts = [], []
    if highlights and not synthesized:
        if len(cands) != len(highlights):
            conflicts.append("candidate_count(%d) != highlight_count(%d)" % (len(cands), len(highlights)))
        for i, a in enumerate(alignment):
            if a["locator"] is None:
                gaps.append("candidate %s has no matching highlight anchor" % a["candidate_id"])

    index = {
        "case_id": case_id,
        "case_path": case_path,
        "task_md_path": find_task_md(input_dir),
        "docx_path": docx_path,
        "case": _sanitize(case_obj),
        "candidates": cands,
        "paragraphs": [{"index": p["index"], "text": _truncate(p["text"], 4000)} for p in paragraphs],
        "highlights": highlights,
        "alignment": alignment,
        "conflicts": conflicts,
        "gaps": gaps,
        "generated_at": now_iso(),
    }
    write_json(index_path, index)

    meta = {
        "case_id": case_id,
        "output_contract": list(CONTRACT_FIELDS),
        "contract_semantics": {
            "case_id": "固定案例编号，来自 case.json 的 id/case_id",
            "result": "主结果：逐候选判定清单 judgments + 覆盖率 coverage",
            "evidence": "每条判定的来源、定位、依据或差异记录",
            "status": "complete|partial|insufficient_evidence|input_error|failed",
            "uncertainties": "未报告、冲突、权限和适用边界等不确定项",
        },
        "judgment_schema": [
            "candidate_id", "observed_features", "verdict(应修改|应保留)",
            "contextual_function", "evidence[]", "handling_direction",
        ],
        "generated_at": now_iso(),
    }
    write_json(meta_path, meta)

    judgments = [{
        "candidate_id": c["id"],
        "observed_features": None,
        "verdict": None,
        "contextual_function": None,
        "evidence": [],
        "handling_direction": None,
        "protected_information": None,
    } for c in cands]
    report["result"] = {
        "judgments": judgments,
        "candidate_count": len(cands),
        "coverage": {"total": len(cands), "judged": 0, "missing": len(cands), "extra": 0, "duplicate": 0},
    }
    if not cands and not highlights:
        status = "insufficient_evidence"
        note = "no candidates and no docx anchors found"
    elif not cands:
        status = "insufficient_evidence"
        note = "no candidates found; docx has %d highlights" % len(highlights)
    else:
        status = "partial"
        note = "skeleton written; %d candidates pending judgment" % len(cands)
    if synthesized:
        note += " (candidate ids synthesized from highlights, verify against official list)"
    return commit(status, note)


# ---------------------------------------------------------------- 证据校验
def _get_judgments(result):
    if not isinstance(result, dict):
        return []
    r = result.get("result")
    if isinstance(r, dict):
        return r.get("judgments") or []
    if isinstance(r, list):
        return r
    return []


def _quote_in_index(quote, index):
    q = (quote or "").strip()
    if not q:
        return False
    if any(m in q for m in PLACEHOLDER_MARKERS):
        return True  # 显式占位符不算悬空
    haystacks = []
    for p in index.get("paragraphs", []):
        haystacks.append(p.get("text") or "")
    for h in index.get("highlights", []):
        haystacks.append(h.get("text") or "")
    for a in index.get("alignment", []):
        haystacks.append(a.get("sentence") or "")
        haystacks.append(a.get("context") or "")
        haystacks.append(a.get("quote") or "")
    return any(q in h for h in haystacks)


def _verify_locator(loc, quote, index):
    """对解析器生成的 pN[start:end] locator 做区间-引文一致性核验。

    返回 None（通过 / 无法自动核验）或错误描述。题面锚点（非该格式）跳过自动核验。
    """
    import re
    m = re.match(r"^p(\d+)\[(\d+):(\d+)\]$", (loc or "").strip())
    if not m:
        return None
    pidx, start, end = int(m.group(1)), int(m.group(2)), int(m.group(3))
    paragraphs = index.get("paragraphs", [])
    if pidx >= len(paragraphs):
        return "locator 段落越界：%s" % loc
    text = paragraphs[pidx].get("text") or ""
    if end > len(text) or start > end:
        return "locator 区间越界：%s" % loc
    if text[start:end] != (quote or ""):
        return "locator 区间文本与 quote 不一致：%s => %r" % (loc, text[start:end][:40])
    return None


def validate_evidence(result_path, index_path, work_dir):
    result, rerr = read_json(result_path)
    index, ierr = read_json(index_path)
    if rerr or ierr:
        report = {"ok": False, "issues": [
            "result_error: %s" % rerr, "index_error: %s" % ierr], "checked": 0}
        os.makedirs(work_dir, exist_ok=True)
        write_json(os.path.join(work_dir, "evidence_report.json"), report)
        return report

    issues = []
    judgments = _get_judgments(result)
    for j in judgments:
        cid = j.get("candidate_id")
        if j.get("verdict") not in VERDICTS:
            issues.append("%s: verdict 非二选一（须为 应修改/应保留），当前=%r" % (cid, j.get("verdict")))
        evs = j.get("evidence")
        if not isinstance(evs, list) or not evs:
            issues.append("%s: 缺 evidence（至少一条 locator+quote）" % cid)
            continue
        for i, e in enumerate(evs):
            loc = e.get("locator")
            quote = e.get("quote")
            if not loc:
                issues.append("%s.evidence[%d]: 缺 locator" % (cid, i))
            if quote in (None, ""):
                issues.append("%s.evidence[%d]: 缺 quote" % (cid, i))
            if quote and not _quote_in_index(quote, index):
                issues.append("%s.evidence[%d]: quote 未在材料索引中逐字命中: %r" % (cid, i, quote[:40]))
            if loc and quote and not any(m in quote for m in PLACEHOLDER_MARKERS):
                lerr = _verify_locator(loc, quote, index)
                if lerr:
                    issues.append("%s.evidence[%d]: %s" % (cid, i, lerr))
    report = {"ok": not issues, "issues": issues, "checked": len(judgments),
              "generated_at": now_iso()}
    os.makedirs(work_dir, exist_ok=True)
    write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


# ---------------------------------------------------------------- 一致性检查
def check_consistency(result_path, index_path, work_dir):
    result, rerr = read_json(result_path)
    index, ierr = read_json(index_path)
    issues, warnings = [], []

    if rerr:
        issues.append("result_error: %s" % rerr)
    if ierr:
        issues.append("index_error: %s" % ierr)
    if not isinstance(result, dict):
        issues.append("result root is not an object")
    else:
        for f in CONTRACT_FIELDS:
            if f not in result:
                issues.append("missing contract field: %s" % f)

    judgments = _get_judgments(result)
    cand_ids = [str(c.get("id")) for c in index.get("candidates", [])] if isinstance(index, dict) else []
    j_ids = [str(j.get("candidate_id")) for j in judgments]

    missing = [c for c in cand_ids if c not in j_ids]
    extra = [j for j in j_ids if j not in cand_ids]
    dupes = sorted({j for j in j_ids if j_ids.count(j) > 1})

    if missing:
        issues.append("候选缺失 %d 个: %s" % (len(missing), missing[:10]))
    if extra:
        issues.append("候选越界（扩大了范围）%d 个: %s" % (len(extra), extra[:10]))
    if dupes:
        issues.append("候选重复 %d 个: %s" % (len(dupes), dupes))

    null_verdicts = 0
    for j in judgments:
        cid = j.get("candidate_id")
        if j.get("verdict") not in VERDICTS:
            if j.get("verdict") is None:
                null_verdicts += 1
            else:
                issues.append("%s: verdict 非二选一: %r" % (cid, j.get("verdict")))
        for field in ("observed_features", "contextual_function", "handling_direction"):
            v = j.get(field)
            if v in (None, ""):
                issues.append("%s: 缺 %s" % (cid, field))
        if not isinstance(j.get("evidence"), list) or not j.get("evidence"):
            issues.append("%s: 缺 evidence" % cid)

    if isinstance(result, dict) and result.get("result") is not None and isinstance(result.get("result"), dict):
        result["result"]["coverage"] = {
            "total": len(cand_ids), "judged": len(judgments) - null_verdicts,
            "missing": len(missing), "extra": len(extra), "duplicate": len(dupes),
        }

    blob = json.dumps(result, ensure_ascii=False)
    uncertainties = result.get("uncertainties", []) if isinstance(result, dict) else []
    unc_blob = json.dumps(uncertainties, ensure_ascii=False)
    for m in PLACEHOLDER_MARKERS:
        if m in blob and m not in unc_blob:
            warnings.append("标记 %s 出现在结果中但未写入 uncertainties" % m)

    desired = ("complete" if (not issues and judgments and null_verdicts == 0
                              and not missing and not extra and not dupes) else None)
    if desired and isinstance(result, dict) and result.get("status") != "complete":
        warnings.append("status 应为 complete，当前=%s（merge 时自动提升）" % result.get("status"))

    report = {
        "ok": not issues,
        "issues": issues,
        "warnings": warnings,
        "coverage": {"total": len(cand_ids), "judged": len(judgments),
                     "null_verdicts": null_verdicts, "missing": missing,
                     "extra": extra, "duplicate": dupes},
        "desired_status": desired,
        "generated_at": now_iso(),
    }
    os.makedirs(work_dir, exist_ok=True)
    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# ---------------------------------------------------------------- 收口合并
def _collect_sources(result):
    seen, out = set(), []
    for j in _get_judgments(result):
        cid = j.get("candidate_id")
        for e in (j.get("evidence") or []):
            key = (cid, e.get("locator"), (e.get("quote") or "")[:80])
            if key in seen:
                continue
            seen.add(key)
            out.append({
                "candidate_id": cid,
                "locator": e.get("locator"),
                "quote": e.get("quote"),
                "role": e.get("role"),
            })
    return out


def _build_uncertainty_rollup(result, chk_rep):
    unc = result.get("uncertainties", [])
    by_type = {}
    for u in unc:
        if isinstance(u, dict):
            t = u.get("type") or "other"
            by_type[t] = by_type.get(t, 0) + 1
    unresolved = [m for m in PLACEHOLDER_MARKERS
                  if m in json.dumps(result, ensure_ascii=False)]
    return {
        "total": len(unc),
        "by_type": by_type,
        "unresolved_markers": unresolved,
        "has_open_issues": bool(chk_rep and (chk_rep.get("issues") or chk_rep.get("warnings"))),
    }


def merge_reports(result_path, work_dir):
    result, rerr = read_json(result_path)
    if rerr or not isinstance(result, dict):
        return {"ok": False, "error": "result unreadable: %s" % rerr}

    ev_rep, _ = read_json(os.path.join(work_dir, "evidence_report.json"))
    chk_rep, _ = read_json(os.path.join(work_dir, "check_report.json"))
    if chk_rep is None:
        check_consistency(result_path, os.path.join(work_dir, "material_index.json"), work_dir)
        chk_rep, _ = read_json(os.path.join(work_dir, "check_report.json"))

    result["sources"] = _collect_sources(result)
    result["uncertainty"] = _build_uncertainty_rollup(result, chk_rep)

    ev_ok = bool(ev_rep and ev_rep.get("ok"))
    chk_ok = bool(chk_rep and chk_rep.get("ok"))
    has_judgments = bool(_get_judgments(result))

    note_parts = []
    if ev_ok and chk_ok and has_judgments:
        result["status"] = "complete"
        result["status_reason"] = "all checks passed; %d candidates fully traced" % len(_get_judgments(result))
        note_parts.append("merge: promoted to complete")
    else:
        reasons = []
        if not ev_ok:
            reasons.append("evidence issues=%d" % (len((ev_rep or {}).get("issues", []))))
        if not chk_ok:
            reasons.append("check issues=%d" % (len((chk_rep or {}).get("issues", []))))
        if result.get("status") == "insufficient_evidence" and has_judgments:
            result["status"] = "partial"
        if result.get("status") not in ("complete", "input_error", "insufficient_evidence", "failed"):
            result["status"] = "partial"
        result["status_reason"] = "; ".join(reasons) or "open issues remain"
        note_parts.append("merge: kept %s" % result["status"])

    result["change_log"].append({"ts": now_iso(), "step": "merge", "note": "; ".join(note_parts)})
    result["uncertainty"]["has_open_issues"] = result["status"] in ("partial", "failed")
    _finish(result)
    write_json(result_path, result)
    return {"ok": result["status"] == "complete", "status": result["status"],
            "sources": len(result["sources"]), "uncertainty": result["uncertainty"]}


# ---------------------------------------------------------------- 最小自检
def _make_minimal_docx(path):
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           "<w:body>"
           "<w:p><w:r><w:t>这是引言句。</w:t></w:r>"
           '<w:r><w:rPr><w:highlight w:val="yellow"/></w:rPr><w:t>值得注意的是</w:t></w:r>'
           "<w:r><w:t>，该方法有效。</w:t></w:r></w:p>"
           "<w:p><w:r><w:t>方法按顺序执行。</w:t></w:r>"
           '<w:r><w:rPr><w:highlight w:val="yellow"/></w:rPr><w:t>首先</w:t></w:r>'
           "<w:r><w:t>采样，然后分析。</w:t></w:r></w:p>"
           "</w:body></w:document>")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", doc)


def selfcheck():
    import shutil
    import tempfile
    tmp = tempfile.mkdtemp(prefix="skill_selfcheck_")
    details = []
    ok = False
    try:
        input_dir = os.path.join(tmp, "input")
        output_dir = os.path.join(tmp, "output")
        work_dir = os.path.join(tmp, "work")
        os.makedirs(input_dir)
        case = {"id": "C99",
                "candidates": [{"id": "C99-1", "note": "强调语"}, {"id": "C99-2", "note": "顺序词"}]}
        write_json(os.path.join(input_dir, "case.json"), case)
        _make_minimal_docx(os.path.join(input_dir, "C99.docx"))

        rep = bootstrap_result(input_dir, output_dir, work_dir)
        assert rep["status"] == "partial", rep
        assert len(rep["result"]["judgments"]) == 2
        details.append("init: %d candidates, status=%s" % (len(rep["result"]["judgments"]), rep["status"]))

        result_path = os.path.join(output_dir, "result.json")
        result, _ = read_json(result_path)
        js = result["result"]["judgments"]
        js[0].update({
            "observed_features": "程度副词 + 评价性引导语",
            "verdict": "应修改",
            "contextual_function": "非因果限定的包装语",
            "evidence": [{"locator": "p0[6:12]", "quote": "值得注意的是", "role": "candidate_text"}],
            "handling_direction": "清理引导语，保留后接的因果限定句",
        })
        js[1].update({
            "observed_features": "顺序连接词",
            "verdict": "应保留",
            "contextual_function": "方法步骤顺序标记",
            "evidence": [{"locator": "p1[8:10]", "quote": "首先", "role": "candidate_text"}],
            "handling_direction": "保留顺序标记，确保方法顺序不丢失",
        })
        write_json(result_path, result)

        index_path = os.path.join(work_dir, "material_index.json")
        ev = validate_evidence(result_path, index_path, work_dir)
        assert ev["ok"], ev
        chk = check_consistency(result_path, index_path, work_dir)
        assert chk["ok"], chk
        mg = merge_reports(result_path, work_dir)
        assert mg["status"] == "complete", mg
        final, _ = read_json(result_path)
        assert final["status"] == "complete"
        details.append("evidence/check/merge: pass, promoted to complete")

        # 坏 JSON 降级
        bad_dir = os.path.join(tmp, "bad")
        os.makedirs(bad_dir)
        with open(os.path.join(bad_dir, "case.json"), "w", encoding="utf-8") as f:
            f.write("{not valid json")
        bad_out = os.path.join(tmp, "bad_out")
        bad_work = os.path.join(tmp, "bad_work")
        bad_rep = bootstrap_result(bad_dir, bad_out, bad_work)
        assert bad_rep["status"] == "input_error", bad_rep
        assert os.path.isfile(os.path.join(bad_out, "result.json"))
        details.append("bad-json degradation: input_error, result.json exists")

        ok = True
    except AssertionError as e:
        details.append("ASSERT_FAIL: %s" % e)
    except Exception as e:  # noqa: BLE001
        details.append("EXCEPTION: %s: %s" % (type(e).__name__, e))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {"ok": ok, "details": details, "generated_at": now_iso()}


if __name__ == "__main__":
    print(json.dumps(selfcheck(), ensure_ascii=False, indent=2))
