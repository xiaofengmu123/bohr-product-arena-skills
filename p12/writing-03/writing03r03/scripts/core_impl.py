#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 保真改写 Skill 的共享实现（仅 Python 标准库）。

职责边界（与 SKILL.md 第 4 节一致）：
- 发现并解析 /input 下的 case.json、task.md 与 Word(.docx) 材料；
- 抽取编号目标段（E01—E08/E09）与黄色高亮短语，生成 target_index.json；
- 落盘 result.json 骨架（status=partial/insufficient_evidence/input_error），
  随后由 evidence / check / merge 增量校验并收口；
- 所有抽取、排序与校验均为确定性实现：同一输入两次运行得到字节相同的
  target_index.json 与 evidence/check 报告。

本模块不生成任何改写内容；改写由调用 Agent 依据 SKILL.md 与索引完成。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import zipfile
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

# --------------------------------------------------------------------------- #
# 常量
# --------------------------------------------------------------------------- #
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = "{%s}" % W_NS

# 与题目评分 R1（事实与技术含义保真）、R2（证据与论断保真）子项对应的
# 八个最小保护点，作为保真核对表与覆盖率报告的规范类别。
PROTECTION_ASPECTS = [
    "研究状态与对象",
    "数据及比较基准",
    "术语与定义",
    "方法步骤与方向",
    "引文与归属",
    "共同前提与否定范围",
    "观测/解释/方案/示例的区分",
    "结论强度与适用边界",
]

# 每个保护点的粗略关键词，仅用于 check 子命令的“覆盖率”报告，
# 不作语义结论；程序只报告可定位的字符串事实。
ASPECT_KEYWORDS = {
    "研究状态与对象": ("研究状态", "对象", "待验证", "尚未", "计划", "拟", "未开展"),
    "数据及比较基准": ("数据", "基准", "比较", "数值", "样本", "样本量", "验收值"),
    "术语与定义": ("术语", "定义", "概念", "口径"),
    "方法步骤与方向": ("方法", "步骤", "方向", "流程", "验收", "顺序"),
    "引文与归属": ("引文", "引用", "归属", "作者", "文献", "citation"),
    "共同前提与否定范围": ("前提", "否定", "范围", "条件", "限定"),
    "观测/解释/方案/示例的区分": ("观测", "解释", "方案", "示例", "区分", "构造", "设想"),
    "结论强度与适用边界": ("结论", "强度", "边界", "外推", "适用", "局限"),
}

STATUS_VALUES = {"complete", "partial", "insufficient_evidence", "input_error", "failed"}

# 状态值与题面“成功/部分完成/无法判断/失败”的固定映射。
STATUS_MAP = {
    "complete": "成功",
    "partial": "部分完成",
    "insufficient_evidence": "无法判断",
    "input_error": "失败（输入无法解析）",
    "failed": "失败",
}

DEFAULT_OUTPUT_CONTRACT = ["case_id", "result", "evidence", "status", "uncertainties"]

MAX_FILE_BYTES = 2 * 1024 * 1024

TARGET_ID_RE = re.compile(r"\bE0?([1-9])\b")

# 触发“不得虚标 complete”的硬性问题。
_HARD_ISSUES = {
    "missing_passage", "empty_original", "empty_replacement", "empty_checklist",
    "quote_not_found", "missing_quote", "no_evidence", "dangling_evidence",
    "missing_top_key", "case_id_mismatch", "bad_status", "missing_locator",
    "evidence_missing_target_id", "original_mismatch", "status_overclaimed",
}


# --------------------------------------------------------------------------- #
# 基础 IO（全部容错；坏编码/坏 JSON/缺文件不抛异常）
# --------------------------------------------------------------------------- #
def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")


def read_json_safe(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return None


def _read_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def _safe_read_text(path, cap=MAX_FILE_BYTES):
    raw = _read_bytes(path)
    if raw is None:
        return None
    if len(raw) > cap:
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def _file_sha256(path):
    raw = _read_bytes(path)
    return hashlib.sha256(raw).hexdigest() if raw is not None else None


# --------------------------------------------------------------------------- #
# 输入发现
# --------------------------------------------------------------------------- #
def discover_input(input_dir):
    """扫描输入目录，返回确定性的输入清单。不假设固定文件名，只做有序发现。"""
    files = []
    if os.path.isdir(input_dir):
        for root, dirs, names in os.walk(input_dir):
            dirs.sort()
            for n in sorted(names):
                files.append(os.path.join(root, n))
    elif os.path.exists(input_dir):
        files.append(input_dir)

    case_json_paths = [p for p in files if os.path.basename(p).lower() == "case.json"]
    if not case_json_paths:
        case_json_paths = [p for p in files if p.lower().endswith(".json")][:1]
    task_md_paths = [p for p in files if os.path.basename(p).lower() == "task.md"]
    docx_paths = sorted(p for p in files if p.lower().endswith(".docx"))
    doc_paths = sorted(p for p in files if p.lower().endswith(".doc"))

    case_json = case_json_paths[0] if case_json_paths else None
    task_md = task_md_paths[0] if task_md_paths else None

    case_id = None
    case_data = None
    if case_json:
        case_data = read_json_safe(case_json)
        if isinstance(case_data, dict):
            case_id = case_data.get("id") or case_data.get("case_id")

    if not case_id and docx_paths:
        case_id = os.path.splitext(os.path.basename(docx_paths[0]))[0]
    if not case_id:
        case_id = "unknown"

    # 确定性哈希：排序后的“相对路径 + 内容”。
    h = hashlib.sha256()
    for p in sorted(files):
        b = _read_bytes(p)
        if b is None:
            continue
        h.update(p.replace("\\", "/").encode("utf-8"))
        h.update(b)

    return {
        "files": files,
        "case_json": case_json,
        "task_md": task_md,
        "docx_paths": docx_paths,
        "doc_paths": doc_paths,
        "case_id": case_id,
        "case_data": case_data,
        "input_sha256": h.hexdigest(),
    }


def _output_contract_from(meta):
    case_data = meta.get("case_data")
    if isinstance(case_data, dict):
        oc = case_data.get("output_contract")
        if isinstance(oc, dict):
            return sorted(str(k) for k in oc.keys())
        if isinstance(oc, list):
            return [str(x) for x in oc]
    return list(DEFAULT_OUTPUT_CONTRACT)


# --------------------------------------------------------------------------- #
# Word(.docx) 解析（zipfile + ElementTree，纯标准库）
# --------------------------------------------------------------------------- #
def extract_docx_paragraphs(path):
    """返回 (段落列表, 错误信息)。每段为 {'text','highlighted'}。"""
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if "word/document.xml" not in names:
                return None, "docx 缺少 word/document.xml"
            xml = z.read("word/document.xml")
    except Exception as e:  # noqa: BLE001
        return None, "docx 打开失败: %s" % e
    try:
        root = ET.fromstring(xml)
    except Exception as e:  # noqa: BLE001
        return None, "document.xml 解析失败: %s" % e

    paras = []
    for p in root.iter(W + "p"):
        parts = []
        highlighted = []
        for r in p.iter(W + "r"):
            rpr = r.find(W + "rPr")
            hl_val = None
            if rpr is not None:
                hl = rpr.find(W + "highlight")
                if hl is not None:
                    hl_val = hl.get(W + "val")
            for t in r.iter(W + "t"):
                txt = t.text or ""
                parts.append(txt)
                if hl_val in ("yellow", "lightYellow", "yellowish") and txt.strip():
                    highlighted.append(txt)
        text = "".join(parts)
        if text.strip():
            paras.append({"text": text, "highlighted": highlighted})
    return paras, None


def find_target_ids(text):
    ids = []
    seen = set()
    for m in TARGET_ID_RE.finditer(text or ""):
        tid = "E%02d" % int(m.group(1))
        if tid not in seen:
            seen.add(tid)
            ids.append(tid)
    return ids


def build_target_index(meta, work_dir=None):
    """从 docx 抽取编号目标段，返回 (index, summary)。"""
    errors = []
    paras = []
    for path in meta.get("docx_paths") or []:
        ps, err = extract_docx_paragraphs(path)
        if err:
            errors.append({"file": os.path.basename(path), "error": err})
            continue
        if ps:
            paras.extend(ps)

    grouped = {}
    for i, p in enumerate(paras):
        for tid in find_target_ids(p["text"]):
            rec = grouped.setdefault(tid, {"target_id": tid, "paragraphs": [], "highlighted": []})
            rec["paragraphs"].append(i + 1)
            rec["highlighted"].extend(p["highlighted"])

    targets = []
    for tid in sorted(grouped):
        rec = grouped[tid]
        idxs = rec["paragraphs"]
        texts = [paras[idx - 1]["text"] for idx in idxs]
        locator = ("P%d" % idxs[0]) if len(idxs) == 1 else "P%d-%d" % (min(idxs), max(idxs))
        before = paras[idxs[0] - 2]["text"] if (idxs[0] - 2) >= 0 else ""
        after = paras[idxs[-1]]["text"] if idxs[-1] < len(paras) else ""
        targets.append({
            "target_id": tid,
            "locator": locator,
            "original": "\n".join(texts),
            "highlighted": sorted(set(rec["highlighted"])),
            "context_before": before,
            "context_after": after,
        })

    index = {
        "case_id": meta["case_id"],
        "input_sha256": meta["input_sha256"],
        "source_files": [os.path.basename(p) for p in (meta.get("docx_paths") or [])],
        "target_ids": sorted(grouped),
        "targets": targets,
        "errors": errors,
    }
    if work_dir:
        _write_json(os.path.join(work_dir, "target_index.json"), index)
    summary = {
        "case_id": meta["case_id"],
        "targets_found": sorted(grouped),
        "errors": errors,
    }
    return index, summary


# --------------------------------------------------------------------------- #
# Step 0：落盘骨架 + 索引
# --------------------------------------------------------------------------- #
def bootstrap_result(input_dir, output_dir, work_dir):
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    meta = discover_input(input_dir)
    output_contract = _output_contract_from(meta)
    index, summary = build_target_index(meta, work_dir)

    input_error = bool(meta["case_json"]) and meta["case_data"] is None
    if input_error:
        status = "input_error"
    elif not index["target_ids"]:
        status = "insufficient_evidence"
    else:
        status = "partial"

    result = {
        "case_id": meta["case_id"],
        "status": status,
        "result": {"passages": []},
        "evidence": [],
        "uncertainties": [],
        "uncertainty": [],
        "sources": [
            {"file": os.path.basename(p), "kind": "docx", "sha256": _file_sha256(p)}
            for p in (meta.get("docx_paths") or [])
        ],
        "pending_human": [],
        "change_log": [
            {
                "ts": _now_iso(),
                "step": "init",
                "note": "落盘 result.json 骨架；已抽取目标段 %s" % sorted(index["target_ids"]),
            }
        ],
        "errors": [{"file": e["file"], "note": e["error"]} for e in index["errors"]],
        "runtime": {
            "input_sha256": meta["input_sha256"],
            "targets_found": sorted(index["target_ids"]),
            "input_error": input_error,
            "deterministic": True,
            "toolchain": "python-stdlib",
        },
    }
    # 回填 output_contract 全部字段：未知键不删不改名，缺失给 null/[]
    for k in output_contract:
        if k not in result:
            result[k] = []

    contract_meta = {
        "case_id": meta["case_id"],
        "input_sha256": meta["input_sha256"],
        "task_md_present": bool(meta["task_md"]),
        "case_json_present": bool(meta["case_json"]),
        "docx_files": [os.path.basename(p) for p in (meta.get("docx_paths") or [])],
        "output_contract": output_contract,
        "status_map": STATUS_MAP,
        "protection_aspects": PROTECTION_ASPECTS,
    }
    _write_json(os.path.join(output_dir, "result.json"), result)
    _write_json(os.path.join(work_dir, "contract_meta.json"), contract_meta)

    out = {
        "case_id": meta["case_id"],
        "status": status,
        "targets": sorted(index["target_ids"]),
        "input_sha256": meta["input_sha256"],
        "errors": summary["errors"],
    }
    return out


# --------------------------------------------------------------------------- #
# Step 3a：证据溯源校验（locator + 逐字 quote）
# --------------------------------------------------------------------------- #
def validate_evidence(result_path, index_path, work_dir):
    result = read_json_safe(result_path)
    index = read_json_safe(index_path)
    if result is None:
        return _report(work_dir, "evidence_report.json", False,
                       [{"issue": "result_unparseable"}],
                       "result.json 无法解析")
    if index is None:
        return _report(work_dir, "evidence_report.json", False,
                       [{"issue": "index_unparseable"}],
                       "target_index.json 无法解析")

    targets_by_id = {t["target_id"]: t for t in (index.get("targets") or [])}
    problems = []

    # 1) 每条 evidence 的 target_id / locator / quote 完整且逐字可回溯。
    for ev in result.get("evidence") or []:
        tid = ev.get("target_id")
        if not tid:
            problems.append({"target_id": None, "issue": "evidence_missing_target_id"})
            continue
        if tid not in targets_by_id:
            problems.append({"target_id": tid, "issue": "dangling_evidence"})
            continue
        if not ev.get("locator"):
            problems.append({"target_id": tid, "issue": "missing_locator"})
        q = ev.get("quote")
        if not q:
            problems.append({"target_id": tid, "issue": "missing_quote"})
        elif q not in targets_by_id[tid]["original"]:
            problems.append({"target_id": tid, "issue": "quote_not_found"})

    # 2) 每个目标段至少一条 evidence。
    evidenced = {ev.get("target_id") for ev in result.get("evidence") or []}
    for tid in sorted(targets_by_id):
        if tid not in evidenced:
            problems.append({"target_id": tid, "issue": "no_evidence"})

    # 3) 改写稿的 original 必须与材料逐字一致。
    by_id = {p.get("target_id"): p for p in result.get("result", {}).get("passages", [])}
    for tid in sorted(targets_by_id):
        p = by_id.get(tid)
        if not p:
            continue  # missing_passage 归 check 处理
        orig = p.get("original") or ""
        if orig and orig not in targets_by_id[tid]["original"]:
            problems.append({"target_id": tid, "issue": "original_mismatch"})

    return _report(work_dir, "evidence_report.json", not problems, problems,
                   "证据溯源校验" if not problems else "存在证据溯源问题")


# --------------------------------------------------------------------------- #
# Step 3b：结构一致性检查（E01—E08 齐全、字段完整、状态诚实）
# --------------------------------------------------------------------------- #
def check_consistency(result_path, index_path, work_dir):
    result = read_json_safe(result_path)
    index = read_json_safe(index_path)
    if result is None:
        return _report(work_dir, "check_report.json", False,
                       [{"issue": "result_unparseable"}], "result.json 无法解析")
    if index is None:
        return _report(work_dir, "check_report.json", False,
                       [{"issue": "index_unparseable"}], "target_index.json 无法解析")

    problems = []
    for k in DEFAULT_OUTPUT_CONTRACT:
        if k not in result:
            problems.append({"issue": "missing_top_key", "detail": k})
    if result.get("case_id") != index.get("case_id"):
        problems.append({"issue": "case_id_mismatch"})
    if result.get("status") not in STATUS_VALUES:
        problems.append({"issue": "bad_status", "detail": str(result.get("status"))})

    targets = index.get("targets") or []
    passages = result.get("result", {}).get("passages") or []
    by_id = {p.get("target_id"): p for p in passages}

    for t in targets:
        tid = t["target_id"]
        if tid not in by_id:
            problems.append({"target_id": tid, "issue": "missing_passage"})
            continue
        p = by_id[tid]
        if not (p.get("original") or "").strip():
            problems.append({"target_id": tid, "issue": "empty_original"})
        if not (p.get("replacement") or "").strip():
            problems.append({"target_id": tid, "issue": "empty_replacement"})
        if not (p.get("rationale") or "").strip():
            problems.append({"target_id": tid, "issue": "empty_rationale"})
        if not (p.get("fidelity_checklist") or []):
            problems.append({"target_id": tid, "issue": "empty_checklist"})

    coverage = _checklist_coverage(passages)
    hard = [p for p in problems if p.get("issue") in _HARD_ISSUES]
    status_honest = not (result.get("status") == "complete" and hard)
    if not status_honest:
        problems.append({"issue": "status_overclaimed", "detail": "status=complete 但存在硬性问题 %d 项" % len(hard)})

    return _report(
        work_dir, "check_report.json", not problems, problems,
        "结构一致性检查" if not problems else "存在结构一致性问题",
        coverage=coverage,
        status_honest=status_honest,
        targets_expected=[t["target_id"] for t in targets],
        targets_found=sorted(by_id),
    )


def _checklist_coverage(passages):
    cov = {a: 0 for a in PROTECTION_ASPECTS}
    for p in passages or []:
        texts = []
        for item in p.get("fidelity_checklist") or []:
            if isinstance(item, dict):
                texts.append((item.get("aspect") or "") + " " + (item.get("check") or ""))
            else:
                texts.append(str(item))
        joined = " ".join(texts)
        for a, kws in ASPECT_KEYWORDS.items():
            if any(k in joined for k in kws):
                cov[a] += 1
    return {"per_aspect": cov, "total_passages": len(passages or [])}


def _report(work_dir, name, ok, problems, message, **extra):
    report = {"ok": ok, "message": message, "problems": problems}
    report.update(extra)
    if work_dir:
        os.makedirs(work_dir, exist_ok=True)
        _write_json(os.path.join(work_dir, name), report)
    return report


# --------------------------------------------------------------------------- #
# Step 4：合并报告并收口
# --------------------------------------------------------------------------- #
def merge_reports(result_path, work_dir):
    result = read_json_safe(result_path)
    if result is None:
        return {"ok": False, "error": "result.json 无法解析"}

    ev = read_json_safe(os.path.join(work_dir, "evidence_report.json"))
    chk = read_json_safe(os.path.join(work_dir, "check_report.json"))
    if ev is None or chk is None:
        result.setdefault("change_log", []).append({
            "ts": _now_iso(), "step": "merge",
            "note": "evidence/check 报告缺失，未收口；请先运行 evidence 与 check",
        })
        result.setdefault("pending_human", []).append(
            "evidence/check 报告缺失，需重跑 scripts/main.py evidence 与 check")
        _write_json(result_path, result)
        return {"ok": False, "error": "evidence/check 报告缺失"}

    problems = _dedupe_problems((chk.get("problems") or []) + (ev.get("problems") or []))
    unc = result.setdefault("uncertainties", [])
    for pr in problems:
        unc.append({
            "source": "check+evidence",
            "target_id": pr.get("target_id"),
            "issue": pr.get("issue"),
            "detail": pr.get("detail") or pr.get("message") or "",
        })
    result["uncertainties"] = _dedupe_records(unc)
    result["uncertainty"] = result["uncertainties"]
    result.setdefault("change_log", []).append({
        "ts": _now_iso(), "step": "merge",
        "note": "合并 evidence/check 报告；问题 %d 项，覆盖率见 check_report.json" % len(problems),
    })

    result["status"] = _recompute_status(result, chk, ev)
    _write_json(result_path, result)
    return {"ok": True, "status": result["status"], "problems": len(problems)}


def _recompute_status(result, chk, ev):
    rt = result.get("runtime") or {}
    if rt.get("input_error"):
        return "input_error"
    targets_expected = chk.get("targets_expected") or []
    if not targets_expected:
        return "insufficient_evidence"
    hard = [p for p in (chk.get("problems") or []) if p.get("issue") in _HARD_ISSUES]
    hard += [p for p in (ev.get("problems") or []) if p.get("issue") in _HARD_ISSUES]
    return "complete" if not hard else "partial"


def _dedupe_problems(problems):
    seen = set()
    out = []
    for p in problems:
        key = json.dumps(p, ensure_ascii=False, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def _dedupe_records(records):
    seen = set()
    out = []
    for r in records:
        key = json.dumps(r, ensure_ascii=False, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


# --------------------------------------------------------------------------- #
# 自检（最小夹具全流程 + 确定性验证）
# --------------------------------------------------------------------------- #
def selfcheck():
    tmp = tempfile.mkdtemp(prefix="faithful_rewrite_selfcheck_")
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(inp)
        os.makedirs(out)
        os.makedirs(work)
        _write_case_fixture(inp)

        boot = bootstrap_result(inp, out, work)
        idx1 = _read_bytes(os.path.join(work, "target_index.json"))

        res_path = os.path.join(out, "result.json")
        _seed_passages(res_path)
        ev = validate_evidence(res_path, os.path.join(work, "target_index.json"), work)
        chk = check_consistency(res_path, os.path.join(work, "target_index.json"), work)

        out2 = os.path.join(tmp, "output2")
        work2 = os.path.join(tmp, "work2")
        os.makedirs(out2)
        os.makedirs(work2)
        bootstrap_result(inp, out2, work2)
        idx2 = _read_bytes(os.path.join(work2, "target_index.json"))
        det_ok = bool(idx1) and idx1 == idx2

        ok = bool(boot.get("targets")) and ev.get("ok") and chk.get("ok") and det_ok
        return {
            "ok": ok,
            "case_id": boot.get("case_id"),
            "targets": boot.get("targets"),
            "evidence_ok": ev.get("ok"),
            "check_ok": chk.get("ok"),
            "deterministic_index": det_ok,
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _write_case_fixture(input_dir):
    case = {
        "id": "SELFTEST",
        "task": "保真改写自检夹具",
        "output_contract": {
            "case_id": "string", "result": "object", "evidence": "array",
            "status": "string", "uncertainties": "array",
        },
    }
    _write_json(os.path.join(input_dir, "case.json"), case)
    with open(os.path.join(input_dir, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 保真改写自检夹具\n")
    _make_minimal_docx(os.path.join(input_dir, "SELFTEST.docx"))


def _make_minimal_docx(path):
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        "<w:p><w:r><w:t>E01 </w:t></w:r>"
        '<w:r><w:rPr><w:highlight w:val="yellow"/></w:rPr><w:t>拟验证事项</w:t></w:r>'
        "<w:r><w:t>，本方案尚未开展实测，待冻结验收值为 X。</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>E02 方法步骤：先校准传感器，再采集叶片图像。</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", doc_xml)


def _seed_passages(result_path):
    r = read_json_safe(result_path)
    if not isinstance(r, dict):
        return
    r["result"]["passages"] = [
        {
            "target_id": "E01",
            "original": "E01 拟验证事项，本方案尚未开展实测，待冻结验收值为 X。",
            "replacement": "E01 拟验证事项；本方案尚未开展实测，待冻结验收值为 X。",
            "rationale": "删除重复衔接，保留待验证状态、阶段顺序与验收条件。",
            "fidelity_checklist": [
                {"aspect": "研究状态与对象", "status": "preserved",
                 "check": "仍为待验证状态，未写成已完成研究", "evidence": "拟验证事项"},
                {"aspect": "数据及比较基准", "status": "preserved",
                 "check": "验收值 X 未改动", "evidence": "X"},
                {"aspect": "结论强度与适用边界", "status": "preserved",
                 "check": "保留“尚未开展实测”的限制", "evidence": "尚未开展实测"},
            ],
        },
        {
            "target_id": "E02",
            "original": "E02 方法步骤：先校准传感器，再采集叶片图像。",
            "replacement": "E02 方法步骤：先校准传感器，再采集叶片图像。",
            "rationale": "表达已清楚，原样保留（C01 E01 同类保留例外）。",
            "fidelity_checklist": [
                {"aspect": "方法步骤与方向", "status": "preserved",
                 "check": "步骤顺序与方向不变", "evidence": "先校准传感器，再采集叶片图像"},
            ],
        },
    ]
    r["evidence"] = [
        {"target_id": "E01", "locator": "P1", "quote": "拟验证事项",
         "diff_note": "仅调整标点衔接，未改变事实"},
        {"target_id": "E02", "locator": "P2", "quote": "先校准传感器，再采集叶片图像",
         "diff_note": "原样保留"},
    ]
    _write_json(result_path, r)
