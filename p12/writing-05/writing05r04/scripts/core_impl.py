#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — discussion-drafting Skill 共享实现（仅 Python 标准库）。

职责：
- init      扫描 /input，解析 case.json / task.md / 材料，落盘 result.json 骨架与
             evidence_index.json（证据索引：claim_id + 认知状态 + locator + 逐字 quote）。
- audit     证据溯源校验 + 防御性表达审计：识别"把待核实问题写成研究缺陷"、
             "无来源的空洞退让"、"有依据发现被过度削弱"三类问题。
- check     字数范围、章节完整性、悬空标记、遗留待核标记一致性检查。
- finalize  去掉正文内联 [S:claim_id] 标记，产出干净可编辑的 discussion.md，
             合并审计/检查报告回 result.json，诚实判定 status。
- selfcheck 最小夹具自检。

本模块不生成科研内容，只落盘骨架、抽取事实、审计与收口。所有路径参数由命令行传入，
不以文件名猜测科学内容。
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import sys

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

STATUS_COMPLETE = "complete"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"
STATUS_FAILED = "failed"

# 认知状态（证据索引里每条 claim 必须二选其一，映射到讨论正文的写法）
EPISTEMIC_STATUSES = {
    "fact_established",   # 研究事实：有明确观察/结果支持，可据证据力度平实陈述
    "fact_reported",      # 设计边界 / 阴性结果 / 真实限制：材料里明确报告，必须保留
    "unverified_question",# 提纲中的待核实问题/假设：保留为开放问题，不得写成研究缺陷
    "future_direction",   # 未来建议：写为"后续可…"，不得写成当前研究的不足
    "not_reported",       # 材料未报告的信息：不得编造为具体缺陷，只能写"未评估/未报告"
    "conflict",           # 材料间冲突：并列各方 + 来源，标冲突待确认
}

# 内联标记（只在 work/draft_traced.md 里出现，finalize 时全部去除）
MARKER_RE = re.compile(r"\[S:([A-Za-z0-9][A-Za-z0-9_.\-]*)\]")
ANNOTATION_RE = re.compile(r"\[(?:S|H|E|Q|C):[^\]]*\]")
LEFTOVER_TAG_RE = re.compile(
    r"\[(?:待确认|缺失|冲突待确认|无法解析|待核|无法判定|数据缺失)\](?:\([^)]*\))?"
)

# 防御性表达词表。三者语义不同：
#   DEFECT_STRONG：把一件事写成"具体缺陷/局限"的强词；
#   HEDGE_WORDS：  空洞的退让/弱化词，材料不支持时属于冗余防御；
#   FUTURE_WORDS： 未来建议标记，通常合法，但不得伪装成当前缺陷。
DEFECT_STRONG = (
    "缺陷", "不足", "局限", "局限性", "未能排除", "不能排除", "无法排除", "未排除",
    "未控制", "没有控制", "未纳入", "没有纳入", "未考虑", "没有考虑", "样本量不足",
    "样本量有限", "样本太小", "样本较小", "说服力有限", "证据不足", "证据有限",
    "无法确定", "不能确定", "无法判定", "不能判定", "混杂", "偏倚", "未校正",
    "未调整", "未匹配", "没有校正", "没有调整", "硬伤", "短板", "盲区", "失败",
    "未能证明", "没有证明", "无法证实", "不能证实", "因果关系不成立",
    # 英文（保守，只收明确缺陷词，避免误报普通 may/could）
    "limitation", "limitations", "limited by", "small sample", "underpowered",
    "confound", "confounding", "bias", "cannot exclude", "could not exclude",
    "did not control", "not adjusted", "failed to", "unable to determine", "insufficient",
)

HEDGE_WORDS = (
    "可能", "或许", "也许", "大概", "似乎", "尚不清楚", "尚未清楚", "有待进一步",
    "有待证实", "有待验证", "还需要更多", "需要更多研究", "需要进一步研究",
    "初步", "推测", "不确定", "难以判断", "不好说", "存疑",
)

FUTURE_WORDS = (
    "后续", "未来", "将来", "下一步", "今后", "值得进一步", "可进一步", "建议进一步",
    "还需进一步", "有待进一步研究", "后续研究", "进一步研究", "进一步探讨",
    "future", "further", "next step", "warrants", "should be investigated",
)

# 待核实问题应以开放问题/未来方向呈现的标志词；没有这些标志且又非缺陷强词时，
# 提示"待核实问题被当作既定事实陈述"。
QUESTION_MARKERS = (
    "是否", "会不会", "有待", "尚需", "尚不", "仍未", "仍需", "需进一步", "进一步",
    "？", "?", "有待探究", "有待厘清", "尚待", "remains unclear", "requires further",
)

# 章节检测：讨论正文允许不同学科模板，这里只做启发式存在性检查。
SECTION_HINTS = ("讨论", "结论", "局限", "限制", "结果与讨论", "Discussion", "Conclusion", "Limitation")
OUTLINE_HINTS = ("建议如下", "写作建议", "提纲", "供参考", "可以这样写", "思路如下")

DEFAULT_CONTRACT = {
    "deliverable": None,
    "format": "markdown",
    "word_count": None,
    "fact_source_map": None,
    "version_limits": None,
}

WORD_RANGE_KEYS = (
    "word_range", "words", "word_count_range", "length", "字数", "字数范围",
    "word", "min_words", "max_words", "min_word_count", "max_word_count",
)

# ---------------------------------------------------------------------------
# 基础 IO（容错）
# ---------------------------------------------------------------------------


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def safe_read_text(path: str) -> str:
    """按 utf-8-sig / utf-8 / gb18030 顺序容错读取文本。"""
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc, errors="strict") as fh:
                return fh.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
        except OSError:
            return ""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def safe_load_json(path: str, default=None):
    """容错读取 JSON；坏 JSON / 坏编码返回 default，不抛异常。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except (OSError, ValueError, TypeError):
        return default


def write_json(path: str, obj) -> bool:
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
        return True
    except OSError:
        return False


def read_draft(path: str) -> str:
    return safe_read_text(path)


def file_sha256(path: str) -> str:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


# ---------------------------------------------------------------------------
# 输入发现与解析
# ---------------------------------------------------------------------------


def discover_input(input_dir: str):
    """扫描输入目录，返回 case 路径、task 路径、材料清单。不假设固定文件名。"""
    case_path = None
    task_path = None
    materials = []
    if not input_dir or not os.path.isdir(input_dir):
        return case_path, task_path, materials, []

    for root, dirs, files in os.walk(input_dir):
        # 跳过 /input 下的 output/work 若被误传入
        dirs[:] = [d for d in dirs if d not in ("output", "work", "__pycache__", ".git")]
        for name in sorted(files):
            full = os.path.join(root, name)
            low = name.lower()
            if low == "case.json" and case_path is None:
                case_path = full
            elif low in ("task.md", "task.txt") and task_path is None:
                task_path = full
            elif low.endswith((".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".jsonl", ".pdf")):
                materials.append(full)
    return case_path, task_path, materials, []


def extract_case_id(case_obj, case_path: str) -> str:
    if isinstance(case_obj, dict):
        for key in ("case_id", "id", "challenge_id", "armiId"):
            v = case_obj.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
    if case_path:
        base = os.path.basename(case_path)
        if base.lower() != "case.json":
            return os.path.splitext(base)[0]
    return "unknown_case"


def extract_output_contract(case_obj):
    """以 case.json 的 output_contract 为准；缺省回落到默认字段。未知键保留。"""
    contract = {}
    if isinstance(case_obj, dict) and isinstance(case_obj.get("output_contract"), dict):
        contract = dict(case_obj["output_contract"])
    if not contract:
        contract = dict(DEFAULT_CONTRACT)
    for key, default in DEFAULT_CONTRACT.items():
        contract.setdefault(key, default)
    return contract


def _parse_range_token(text: str):
    """从文本中提取形如 '300-500字' / '300—500 words' / '字数 300 到 500' 的范围。"""
    text = text or ""
    patterns = [
        r"(\d{2,6})\s*(?:—|–|-|~|～|至|到)\s*(\d{2,6})\s*(?:字|词|words?|字符)",
        r"(?:字数|篇幅|字数范围|word range|length|word count)\D{0,12}(\d{2,6})\D{0,8}(\d{2,6})",
        r"(?:不少于|至少|≥)\s*(\d{2,6})\s*(?:字|词|words?|字符)",
        r"(?:不超过|至多|最多|≤)\s*(\d{2,6})\s*(?:字|词|words?|字符)",
    ]
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            nums = [int(x) for x in m.groups() if x is not None]
            if len(nums) == 2:
                return [min(nums), max(nums)]
            if len(nums) == 1:
                # 单边：由"不少于/至少/≥"或"不超过/至多/≤"决定方向
                if any(k in pat for k in ("不少于", "至少", "≥")):
                    return [nums[0], None]
                return [None, nums[0]]
    return None


def find_word_range(case_obj, task_text: str, materials_texts):
    """从 case.json、task.md、材料里找字数范围；找不到返回 None。"""
    blob = ""
    if isinstance(case_obj, dict):
        blob += json.dumps(case_obj, ensure_ascii=False)
    blob += "\n" + (task_text or "")
    for mt in materials_texts:
        blob += "\n" + mt
    rng = _parse_range_token(blob)
    if rng and rng[0] is None and rng[1] is None:
        return None
    return rng


def count_words(text: str) -> dict:
    """按中文按字、英文按词统计，返回各分量与合计。"""
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text or ""))
    tokens = re.findall(r"[A-Za-z0-9]+(?:[-'][A-Za-z0-9]+)*", text or "")
    return {"cjk": cjk, "latin_tokens": len(tokens), "total": cjk + len(tokens)}


# ---------------------------------------------------------------------------
# Step 0：init 落盘骨架
# ---------------------------------------------------------------------------


def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    started = now_iso()
    errors = []
    degradations = []

    case_path, task_path, materials, _ = discover_input(input_dir)
    case_obj = safe_load_json(case_path, {}) if case_path else None
    task_text = safe_read_text(task_path) if task_path else ""

    case_id = extract_case_id(case_obj, case_path) if case_obj is not None else (
        "unknown_case" if not case_path else os.path.splitext(os.path.basename(case_path))[0]
    )
    contract = extract_output_contract(case_obj)

    if case_obj is None:
        errors.append("无法解析 /input/case.json（缺失或坏 JSON）")
    if not task_text:
        degradations.append("task.md 缺失或为空")

    material_records = []
    material_texts = []
    MAX_FILE = 2 * 1024 * 1024  # 单文件 2MB 上限
    for mp in materials:
        size = 0
        try:
            size = os.path.getsize(mp)
        except OSError:
            pass
        if size > MAX_FILE:
            degradations.append(f"材料超长被跳过（>2MB）：{mp}")
            material_records.append({"path": mp, "kind": "skipped_oversize", "chars": 0, "sha256": ""})
            continue
        txt = safe_read_text(mp) if mp.lower().endswith((".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".jsonl")) else ""
        if mp.lower().endswith(".pdf"):
            degradations.append(f"PDF 需运行期用 pdftotext 解析后写入文本索引：{mp}")
            txt = ""
        material_records.append({
            "path": mp, "kind": "text" if txt else "unparsed",
            "chars": len(txt), "sha256": file_sha256(mp),
        })
        if txt:
            material_texts.append(txt)

    word_range = find_word_range(case_obj, task_text, material_texts)

    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)

    index = {
        "case_id": case_id,
        "created_at": started,
        "materials": material_records,
        "claims": [],        # 由 Agent 在 Step 1 填写：claim_id/epistemic_status/locator/quote/topic
        "citations": [],
        "outline_items": [], # 提纲条目：source_status（事实/待核实/未来建议）+ 原文
        "gaps": [],
        "conflicts": [],
    }
    contract_meta = {
        "case_id": case_id,
        "case_path": case_path,
        "task_path": task_path,
        "output_contract": contract,
        "word_range": word_range,
        "created_at": started,
    }

    # 缺材料 / 缺 case → 诚实降级
    has_material = any(r.get("kind") == "text" for r in material_records)
    status = STATUS_PARTIAL
    if case_obj is None:
        status = STATUS_INPUT_ERROR if case_path else STATUS_INSUFFICIENT
    elif not has_material:
        status = STATUS_INSUFFICIENT

    result = {
        "case_id": case_id,
        "status": status,
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [{"ts": started, "step": "init", "note": "落盘结果骨架与证据索引"}],
        "errors": errors,
        "degradations": degradations,
        "runtime": {"started_at": started, "finished_at": None, "seconds": None},
    }
    # 回填 output_contract 全部字段（未知键不改名、不删；缺失值保留 null）
    for key, value in contract.items():
        result[key] = value

    if not write_json(os.path.join(work_dir, "evidence_index.json"), index):
        errors.append("写入 evidence_index.json 失败")
    if not write_json(os.path.join(work_dir, "contract_meta.json"), contract_meta):
        errors.append("写入 contract_meta.json 失败")
    if not write_json(os.path.join(output_dir, "result.json"), result):
        errors.append("写入 result.json 失败")

    return {
        "case_id": case_id,
        "status": status,
        "case_path": case_path,
        "task_path": task_path,
        "materials": len(material_records),
        "word_range": word_range,
        "output_contract": contract,
        "errors": errors,
        "degradations": degradations,
    }


# ---------------------------------------------------------------------------
# 证据索引读取与校验
# ---------------------------------------------------------------------------


def load_index(index_path: str) -> dict:
    idx = safe_load_json(index_path, {})
    if not isinstance(idx, dict):
        idx = {}
    idx.setdefault("claims", [])
    idx.setdefault("citations", [])
    idx.setdefault("gaps", [])
    idx.setdefault("conflicts", [])
    return idx


def claims_by_id(index: dict) -> dict:
    out = {}
    for c in index.get("claims", []) or []:
        if isinstance(c, dict) and c.get("claim_id"):
            out[c["claim_id"]] = c
    return out


def split_sentences(paragraph: str):
    parts = re.split(r"(?<=[。！？!?；;])|\n+", paragraph)
    return [p.strip() for p in parts if p and p.strip()]


def audit_text(text: str, claims: dict):
    """返回 (findings, all_ids)。findings 按 error/warn/info 分级。"""
    findings = []
    all_ids = set()
    paragraphs = [p for p in re.split(r"\n\s*\n", text) if p.strip()]

    for pidx, para in enumerate(paragraphs, 1):
        stripped_para = para.strip()
        # 跳过 Markdown 标题、表格行、引用块，避免把"研究局限"这类标题误判为缺陷表述
        if stripped_para.startswith(("#", "|", ">")):
            continue
        ids_in_para = MARKER_RE.findall(para)
        all_ids.update(ids_in_para)
        sentences = split_sentences(para)
        for sidx, sent in enumerate(sentences, 1):
            ids = MARKER_RE.findall(sent)
            low = sent.lower()
            strong = [w for w in DEFECT_STRONG if w in sent or w in low]
            hedge = [w for w in HEDGE_WORDS if w in sent]
            future = [w for w in FUTURE_WORDS if w in sent or w in low]
            question = [w for w in QUESTION_MARKERS if w in sent or w in low]
            loc = f"段落{pidx}·句{sidx}"

            statuses = [claims[i].get("epistemic_status") for i in ids if i in claims]

            # 1) 把待核实/未报告/未来建议写成具体缺陷 → error
            if strong and ids:
                bad = [i for i, s in zip(ids, statuses)
                       if s in ("unverified_question", "not_reported", "future_direction", "conflict")]
                if bad:
                    findings.append({
                        "level": "error", "kind": "hypothesis_as_defect", "locator": loc,
                        "text": sent.strip(), "claim_ids": bad, "matched": strong,
                        "note": "待核实/未报告/未来建议被写成具体缺陷或局限，需改为开放问题、未来方向或如实标 not_reported",
                    })
            # 1b) 待核实问题未以开放问题/未来方向呈现，而是当作既定事实陈述 → warn
            if ids:
                unverified = [i for i, s in zip(ids, statuses) if s == "unverified_question"]
                if unverified and not question and not future and not strong:
                    findings.append({
                        "level": "warn", "kind": "unverified_not_question", "locator": loc,
                        "text": sent.strip(), "claim_ids": unverified,
                        "note": "待核实问题未以'是否/会不会/有待…'等开放问题呈现，宜改写为开放问题或未来方向",
                    })
            # 2) 无来源的强缺陷词 → warn（除非是未来方向句）
            if strong and not ids and not future:
                findings.append({
                    "level": "warn", "kind": "unsourced_defect", "locator": loc,
                    "text": sent.strip(), "matched": strong,
                    "note": "出现缺陷/局限表述但无 [S:claim_id] 溯源，需补来源或删除，避免凭空退让",
                })
            # 3) 无来源的空洞退让词 → warn
            if hedge and not ids and not future:
                findings.append({
                    "level": "warn", "kind": "unsourced_hedge", "locator": loc,
                    "text": sent.strip(), "matched": hedge,
                    "note": "出现弱化/退让词但无来源，需确认材料支持或删除",
                })
            # 4) 有依据的发现被过度削弱 → warn（供人工复核，不强判）
            if hedge and ids:
                established = [i for i, s in zip(ids, statuses) if s == "fact_established"]
                if established:
                    findings.append({
                        "level": "warn", "kind": "finding_overhedged", "locator": loc,
                        "text": sent.strip(), "claim_ids": established, "matched": hedge,
                        "note": "有依据的发现可能被过度削弱，核对材料的证据力度后调整动词强度",
                    })
            # 5) 未来方向未溯源 → info
            if future and not ids and not strong:
                findings.append({
                    "level": "info", "kind": "future_untraced", "locator": loc,
                    "text": sent.strip(), "matched": future,
                    "note": "未来方向句未挂 claim_id，建议挂 future_direction 类 claim",
                })
    return findings, all_ids


def validate_evidence(draft_path: str, index_path: str, work_dir: str) -> dict:
    text = read_draft(draft_path)
    index = load_index(index_path)
    claims = claims_by_id(index)
    findings, all_ids = audit_text(text, claims)
    evidence_findings = []

    # 悬空标记
    for cid in sorted(all_ids):
        if cid not in claims:
            evidence_findings.append({
                "level": "error", "kind": "dangling_marker", "claim_id": cid,
                "note": "正文引用 [S:%s] 但证据索引无该 claim，需补索引或删标记" % cid,
            })
    # 索引条目完整性
    for c in index.get("claims", []) or []:
        cid = c.get("claim_id", "?")
        problems = []
        if not c.get("locator"):
            problems.append("缺 locator")
        if not c.get("quote"):
            problems.append("缺逐字 quote")
        if c.get("epistemic_status") not in EPISTEMIC_STATUSES:
            problems.append("epistemic_status 非法/缺失")
        if problems:
            evidence_findings.append({
                "level": "error", "kind": "claim_incomplete", "claim_id": cid,
                "note": "；".join(problems),
            })
        elif cid not in all_ids:
            evidence_findings.append({
                "level": "warn", "kind": "claim_unused", "claim_id": cid,
                "note": "索引存在但正文未引用，可删除该索引条目或在正文引用",
            })

    report = {
        "target": os.path.basename(draft_path),
        "index": os.path.basename(index_path),
        "claim_count": len(claims),
        "cited_count": len(all_ids),
        "defensive_findings": findings,
        "evidence_findings": evidence_findings,
        "error_count": sum(1 for f in findings + evidence_findings if f["level"] == "error"),
        "warn_count": sum(1 for f in findings + evidence_findings if f["level"] == "warn"),
        "info_count": sum(1 for f in findings + evidence_findings if f["level"] == "info"),
        "ok": all(f["level"] != "error" for f in findings + evidence_findings),
    }
    write_json(os.path.join(work_dir, "audit_report.json"), report)
    return report


# ---------------------------------------------------------------------------
# Step 3：一致性检查
# ---------------------------------------------------------------------------


def check_consistency(draft_path: str, index_path: str, work_dir: str, result_path: str = None) -> dict:
    text = read_draft(draft_path)
    index = load_index(index_path)
    meta = safe_load_json(os.path.join(work_dir, "contract_meta.json"), {}) or {}
    findings = []

    wc = count_words(strip_annotations(text))
    rng = meta.get("word_range")
    if rng:
        lo, hi = rng
        if lo is not None and wc["total"] < lo:
            findings.append({"level": "error", "kind": "below_word_range",
                             "note": f"字数 {wc['total']} 低于下限 {lo}（中文按字、英文按词合计）"})
        if hi is not None and wc["total"] > hi:
            findings.append({"level": "warn", "kind": "above_word_range",
                             "note": f"字数 {wc['total']} 高于上限 {hi}"})
    elif wc["total"] == 0:
        findings.append({"level": "error", "kind": "empty_draft", "note": "正文为空"})

    # 提纲/写作建议误作为正文
    if any(h in text for h in OUTLINE_HINTS):
        findings.append({"level": "error", "kind": "looks_like_outline",
                         "note": "正文疑似写作建议/提纲，需交付完整讨论段落而非素材堆叠"})

    # 遗留待核标记必须清零或已写进 uncertainty
    leftovers = LEFTOVER_TAG_RE.findall(text)
    if leftovers:
        findings.append({"level": "warn", "kind": "leftover_tag",
                         "note": f"正文遗留待核标记 {leftovers}，需在收口前处理（改定或写入 uncertainty）"})

    # 章节启发式：讨论正文可无小节标题，但应有实质讨论信号
    has_section = any(s in text for s in SECTION_HINTS)
    if not has_section and wc["total"] > 0:
        findings.append({"level": "info", "kind": "no_section_hint",
                         "note": "未检测到常见讨论/结论章节提示，核对文体要求（正文式讨论可不设小节标题）"})

    # 摘要-正文/正文-图注冲突此处不自动判定，转人工
    for gap in index.get("gaps", []) or []:
        findings.append({"level": "warn", "kind": "gap", "note": str(gap)})
    for conf in index.get("conflicts", []) or []:
        findings.append({"level": "warn", "kind": "conflict", "note": str(conf)})

    report = {
        "target": os.path.basename(draft_path),
        "word_count": wc,
        "word_range": rng,
        "findings": findings,
        "error_count": sum(1 for f in findings if f["level"] == "error"),
        "warn_count": sum(1 for f in findings if f["level"] == "warn"),
        "info_count": sum(1 for f in findings if f["level"] == "info"),
        "ok": all(f["level"] != "error" for f in findings),
    }
    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# ---------------------------------------------------------------------------
# Step 4：finalize 收口
# ---------------------------------------------------------------------------


def strip_annotations(text: str) -> str:
    text = ANNOTATION_RE.sub("", text)
    text = LEFTOVER_TAG_RE.sub("", text)
    # 去掉中英文标点前的多余空格（标记去除后遗留），再收拢空格
    text = re.sub(r"\s+([，。！？；：、）\]])", r"\1", text)
    text = re.sub(r"([（\[])\s+", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() + "\n"


def _contract_text_fields(contract: dict):
    keys = []
    for k in contract:
        if any(t in k.lower() for t in ("discussion", "manuscript", "body", "text", "content", "deliverable_text")):
            keys.append(k)
    return keys


def finalize(draft_path: str, index_path: str, result_path: str, output_dir: str, work_dir: str) -> dict:
    started = now_iso()
    text = read_draft(draft_path)
    index = load_index(index_path)
    claims = claims_by_id(index)
    meta = safe_load_json(os.path.join(work_dir, "contract_meta.json"), {}) or {}
    result = safe_load_json(result_path, {}) or {}
    if not isinstance(result, dict):
        result = {}

    findings, all_ids = audit_text(text, claims)
    evidence_findings = []
    for cid in sorted(all_ids):
        if cid not in claims:
            evidence_findings.append({"level": "error", "kind": "dangling_marker", "claim_id": cid})
    for c in index.get("claims", []) or []:
        if not c.get("locator") or not c.get("quote") or c.get("epistemic_status") not in EPISTEMIC_STATUSES:
            evidence_findings.append({"level": "error", "kind": "claim_incomplete", "claim_id": c.get("claim_id", "?")})

    # 现场重建审计报告（避免依赖外部未运行的 audit 命令），保证 finalize 自包含
    audit_rep = {
        "target": os.path.basename(draft_path),
        "index": os.path.basename(index_path),
        "claim_count": len(claims),
        "cited_count": len(all_ids),
        "defensive_findings": findings,
        "evidence_findings": evidence_findings,
        "error_count": sum(1 for f in findings + evidence_findings if f["level"] == "error"),
        "warn_count": sum(1 for f in findings + evidence_findings if f["level"] == "warn"),
        "info_count": sum(1 for f in findings + evidence_findings if f["level"] == "info"),
        "ok": all(f["level"] != "error" for f in findings + evidence_findings),
    }
    write_json(os.path.join(work_dir, "audit_report.json"), audit_rep)
    check_rep = check_consistency(draft_path, index_path, work_dir, result_path)

    has_errors = any(f["level"] == "error" for f in findings + evidence_findings)
    check_errors = check_rep.get("error_count", 0) > 0 if check_rep else False

    # 干净正文
    clean = strip_annotations(text)
    out_name = "discussion.md"
    deliverable_path = os.path.join(output_dir, out_name)
    if not clean.strip():
        has_errors = True
    ok_write = True
    if clean.strip():
        try:
            os.makedirs(output_dir, exist_ok=True)
            with open(deliverable_path, "w", encoding="utf-8") as fh:
                fh.write(clean)
        except OSError:
            ok_write = False
            has_errors = True

    wc = count_words(clean)

    # 更新 result.json（保留手工字段，增量合并）
    contract = meta.get("output_contract", dict(DEFAULT_CONTRACT))
    result["case_id"] = index.get("case_id", result.get("case_id", "unknown_case"))
    result["deliverable"] = out_name if ok_write else result.get("deliverable")
    result["word_count"] = wc["total"]
    result["format"] = contract.get("format", "markdown")
    # 其余 contract 字段：text 类回填全文，其余缺值保持 null
    for key, value in contract.items():
        if key in ("deliverable", "format", "word_count"):
            continue
        if key in _contract_text_fields(contract):
            result[key] = clean
        else:
            result.setdefault(key, value)

    # sources：仅保留正文实际引用且完整的 claim
    sources = []
    for c in index.get("claims", []) or []:
        cid = c.get("claim_id")
        if cid in all_ids:
            sources.append({
                "claim_id": cid,
                "epistemic_status": c.get("epistemic_status"),
                "locator": c.get("locator"),
                "quote": c.get("quote"),
                "topic": c.get("topic"),
            })
    result["sources"] = sources

    # fact_source_map：claim_id → locator + 逐字 quote + 认知状态（供复核，正文不另附）
    fact_map = {c["claim_id"]: {"locator": c.get("locator"), "quote": c.get("quote"),
                                "epistemic_status": c.get("epistemic_status")}
                for c in index.get("claims", []) or []
                if c.get("claim_id") in all_ids}
    result["fact_source_map"] = fact_map
    if result.get("version_limits") in (None, []):
        result["version_limits"] = {"skill_version": "1.0.0",
                                    "case_package_version": "unknown",
                                    "content_version": "unknown",
                                    "note": "以运行时 /input 实际材料版本为准，未知项不杜撰"}

    # uncertainty：审计错误/警告 + 索引 gaps/conflicts + 未报告类 claim
    uncertainty = list(result.get("uncertainty") or [])
    for f in findings + evidence_findings:
        if f["level"] in ("error", "warn"):
            uncertainty.append({"kind": f["kind"], "note": f.get("note", ""), "locator": f.get("locator"),
                                "claim_id": f.get("claim_id")})
    for gap in index.get("gaps", []) or []:
        uncertainty.append({"kind": "gap", "note": str(gap)})
    for conf in index.get("conflicts", []) or []:
        uncertainty.append({"kind": "conflict", "note": str(conf)})
    for c in index.get("claims", []) or []:
        if c.get("epistemic_status") == "not_reported":
            uncertainty.append({"kind": "not_reported", "claim_id": c.get("claim_id"), "note": c.get("topic", "")})
    # 去重（同 kind+note）
    seen = set()
    dedup = []
    for u in uncertainty:
        k = (u.get("kind"), u.get("note"), u.get("claim_id"))
        if k not in seen:
            seen.add(k)
            dedup.append(u)
    result["uncertainty"] = dedup

    if "change_log" not in result or not isinstance(result.get("change_log"), list):
        result["change_log"] = []
    result["change_log"].append({
        "ts": started, "step": "finalize",
        "note": f"去除内联标记，产出 {out_name}；error={len([f for f in findings + evidence_findings if f['level']=='error'])}，"
                f"warn={len([f for f in findings + evidence_findings if f['level']=='warn'])}",
    })

    # 诚实判定 status
    if result.get("status") == STATUS_INSUFFICIENT:
        pass  # 材料不足保持不变
    elif not clean.strip() or not ok_write:
        result["status"] = STATUS_FAILED
    elif has_errors or check_errors:
        result["status"] = STATUS_PARTIAL
    else:
        result["status"] = STATUS_COMPLETE

    finished = now_iso()
    runtime = result.get("runtime") or {}
    runtime["finished_at"] = finished
    try:
        runtime["seconds"] = round(
            (datetime.datetime.fromisoformat(finished) - datetime.datetime.fromisoformat(runtime.get("started_at", started))).total_seconds(), 1)
    except (ValueError, TypeError):
        runtime["seconds"] = None
    result["runtime"] = runtime

    out_report = {
        "deliverable": deliverable_path if ok_write else None,
        "word_count": wc,
        "status": result["status"],
        "error_count": sum(1 for f in findings + evidence_findings if f["level"] == "error"),
        "warn_count": sum(1 for f in findings + evidence_findings if f["level"] == "warn"),
        "sources": len(sources),
        "uncertainty": len(dedup),
        "write_ok": ok_write,
    }

    # 复现留档：审计/检查/收口报告合并回 result.json（正文不另附，评审可回查）
    merged_reports = result.get("reports") if isinstance(result.get("reports"), dict) else {}
    if isinstance(audit_rep, dict) and audit_rep:
        merged_reports["audit"] = audit_rep
    if isinstance(check_rep, dict) and check_rep:
        merged_reports["check"] = check_rep
    merged_reports["finalize"] = out_report
    result["reports"] = merged_reports

    write_json(result_path, result)
    write_json(os.path.join(work_dir, "finalize_report.json"), out_report)
    return out_report


def merge_reports(result_path: str, work_dir: str) -> dict:
    """把 audit/check/finalize 报告合并回 result.json（幂等）。"""
    result = safe_load_json(result_path, {}) or {}
    if not isinstance(result, dict):
        result = {}
    reports = {
        "audit": safe_load_json(os.path.join(work_dir, "audit_report.json"), {}),
        "check": safe_load_json(os.path.join(work_dir, "check_report.json"), {}),
        "finalize": safe_load_json(os.path.join(work_dir, "finalize_report.json"), {}),
    }
    merged = result.get("reports") if isinstance(result.get("reports"), dict) else {}
    for name, rep in reports.items():
        if isinstance(rep, dict) and rep:
            merged[name] = rep
    result["reports"] = merged

    # 无 sources/uncertainty 时从报告回填
    if not result.get("sources"):
        result["sources"] = []
    if "uncertainty" not in result or not isinstance(result.get("uncertainty"), list):
        result["uncertainty"] = []
    if "change_log" not in result or not isinstance(result.get("change_log"), list):
        result["change_log"] = []
    result["change_log"].append({"ts": now_iso(), "step": "merge", "note": "合并 audit/check/finalize 报告"})
    write_json(result_path, result)
    return {"merged": list(merged.keys()), "status": result.get("status")}


# ---------------------------------------------------------------------------
# 最小夹具自检
# ---------------------------------------------------------------------------


def selfcheck() -> dict:
    import tempfile
    import shutil

    errors = []
    tmp = tempfile.mkdtemp(prefix="discussion_skill_selftest_")
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(inp)
        case = {
            "case_id": "self-test-case",
            "output_contract": {"deliverable": None, "format": "markdown", "word_range": [10, 500]},
        }
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
            json.dump(case, fh)
        mat_dir = os.path.join(inp, "materials")
        os.makedirs(mat_dir, exist_ok=True)
        with open(os.path.join(mat_dir, "record.md"), "w", encoding="utf-8") as fh:
            fh.write("研究记录：干预组 12 例，对照组 11 例，主要终点改善。字数 10-500 字。")

        b = bootstrap_result(inp, out, work)
        assert b["case_id"] == "self-test-case", "case_id 错误"
        assert os.path.exists(os.path.join(out, "result.json")), "result.json 未落盘"

        idx = {
            "case_id": "self-test-case",
            "claims": [
                {"claim_id": "S1", "epistemic_status": "fact_established",
                 "locator": "materials/record.md#L1", "quote": "主要终点改善"},
                {"claim_id": "S2", "epistemic_status": "unverified_question",
                 "locator": "materials/record.md#L2", "quote": "会不会还有别的因素"},
            ],
        }
        draft = (
            "讨论\n\n"
            "干预组主要终点改善 [S:S1]，这一观察支持主要终点获益。\n\n"
            "本研究的缺陷是未控制其他可能因素 [S:S2]。\n\n"
        )
        dpath = os.path.join(work, "draft_traced.md")
        with open(dpath, "w", encoding="utf-8") as fh:
            fh.write(draft)
        with open(os.path.join(work, "evidence_index.json"), "w", encoding="utf-8") as fh:
            json.dump(idx, fh)
        with open(os.path.join(work, "contract_meta.json"), "w", encoding="utf-8") as fh:
            json.dump({"output_contract": case["output_contract"], "word_range": [10, 500]}, fh)

        aud = validate_evidence(dpath, os.path.join(work, "evidence_index.json"), work)
        assert not aud["ok"], "应检出 hypothesis_as_defect 错误"
        assert any(f["kind"] == "hypothesis_as_defect" for f in aud["defensive_findings"]), "未检出假设写成缺陷"

        chk = check_consistency(dpath, os.path.join(work, "evidence_index.json"), work,
                                os.path.join(out, "result.json"))
        assert chk["ok"], "最小夹具 check 应通过"
        fin = finalize(dpath, os.path.join(work, "evidence_index.json"), os.path.join(out, "result.json"), out, work)
        assert fin["status"] == STATUS_PARTIAL, "存在 hypothesis_as_defect 时 status 应为 partial"

        clean = read_draft(os.path.join(out, "discussion.md"))
        assert "[S:S1]" not in clean and "[S:S2]" not in clean, "内联标记未去除"
        r = safe_load_json(os.path.join(out, "result.json"), {})
        assert r.get("case_id") == "self-test-case"
        assert r.get("sources") and r["sources"][0]["claim_id"] == "S1"

        # 空输入降级
        empty_in = os.path.join(tmp, "empty_in")
        os.makedirs(empty_in)
        eb = bootstrap_result(empty_in, os.path.join(tmp, "empty_out"), os.path.join(tmp, "empty_work"))
        assert eb["status"] == STATUS_INSUFFICIENT, "空输入应 insufficient_evidence"

        # 坏 JSON 降级
        bad_in = os.path.join(tmp, "bad_in")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{not valid json")
        bb = bootstrap_result(bad_in, os.path.join(tmp, "bad_out"), os.path.join(tmp, "bad_work"))
        assert bb["status"] in (STATUS_INPUT_ERROR, STATUS_INSUFFICIENT), "坏 JSON 应诚实降级"

        return {"ok": True, "checked": ["bootstrap", "evidence", "check", "finalize", "empty_input", "bad_json"],
                "errors": errors}
    except AssertionError as exc:
        return {"ok": False, "errors": [str(exc)]}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "errors": [f"{type(exc).__name__}: {exc}"]}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
