#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研保真改写 Skill 的共享实现（纯标准库，无第三方依赖）。

职责：输入发现、DOCX 解析、目标段落定位、数字/引文/论断力度审计、
结果骨架落盘、证据溯源校验、一致性检查、报告合并与自检。

设计约束：
- 不生成科研内容，只做机械、可复核的处理；改写本身由模型完成。
- 任何函数面对空输入/坏 JSON/坏编码/缺文件都不抛异常，返回结构化结果。
- 重复运行结果一致（无随机性）。
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import time
import zipfile
from xml.etree import ElementTree as ET

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# 目标段落编号：E01–E08（固定案例 8 处），公开案例 9 处；兼容 1–3 位编号。
# 前后加词边界，避免误匹配 [S:e01_1] 等标记内部的 "e01"。
TARGET_RE = re.compile(r"(?<![\w])E\s*(\d{1,3})(?!\w)", re.IGNORECASE)

# 论断力度码（SKILL 约定，用于"力度锁定"核对）
STRENGTH_CODES = ("fact", "corr", "causal", "hyp", "plan", "example", "explain", "qual")

# 逐字引用标记与引用键标记
S_MARK_RE = re.compile(r"\[S:([A-Za-z0-9_.\-]+)\]")
C_MARK_RE = re.compile(r"\[C:([A-Za-z0-9_.\-]+)\]")

# 数字（含单位）抽取：先剔除 E 编号与 [1] 型引文，再抽数值。
_CITE_BRACKET_RE = re.compile(r"\[\s*\d+(?:\s*[-,，;]\s*\d+)*\s*\]")
_NUM_RE = re.compile(
    r"(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)"
    r"\s*(%|‰|°C|℃|°|mm|cm|dm|m|km|kg|g|mg|μg|s|ms|min|h|hr|kPa|MPa|GPa|Pa|"
    r"W|kW|MW|GW|Hz|kHz|MHz|GHz|V|kV|A|mA|N|kN|m/s|m²|m³|m2|m3|dB|倍|个|次|例|项|台|套)?"
)

# 引文键（[1] / [3,5] / [1-3] / (作者, 2020a)）
_BRACKET_CITE_RE = re.compile(r"\[(\d+(?:[-,，;]\d+)*)\]")
_AUTHYEAR_CITE_RE = re.compile(r"\(([^()]{0,60}?\b(?:19|20)\d{2}[a-z]?)\)")

DEFAULT_STATUSES = ("complete", "partial", "insufficient_evidence", "input_error", "failed")


# ---------------------------------------------------------------------------
# 基础 IO（容错）
# ---------------------------------------------------------------------------
def read_text(path):
    """按 utf-8-sig → utf-8 → latin-1 顺序容错读取文本。失败返回 None。"""
    if not path or not os.path.exists(path):
        return None
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
        except OSError:
            return None
    return None


def load_json(path, default=None):
    """容错读取 JSON。坏 JSON / 缺文件返回 default。"""
    txt = read_text(path)
    if txt is None:
        return default
    try:
        return json.loads(txt)
    except (ValueError, TypeError):
        return default


def write_json(path, obj):
    """原子写入 JSON（先写临时文件再替换）。"""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _strip_ns(tag):
    return tag.split("}")[-1]


# ---------------------------------------------------------------------------
# DOCX 解析
# ---------------------------------------------------------------------------
def parse_docx(data: bytes):
    """解析 docx 字节，返回 [{text, runs:[{text, highlight}]}]；失败返回 None。"""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError):
        return None
    try:
        doc_xml = zf.read("word/document.xml")
    except KeyError:
        return None
    try:
        root = ET.fromstring(doc_xml)
    except ET.ParseError:
        return None

    paragraphs = []
    for p in root.iter(W_NS + "p"):
        runs = []
        parts = []
        for r in p.iter(W_NS + "r"):
            t = ""
            for node in r.iter(W_NS + "t"):
                if node.text:
                    t += node.text
            hl = False
            rpr = r.find(W_NS + "rPr")
            if rpr is not None and rpr.find(W_NS + "highlight") is not None:
                hl = True
            runs.append({"text": t, "highlight": hl})
            parts.append(t)
        text = "".join(parts)
        if text.strip():
            paragraphs.append({"text": text, "runs": runs})
    return paragraphs


def find_targets(paragraphs):
    """从段落序列定位 E01–E08 等目标段。

    约定：出现 `E` 编号的段落开启一个目标段；后续段落归属同一目标段，
    直到出现新的编号或出现明显分隔（此处仅作启发，边界以模型复核为准）。
    返回 (targets: dict, order: list)。targets[id] = {passage_id, locator, text, highlighted, paragraph_indexes}
    """
    targets, order = {}, []
    current = None
    for idx, p in enumerate(paragraphs):
        m = TARGET_RE.search(p["text"])
        if m:
            pid = "E" + m.group(1).zfill(2)
            current = {
                "passage_id": pid,
                "locator": "docx:para[%d]" % idx,
                "text": p["text"],
                "highlighted": [r["text"].strip() for r in p["runs"] if r["highlight"] and r["text"].strip()],
                "paragraph_indexes": [idx],
            }
            if pid not in targets:
                targets[pid] = current
                order.append(pid)
            else:
                # 同编号重复出现：追加段落内容
                targets[pid]["text"] += "\n" + p["text"]
                targets[pid]["paragraph_indexes"].append(idx)
                targets[pid]["highlighted"].extend(
                    r["text"].strip() for r in p["runs"] if r["highlight"] and r["text"].strip()
                )
        elif current is not None:
            current["text"] += "\n" + p["text"]
            current["paragraph_indexes"].append(idx)
            for r in p["runs"]:
                if r["highlight"] and r["text"].strip():
                    current["highlighted"].append(r["text"].strip())
    return targets, order


def discover_documents(case, input_dir):
    """从 case.json 发现材料文档。返回 [{kind, name, docx(base64/bytes) 或 text, error}]。

    支持：docx 路径、docx base64、纯文本（含 E 编号）、documents/materials 列表、
    input/materials 目录下的 .docx 文件。找不到任何材料时返回空列表（调用方降级）。
    """
    docs = []
    if not isinstance(case, dict):
        return docs

    # 1) 显式材料字段
    for key in ("documents", "materials", "files", "attachments"):
        val = case.get(key)
        if isinstance(val, list):
            for item in val:
                docs.append(_normalize_material(item, input_dir))
        elif isinstance(val, (str, dict)):
            docs.append(_normalize_material(val, input_dir))

    # 2) 单材料字段
    for key in ("document", "material", "docx", "docx_path", "content", "text", "input"):
        val = case.get(key)
        if isinstance(val, str):
            if key in ("docx_path",) and os.path.exists(os.path.join(input_dir, val)):
                docs.append({"kind": "docx_path", "name": val, "path": os.path.join(input_dir, val), "error": None})
            elif key == "docx" and _looks_base64(val):
                docs.append({"kind": "docx_b64", "name": "case.docx", "data": val, "error": None})
            elif len(val.strip()) >= 20:
                docs.append({"kind": "text", "name": key + ".txt", "text": val, "error": None})
        elif isinstance(val, dict):
            docs.append(_normalize_material(val, input_dir))

    # 3) 扫描 /input 与 /input/materials 下的 .docx
    for sub in (input_dir, os.path.join(input_dir, "materials")):
        if os.path.isdir(sub):
            for fn in sorted(os.listdir(sub)):
                if fn.lower().endswith(".docx"):
                    docs.append({
                        "kind": "docx_path",
                        "name": fn,
                        "path": os.path.join(sub, fn),
                        "error": None,
                    })

    # 去重（按名字/路径）
    seen, uniq = set(), []
    for d in docs:
        key = d.get("path") or d.get("name") or d.get("text", "")[:80]
        if key in seen:
            continue
        seen.add(key)
        uniq.append(d)
    return uniq


def _normalize_material(item, input_dir):
    if isinstance(item, str):
        if item.lower().endswith(".docx"):
            p = os.path.join(input_dir, item)
            return {"kind": "docx_path", "name": item, "path": p, "error": None}
        if _looks_base64(item):
            return {"kind": "docx_b64", "name": "case.docx", "data": item, "error": None}
        return {"kind": "text", "name": "material.txt", "text": item, "error": None}
    if isinstance(item, dict):
        d = dict(item)
        d.setdefault("error", None)
        for b64k in ("docx_base64", "docx_b64", "base64", "b64"):
            if isinstance(d.get(b64k), str) and _looks_base64(d[b64k]):
                return {"kind": "docx_b64", "name": d.get("name") or "case.docx", "data": d[b64k], "error": None}
        if isinstance(d.get("path"), str):
            d["kind"] = "docx_path"
            d["path"] = os.path.join(input_dir, d["path"]) if not os.path.isabs(d["path"]) else d["path"]
            return d
        for tk in ("text", "content", "body"):
            if isinstance(d.get(tk), str) and len(d[tk].strip()) >= 20:
                return {"kind": "text", "name": d.get("name") or "material.txt", "text": d[tk], "error": None}
        return {"kind": "unknown", "name": d.get("name") or "material", "error": "无法识别的材料条目"}
    return {"kind": "unknown", "name": "material", "error": "无法识别的材料条目"}


def _looks_base64(s):
    if not s or len(s) < 40:
        return False
    if not re.fullmatch(r"[A-Za-z0-9+/=\r\n\s]+", s):
        return False
    try:
        base64.b64decode(s.replace("\n", "").replace("\r", ""), validate=True)
        return True
    except Exception:
        return False


def load_document_text(doc):
    """把任一材料条目解析为 {ok, name, text, paragraphs, targets, order, error}。"""
    out = {"ok": False, "name": doc.get("name", "material"), "error": doc.get("error"),
           "text": "", "paragraphs": [], "targets": {}, "order": []}
    kind = doc.get("kind")
    try:
        if kind == "docx_path":
            p = doc.get("path")
            if not p or not os.path.exists(p):
                out["error"] = "docx 文件不存在: %s" % (p or "")
                return out
            with open(p, "rb") as fh:
                raw = fh.read()
            out["sha256"] = sha256_bytes(raw)
            paragraphs = parse_docx(raw)
        elif kind == "docx_b64":
            raw = base64.b64decode(doc["data"].replace("\n", "").replace("\r", ""))
            out["sha256"] = sha256_bytes(raw)
            paragraphs = parse_docx(raw)
        elif kind == "text":
            out["text"] = doc.get("text", "")
            out["sha256"] = sha256_bytes(out["text"].encode("utf-8"))
            paragraphs = [{"text": seg.strip(), "runs": []} for seg in re.split(r"\n\s*\n", out["text"]) if seg.strip()]
        else:
            out["error"] = out["error"] or "不支持的输入格式"
            return out

        if paragraphs is None:
            out["error"] = "DOCX 解析失败（损坏或非 docx）"
            return out

        # 纯文本材料：若段落过少，按行切分以定位编号
        if kind == "text" and len(paragraphs) <= 1 and "\n" in out["text"]:
            paragraphs = [{"text": line.strip(), "runs": []} for line in out["text"].splitlines() if line.strip()]

        out["paragraphs"] = paragraphs
        targets, order = find_targets(paragraphs)
        out["targets"] = targets
        out["order"] = order
        out["text"] = "\n\n".join(p["text"] for p in paragraphs)
        out["ok"] = True
    except Exception as exc:  # noqa: BLE001 兜底，绝不崩
        out["error"] = "%s: %s" % (type(exc).__name__, exc)
    return out


# ---------------------------------------------------------------------------
# 数字 / 引文 / 力度审计
# ---------------------------------------------------------------------------
def extract_numbers(text):
    """抽取数值（剔除 E 编号、[S:]/[C:] 标记与 [n] 引文）。返回 [{'raw','value','unit'}]。"""
    if not text:
        return []
    t = S_MARK_RE.sub(" ", text)
    t = C_MARK_RE.sub(" ", t)
    t = TARGET_RE.sub(" ", t)
    t = _CITE_BRACKET_RE.sub(" ", t)
    nums = []
    for m in _NUM_RE.finditer(t):
        raw = m.group(0).strip()
        val_s = m.group(1)
        try:
            val = float(val_s)
        except ValueError:
            val = val_s
        nums.append({"raw": raw, "value": val, "unit": (m.group(2) or "")})
    return nums


def extract_citation_keys(text):
    """抽取引文键。返回 {'bracket': [...], 'authoryear': [...]}。"""
    if not text:
        return {"bracket": [], "authoryear": []}
    bracket = sorted(set(_BRACKET_CITE_RE.findall(text)))
    ay = sorted(set(m.strip() for m in _AUTHYEAR_CITE_RE.findall(text) if m.strip()))
    return {"bracket": bracket, "authoryear": ay}


def compare_tokens(orig_text, new_text):
    """比较原文与改写的数字/引文，返回差异报告。"""
    o_nums = extract_numbers(orig_text)
    n_nums = extract_numbers(new_text)
    # 数字：按 value 比较，单位存在时也记录
    def num_sig(nums):
        return {(n["value"] if isinstance(n["value"], float) else n["raw"], n["unit"]) for n in nums}

    o_sig, n_sig = num_sig(o_nums), num_sig(n_nums)
    o_vals = {v for v, _ in o_sig}
    n_vals = {v for v, _ in n_sig}
    added = sorted([n for n in n_nums if n["value"] not in o_vals], key=lambda x: str(x["raw"]))
    dropped = sorted([n for n in o_nums if n["value"] not in n_vals], key=lambda x: str(x["raw"]))

    o_c = extract_citation_keys(orig_text)
    n_c = extract_citation_keys(new_text)
    cite_added = sorted(set(n_c["bracket"]) - set(o_c["bracket"]))
    cite_dropped = sorted(set(o_c["bracket"]) - set(n_c["bracket"]))
    ay_added = sorted(set(n_c["authoryear"]) - set(o_c["authoryear"]))
    ay_dropped = sorted(set(o_c["authoryear"]) - set(n_c["authoryear"]))

    return {
        "numbers": {"added": added, "dropped": dropped},
        "citations": {"added": cite_added, "dropped": cite_dropped,
                      "authoryear_added": ay_added, "authoryear_dropped": ay_dropped},
    }


def _num_key(n):
    return n


# ---------------------------------------------------------------------------
# 改写稿解析（rewrites.md 约定格式）
# ---------------------------------------------------------------------------
def parse_rewrites_md(text):
    """解析 rewrites.md。返回 {passages: {E01: {fields, strength_pairs, s_marks, c_marks}},
    claims: {claim_id: {locator, quote}}, citations: {key: definition}}。

    约定（详见 references/conventions.md）：
    - `## E01` 开启一段；`- 字段: 值` 为字段行。
    - `## 证据映射` 下每行 `[S:id] | locator | 逐字 quote`。
    - `## 参考文献` 下每行 `[C:key] 定义`。
    - 保真核对里的 `- 力度: fact→fact; corr→corr` 记录论断力度锁定对。
    """
    out = {"passages": {}, "claims": {}, "citations": {}}
    if not text:
        return out

    cur_passage = None
    section = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.strip().startswith("#"):
            name = line.lstrip("#").strip()
            if name.startswith("证据映射") or name.lower().startswith("evidence"):
                section, cur_passage = "claims", None
            elif name.startswith("参考文献") or name.lower().startswith("references"):
                section, cur_passage = "citations", None
            else:
                m = TARGET_RE.search(line)
                if m:
                    pid = "E" + m.group(1).zfill(2)
                    cur_passage = pid
                    section = "passages"
                    out["passages"].setdefault(pid, {"fields": {}, "s_marks": [], "c_marks": [],
                                                     "strength_pairs": [], "body": []})
                else:
                    section = None
            continue

        if section == "claims":
            m = re.match(r"\s*\[S:([A-Za-z0-9_.\-]+)\]\s*[|｜]\s*(.+?)\s*[|｜]\s*(.+)$", line)
            if m:
                out["claims"][m.group(1)] = {"locator": m.group(2).strip(), "quote": m.group(3).strip()}
            continue
        if section == "citations":
            m = re.match(r"\s*\[C:([A-Za-z0-9_.\-]+)\]\s*(.+)$", line)
            if m:
                out["citations"][m.group(1)] = m.group(2).strip()
            continue
        if section == "passages" and cur_passage:
            p = out["passages"][cur_passage]
            p["body"].append(line)
            m = re.match(r"\s*-\s*([^:：]{1,20})\s*[:：]\s*(.*)$", line)
            if m:
                key, val = m.group(1).strip(), m.group(2).strip()
                p["fields"][key] = val
                if key in ("力度", "力度锁定", "strength"):
                    p["strength_pairs"] = _parse_strength_pairs(val)
            p["s_marks"].extend(S_MARK_RE.findall(line))
            p["c_marks"].extend(C_MARK_RE.findall(line))
    return out


def _parse_strength_pairs(val):
    pairs = []
    for piece in re.split(r"[;；,，]", val):
        m = re.match(r"\s*([A-Za-z]+)\s*(?:→|->|=>|到|变|→)\s*([A-Za-z]+)\s*", piece)
        if m:
            pairs.append((m.group(1).strip(), m.group(2).strip()))
    return pairs


# ---------------------------------------------------------------------------
# 骨架落盘（P0）
# ---------------------------------------------------------------------------
def discover_case(input_dir):
    """读取 /input/case.json + task.md，返回 {case_id, case, task, docs, materials}。"""
    case_path = os.path.join(input_dir, "case.json")
    case = load_json(case_path, default=None)
    task = read_text(os.path.join(input_dir, "task.md")) or ""

    case_id = None
    if isinstance(case, dict):
        case_id = case.get("case_id") or case.get("id") or case.get("challenge_id")
    if not case_id:
        m = re.search(r"(?:case[_-]?id|challenge[_-]?id)[\"'=：:\s]+([A-Za-z0-9_\-]+)", task, re.I)
        if m:
            case_id = m.group(1)
    if not case_id:
        case_id = os.path.basename(input_dir.rstrip("/\\")) or "unknown"

    docs = discover_documents(case if isinstance(case, dict) else {}, input_dir)
    materials = []
    for d in docs:
        res = load_document_text(d)
        if res.get("ok"):
            materials.append(res)
        else:
            materials.append({"ok": False, "name": d.get("name", "material"), "error": res.get("error"),
                              "text": "", "targets": {}, "order": []})
    return {"case_id": str(case_id), "case": case, "task": task, "docs": docs, "materials": materials}


def bootstrap_result(input_dir, output_dir, work_dir):
    """P0：落盘 result.json 骨架、material_index.json、budget.json。

    空输入 → status=insufficient_evidence；坏 JSON/无材料 → 诚实降级，不崩。
    """
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    t0 = time.time()
    ctx = discover_case(input_dir)
    case_id = ctx["case_id"]
    materials = ctx["materials"]
    valid = [m for m in materials if m.get("ok")]

    all_targets = {}
    all_order = []
    for m in valid:
        for pid in m.get("order", []):
            if pid not in all_targets:
                all_targets[pid] = m["targets"][pid]
                all_order.append(pid)

    # 输出契约字段（原题统一输出字段，缺省时按通用字段）
    contract = {}
    if isinstance(ctx["case"], dict):
        contract = ctx["case"].get("output_contract")
    if not isinstance(contract, dict):
        contract = {"result": None, "evidence": [], "uncertainties": []}

    material_index = {
        "case_id": case_id,
        "input_dir": input_dir,
        "generated_at": now_iso(),
        "materials": [
            {
                "name": m.get("name"),
                "ok": m.get("ok", False),
                "error": m.get("error"),
                "sha256": m.get("sha256"),
                "text": m.get("text", ""),
                "targets": {k: {kk: vv for kk, vv in v.items() if kk != "paragraphs"}
                            for k, v in m.get("targets", {}).items()},
                "order": m.get("order", []),
            }
            for m in materials
        ],
        "targets": all_targets,
        "order": all_order,
        "claims": {},  # 模型后续追加 claim_id → locator + quote
        "citations": {},
        "conflicts": [],
        "gaps": [],
    }

    budget = {
        "case_id": case_id,
        "started_at": t0,
        "deadline": t0 + 900.0,
        "budget_seconds": 900,
        "budget_requests": 64,
        "phases": {
            "P0_read_skeleton": {"window_s": 180, "requests": 8, "deadline": t0 + 180.0},
            "P1_diagnose": {"window_s": 180, "requests": 10, "deadline": t0 + 360.0},
            "P2_rewrite": {"window_s": 300, "requests": 28, "deadline": t0 + 660.0},
            "P3_review": {"window_s": 180, "requests": 12, "deadline": t0 + 840.0},
            "P4_close": {"window_s": 60, "requests": 6, "deadline": t0 + 900.0},
        },
        "ledger": [],
    }

    if not valid:
        status = "insufficient_evidence"
    elif not all_order:
        status = "insufficient_evidence"  # 有材料但找不到任何 E 编号目标
        material_index["gaps"].append("未在材料中定位到任何 E 编号目标段；请确认编号格式或材料是否完整")
    else:
        status = "partial"

    result = {
        "case_id": case_id,
        "status": status,
        "result": None,
        "evidence": [],
        "uncertainties": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "runtime": {},
        "change_log": [
            {
                "ts": now_iso(),
                "step": "P0_init",
                "note": "落盘骨架：发现 %d 个目标段（%s）；材料 %d 份有效" % (
                    len(all_order), ",".join(all_order) if all_order else "无", len(valid)),
            }
        ],
    }
    # 回填 output_contract 字段（原样键，不删不改名）
    for k in contract:
        result.setdefault(k, contract[k] if isinstance(contract[k], (list, dict)) else None)

    write_json(os.path.join(work_dir, "material_index.json"), material_index)
    write_json(os.path.join(work_dir, "budget.json"), budget)
    write_json(os.path.join(output_dir, "result.json"), result)
    return {
        "case_id": case_id,
        "status": status,
        "targets": all_order,
        "target_count": len(all_order),
        "materials_valid": len(valid),
        "wrote": [
            os.path.join(work_dir, "material_index.json"),
            os.path.join(work_dir, "budget.json"),
            os.path.join(output_dir, "result.json"),
        ],
    }


# ---------------------------------------------------------------------------
# 证据溯源校验（P3）
# ---------------------------------------------------------------------------
def validate_evidence(draft_path, index_path, work_dir):
    """校验 [S:]/[C:] 标记：悬空、缺 locator/quote、quote 是否为原文子串。"""
    draft = read_text(draft_path) or ""
    index = load_json(index_path, default={}) or {}
    parsed = parse_rewrites_md(draft)

    targets = index.get("targets", {})
    # 原文全文本（供 quote 子串校验）
    corpus = {}
    for pid, t in targets.items():
        corpus[pid] = t.get("text", "")
    for m in index.get("materials", []):
        if m.get("text"):
            corpus.setdefault("__all__", "")
            corpus["__all__"] += m.get("text", "") + "\n"

    claims = index.get("claims", {}) or {}
    # 也接受稿内"证据映射"节定义的 claim
    claims = {**claims, **parsed.get("claims", {})}
    citations = index.get("citations", {}) or {}
    citations = {**citations, **parsed.get("citations", {})}

    used_s, used_c = set(), set()
    for p in parsed["passages"].values():
        used_s.update(p["s_marks"])
        used_c.update(p["c_marks"])

    report = {"dangling_s": [], "dangling_c": [], "missing_quote": [], "missing_locator": [],
              "quote_mismatch": [], "unused_claims": [], "unused_citations": [], "ok": True}

    for sid in sorted(used_s):
        if sid not in claims:
            report["dangling_s"].append(sid)
            continue
        c = claims[sid]
        if not c.get("locator"):
            report["missing_locator"].append(sid)
        if not c.get("quote"):
            report["missing_quote"].append(sid)
        else:
            q = c["quote"]
            # quote 必须出现在对应目标段原文或全文材料中
            loc = c.get("locator", "")
            pid = None
            m = TARGET_RE.search(loc or "")
            if m:
                pid = "E" + m.group(1).zfill(2)
            hay = corpus.get(pid) or corpus.get("__all__", "")
            if q and q not in hay:
                report["quote_mismatch"].append(sid)

    for cid in sorted(used_c):
        if cid not in citations:
            report["dangling_c"].append(cid)

    report["unused_claims"] = sorted(set(claims) - used_s)
    report["unused_citations"] = sorted(set(citations) - used_c)
    report["ok"] = not (report["dangling_s"] or report["dangling_c"] or report["missing_quote"]
                        or report["missing_locator"] or report["quote_mismatch"])

    write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


# ---------------------------------------------------------------------------
# 一致性检查（P3）
# ---------------------------------------------------------------------------
def check_consistency(draft_path, index_path, work_dir, result_path=None):
    """检查目标段完整性、数字/引文漂移、力度锁定、正文冲突标记。"""
    draft = read_text(draft_path) or ""
    index = load_json(index_path, default={}) or {}
    parsed = parse_rewrites_md(draft)

    targets = index.get("targets", {})
    expected = index.get("order", []) or sorted(targets.keys())
    present = sorted(parsed["passages"].keys())

    missing_passages = [p for p in expected if p not in present]
    extra_passages = [p for p in present if p not in expected]

    reports = []
    drift = []
    strength_violations = []

    for pid in present:
        p = parsed["passages"][pid]
        f = p["fields"]
        issues = []
        if "原文" not in f or not f.get("原文"):
            issues.append("缺原文")
        if "改写" not in f or not f.get("改写"):
            issues.append("缺改写")
        if "诊断" not in f:
            issues.append("缺诊断")
        # 数字/引文漂移：改写与原文比较
        orig = f.get("原文", "")
        repl = f.get("改写", "")
        if orig and repl:
            diff = compare_tokens(orig, repl)
            added = diff["numbers"]["added"]
            dropped = diff["numbers"]["dropped"]
            c_add = diff["citations"]["added"] + diff["citations"]["authoryear_added"]
            c_drop = diff["citations"]["dropped"] + diff["citations"]["authoryear_dropped"]
            if added:
                issues.append("新增数字:%s" % ", ".join(n["raw"] for n in added))
                drift.append({"passage": pid, "type": "number_added", "detail": [n["raw"] for n in added]})
            if dropped:
                issues.append("数字缺失:%s" % ", ".join(n["raw"] for n in dropped))
                drift.append({"passage": pid, "type": "number_dropped", "detail": [n["raw"] for n in dropped]})
            if c_add:
                issues.append("新增引文:%s" % ", ".join(c_add))
                drift.append({"passage": pid, "type": "citation_added", "detail": c_add})
            if c_drop:
                issues.append("引文缺失:%s" % ", ".join(c_drop))
                drift.append({"passage": pid, "type": "citation_dropped", "detail": c_drop})
        # 力度锁定：左→右必须一致（否则即重大保真错误风险）
        for left, right in p["strength_pairs"]:
            if left != right:
                strength_violations.append({"passage": pid, "from": left, "to": right})
                issues.append("力度漂移:%s→%s" % (left, right))
        # 待核/缺失标记
        flags = re.findall(r"\[(待确认|待核|冲突待确认|缺失|无法解析)\]", orig + " " + repl)
        reports.append({"passage": pid, "issues": issues, "flags": sorted(set(flags))})

    problems = reports and any(r["issues"] for r in reports)

    check_report = {
        "case_id": index.get("case_id"),
        "expected_passages": expected,
        "present_passages": present,
        "missing_passages": missing_passages,
        "extra_passages": extra_passages,
        "per_passage": reports,
        "drift": drift,
        "strength_violations": strength_violations,
        "ok": not missing_passages and not extra_passages and not problems and not strength_violations,
    }
    write_json(os.path.join(work_dir, "check_report.json"), check_report)
    return check_report


# ---------------------------------------------------------------------------
# 报告合并（P4）
# ---------------------------------------------------------------------------
def merge_reports(result_path, work_dir):
    """把 evidence/check 报告合并回 result.json，回填 sources/uncertainty/version_limits。

    status 提升为 complete 当且仅当：改写稿存在、无悬空、无漂移、无力度违规、目标段齐全。
    """
    result = load_json(result_path, default=None)
    if not isinstance(result, dict):
        result = {"case_id": "unknown", "status": "failed", "result": None, "evidence": [],
                  "uncertainties": [], "sources": [], "uncertainty": [], "pending_human": [],
                  "errors": [], "degradations": [], "runtime": {}, "change_log": []}

    ev = load_json(os.path.join(work_dir, "evidence_report.json"), default={}) or {}
    chk = load_json(os.path.join(work_dir, "check_report.json"), default={}) or {}
    budget = load_json(os.path.join(work_dir, "budget.json"), default={}) or {}

    draft_path = os.path.join(os.path.dirname(result_path), "rewrites.md")
    draft_exists = os.path.exists(draft_path)
    parsed = parse_rewrites_md(read_text(draft_path) or "")

    result["sources"] = _build_sources(parsed)
    result["uncertainty"] = _build_uncertainty(ev, chk)
    # 同步原题 output_contract 的 uncertainties 字段（与 uncertainty 语义一致）
    result.setdefault("uncertainties", [])
    if isinstance(result["uncertainties"], list) and not result["uncertainties"]:
        result["uncertainties"] = list(result["uncertainty"])
    result["version_limits"] = {
        "targets_expected": chk.get("expected_passages", []),
        "targets_present": chk.get("present_passages", []),
        "draft_exists": draft_exists,
        "ev_ok": ev.get("ok", False),
        "chk_ok": chk.get("ok", False),
    }
    if budget.get("started_at"):
        elapsed = max(0.0, time.time() - budget["started_at"])
        result["runtime"] = {
            "elapsed_seconds": round(elapsed, 1),
            "budget_seconds": budget.get("budget_seconds", 900),
            "over_budget": elapsed > budget.get("budget_seconds", 900),
            "started_at": budget.get("started_at"),
            "deadline": budget.get("deadline"),
        }
    result["change_log"].append({
        "ts": now_iso(), "step": "P4_merge",
        "note": "evidence_ok=%s check_ok=%s draft=%s drift=%d strength_violations=%d" % (
            ev.get("ok"), chk.get("ok"), draft_exists,
            len(chk.get("drift", [])), len(chk.get("strength_violations", []))),
    })

    # result 主产物：解析改稿为结构化 passages
    if draft_exists and parsed["passages"]:
        result["result"] = {
            "deliverable": draft_path,
            "passages": [
                {
                    "passage_id": pid,
                    "original": p["fields"].get("原文", ""),
                    "replacement": p["fields"].get("改写", ""),
                    "diagnosis": p["fields"].get("诊断", ""),
                    "rationale": p["fields"].get("理由", ""),
                    "strength_pairs": p["strength_pairs"],
                }
                for pid, p in sorted(parsed["passages"].items())
            ],
        }
    elif not draft_exists:
        result["result"] = None
        result["degradations"].append("rewrites.md 未产出")

    # 状态提升
    if result.get("status") == "insufficient_evidence":
        pass  # 保持
    elif draft_exists and ev.get("ok") and chk.get("ok") and not chk.get("missing_passages"):
        result["status"] = "complete"
    else:
        result["status"] = "partial"
        if not draft_exists:
            result["pending_human"].append("rewrites.md 未产出，需模型生成")
        for d in chk.get("drift", []):
            result["pending_human"].append("%s: %s %s" % (d["passage"], d["type"], d["detail"]))

    # 保真核对（evidence）字段：写入主证据
    result["evidence"] = _build_evidence(parsed, chk, ev)

    write_json(result_path, result)
    return result


def _build_sources(parsed):
    sources = []
    for pid, p in sorted(parsed["passages"].items()):
        sources.append({
            "passage_id": pid,
            "locator": "docx:%s" % pid,
            "quote": p["fields"].get("原文", ""),
            "claims": sorted(set(p["s_marks"])),
            "citations": sorted(set(p["c_marks"])),
        })
    return sources


def _build_uncertainty(ev, chk):
    u = []
    if ev.get("dangling_s"):
        u.append("悬空 [S:] 标记: %s" % ", ".join(ev["dangling_s"]))
    if ev.get("dangling_c"):
        u.append("未定义 [C:] 标记: %s" % ", ".join(ev["dangling_c"]))
    if ev.get("quote_mismatch"):
        u.append("quote 非原文逐字子串: %s" % ", ".join(ev["quote_mismatch"]))
    if chk.get("missing_passages"):
        u.append("缺失目标段: %s" % ", ".join(chk["missing_passages"]))
    for v in chk.get("strength_violations", []):
        u.append("力度漂移 %s: %s→%s" % (v["passage"], v["from"], v["to"]))
    for d in chk.get("drift", []):
        u.append("保真漂移 %s: %s %s" % (d["passage"], d["type"], d["detail"]))
    return u


def _build_evidence(parsed, chk, ev):
    evidence = {
        "fidelity_checklist": [
            {
                "passage_id": pid,
                "scope_locked": True,  # 仅改编号段，由"范围"字段体现
                "claim_trace": sorted(set(p["s_marks"])),
                "strength_locked": [f"{a}→{b}" for a, b in p["strength_pairs"]],
            }
            for pid, p in sorted(parsed["passages"].items())
        ],
        "evidence_report": ev,
        "check_report": chk,
    }
    return evidence


# ---------------------------------------------------------------------------
# 自检（最小夹具全流程）
# ---------------------------------------------------------------------------
def selfcheck():
    """在临时目录构造最小夹具，跑 init → evidence → check → merge 全流程。"""
    report = {"ok": False, "cases": {}}
    tmp = tempfile.mkdtemp(prefix="fidelity_selftest_")
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        wrk = os.path.join(tmp, "work")
        os.makedirs(inp)

        case = {
            "id": "C01",
            "output_contract": {"result": None, "evidence": [], "uncertainties": []},
            "content": (
                "E01 风电叶片检测系统拟采用无人机巡检方案，检测覆盖率约为 85%。\n\n"
                "E02 该方案与人工检测相比，拟验证检测效率提升 30%，具体验收值待冻结。"
            ),
        }
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
            json.dump(case, fh, ensure_ascii=False)
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as fh:
            fh.write("# 保真改写测试\nchallenge_id: C01\n")

        # 1) init
        b = bootstrap_result(inp, out, wrk)
        report["cases"]["init"] = {"ok": b["target_count"] == 2 and b["status"] == "partial",
                                   "detail": b}

        # 2) 构造一版改稿（含力度锁定与 [S:] 溯源）
        draft = (
            "# 保真改写稿\n\n"
            "## E01\n"
            "- 原文: 风电叶片检测系统拟采用无人机巡检方案，检测覆盖率约为 85%。\n"
            "- 诊断: 套话\n"
            "- 改写: 拟采用无人机巡检风电叶片，检测覆盖率约 85%。[S:e01_1]\n"
            "- 理由: 压缩表态、保留拟验证状态\n"
            "- 力度: plan→plan; fact→fact\n"
            "- 范围: 仅改本段\n"
            "\n"
            "## E02\n"
            "- 原文: 该方案与人工检测相比，拟验证检测效率提升 30%，具体验收值待冻结。\n"
            "- 诊断: 拔高\n"
            "- 改写: 相比人工检测，拟验证检测效率提升 30%，验收值待冻结。[S:e02_1]\n"
            "- 理由: 保留比较基准与待验证状态\n"
            "- 力度: plan→plan; qual→qual\n"
            "- 范围: 仅改本段\n"
            "\n"
            "## 证据映射\n"
            "[S:e01_1] | E01 | 风电叶片检测系统拟采用无人机巡检方案\n"
            "[S:e02_1] | E02 | 该方案与人工检测相比\n"
        )
        draft_path = os.path.join(out, "rewrites.md")
        with open(draft_path, "w", encoding="utf-8") as fh:
            fh.write(draft)

        # 3) evidence
        ev = validate_evidence(draft_path, os.path.join(wrk, "material_index.json"), wrk)
        report["cases"]["evidence"] = {"ok": ev.get("ok"), "detail": ev}

        # 4) check
        chk = check_consistency(draft_path, os.path.join(wrk, "material_index.json"), wrk,
                                result_path=os.path.join(out, "result.json"))
        report["cases"]["check"] = {"ok": chk.get("ok"), "detail": chk}

        # 5) merge
        merged = merge_reports(os.path.join(out, "result.json"), wrk)
        report["cases"]["merge"] = {
            "ok": merged.get("status") == "complete" and merged.get("result") is not None,
            "detail": {"status": merged.get("status"), "result_has_passages": bool(merged.get("result"))},
        }

        # 6) 空输入降级
        empty_in = os.path.join(tmp, "empty_in")
        empty_out = os.path.join(tmp, "empty_out")
        empty_wrk = os.path.join(tmp, "empty_wrk")
        os.makedirs(empty_in)
        eb = bootstrap_result(empty_in, empty_out, empty_wrk)
        report["cases"]["empty_input"] = {"ok": eb["status"] == "insufficient_evidence", "detail": eb}

        # 7) 坏 JSON 降级
        bad_in = os.path.join(tmp, "bad_in")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{ not valid json")
        bad_out = os.path.join(tmp, "bad_out")
        bad_wrk = os.path.join(tmp, "bad_wrk")
        bb = bootstrap_result(bad_in, bad_out, bad_wrk)
        report["cases"]["bad_json"] = {"ok": bb["status"] in ("insufficient_evidence", "partial"), "detail": bb}

        report["ok"] = all(c["ok"] for c in report["cases"].values())
    finally:
        try:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
        except Exception:
            pass
    return report


if __name__ == "__main__":
    print(json.dumps(selfcheck(), ensure_ascii=False, indent=2))
