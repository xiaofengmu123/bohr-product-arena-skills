#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 保真改写 Skill 的共享实现（纯 Python 标准库）。

本模块被 main.py 与 selftest.py 复用，不生成科研内容；只负责：
输入发现、docx/文本真实解析（含黄色高亮）、编号段 E01—E08 定位、
结构化中间产物（passage_model.json / plan.json）落盘、
输出契约 / 证据溯源 / 范围一致性校验、报告合并与最小夹具自检。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

STATUS_COMPLETE = "complete"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"
STATUS_FAILED = "failed"

# 题目 output_contract 统一字段（见 task.md「统一输出字段」）。
CONTRACT_FIELDS = ["case_id", "result", "evidence", "status", "uncertainties"]
# 固定附加字段：保证可复核、可追溯、可留痕。
EXTRA_FIELDS = [
    "sources", "uncertainty", "pending_human", "change_log",
    "errors", "degradations", "runtime",
]

# R1/R2 八类保真原子单元 + 跨类数值 + 锁定文本。
ATOMIC_KINDS = [
    "research_state",    # 研究状态与对象（R1）
    "data_baseline",     # 数据及比较基准（R1）
    "term_definition",   # 术语与定义（R1）
    "method_direction",  # 方法步骤与方向（R1）
    "citation",          # 引文与归属（R2）
    "premise_negation",  # 共同前提与否定范围（R2）
    "obs_expl_plan",     # 观测/解释/方案/示例区分（R2）
    "claim_strength",    # 结论强度与适用边界（R2）
    "number_unit",       # 数值/单位/样本量/显著性（跨类）
    "locked_text",       # 锁定文本
]

FIDELITY_STATUSES = ("preserved", "changed_intentionally", "needs_review")

_MATERIAL_EXTS = {".docx", ".doc", ".md", ".txt", ".json", ".html", ".xml"}
_MAX_FILE_BYTES = 4 * 1024 * 1024  # 4MB


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _makedirs(path: str) -> None:
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)


def _read_text(path: str, fallback: str = "") -> str:
    """utf-8-sig 读取并容错 BOM/坏编码。"""
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
        except OSError:
            return fallback
    return fallback


def _read_json(path: str, default=None):
    if not path or not os.path.isfile(path):
        return default
    try:
        raw = _read_text(path)
        if not raw.strip():
            return default
        return json.loads(raw)
    except Exception:
        return default


def _write_text(path: str, text: str) -> None:
    _makedirs(path)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _write_json(path: str, obj) -> None:
    _makedirs(path)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _p(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2)


# --------------------------------------------------------------------------- #
# 输入发现
# --------------------------------------------------------------------------- #
def discover_inputs(input_dir: str) -> dict:
    info = {
        "input_dir": input_dir,
        "case_json_path": None,
        "task_md_path": None,
        "case_id": None,
        "case_meta": {},
        "embedded_text": "",
        "materials": [],
        "errors": [],
        "degradations": [],
    }
    if not os.path.isdir(input_dir):
        info["errors"].append(f"输入目录不存在: {input_dir}")
        info["case_id"] = os.path.basename(input_dir.rstrip("/\\")) or "unknown"
        return info

    for name in ("case.json", "input.json", "task.json"):
        p = os.path.join(input_dir, name)
        if os.path.isfile(p):
            info["case_json_path"] = p
            break
    for name in ("task.md", "task.txt", "instruction.txt", "README.md"):
        p = os.path.join(input_dir, name)
        if os.path.isfile(p):
            info["task_md_path"] = p
            break

    data = None
    if info["case_json_path"]:
        try:
            data = _read_json(info["case_json_path"])
            if not isinstance(data, dict):
                raise ValueError("case.json 顶层不是对象")
        except Exception as exc:  # noqa: BLE001
            info["errors"].append(f"case.json 解析失败: {exc}")
            data = None

    if isinstance(data, dict):
        info["case_id"] = data.get("case_id") or data.get("id") or data.get("caseId")
        meta = {}
        for key in ("target_ids", "targets", "expected_targets"):
            v = data.get(key)
            if isinstance(v, list) and v:
                meta["target_ids"] = [str(x) for x in v]
                break
        if isinstance(data.get("num_targets"), int) and data["num_targets"] > 0:
            meta["num_targets"] = data["num_targets"]
        if data.get("language") in ("zh", "en"):
            meta["language"] = data["language"]
        info["case_meta"] = meta
        # 可能的正文内嵌文本（Word 也可能以 base64 形式出现）。
        for key in ("content", "text", "manuscript", "manuscript_text", "document_text", "body"):
            v = data.get(key)
            if isinstance(v, str) and v.strip():
                info["embedded_text"] = v[:400000]
                break
        _collect_material_refs(data, input_dir, info)

    if not info["case_id"]:
        info["case_id"] = os.path.basename(input_dir.rstrip("/\\")) or "unknown"

    _scan_material_files(input_dir, info)
    return info


def _collect_material_refs(data: dict, input_dir: str, info: dict) -> None:
    """处理 case.json 内可能指向材料的字段（路径列表或 base64 内容）。"""
    # 1) 文件路径引用
    for key in ("materials", "files", "documents"):
        items = data.get(key)
        if not isinstance(items, list):
            continue
        for it in items:
            if isinstance(it, dict):
                p = it.get("path") or it.get("file") or it.get("file_path")
                if isinstance(p, str):
                    cand = p if os.path.isabs(p) else os.path.join(input_dir, p)
                    if os.path.isfile(cand):
                        _append_material(info, cand)
                content = it.get("content") or it.get("data") or it.get("base64")
                name = it.get("name") or it.get("filename")
                if isinstance(content, str) and content and _looks_base64(content):
                    _decode_embedded(info, input_dir, name, content)
    # 2) 直接 base64 字段
    for key in ("docx_base64", "document_base64", "file_base64"):
        v = data.get(key)
        if isinstance(v, str) and _looks_base64(v):
            _decode_embedded(info, input_dir, None, v)


def _looks_base64(s: str) -> bool:
    if not s or len(s) < 64:
        return False
    if re.fullmatch(r"[A-Za-z0-9+/=\s]+", s):
        return True
    return False


def _decode_embedded(info: dict, input_dir: str, name, b64: str) -> None:
    import base64
    try:
        raw = base64.b64decode("".join(b64.split()))
    except Exception:  # noqa: BLE001
        return
    if len(raw) > _MAX_FILE_BYTES:
        info["degradations"].append("内嵌材料过大被跳过")
        return
    if not name:
        name = "embedded.docx"
    if not re.search(r"\.(docx|md|txt)$", name, re.I):
        name += ".docx" if raw[:2] == b"PK" else ".txt"
    dst = os.path.join(input_dir, name)
    try:
        _write_text(dst, raw.decode("utf-8", "replace")) if raw[:2] != b"PK" else _write_bytes(dst, raw)
        _append_material(info, dst)
    except OSError:
        return


def _write_bytes(path: str, raw: bytes) -> None:
    _makedirs(path)
    with open(path, "wb") as f:
        f.write(raw)


def _scan_material_files(input_dir: str, info: dict) -> None:
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            if fn in ("case.json", "input.json", "task.json", "task.md", "task.txt"):
                continue
            p = os.path.join(root, fn)
            ext = os.path.splitext(fn)[1].lower()
            if ext not in _MATERIAL_EXTS:
                continue
            _append_material(info, p)


def _append_material(info: dict, path: str) -> None:
    if not os.path.isfile(path):
        return
    try:
        size = os.path.getsize(path)
    except OSError:
        return
    if size > _MAX_FILE_BYTES:
        info["degradations"].append(f"材料过大被跳过({size // 1024}KB): {os.path.basename(path)}")
        return
    key = os.path.abspath(path)
    if any(m["path"] == key for m in info["materials"]):
        return
    info["materials"].append({
        "path": key,
        "name": os.path.basename(path),
        "ext": os.path.splitext(path)[1].lower(),
        "size": size,
    })


# --------------------------------------------------------------------------- #
# 解析：docx / 文本 -> 段落 -> 编号段
# --------------------------------------------------------------------------- #
def extract_docx(path: str):
    """解析 .docx，返回段落列表 [{index, text, highlighted, has_highlight}]。"""
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        doc_entry = "word/document.xml"
        if doc_entry not in names:
            doc_entry = next((n for n in names if n.endswith("/document.xml")), None)
        if not doc_entry:
            raise ValueError("docx 中未找到 document.xml")
        xml_bytes = z.read(doc_entry)
    root = ET.fromstring(xml_bytes)
    body = root.find(W_NS + "body")
    if body is None:
        body = root
    paragraphs = []
    for i, p in enumerate(body.findall(W_NS + "p")):
        parts, hl_parts = [], []
        for r in p.iter(W_NS + "r"):
            t = r.find(W_NS + "t")
            txt = ""
            if t is not None and t.text:
                txt = t.text
            rpr = r.find(W_NS + "rPr")
            hl = None
            if rpr is not None:
                h = rpr.find(W_NS + "highlight")
                if h is not None:
                    hl = h.get(W_NS + "val") or h.get("val")
            if txt:
                parts.append(txt)
                if hl == "yellow":
                    hl_parts.append(txt)
            # 软换行作为段落内换行
            if r.find(W_NS + "br") is not None:
                parts.append("\n")
        text = "".join(parts)
        paragraphs.append({
            "index": i,
            "text": text,
            "highlighted": hl_parts,
            "has_highlight": bool(hl_parts),
        })
    return paragraphs


def extract_text(path: str):
    """把纯文本/markdown 按空行拆成段落。"""
    raw = _read_text(path)
    paras = []
    idx = 0
    for block in re.split(r"\n\s*\n|\r\n\s*\r\n", raw):
        block = block.strip()
        if not block:
            continue
        # markdown 标题等仍作为段落保留，便于定位
        paras.append({"index": idx, "text": block, "highlighted": [], "has_highlight": False})
        idx += 1
    return paras


def _find_marker(text: str):
    """定位编号段标签 E01—E08（容忍【E01】/（E01）/E01: 等写法，避免词内误报）。"""
    for m in re.finditer(r"E0[1-9]", text):
        s, e = m.start(), m.end()
        before = text[s - 1] if s > 0 else ""
        after = text[e] if e < len(text) else ""
        ok_before = before in ("", " ", "\u3000", "【", "[", "（", "(", "、", "。", "\n", "\t", "：", ":", "—")
        ok_after = after in ("", " ", "\u3000", "】", "]", "）", ")", "、", "。", "\n", "\t", "：", ":", "-", "—")
        if ok_before and ok_after:
            return m.group(0)
    return None


def detect_targets(paragraphs):
    """把段落序列切分为编号目标段。返回 [{id, start_index, end_index, flagged}]。"""
    targets, current = [], None
    for p in paragraphs:
        marker = _find_marker(p["text"])
        if marker:
            if current is not None:
                current["end_index"] = p["index"]
                targets.append(current)
            current = {"id": marker, "start_index": p["index"], "end_index": None}
    if current is not None:
        current["end_index"] = len(paragraphs)
        targets.append(current)
    return targets


def _detect_language(paragraphs, info) -> str:
    if info.get("case_meta", {}).get("language"):
        return info["case_meta"]["language"]
    text = " ".join(p["text"] for p in paragraphs)[:20000]
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    latin = sum(1 for ch in text if ch.isalpha() and ord(ch) < 128)
    return "zh" if cjk >= latin * 0.5 else "en"


def _load_paragraphs(info):
    """选择最可能包含编号段的材料进行解析，返回 (paragraphs, source, source_type)。"""
    best, best_score, source, src_type = [], -1, None, None
    for mat in info.get("materials", []):
        try:
            if mat["ext"] == ".docx":
                paras = extract_docx(mat["path"])
                st = "docx"
            elif mat["ext"] in (".md", ".txt"):
                paras = extract_text(mat["path"])
                st = mat["ext"][1:]
            elif mat["ext"] == ".json":
                data = _read_json(mat["path"])
                txt = data.get("content") or data.get("text") if isinstance(data, dict) else None
                if not isinstance(txt, str):
                    continue
                paras = _split_paragraphs(txt)
                st = "json"
            else:
                continue
        except Exception as exc:  # noqa: BLE001
            info["degradations"].append(f"{mat['name']} 解析失败: {exc}")
            continue
        score = sum(1 for p in paras if _find_marker(p["text"]))
        if score > best_score:
            best, best_score, source, src_type = paras, score, mat["path"], st
    if best:
        return best, source, src_type
    if info.get("embedded_text"):
        return _split_paragraphs(info["embedded_text"]), "case.json(embedded)", "embedded"
    return [], None, None


def _split_paragraphs(text: str):
    paras = []
    idx = 0
    for block in re.split(r"\n\s*\n|\r\n\s*\r\n", text):
        block = block.strip()
        if not block:
            continue
        paras.append({"index": idx, "text": block, "highlighted": [], "has_highlight": False})
        idx += 1
    return paras


# --------------------------------------------------------------------------- #
# 骨架 / 中间产物
# --------------------------------------------------------------------------- #
def _expected_targets(info) -> list:
    meta = info.get("case_meta", {})
    if meta.get("target_ids"):
        return meta["target_ids"]
    n = meta.get("num_targets")
    if n and 1 <= n <= 9:
        return [f"E0{i}" for i in range(1, n + 1)]
    return [f"E0{i}" for i in range(1, 9)]


def _empty_result(case_id: str, info: dict) -> dict:
    errors = list(info.get("errors", []))
    degradations = list(info.get("degradations", []))
    status = STATUS_PARTIAL
    if any("case.json 解析失败" in e for e in errors):
        status = STATUS_INPUT_ERROR
    elif not info.get("case_json_path") and not info.get("materials") and not info.get("embedded_text"):
        status = STATUS_INSUFFICIENT
    return {
        "case_id": case_id,
        "result": {"targets": [], "rewrites": {}, "fidelity_checklist": [], "deliverable_files": []},
        "evidence": [],
        "status": status,
        "uncertainties": [],
        "uncertainty": {"items": [], "count": 0},
        "sources": [],
        "pending_human": [],
        "change_log": [{"ts": _now(), "step": "init", "note": "result.json 骨架落盘"}],
        "errors": errors,
        "degradations": degradations,
        "runtime": {"created_at": _now(), "model_requests": 0, "elapsed_seconds": None},
    }


def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    """Step 0：落盘 contract_meta / material_index / result.json 骨架。"""
    info = discover_inputs(input_dir)
    case_id = info["case_id"]

    contract_meta = {
        "case_id": case_id,
        "output_contract_fields": CONTRACT_FIELDS,
        "extra_fields": EXTRA_FIELDS,
        "atomic_kinds": ATOMIC_KINDS,
        "fidelity_statuses": FIDELITY_STATUSES,
        "expected_targets": _expected_targets(info),
        "created_at": _now(),
    }
    _write_json(os.path.join(work_dir, "contract_meta.json"), contract_meta)

    material_index = {
        "case_id": case_id,
        "case_json_path": info["case_json_path"],
        "task_md_path": info["task_md_path"],
        "input_files": info["materials"],
        "targets": [],
        "errors": info["errors"],
        "degradations": info["degradations"],
        "created_at": _now(),
    }
    _write_json(os.path.join(work_dir, "material_index.json"), material_index)

    result = _empty_result(case_id, info)
    _write_json(os.path.join(output_dir, "result.json"), result)
    return {
        "ok": True,
        "case_id": case_id,
        "status": result["status"],
        "materials": len(info["materials"]),
        "expected_targets": contract_meta["expected_targets"],
        "errors": info["errors"],
        "degradations": info["degradations"],
    }


def parse_materials(input_dir: str, work_dir: str) -> dict:
    """Step 0/1：解析材料，落盘 passage_model.json 与 plan.json 骨架。"""
    info = discover_inputs(input_dir)
    paragraphs, source, src_type = _load_paragraphs(info)
    targets = detect_targets(paragraphs)
    case_id = info["case_id"]
    language = _detect_language(paragraphs, info)

    pm = {
        "case_id": case_id,
        "language": language,
        "source": source,
        "source_type": src_type,
        "full_document_paragraphs": [
            {"index": p["index"], "text": p["text"]} for p in paragraphs
        ],
        "targets": [],
        "conflicts": [],
        "gaps": [],
        "pending_human": [],
        "updated_at": _now(),
    }
    for t in targets:
        start, end = t["start_index"], t["end_index"] or len(paragraphs)
        seg = paragraphs[start:end]
        orig = "\n".join(p["text"] for p in seg if p["text"].strip())
        flagged = []
        for p in seg:
            flagged.extend(p.get("highlighted") or [])
        pm["targets"].append({
            "id": t["id"],
            "paragraph_range": [start, end],
            "original_verbatim": orig,
            "flagged_spans": flagged,
            "scope_note": "仅改本编号段及高亮表达所在句，未编号段落不改",
            "diagnosis": {"issues": [], "edit_intent": ""},
            "atomic_units": [],
            "rewrite": "",
            "fidelity_rows": [],
        })

    _write_json(os.path.join(work_dir, "passage_model.json"), pm)

    plan = {
        "case_id": case_id,
        "language": language,
        "targets": [
            {
                "id": t["id"],
                "status": "planned",
                "diagnosis": "",
                "plan": "",
                "protected_points": [],
            }
            for t in pm["targets"]
        ],
        "global_rules": [
            "只改编号段/高亮表达，未编号段落不动",
            "保留全部数值/单位/样本量/引文/术语/方向/范围",
            "不得把计划/示例/解释写成已完成研究",
            "不得升级因果或外推结论",
            "缺项显式标注（[缺失]/[待确认]），不编造",
        ],
        "updated_at": _now(),
    }
    _write_json(os.path.join(work_dir, "plan.json"), plan)

    mi_path = os.path.join(work_dir, "material_index.json")
    mi = _read_json(mi_path, {})
    mi["targets"] = [
        {"id": t["id"], "paragraph_range": [t["start_index"], t["end_index"] or len(paragraphs)]}
        for t in targets
    ]
    mi["expected_targets"] = _expected_targets(info)
    mi["paragraph_count"] = len(paragraphs)
    mi["source"] = source
    mi["updated_at"] = _now()
    _write_json(mi_path, mi)

    return {
        "ok": True,
        "case_id": case_id,
        "targets_found": [t["id"] for t in targets],
        "expected_targets": _expected_targets(info),
        "paragraphs": len(paragraphs),
        "flagged_spans_total": sum(len(t["flagged_spans"]) for t in pm["targets"]),
        "source": source,
        "language": language,
    }


# --------------------------------------------------------------------------- #
# 校验
# --------------------------------------------------------------------------- #
def check_consistency(work_dir: str, result_path: str) -> dict:
    """Step 3：契约字段 / 编号段齐备 / 溯源 quote / 核对行 三查。"""
    pm = _read_json(os.path.join(work_dir, "passage_model.json"))
    result = _read_json(result_path)
    mi = _read_json(os.path.join(work_dir, "material_index.json"), {})
    report = {"ok": True, "issues": [], "warnings": [], "contract_missing": [],
              "target_summary": {}, "checked_at": _now()}

    if result is None:
        report["ok"] = False
        report["issues"].append("result.json 不存在或无法解析")
    else:
        for k in CONTRACT_FIELDS:
            if k not in result:
                report["contract_missing"].append(k)
                report["issues"].append(f"result.json 缺契约字段 {k}")
        for k in ("sources", "change_log"):
            if k not in result:
                report["issues"].append(f"result.json 缺附加字段 {k}")

    if pm is None:
        report["ok"] = False
        report["issues"].append("passage_model.json 缺失：先运行 parse")
        _write_json(os.path.join(work_dir, "check_report.json"), report)
        return report

    expected = list((mi or {}).get("expected_targets") or [f"E0{i}" for i in range(1, 9)])
    found = [t["id"] for t in pm.get("targets", [])]
    missing = [x for x in expected if x not in found]
    report["target_summary"] = {"expected": expected, "found": found, "missing": missing}

    for t in pm.get("targets", []):
        tid = t.get("id", "?")
        if not (t.get("original_verbatim") or "").strip():
            report["issues"].append(f"{tid}: 缺 original_verbatim")
        if not (t.get("rewrite") or "").strip():
            report["issues"].append(f"{tid}: 缺 rewrite（可直接替换的改写稿）")
        rows = t.get("fidelity_rows") or []
        if not rows:
            report["issues"].append(f"{tid}: 缺 fidelity_rows（保真核对表）")
        for r in rows:
            if not (r.get("original_quote") and r.get("original_locator")):
                report["issues"].append(f"{tid}: 核对行缺 original_quote/original_locator")
            if not r.get("status"):
                report["issues"].append(f"{tid}: 核对行缺 status")
            elif r.get("status") not in FIDELITY_STATUSES:
                report["warnings"].append(f"{tid}: 核对行状态 {r.get('status')} 不在 {FIDELITY_STATUSES}")
        for au in t.get("atomic_units") or []:
            if not (au.get("quote") and au.get("locator")):
                report["issues"].append(f"{tid}: 原子单元 {au.get('id', '?')} 缺 quote/locator")
            if au.get("kind") and au["kind"] not in ATOMIC_KINDS:
                report["warnings"].append(f"{tid}: 未知原子类别 {au.get('kind')}")

    for x in missing:
        report["issues"].append(f"缺失目标段 {x}")
    if report["issues"]:
        report["ok"] = False
    _write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# --------------------------------------------------------------------------- #
# 合并 / 交付
# --------------------------------------------------------------------------- #
def merge_reports(result_path: str, work_dir: str, output_dir: str) -> dict:
    """Step 4：把 passage_model/plan/check 合并进 result.json 并出可编辑交付物。"""
    pm = _read_json(os.path.join(work_dir, "passage_model.json"))
    plan = _read_json(os.path.join(work_dir, "plan.json"))
    report = _read_json(os.path.join(work_dir, "check_report.json")) or {
        "ok": False, "issues": ["未运行 check"], "warnings": []
    }
    result = _read_json(result_path) or {}

    case_id = result.get("case_id") or (pm or {}).get("case_id") or "unknown"
    targets = (pm or {}).get("targets", [])
    rewrites, checklist, evidence = {}, [], []

    for t in targets:
        tid = t["id"]
        rewrites[tid] = t.get("rewrite", "")
        rows = t.get("fidelity_rows", [])
        checklist.append({"target": tid, "rows": rows})
        for au in t.get("atomic_units", []):
            evidence.append({
                "target": tid, "unit_id": au.get("id"), "kind": au.get("kind"),
                "locator": au.get("locator"), "quote": au.get("quote"),
                "preserve": au.get("preserve", True),
            })
        for r in rows:
            evidence.append({
                "target": tid, "unit_id": r.get("id", "fidelity"), "kind": "fidelity_check",
                "locator": r.get("original_locator"), "quote": r.get("original_quote"),
                "new_quote": r.get("new_quote"), "status": r.get("status"),
            })

    result["case_id"] = case_id
    result["result"] = {
        "targets": [t["id"] for t in targets],
        "rewrites": rewrites,
        "fidelity_checklist": checklist,
        "deliverable_files": ["rewrites.md", "fidelity_checklist.md", "passage_model.json", "plan.json"],
    }
    result["evidence"] = evidence
    result["sources"] = _build_sources(pm)
    result["uncertainties"] = _build_uncertainties(pm, report)
    result["uncertainty"] = {"items": result["uncertainties"], "count": len(result["uncertainties"])}
    result["pending_human"] = list((pm or {}).get("pending_human", []))
    result["pending_human"].extend(u for u in result["uncertainties"] if "待确认" in u or "待复核" in u)
    result["errors"] = result.get("errors", [])
    result["degradations"] = result.get("degradations", [])

    result["status"] = _decide_status(result, pm, report)
    log = result.get("change_log", [])
    log.append({"ts": _now(), "step": "merge",
                "note": f"合并 check 报告，status={result['status']}，targets={len(targets)}"})
    result["change_log"] = log
    result["runtime"] = {
        "created_at": result.get("runtime", {}).get("created_at", _now()),
        "merged_at": _now(),
        "model_requests": result.get("runtime", {}).get("model_requests", 0),
    }
    _write_json(result_path, result)

    # 交付物
    _write_text(os.path.join(output_dir, "rewrites.md"), render_rewrites_md(pm, case_id))
    _write_text(os.path.join(output_dir, "fidelity_checklist.md"), render_fidelity_md(pm, case_id))
    if pm is not None:
        _write_json(os.path.join(output_dir, "passage_model.json"), pm)
    if plan is not None:
        _write_json(os.path.join(output_dir, "plan.json"), plan)

    return {
        "ok": True,
        "status": result["status"],
        "targets": len(targets),
        "issues": report.get("issues", []),
        "warnings": report.get("warnings", []),
        "deliverable_files": result["result"]["deliverable_files"],
    }


def _build_sources(pm) -> list:
    if not pm:
        return []
    return [{
        "source": pm.get("source"),
        "type": pm.get("source_type"),
        "case_id": pm.get("case_id"),
        "note": "材料定位：passage_model.json 的 original_verbatim / flagged_spans / atomic_units 逐字引用该来源",
    }]


def _build_uncertainties(pm, report) -> list:
    items = []
    for g in (pm or {}).get("gaps", []):
        items.append(str(g))
    for c in (pm or {}).get("conflicts", []):
        items.append(str(c))
    for t in (pm or {}).get("targets", []):
        for r in t.get("fidelity_rows", []):
            if r.get("status") == "needs_review":
                items.append(f"{t['id']} 核对行待复核: {r.get('check', '')}")
    for iss in report.get("issues", []):
        items.append(iss)
    seen, out = set(), []
    for x in items:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _decide_status(result, pm, report) -> str:
    errs = result.get("errors", [])
    if any("case.json 解析失败" in e for e in errs):
        return STATUS_INPUT_ERROR
    targets = (pm or {}).get("targets", [])
    if not targets and not (pm or {}).get("source"):
        return STATUS_INSUFFICIENT
    all_done = bool(report.get("ok")) and all((t.get("rewrite") or "").strip() for t in targets)
    return STATUS_COMPLETE if all_done else STATUS_PARTIAL


# --------------------------------------------------------------------------- #
# 渲染
# --------------------------------------------------------------------------- #
def render_rewrites_md(pm, case_id: str) -> str:
    lines = [f"# 逐段可替换改写稿 — {case_id}", "",
             "> 范围：仅替换编号段落（高亮表达及其所在句）；未编号段落保持原样。",
             "> 每段标题下的文本可直接粘贴替换原稿对应编号段落（不含 E0X 编号标签）。", ""]
    for t in (pm or {}).get("targets", []):
        lines.append(f"## {t['id']}")
        lines.append("")
        lines.append((t.get("rewrite") or "`[缺失]`").strip())
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_fidelity_md(pm, case_id: str) -> str:
    lines = [f"# 保真核对表 — {case_id}", "",
             "状态：`preserved`=原义保留；`changed_intentionally`=有意调整且有依据；`needs_review`=待人工复核。", ""]
    for t in (pm or {}).get("targets", []):
        lines.append(f"## {t['id']}")
        lines.append("")
        lines.append("| 检查项 | 原文依据（locator+quote） | 改稿对应 | 状态 |")
        lines.append("|-|-|-|-|")
        rows = t.get("fidelity_rows") or []
        if not rows:
            lines.append("| `[缺失]` | `[缺失]` | `[缺失]` | needs_review |")
        for r in rows:
            oq = (r.get("original_quote") or "?").replace("|", "\\|")
            loc = (r.get("original_locator") or "?").replace("|", "\\|")
            nq = (r.get("new_quote") or "?").replace("|", "\\|")
            st = r.get("status") or "needs_review"
            lines.append(f"| {r.get('check', '?')} | {loc}: “{oq}” | “{nq}” | {st} |")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------- #
# 自检
# --------------------------------------------------------------------------- #
def _make_docx(path: str) -> None:
    ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" '
          'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
          '</Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>')
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
           '<w:p><w:r><w:t>E01 风电叶片检测方案当前处于概念阶段。</w:t></w:r></w:p>'
           '<w:p><w:r><w:rPr><w:highlight w:val="yellow"/></w:rPr><w:t>本文提出一种新的检测方法。</w:t></w:r></w:p>'
           '<w:p><w:r><w:t>E02 需要验证叶片表面裂纹的识别能力。</w:t></w:r></w:p>'
           '</w:body></w:document>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)


def selfcheck() -> dict:
    """最小夹具全流程自检：空输入 / 坏 JSON / 完整 docx 夹具。退出码 0 为通过。"""
    details, ok = [], True
    base = tempfile.mkdtemp(prefix="fidelity_skill_selfcheck_")
    try:
        # 1) 空输入目录
        d = os.path.join(base, "empty")
        os.makedirs(os.path.join(d, "input"))
        bootstrap_result(os.path.join(d, "input"), os.path.join(d, "output"), os.path.join(d, "work"))
        r1 = _read_json(os.path.join(d, "output", "result.json"))
        if not (r1 and r1.get("status") == STATUS_INSUFFICIENT):
            ok = False
            details.append("空输入未返回 insufficient_evidence")
        else:
            details.append("空输入 OK")

        # 2) 坏 JSON
        d2 = os.path.join(base, "badjson")
        os.makedirs(os.path.join(d2, "input"))
        with open(os.path.join(d2, "input", "case.json"), "w", encoding="utf-8") as f:
            f.write("{ not valid json")
        bootstrap_result(os.path.join(d2, "input"), os.path.join(d2, "output"), os.path.join(d2, "work"))
        r2 = _read_json(os.path.join(d2, "output", "result.json"))
        if not (r2 and r2.get("status") == STATUS_INPUT_ERROR and any("case.json 解析失败" in e for e in r2.get("errors", []))):
            ok = False
            details.append("坏 JSON 未正确降级为 input_error")
        else:
            details.append("坏 JSON OK")

        # 3) 完整 docx 夹具（2 个编号段 + 黄色高亮）
        d3 = os.path.join(base, "full")
        os.makedirs(os.path.join(d3, "input"))
        with open(os.path.join(d3, "input", "case.json"), "w", encoding="utf-8") as f:
            json.dump({"case_id": "C01", "target_ids": ["E01", "E02"]}, f, ensure_ascii=False)
        _make_docx(os.path.join(d3, "input", "manuscript.docx"))
        bootstrap_result(os.path.join(d3, "input"), os.path.join(d3, "output"), os.path.join(d3, "work"))
        parse_materials(os.path.join(d3, "input"), os.path.join(d3, "work"))
        pm_path = os.path.join(d3, "work", "passage_model.json")
        pm = _read_json(pm_path)
        if not pm or len(pm.get("targets", [])) != 2:
            ok = False
            details.append(f"docx 解析目标数错误: {len((pm or {}).get('targets', []))}")
        else:
            if not any(pm["targets"][0].get("flagged_spans")):
                ok = False
                details.append("docx 黄色高亮未提取")
            else:
                details.append("docx 解析+高亮 OK")
        # 模拟模型写入内容（自检不生成科研结论，仅做机械改写）
        for t in pm["targets"]:
            tid = t["id"]
            quote = t["original_verbatim"][:20]
            loc = f"para {t['paragraph_range'][0]}"
            t["atomic_units"] = [{"id": f"{tid}-a1", "kind": "research_state",
                                  "quote": quote, "locator": loc, "preserve": True}]
            t["rewrite"] = t["original_verbatim"].replace("提出", "给出", 1)
            t["fidelity_rows"] = [{"id": f"{tid}-f1", "check": "研究状态与对象",
                                   "original_quote": quote, "original_locator": loc,
                                   "new_quote": t["rewrite"][:20], "status": "preserved"}]
        _write_json(pm_path, pm)
        rep = check_consistency(os.path.join(d3, "work"), os.path.join(d3, "output", "result.json"))
        if not rep.get("ok"):
            ok = False
            details.append(f"check 未通过: {rep.get('issues')}")
        else:
            details.append("check OK")
        mr = merge_reports(os.path.join(d3, "output", "result.json"),
                           os.path.join(d3, "work"), os.path.join(d3, "output"))
        r3 = _read_json(os.path.join(d3, "output", "result.json"))
        if not (r3 and r3.get("status") == STATUS_COMPLETE):
            ok = False
            details.append(f"merge 未达 complete: {mr.get('status')}")
        else:
            details.append("merge OK")
        for fn in ("rewrites.md", "fidelity_checklist.md", "passage_model.json", "plan.json"):
            if not os.path.isfile(os.path.join(d3, "output", fn)):
                ok = False
                details.append(f"缺少交付文件 {fn}")
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return {"ok": ok, "details": details}
