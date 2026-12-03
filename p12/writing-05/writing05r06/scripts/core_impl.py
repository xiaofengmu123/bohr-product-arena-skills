#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 讨论起草守卫 Skill 的共享实现（纯标准库）。

被 scripts/main.py 与 scripts/selftest.py 复用。职责：
- 输入发现与容错解析（utf-8-sig / 坏 JSON / 超限跳过）
- 骨架落盘（result.json / material_index.json / plan.json / sentence_model.json）
- 认识论层级与证据校验（locator + 逐字 quote）
- 冗余防御性表达检查（hedge / defect 词表）
- 报告合并与最小夹具自检

本模块不生成科研内容，只做骨架、校验、检查与合并。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import time

# ---------------------------------------------------------------------------
# 常量：认识论层级与词表
# ---------------------------------------------------------------------------

TIERS = (
    "finding",              # 研究实际观察/测得、材料有记录的结果
    "boundary",             # 设计边界与适用范围（中性陈述）
    "negative_result",      # 材料报告的阴性/无效结果
    "limitation_reported",  # 材料明确标注、且有依据的真实限制
    "open_question",        # 提纲标注待核实/材料未答的问题
    "future_work",          # 未来建议
    "unsupported_caveat",   # 无材料支持的退让/笼统设防（应删除或改写）
    "external",             # 文献/背景知识（材料允许引用）
)

STRENGTHS = ("确定", "限定成立", "建议", "待确认", "未定")

# 需要证据的层级：来源缺失时记 warning（不自动判错，让 LLM 补或标 [无法解析]）
TIERS_REQUIRE_SOURCE = ("finding", "boundary", "negative_result",
                        "limitation_reported", "external")

UNRESOLVED_QUOTE = "[无法解析]"

# 弱化/设防词（防御性表达信号）。finding 句出现 2 个及以上时告警。
HEDGE_WORDS = (
    "可能", "或许", "也许", "大概", "似乎", "未必", "不排除", "无法排除",
    "未能排除", "尚不清楚", "尚不明确", "尚需", "尚待", "有待", "有待进一步",
    "可能受", "可能受到", "可能不", "难以排除", "不能排除", "不确定", "不明确",
    "可能没有", "可能影响", "可能限制", "待证实", "待验证", "有待商榷", "尚难",
)

# 缺陷化句式：open_question / future_work / boundary 句命中即判为"把待核实/建议/边界写成缺陷"。
DEFECT_PATTERNS = (
    re.compile(r"存在.{0,10}(缺陷|不足|局限|短板|弊端)"),
    re.compile(r"(缺陷|不足|局限|短板|弊端)\s*(在于|是)"),
    re.compile(r"本研究.{0,14}(缺陷|不足|局限|短板|弊端)"),
    re.compile(r"(具有|带有|存在).{0,8}(局限性|局限)"),
    re.compile(r"(不能|无法|难以|很难)(外推|推广|泛化|排除|得出)"),
)

# 范围检测上下文词
_RANGE_CTX = ("字", "词", "范围", "篇幅", "字符", "字数", "word", "char",
              "length", "range", "words")

MAX_FILE_BYTES = 2 * 1024 * 1024          # 单文件大小上限
MAX_CONTENT_CHARS = 200 * 1024            # 单材料入库文本上限
DELIVERABLE_NAME = "discussion.md"        # 正文文件名


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def norm_text(s):
    """去空白后用于逐字匹配的中性文本。"""
    return re.sub(r"\s+", "", s or "")


def read_text_tolerant(path):
    """按常见编码容错解码，绝不抛 UnicodeDecodeError。"""
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeError:
            pass
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeError:
            continue
    return data.decode("utf-8", errors="replace")


def load_json_file(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except Exception:
        return None


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _classify_kind(path):
    base = os.path.basename(path).lower()
    if base == "case.json":
        return "case_input"
    if base == "task.md":
        return "task"
    if base.endswith((".md", ".txt", ".json", ".jsonl", ".csv", ".tsv")):
        return "material"
    return "other"


def iter_files(root):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            yield os.path.join(dirpath, fn)


# ---------------------------------------------------------------------------
# 输入发现与解析
# ---------------------------------------------------------------------------

def build_material_index(input_dir):
    files = []
    if not os.path.isdir(input_dir):
        return files
    for p in iter_files(input_dir):
        rel = os.path.relpath(p, input_dir).replace(os.sep, "/")
        try:
            st = os.stat(p)
        except OSError as e:
            files.append({"path": rel, "abs": p, "kind": _classify_kind(p),
                          "skipped": True, "reason": str(e)})
            continue
        if st.st_size > MAX_FILE_BYTES:
            files.append({"path": rel, "abs": p, "kind": _classify_kind(p),
                          "bytes": st.st_size, "skipped": True,
                          "reason": "over-size > %d bytes" % MAX_FILE_BYTES})
            continue
        try:
            text = read_text_tolerant(p)
        except OSError as e:
            files.append({"path": rel, "abs": p, "kind": _classify_kind(p),
                          "bytes": st.st_size, "skipped": True, "reason": str(e)})
            continue
        files.append({
            "path": rel, "abs": p, "kind": _classify_kind(p),
            "bytes": st.st_size, "sha256": sha256_of(p),
            "content": text[:MAX_CONTENT_CHARS],
            "truncated": len(text) > MAX_CONTENT_CHARS,
        })
    return files


def load_first_case(files):
    for f in files:
        if f.get("skipped"):
            continue
        if f.get("kind") == "case_input" or os.path.basename(f.get("path", "")) == "case.json":
            try:
                obj = json.loads(f.get("content", "{}"))
            except Exception:
                return {}
            if isinstance(obj, dict):
                return obj
    return {}


def extract_case_id(case, files):
    if isinstance(case, dict):
        for key in ("case_id", "id", "challenge_id"):
            v = case.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
    for f in files:
        if not f.get("skipped") and os.path.basename(f.get("path", "")) == "case.json":
            return os.path.splitext(os.path.basename(f["path"]))[0]
    return "unknown_case"


def extract_output_contract(case):
    if isinstance(case, dict) and isinstance(case.get("output_contract"), dict):
        return dict(case["output_contract"])
    if isinstance(case, dict) and isinstance(case.get("output_contract"), list):
        return {k: None for k in case["output_contract"]}
    return {"deliverable": None}


_RANGE_RE = re.compile(
    r"(\d{1,6})\s*[-–—~至到]\s*(\d{1,6})\s*(千)?\s*(字|词|字符|单词|words?|characters?|chars?)?",
    re.IGNORECASE)


def detect_word_range(files):
    for f in files:
        if f.get("skipped"):
            continue
        text = f.get("content", "") or ""
        for line in text.splitlines():
            low = line.lower()
            if not any(k in low for k in _RANGE_CTX):
                continue
            m = _RANGE_RE.search(line)
            if m:
                mn = int(m.group(1))
                mx = int(m.group(2))
                if m.group(3) == "千":
                    mn, mx = mn * 1000, mx * 1000
                unit = (m.group(4) or "字").lower()
                if unit in ("word", "words"):
                    unit = "word"
                elif unit in ("char", "chars", "character", "characters"):
                    unit = "char"
                elif unit in ("词", "单词"):
                    unit = "word"
                else:
                    unit = "char"
                return {"min": mn, "max": mx, "unit": unit,
                        "raw": line.strip()[:160]}
    return None


def detect_style(files):
    hits = []
    for f in files:
        if f.get("skipped"):
            continue
        text = f.get("content", "") or ""
        for m in re.finditer(r"(文体|风格|语气|语言|体裁|语体|style|tone|register)[:：\s]*([^\n]{0,80})",
                             text, re.IGNORECASE):
            snippet = m.group(0).strip()
            if snippet and snippet not in hits:
                hits.append(snippet[:160])
        if len(hits) >= 10:
            break
    return hits[:10]


_OUTLINE_MARKERS = ("待核实", "待确认", "待核", "已核实", "已确认", "未核实",
                    "建议", "限制", "边界", "阴性", "未来", "尚需", "待研究")


def detect_outline_statuses(files):
    out = []
    for f in files:
        if f.get("skipped"):
            continue
        text = f.get("content", "") or ""
        for marker in _OUTLINE_MARKERS:
            idx = text.find(marker)
            if idx >= 0:
                start = max(0, idx - 20)
                end = min(len(text), idx + 40)
                out.append({"file": f.get("path"), "marker": marker,
                            "snippet": text[start:end].replace("\n", " ")})
                if len(out) >= 60:
                    return out
    return out


def extract_requirements(files):
    return {
        "style": detect_style(files),
        "word_range": detect_word_range(files),
    }


# ---------------------------------------------------------------------------
# Step 0：骨架落盘
# ---------------------------------------------------------------------------

def bootstrap_result(input_dir, output_dir, work_dir):
    for d in (output_dir, work_dir):
        os.makedirs(d, exist_ok=True)
    ts = now_iso()
    files = build_material_index(input_dir)
    case = load_first_case(files)
    case_id = extract_case_id(case, files)
    oc = extract_output_contract(case)
    requirements = extract_requirements(files)

    index = {
        "case_id": case_id,
        "generated_at": ts,
        "files": files,
        "requirements": requirements,
        "output_contract": list(oc.keys()),
        "outline_statuses": detect_outline_statuses(files),
    }
    write_json(os.path.join(work_dir, "material_index.json"), index)

    plan = {"case_id": case_id, "outline_points": [],
            "rewrite_rules_applied": [], "notes": []}
    write_json(os.path.join(work_dir, "plan.json"), plan)

    sentence_model = {"case_id": case_id, "sections": [], "discarded": []}
    write_json(os.path.join(work_dir, "sentence_model.json"), sentence_model)

    usable = [f for f in files if not f.get("skipped")]
    has_input = bool(usable)
    status = "partial" if has_input else "insufficient_evidence"

    result = {"case_id": case_id, "status": status}
    for k in oc:
        result[k] = None
    result["deliverable"] = os.path.join(output_dir, DELIVERABLE_NAME)
    result.update({
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [{"ts": ts, "step": "init",
                        "note": "骨架落盘，status=%s，材料文件 %d 个" % (status, len(usable))}],
        "errors": [],
        "degradations": [],
        "runtime": {
            "started_at": ts,
            "ended_at": None,
            "input_hashes": {f["path"]: f.get("sha256")
                             for f in files if f.get("sha256")},
        },
    })
    if not has_input:
        result["uncertainty"].append("输入目录为空或无可解析文件，无法起草讨论正文")
    if isinstance(case, dict) and not case:
        result["degradations"].append("case.json 不可解析或为空对象，已按缺省契约处理")
    write_json(os.path.join(output_dir, "result.json"), result)
    return result


# ---------------------------------------------------------------------------
# 证据校验（evidence）
# ---------------------------------------------------------------------------

def _content_by_locator(locator, index):
    path = (locator or "").split("#")[0].strip()
    if not path:
        return None
    for f in index.get("files", []):
        if f.get("path") == path or f.get("abs", "").endswith(path):
            return f.get("content")
    return None


def validate_evidence(model_path, index_path, work_dir):
    model = load_json_file(model_path) or {}
    index = load_json_file(index_path) or {}
    errors, warnings = [], []
    seen_ids = set()
    total, with_source, unresolved = 0, 0, 0

    for sec in model.get("sections", []):
        for s in sec.get("sentences", []):
            total += 1
            sid = s.get("id")
            if sid in seen_ids:
                errors.append("sentence id 重复：%s" % sid)
            seen_ids.add(sid)

            tier = s.get("tier")
            if tier not in TIERS:
                errors.append("sentence %s 的 tier 非法：%r" % (sid, tier))
            if s.get("strength") not in STRENGTHS:
                errors.append("sentence %s 的 strength 非法：%r" % (sid, s.get("strength")))

            src = s.get("source") or {}
            locator = src.get("locator")
            quote = src.get("quote")
            if tier in TIERS_REQUIRE_SOURCE:
                if not locator or not quote:
                    errors.append("sentence %s（tier=%s）缺 locator 或 quote" % (sid, tier))
                    continue
                with_source += 1
                if quote == UNRESOLVED_QUOTE:
                    unresolved += 1
                    warnings.append("sentence %s 的 quote 标 [无法解析]，已入 uncertainty" % sid)
                else:
                    content = _content_by_locator(locator, index)
                    if content is None:
                        errors.append("sentence %s 的 locator 未命中材料：%s" % (sid, locator))
                    elif norm_text(quote) not in norm_text(content):
                        errors.append("sentence %s 的 quote 未在材料原文中找到（非逐字）：%s"
                                      % (sid, quote[:60]))

    report = {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "stats": {"total_sentences": total, "with_source": with_source,
                  "unresolved": unresolved},
    }
    os.makedirs(work_dir, exist_ok=True)
    write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


# ---------------------------------------------------------------------------
# 防御性表达 / 事实强度 / 字数 / 契约检查（check）
# ---------------------------------------------------------------------------

def _count_hedges(text):
    n = 0
    for w in HEDGE_WORDS:
        n += text.count(w)
    return n


def _check_sentence_defect(s, errors, warnings):
    tier = s.get("tier")
    text = s.get("text", "")
    sid = s.get("id", "?")
    if tier in ("open_question", "future_work", "boundary"):
        for pat in DEFECT_PATTERNS:
            if pat.search(text):
                errors.append(
                    "sentence %s（tier=%s）疑似把待核实/建议/边界写成缺陷：%s"
                    % (sid, tier, text[:60]))
                return
    if tier == "finding":
        n = _count_hedges(text)
        if n >= 2:
            warnings.append(
                "sentence %s（tier=finding）含 %d 个弱化词，疑似过度设防：%s"
                % (sid, n, text[:60]))
        elif re.search(r"可能(存在|受|并非|并不|没有|不)", text):
            warnings.append(
                "sentence %s（tier=finding）含可能弱化表达，建议复核是否有据：%s"
                % (sid, text[:60]))


def _count_body(text, unit):
    if unit in ("word",):
        return len(re.findall(r"\w+", text))
    return len(re.findall(r"[\u4e00-\u9fff]", text)) or len(re.sub(r"\s", "", text))


def check_consistency(draft_path, model_path, work_dir,
                      index_path=None, result_path=None):
    errors, warnings = [], []
    draft = ""
    if os.path.exists(draft_path):
        try:
            draft = read_text_tolerant(draft_path)
        except OSError as e:
            errors.append("无法读取正文：%s" % e)
    else:
        errors.append("正文缺失：%s" % draft_path)

    model = load_json_file(model_path) or {}
    index = load_json_file(index_path) if index_path else {}
    result = load_json_file(result_path) if result_path else {}

    # 1. 正文基本可用性
    stripped = re.sub(r"\s", "", draft)
    if draft and len(stripped) < 100:
        errors.append("正文过短（去空白 %d 字符），疑似未成稿" % len(stripped))
    if draft and draft.strip().startswith(("- ", "* ", "1. ")) and draft.count("\n") > 4:
        warnings.append("正文疑似提纲式列表，请确认已是完整段落正文")

    # 2. 逐句检查
    sentence_count = 0
    unsupported_in_draft = 0
    for sec in model.get("sections", []):
        for s in sec.get("sentences", []):
            sentence_count += 1
            if s.get("tier") == "unsupported_caveat":
                unsupported_in_draft += 1
            _check_sentence_defect(s, errors, warnings)
    if unsupported_in_draft > 0:
        errors.append("正文残留 %d 条 unsupported_caveat，应删除或改写为有据层级"
                      % unsupported_in_draft)

    # 3. 字数范围
    rng = (index or {}).get("requirements", {}).get("word_range")
    if rng:
        n = _count_body(draft, rng.get("unit", "char"))
        lo, hi = rng.get("min", 0), rng.get("max", 10 ** 9)
        if n < lo or n > hi:
            warnings.append("正文字数 %d 超出要求 [%d, %d]（%s），请复核" % (n, lo, hi, rng.get("unit")))
    else:
        warnings.append("未检测到字数/篇幅要求，已跳过范围检查（不臆断）")

    # 4. 契约字段
    if result:
        for k in ("case_id", "status", "sources", "uncertainty",
                  "pending_human", "change_log"):
            if k not in result:
                errors.append("result.json 缺少固定字段：%s" % k)
        oc = (index or {}).get("output_contract") or []
        for k in oc:
            if k not in result:
                errors.append("result.json 缺少 output_contract 字段：%s" % k)
    else:
        errors.append("result.json 缺失或不可解析")

    report = {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "stats": {"sentence_count": sentence_count,
                  "body_chars": len(stripped),
                  "unsupported_caveat": unsupported_in_draft},
    }
    os.makedirs(work_dir, exist_ok=True)
    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# ---------------------------------------------------------------------------
# 合并（merge）
# ---------------------------------------------------------------------------

def collect_sources(model):
    sources = []
    for sec in model.get("sections", []):
        for s in sec.get("sentences", []):
            src = s.get("source") or {}
            sources.append({
                "claim_id": s.get("id"),
                "tier": s.get("tier"),
                "strength": s.get("strength"),
                "locator": src.get("locator"),
                "quote": src.get("quote"),
            })
    return sources


def merge_reports(result_path, work_dir, model_path=None):
    result = load_json_file(result_path)
    if result is None:
        result = {"case_id": "unknown_case", "status": "partial"}
    ev = load_json_file(os.path.join(work_dir, "evidence_report.json")) or {}
    chk = load_json_file(os.path.join(work_dir, "check_report.json")) or {}
    result["verification"] = {"evidence": ev, "check": chk}

    if model_path:
        model = load_json_file(model_path) or {}
        result["sources"] = collect_sources(model)

    errors = (ev.get("errors") or []) + (chk.get("errors") or [])
    deliverable = result.get("deliverable")
    deliverable_ok = bool(deliverable) and os.path.exists(deliverable)
    cur = result.get("status")

    if cur not in ("insufficient_evidence", "input_error", "failed"):
        if not errors and deliverable_ok:
            result["status"] = "complete"
        else:
            result["status"] = "partial"

    runtime = result.get("runtime") or {}
    runtime["ended_at"] = now_iso()
    result["runtime"] = runtime
    result.setdefault("change_log", []).append({
        "ts": now_iso(), "step": "merge",
        "note": "合并 evidence/check 报告；errors=%d；status=%s"
                % (len(errors), result["status"]),
    })
    write_json(result_path, result)
    return result


# ---------------------------------------------------------------------------
# 自检（最小夹具）
# ---------------------------------------------------------------------------

def selfcheck():
    checks = []
    tmp = tempfile.mkdtemp(prefix="draftguard_selftest_")
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    os.makedirs(inp)
    try:
        # --- 夹具 1：正常全流程 ---
        case = {"id": "SELFTEST-01", "output_contract": {"deliverable": None}}
        write_json(os.path.join(inp, "case.json"), case)
        with open(os.path.join(inp, "record.md"), "w", encoding="utf-8") as fh:
            fh.write("# 研究记录\n"
                     "方法：纳入 120 例受试者，随机分为两组。\n"
                     "结果：干预组主要终点改善 12.3%（95%CI 5.1–19.5），p=0.003。\n"
                     "结果：干预组不良事件发生率与对照组相当。\n"
                     "阴性结果：次要终点两组无显著差异。\n"
                     "限制：本研究为单中心设计。\n")
        with open(os.path.join(inp, "outline.md"), "w", encoding="utf-8") as fh:
            fh.write("# 提纲\n"
                     "- 主要发现：干预组主要终点改善。\n"
                     "- 待核实：是否受基线差异影响。（待核实）\n"
                     "- 建议：未来开展多中心验证。（建议）\n")

        r = bootstrap_result(inp, out, work)
        checks.append(("init 产出合法 result.json", r.get("case_id") == "SELFTEST-01"))

        model = {
            "case_id": "SELFTEST-01",
            "sections": [{
                "id": "sec-1", "heading": "结果解释",
                "sentences": [
                    {"id": "s-001", "text": "干预组主要终点改善 12.3%（95%CI 5.1–19.5，p=0.003）。",
                     "tier": "finding", "strength": "确定",
                     "source": {"locator": "record.md#L3",
                                "quote": "干预组主要终点改善 12.3%（95%CI 5.1–19.5），p=0.003"}},
                    {"id": "s-002", "text": "本研究纳入 120 例受试者。",
                     "tier": "boundary", "strength": "确定",
                     "source": {"locator": "record.md#L2", "quote": "纳入 120 例受试者"}},
                    {"id": "s-003", "text": "次要终点两组未见显著差异。",
                     "tier": "negative_result", "strength": "确定",
                     "source": {"locator": "record.md#L4", "quote": "次要终点两组无显著差异"}},
                    {"id": "s-004", "text": "基线差异是否影响结果尚需进一步研究。",
                     "tier": "open_question", "strength": "待确认",
                     "source": {"locator": "outline.md#L3", "quote": "是否受基线差异影响"}},
                    {"id": "s-005", "text": "未来可在多中心设计中验证。",
                     "tier": "future_work", "strength": "建议",
                     "source": {"locator": "outline.md#L4", "quote": "未来开展多中心验证"}},
                    {"id": "s-006", "text": "干预组不良事件发生率与对照组相当。",
                     "tier": "finding", "strength": "确定",
                     "source": {"locator": "record.md#L4", "quote": "干预组不良事件发生率与对照组相当"}},
                    {"id": "s-007", "text": "本研究为单中心设计。",
                     "tier": "limitation_reported", "strength": "确定",
                     "source": {"locator": "record.md#L6", "quote": "本研究为单中心设计"}},
                ],
            }],
            "discarded": [],
        }
        write_json(os.path.join(work, "sentence_model.json"), model)

        draft = "\n\n".join(s["text"] for sec in model["sections"] for s in sec["sentences"])
        draft_path = os.path.join(out, "discussion.md")
        with open(draft_path, "w", encoding="utf-8") as fh:
            fh.write(draft)
        r["deliverable"] = draft_path
        write_json(os.path.join(out, "result.json"), r)

        ev = validate_evidence(os.path.join(work, "sentence_model.json"),
                               os.path.join(work, "material_index.json"), work)
        checks.append(("evidence 全通过", ev.get("ok") is True))

        chk = check_consistency(draft_path, os.path.join(work, "sentence_model.json"),
                                work,
                                index_path=os.path.join(work, "material_index.json"),
                                result_path=os.path.join(out, "result.json"))
        checks.append(("check 全通过", chk.get("ok") is True))

        merged = merge_reports(os.path.join(out, "result.json"), work,
                               model_path=os.path.join(work, "sentence_model.json"))
        checks.append(("merge 状态提升为 complete", merged.get("status") == "complete"))

        # --- 夹具 2：空输入 ---
        empty_in = os.path.join(tmp, "empty_in")
        empty_out = os.path.join(tmp, "empty_out")
        empty_work = os.path.join(tmp, "empty_work")
        os.makedirs(empty_in)
        r2 = bootstrap_result(empty_in, empty_out, empty_work)
        checks.append(("空输入 → insufficient_evidence",
                       r2.get("status") == "insufficient_evidence"))
        checks.append(("空输入 result.json 可读",
                       load_json_file(os.path.join(empty_out, "result.json")) is not None))

        # --- 夹具 3：坏 JSON ---
        bad_in = os.path.join(tmp, "bad_in")
        bad_out = os.path.join(tmp, "bad_out")
        bad_work = os.path.join(tmp, "bad_work")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{ not valid json ")
        with open(os.path.join(bad_in, "rec.txt"), "w", encoding="utf-8") as fh:
            fh.write("记录内容")
        r3 = bootstrap_result(bad_in, bad_out, bad_work)
        checks.append(("坏 JSON 不崩溃且落盘", r3.get("status") == "partial"))

        ok = all(v for _, v in checks)
        return {"ok": ok, "checks": [{"name": n, "pass": v} for n, v in checks]}
    finally:
        # 尽力清理临时目录
        for root, dirs, files in os.walk(tmp, topdown=False):
            for name in files:
                try:
                    os.remove(os.path.join(root, name))
                except OSError:
                    pass
            for name in dirs:
                try:
                    os.rmdir(os.path.join(root, name))
                except OSError:
                    pass
        try:
            os.rmdir(tmp)
        except OSError:
            pass
