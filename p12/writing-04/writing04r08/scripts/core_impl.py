#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 语境化编辑判定 Skill 的共享实现（纯标准库）。

被 scripts/main.py 与 scripts/selftest.py 复用。本模块不产生科研判定内容，只负责：

  * 发现输入（case.json / task.md / *.docx / 候选清单）；
  * 从 Word 黄色高亮与候选清单抽取候选锚点，建立上下文索引（locator + 逐字 quote + 邻句）；
  * 落盘 result.json 骨架（status=partial，先落盘再增量）；
  * 校验逐项判定：字段齐全、二元判定合法、quote 逐字可回查、不越界、不改写；
  * 合并校验报告回 result.json，按完成度提升/降级 status；
  * 最小夹具自检（空输入 / 坏 JSON / 完整流程）。

设计约定：所有函数确定性强、只读不破坏原始材料；任何输入异常都降级为合法结果，
不抛未捕获异常。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

# WordprocessingML 命名空间
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

ALLOWED_VERDICTS = ("应修改", "应保留")
STATUS_CODES = ("complete", "partial", "insufficient_evidence", "input_error", "failed")
# 题目统一字段（不得改名/删除），外加本 Skill 固定附加字段
UNIFIED_FIELDS = ("case_id", "result", "evidence", "status", "uncertainties")
FIXED_FIELDS = ("deliverables", "sources", "uncertainty", "pending_human", "change_log",
                "version_limits", "errors", "degradations")

_SENT_SPLIT = re.compile(r"(?<=[。！？!?；;])")
_CAND_KEYS = ("candidates", "candidate_list", "candidateList", "candidate",
              "候选", "候选清单", "锚点", "anchors")


def now_ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def norm(s) -> str:
    """把任意文本折叠成单空格、去首尾空白的规范串，用于逐字比对。"""
    if s is None:
        return ""
    return re.sub(r"\s+", " ", str(s)).strip()


def read_text(path: str) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, UnicodeError, OSError):
            continue
    return ""


def read_json(path: str):
    t = read_text(path)
    if not t.strip():
        return None, "empty or unreadable"
    try:
        return json.loads(t), None
    except Exception as e:  # noqa: BLE001
        return None, "bad json: %s" % e


def write_json(path: str, obj) -> str:
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def sha256_text(s) -> str:
    return hashlib.sha256(str(s).encode("utf-8")).hexdigest()


def find_files(root: str, exts):
    out = []
    if not root or not os.path.isdir(root):
        return out
    for dirpath, _dirs, files in os.walk(root):
        for fn in files:
            if any(fn.lower().endswith(e.lower()) for e in exts):
                out.append(os.path.join(dirpath, fn))
    return sorted(out)


def split_sentences(text: str):
    parts = _SENT_SPLIT.split(text or "")
    return [p for p in (norm(x) for x in parts) if p]


# --------------------------------------------------------------------------- #
# Word (.docx) 解析：纯标准库 zipfile + ElementTree
# --------------------------------------------------------------------------- #
def _run_text(r) -> str:
    return "".join((t.text or "") for t in r.iter(W + "t"))


def _run_highlight(r):
    rpr = r.find(W + "rPr")
    if rpr is None:
        return None
    hl = rpr.find(W + "highlight")
    if hl is None:
        return None
    return hl.get(W + "val")


def _is_yellow(hl) -> bool:
    return bool(hl) and str(hl).lower() in ("yellow", "ffff00")


def extract_docx(path: str):
    """返回 (paragraphs, highlights, error)。

    paragraphs: [{"text": str, "index": int}, ...]
    highlights: [{"paragraph": int, "text": str, "color": str}, ...]
        连续黄色高亮 run 会合并成一个候选 span；无黄色高亮时回退到全部高亮。
    """
    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml")
    except Exception as e:  # noqa: BLE001
        return [], [], "docx open failed: %s" % e
    try:
        root = ET.fromstring(xml)
    except Exception as e:  # noqa: BLE001
        return [], [], "docx xml parse failed: %s" % e

    paragraphs = []
    all_highlights = []
    yellow_highlights = []
    for i, p in enumerate(root.iter(W + "p")):
        text = "".join((t.text or "") for t in p.iter(W + "t"))
        paragraphs.append({"text": text, "index": i})
        cur = None  # 当前连续高亮 span
        for r in p.iter(W + "r"):
            txt = _run_text(r)
            hl = _run_highlight(r)
            yellow = _is_yellow(hl)
            if (yellow or hl) and txt.strip():
                if cur is None:
                    cur = {"paragraph": i, "text": txt, "color": str(hl)}
                else:
                    cur["text"] += txt
            elif cur is not None and txt.strip():
                all_highlights.append(cur)
                if _is_yellow(cur.get("color")):
                    yellow_highlights.append(cur)
                cur = None
        if cur is not None:
            all_highlights.append(cur)
            if _is_yellow(cur.get("color")):
                yellow_highlights.append(cur)

    highlights = yellow_highlights if yellow_highlights else all_highlights
    return paragraphs, highlights, None


# --------------------------------------------------------------------------- #
# 输入发现与候选抽取
# --------------------------------------------------------------------------- #
def _walk_text(obj, key_path=""):
    """递归产出 (key_path, value)，只保留字符串或数字叶节点。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk_text(v, "%s.%s" % (key_path, k) if key_path else str(k))
    elif isinstance(obj, list):
        for idx, v in enumerate(obj):
            yield from _walk_text(v, "%s[%d]" % (key_path, idx))
    elif isinstance(obj, (str, int, float)):
        yield key_path, obj


def _find_case_id(data) -> str:
    if isinstance(data, dict):
        for k in ("case_id", "caseId", "id", "case", "编号"):
            v = data.get(k)
            if v is not None and isinstance(v, (str, int)):
                return str(v)
    return ""


def _infer_case_id_from_name(input_dir: str) -> str:
    if not os.path.isdir(input_dir):
        return ""
    for fn in sorted(os.listdir(input_dir)):
        m = re.match(r"^([CP]\d{1,2})\b", fn, re.I)
        if m:
            return m.group(1).upper()
    return ""


def _normalize_candidate_items(items):
    """把候选清单统一为 [{"id": str|None, "text": str}]。"""
    out = []
    if not isinstance(items, list):
        return out
    for it in items:
        if isinstance(it, str):
            s = it.strip()
            if not s:
                continue
            if re.match(r"^[CP]\d+-\d+$", s, re.I):
                out.append({"id": s.upper(), "text": ""})
            else:
                out.append({"id": None, "text": s})
        elif isinstance(it, dict):
            tid = None
            for k in ("id", "candidate_id", "candidateId", "编号", "no"):
                if isinstance(it.get(k), (str, int)):
                    tid = str(it[k])
                    break
            txt = ""
            for k in ("text", "quote", "expression", "锚点", "anchor", "highlight", "原文", "候选文本"):
                v = it.get(k)
                if isinstance(v, str) and v.strip():
                    txt = v
                    break
            if tid or txt:
                out.append({"id": tid, "text": txt, "extra": it})
    return out


def _collect_candidates(data):
    """从 case.json 递归收集候选清单，返回统一列表。"""
    collected = []
    if isinstance(data, dict):
        for k, v in data.items():
            if k.lower() in _CAND_KEYS or k in _CAND_KEYS:
                if isinstance(v, list):
                    collected.append(v)
            collected.extend(_collect_candidates(v))
    elif isinstance(data, list):
        for v in data:
            collected.extend(_collect_candidates(v))
    return collected


def discover_case(input_dir: str) -> dict:
    case = {
        "input_dir": input_dir,
        "case_id": "",
        "task_text": "",
        "case_data": None,
        "case_error": None,
        "docx_files": [],
        "txt_files": [],
        "json_files": [],
        "candidates_raw": [],
        "docx_highlights": [],
        "lock": "",
        "scope": "",
        "genre": "",
    }
    if not os.path.isdir(input_dir):
        case["case_error"] = "input dir missing: %s" % input_dir
        return case

    case_json = os.path.join(input_dir, "case.json")
    if os.path.isfile(case_json):
        data, err = read_json(case_json)
        case["case_data"] = data
        case["case_error"] = err
    task_md = os.path.join(input_dir, "task.md")
    if os.path.isfile(task_md):
        case["task_text"] = read_text(task_md)

    case["docx_files"] = find_files(input_dir, (".docx",))
    case["txt_files"] = find_files(input_dir, (".txt", ".md"))
    case["json_files"] = find_files(input_dir, (".json",))

    cid = _find_case_id(case["case_data"] or {})
    if not cid:
        cid = _infer_case_id_from_name(input_dir)
    case["case_id"] = cid or "unknown"

    # 候选清单
    cand_lists = _collect_candidates(case["case_data"] or {})
    # 优先取“最像候选清单”的列表：元素含 id 或文本
    best = None
    for lst in cand_lists:
        normed = _normalize_candidate_items(lst)
        if normed:
            if best is None or len(normed) >= len(best):
                best = normed
    case["candidates_raw"] = best or []

    # 锁定要求 / 编辑范围 / 体裁
    if isinstance(case["case_data"], dict):
        for kp, val in _walk_text(case["case_data"]):
            kl = kp.lower()
            if isinstance(val, str) and val.strip():
                if any(x in kl for x in ("锁定", "lock", "不可修改", "不可改动")):
                    case["lock"] = (case["lock"] + "\n" + val).strip()
                if any(x in kl for x in ("编辑范围", "scope", "作者范围", "范围")):
                    case["scope"] = (case["scope"] + "\n" + val).strip()
                if any(x in kl for x in ("体裁", "genre", "学科", "discipline")):
                    case["genre"] = (case["genre"] + "\n" + val).strip()
    return case


def _collect_sources(case: dict):
    """返回 (sources, combined_text)。sources 元素含 name/locator/text/kind。"""
    sources = []
    chunks = []
    for path in case["docx_files"]:
        paras, highlights, err = extract_docx(path)
        text = "\n".join(p["text"] for p in paras)
        if err:
            sources.append({"name": os.path.basename(path), "locator": "docx:" + os.path.basename(path),
                            "text": "", "kind": "docx", "error": err})
        if text.strip():
            sources.append({"name": os.path.basename(path), "locator": "docx:" + os.path.basename(path),
                            "text": text, "kind": "docx", "path": path})
            chunks.append(text)
        case["docx_highlights"].extend(
            {"paragraph": h["paragraph"], "text": h["text"], "color": h.get("color", ""),
             "locator": "docx:%s#p%d" % (os.path.basename(path), h["paragraph"])}
            for h in highlights)
    for path in case["txt_files"]:
        if os.path.basename(path).lower() in ("case.json", "task.md"):
            continue
        t = read_text(path)
        if t.strip():
            sources.append({"name": os.path.basename(path), "locator": "txt:" + os.path.basename(path),
                            "text": t, "kind": "txt", "path": path})
            chunks.append(t)
    # case.json 中的长文本字段（可能内联全文）；阈值 20 以捕获短材料字段，
    # 同时跳过 case_id/编号/hash 等短元数据。
    if isinstance(case.get("case_data"), dict):
        for kp, val in _walk_text(case["case_data"]):
            if isinstance(val, str) and len(val) > 20:
                sources.append({"name": "case.json#" + kp, "locator": "case.json#" + kp,
                                "text": val, "kind": "inline"})
                chunks.append(val)
    return sources, "\n".join(chunks)


def _locate_sentence(combined: str, quote: str):
    """在全文里定位含 quote 的句子，返回 (index, sentence)。"""
    q = norm(quote)
    if not q or not norm(combined):
        return None, None
    sentences = split_sentences(combined)
    for i, s in enumerate(sentences):
        if q in norm(s):
            return i, s
    # 退一步：允许跨句 quote，回退到段落级定位
    if q in norm(combined):
        return None, q
    return None, None


def _locate_quote(sources, combined: str, quote: str):
    """定位 quote：返回 (locator, sentence_index, sentence, para_text)。

    locator 优先指到具体来源 + 段落号，如 docx:C01.docx#p3 或 case.json#manuscript#p0；
    无法定位时返回空串，交由上层标 [无法解析]。
    """
    q = norm(quote)
    if not q:
        return "", None, None, None
    sent_idx, sent = _locate_sentence(combined, quote)
    for s in sources:
        st = s.get("text", "")
        if not st:
            continue
        for pi, para in enumerate(re.split(r"\n+", st)):
            if q in norm(para):
                loc = "%s#p%d" % (s.get("locator", ""), pi)
                return loc, sent_idx, sent, para.strip()
    return "", sent_idx, sent, None


def build_candidates(input_dir: str):
    """返回 (case, candidates, context_index)。"""
    case = discover_case(input_dir)
    sources, combined = _collect_sources(case)

    raw = list(case["candidates_raw"])
    if not raw and case["docx_highlights"]:
        raw = [{"id": None, "text": h["text"], "locator": h.get("locator", "")}
               for h in case["docx_highlights"]]

    prefix = case["case_id"] if case["case_id"] and case["case_id"] != "unknown" else "CASE"
    candidates = []
    for idx, c in enumerate(raw):
        cid = c.get("id") or "%s-%d" % (prefix, idx + 1)
        quote = c.get("text", "").strip()
        locator = c.get("locator") or ""
        found_loc, sent_idx, sentence, para = _locate_quote(sources, combined, quote)
        if not locator and found_loc:
            locator = found_loc
        context_before, context_after = [], []
        if sent_idx is not None:
            sents = split_sentences(combined)
            context_before = sents[max(0, sent_idx - 2):sent_idx]
            context_after = sents[sent_idx + 1:sent_idx + 3]
        candidates.append({
            "candidate_id": cid,
            "quote": quote,
            "locator": locator,
            "sentence": sentence or "",
            "context_before": context_before,
            "context_after": context_after,
            "paragraph": para or "",
            "note": "" if quote else "候选无原文文本，需人工从原稿定位",
        })

    context_index = {
        "case_id": case["case_id"],
        "input_sha256": sha256_text(combined) if combined else "",
        "sources": [{"name": s["name"], "locator": s["locator"],
                     "char_count": len(s.get("text", "")), "text_sha256": sha256_text(s.get("text", "")),
                     "error": s.get("error", "")} for s in sources],
        "candidates": candidates,
        "combined_text": combined,
        "lock_requirements": case["lock"],
        "edit_scope": case["scope"],
        "genre": case["genre"],
    }
    return case, candidates, context_index


# --------------------------------------------------------------------------- #
# 输出契约 / 骨架落盘
# --------------------------------------------------------------------------- #
def detect_output_contract(case_data) -> dict:
    """提取题目 output_contract；无显式字段时回退到统一字段约定。"""
    if isinstance(case_data, dict):
        oc = case_data.get("output_contract")
        if isinstance(oc, dict):
            return dict(oc)
        if isinstance(oc, list):
            return {k: None for k in oc if isinstance(k, str)}
    return {k: None for k in UNIFIED_FIELDS}


def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    case, candidates, ctx = build_candidates(input_dir)
    case_id = case["case_id"] if case["case_id"] else "unknown"

    contract = detect_output_contract(case.get("case_data"))
    result = {
        "case_id": case_id,
        "status": "partial",
        "deliverables": [],
        "result": [],
        "evidence": [],
        "sources": [],
        "uncertainties": [],
        "uncertainty": {"conflicts": [], "missing": [], "unresolved": []},
        "pending_human": [],
        "change_log": [{"ts": now_ts(), "step": "init", "note": "落盘 result.json 骨架（先落盘再增量）"}],
        "version_limits": {
            "model": "unknown",
            "seed": "unknown",
            "input_sha256": ctx.get("input_sha256", ""),
            "runtime_seconds": 0,
            "tool_permissions": "not_recorded",
        },
        "errors": [],
        "degradations": [],
    }

    for c in candidates:
        result["result"].append({
            "candidate_id": c["candidate_id"],
            "verdict": None,
            "observed_features": "",
            "contextual_function": "",
            "evidence": {
                "locator": c.get("locator", ""),
                "quote": c.get("quote", ""),
                "context_quote": c.get("sentence", ""),
            },
            "handling_direction": "",
            "protected_info": "",
        })
        result["evidence"].append({
            "candidate_id": c["candidate_id"],
            "locator": c.get("locator", ""),
            "quote": c.get("quote", ""),
            "basis": "",
        })

    if not candidates:
        result["status"] = "insufficient_evidence"
        result["uncertainties"].append("未发现候选清单或 Word 高亮锚点，无法执行逐项判定")

    if case.get("case_error") and not candidates:
        result["status"] = "input_error"
        result["errors"].append(case["case_error"])

    write_json(os.path.join(work_dir, "context_index.json"), ctx)
    write_json(os.path.join(work_dir, "material_index.json"),
               {"case_id": case_id, "sources": ctx["sources"], "candidates": candidates})
    write_json(os.path.join(work_dir, "contract_meta.json"),
               {"case_id": case_id, "output_contract": contract,
                "fixed_fields": list(FIXED_FIELDS),
                "unified_fields": list(UNIFIED_FIELDS)})
    out_path = write_json(os.path.join(output_dir, "result.json"), result)
    result["deliverables"] = [out_path]
    write_json(out_path, result)
    return {"case_id": case_id, "status": result["status"], "candidate_count": len(candidates),
            "source_count": len(ctx["sources"]), "output": out_path}


# --------------------------------------------------------------------------- #
# 证据溯源校验（逐项 + 逐字 quote）
# --------------------------------------------------------------------------- #
def _load_result(path: str):
    obj, err = read_json(path)
    if err:
        return None, err
    return obj, None


def _index_ids(index: dict):
    if not isinstance(index, dict):
        return set(), []
    cands = index.get("candidates") or []
    ids = set()
    for c in cands:
        if isinstance(c, dict) and c.get("candidate_id"):
            ids.add(c["candidate_id"])
    return ids, cands


def validate_evidence(result_path: str, index_path: str, work_dir: str) -> dict:
    """逐项校验：字段齐全 + 二元判定 + quote 逐字可回查 + 不越界。"""
    result, err = _load_result(result_path)
    index, ierr = read_json(index_path)
    if err:
        return _report("evidence", False, [err], {"error": err})
    if ierr:
        return _report("evidence", False, ["index 读取失败: %s" % ierr], {"error": ierr})

    ids, cands = _index_ids(index)
    combined = norm(index.get("combined_text", ""))
    issues = []
    rows = result.get("result") if isinstance(result, dict) else None
    if not isinstance(rows, list):
        return _report("evidence", False, ["result.result 缺失或不是列表"], {})

    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            issues.append("存在非对象条目")
            continue
        cid = row.get("candidate_id", "")
        if not cid:
            issues.append("存在缺 candidate_id 的条目")
            continue
        if cid in seen:
            issues.append("候选编号重复: %s" % cid)
        seen.add(cid)
        if ids and cid not in ids:
            issues.append("越界：输出出现输入候选清单之外的编号 %s" % cid)
        verdict = row.get("verdict")
        if verdict not in ALLOWED_VERDICTS:
            issues.append("%s: verdict 必须为 应修改/应保留（当前=%s）" % (cid, verdict))
        for field in ("observed_features", "contextual_function", "handling_direction"):
            if not norm(row.get(field)):
                issues.append("%s: 缺字段 %s" % (cid, field))
        ev = row.get("evidence") or {}
        quote = norm(ev.get("quote", ""))
        if not quote:
            issues.append("%s: evidence.quote 缺失" % cid)
        elif combined and quote not in combined:
            issues.append("%s: evidence.quote 非原文逐字（无法在材料中回查）" % cid)
        if not norm(ev.get("locator")):
            issues.append("%s: evidence.locator 缺失" % cid)

    # 缺覆盖（在 check 中细查；这里只提示）
    missing = sorted(ids - seen) if ids else []
    ok = not issues
    return _report("evidence", ok, issues,
                   {"checked": len(rows), "missing_in_result": missing, "known_ids": sorted(ids)})


def check_consistency(result_path: str, index_path: str, work_dir: str) -> dict:
    """结构一致性：全覆盖、无越界、无改写、status 诚实。"""
    result, err = _load_result(result_path)
    index, ierr = read_json(index_path)
    if err:
        return _report("check", False, [err], {"error": err})
    if ierr:
        return _report("check", False, ["index 读取失败: %s" % ierr], {"error": ierr})

    ids, cands = _index_ids(index)
    issues = []
    rows = result.get("result") if isinstance(result, dict) else None
    if not isinstance(rows, list):
        return _report("check", False, ["result.result 缺失或不是列表"], {})

    seen = [r.get("candidate_id") for r in rows if isinstance(r, dict) and r.get("candidate_id")]
    if ids:
        missing = sorted(ids - set(seen))
        extra = sorted(set(seen) - ids)
        if missing:
            issues.append("缺项：输入候选未覆盖 %s" % ", ".join(missing))
        if extra:
            issues.append("越界：输出多出输入候选 %s（R3 越界处理）" % ", ".join(extra))
    if len(seen) != len(set(seen)):
        issues.append("存在重复候选编号")

    # 改写检测：输出不应包含对原句的改写稿
    rewrite_keys = ("rewrite", "改写", "rewritten", "改写稿", "替换为")
    for i, row in enumerate(rows):
        if isinstance(row, dict):
            for rk in rewrite_keys:
                if norm(row.get(rk)):
                    issues.append("row[%d] 含改写字段 %s：不得改写原文" % (i, rk))

    # 应保留项必须有 protected_info（R3 边界保护）
    for row in rows:
        if isinstance(row, dict) and row.get("verdict") == "应保留" and not norm(row.get("protected_info")):
            issues.append("%s: 应保留但未说明保护内容（protected_info）" % row.get("candidate_id", "?"))

    ok = not issues
    return _report("check", ok, issues, {"rows": len(rows), "known_ids": sorted(ids)})


def _report(kind: str, ok: bool, issues, detail) -> dict:
    return {"kind": kind, "ok": ok, "issues": issues, "detail": detail, "ts": now_ts()}


def merge_reports(result_path: str, work_dir: str) -> dict:
    """把 evidence/check 报告合并回 result.json，回填 sources/uncertainty/status。"""
    result, err = _load_result(result_path)
    if err or not isinstance(result, dict):
        return {"ok": False, "error": err or "result 不可读"}
    ev = read_json(os.path.join(work_dir, "report_evidence.json"))
    chk = read_json(os.path.join(work_dir, "report_check.json"))
    ev_obj = ev[0] if isinstance(ev, tuple) and not ev[1] and ev[0] else {}
    chk_obj = chk[0] if isinstance(chk, tuple) and not chk[1] and chk[0] else {}

    all_issues = []
    if isinstance(ev_obj, dict) and ev_obj.get("issues"):
        all_issues.extend(ev_obj["issues"])
    if isinstance(chk_obj, dict) and chk_obj.get("issues"):
        all_issues.extend(chk_obj["issues"])

    result.setdefault("uncertainties", [])
    result.setdefault("uncertainty", {"conflicts": [], "missing": [], "unresolved": []})
    result.setdefault("pending_human", [])
    result.setdefault("errors", [])
    result.setdefault("sources", [])
    result.setdefault("change_log", [])

    # 回填 sources（来自 context_index）
    idx, _ = read_json(os.path.join(work_dir, "context_index.json"))
    if isinstance(idx, dict):
        existing = {s.get("locator") for s in result.get("sources", []) if isinstance(s, dict)}
        for s in idx.get("sources", []):
            if isinstance(s, dict) and s.get("locator") and s.get("locator") not in existing:
                result["sources"].append({"locator": s["locator"], "char_count": s.get("char_count"),
                                          "text_sha256": s.get("text_sha256", "")})
                existing.add(s.get("locator"))

    for it in all_issues:
        if isinstance(it, str) and it not in result["uncertainties"]:
            result["uncertainties"].append(it)

    # 状态提升/降级
    verdicts_ok = all(isinstance(r, dict) and r.get("verdict") in ALLOWED_VERDICTS
                      for r in result.get("result", []))
    has_rows = bool(result.get("result"))
    ev_ok = bool(ev_obj.get("ok")) if isinstance(ev_obj, dict) else False
    chk_ok = bool(chk_obj.get("ok")) if isinstance(chk_obj, dict) else False
    if result.get("status") in ("insufficient_evidence", "input_error"):
        pass  # 保持诚实，不强行提升
    elif has_rows and verdicts_ok and ev_ok and chk_ok and not all_issues:
        result["status"] = "complete"
    else:
        result["status"] = "partial"

    result["change_log"].append({
        "ts": now_ts(), "step": "merge",
        "note": "evidence_ok=%s check_ok=%s issues=%d status=%s" % (
            ev_ok, chk_ok, len(all_issues), result["status"]),
    })
    write_json(result_path, result)
    return {"ok": True, "status": result["status"], "issue_count": len(all_issues),
            "output": result_path}


# --------------------------------------------------------------------------- #
# 最小夹具自检
# --------------------------------------------------------------------------- #
def _make_fixture_case(tmpdir: str) -> str:
    case_dir = os.path.join(tmpdir, "input")
    os.makedirs(case_dir, exist_ok=True)
    case = {
        "case_id": "C01",
        "genre": "医学文献综述",
        "lock": "临床适用范围与证据限制不得删除或削弱",
        "scope": "仅复核脚本命中候选，不改写、不扩大范围",
        "candidates": [
            {"id": "C01-1", "text": "值得注意的是"},
            {"id": "C01-2", "text": "可能提示"},
        ],
        "manuscript": "值得注意的是，本综述纳入的观察性研究可能提示治疗获益，但尚不能确立因果。"
                      "上述结论仅适用于特定人群。",
    }
    write_json(os.path.join(case_dir, "case.json"), case)
    with open(os.path.join(case_dir, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 语境判别测试\n")
    return case_dir


def _fill_valid_result(result_path: str, index_path: str) -> None:
    result, _ = read_json(result_path)
    idx, _ = read_json(index_path)
    quotes = {c["candidate_id"]: c["quote"] for c in (idx or {}).get("candidates", [])}
    for row in result.get("result", []):
        cid = row["candidate_id"]
        row["verdict"] = "应保留" if "可能" in cid else "应修改"
        row["observed_features"] = "程度/连接类 AI 式表达"
        row["contextual_function"] = "承担证据限定与边界功能" if "可能" in cid else "纯连接语"
        row["handling_direction"] = "保留其证据边界" if "可能" in cid else "可删除连接语，不损失信息"
        row["protected_info"] = "证据限定" if "可能" in cid else ""
        row["evidence"]["quote"] = quotes.get(cid, "")
    write_json(result_path, result)


def selfcheck() -> dict:
    tmp = tempfile.mkdtemp(prefix="ctxjudge_selftest_")
    try:
        case_dir = _make_fixture_case(tmp)
        out_dir = os.path.join(tmp, "output")
        work_dir = os.path.join(tmp, "work")
        checks = []

        # 1) 完整流程
        boot = bootstrap_result(case_dir, out_dir, work_dir)
        checks.append(("bootstrap", boot.get("candidate_count") == 2))
        rp = os.path.join(out_dir, "result.json")
        ip = os.path.join(work_dir, "context_index.json")
        _fill_valid_result(rp, ip)
        ev = validate_evidence(rp, ip, work_dir)
        chk = check_consistency(rp, ip, work_dir)
        write_json(os.path.join(work_dir, "report_evidence.json"), ev)
        write_json(os.path.join(work_dir, "report_check.json"), chk)
        checks.append(("validate_ok", bool(ev.get("ok"))))
        checks.append(("check_ok", bool(chk.get("ok"))))
        merged = merge_reports(rp, work_dir)
        checks.append(("merge_complete", merged.get("status") == "complete"))

        # 2) 空输入目录
        empty_dir = os.path.join(tmp, "empty")
        os.makedirs(empty_dir, exist_ok=True)
        empty_out = os.path.join(tmp, "empty_out")
        empty_work = os.path.join(tmp, "empty_work")
        eb = bootstrap_result(empty_dir, empty_out, empty_work)
        checks.append(("empty_status", eb.get("status") in ("insufficient_evidence", "input_error")))

        # 3) 坏 JSON
        bad_dir = os.path.join(tmp, "bad")
        os.makedirs(bad_dir, exist_ok=True)
        with open(os.path.join(bad_dir, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ not valid json")
        bad_out = os.path.join(tmp, "bad_out")
        bad_work = os.path.join(tmp, "bad_work")
        bb = bootstrap_result(bad_dir, bad_out, bad_work)
        checks.append(("bad_json_no_crash", bb.get("status") in ("insufficient_evidence", "input_error", "partial")))

        ok = all(passed for _, passed in checks)
        return {"ok": ok, "checks": [{"name": n, "ok": p} for n, p in checks], "tmp": tmp}
    finally:
        # 自检夹具是临时目录，清理失败也不影响结果
        try:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass
