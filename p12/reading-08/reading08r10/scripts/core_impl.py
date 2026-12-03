#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""nanopub-reader 核心实现库（仅依赖 Python 标准库）。

与单文件脚手架的架构差异（差异化设计）：
  1. 引入 plan 中间表示：把 output_contract 的解析与「断言 schema」解耦。
     同一套抽取/校验逻辑既回填任意契约字段，又总是输出标准 Nanopublication
     主结构（assertions / evidence_map / answer_summary），不因契约字段而丢失
     富结构。
  2. 证据定位在脚本内完成：给定逐字 quote，在索引语料中反向检索并回填
     locator；locator 是否真实落在原文内由脚本验证，而不是靠人工声明。
  3. 校验分两阶段：extract 阶段做内容级 lint（原子性、词表、置信度一致性），
     validate 阶段做契约级硬校验。质量告警不会误判为硬错误。
  4. 断言 ID 由内容哈希确定性生成，重复运行结果一致。

本模块不依赖第三方包；所有路径由调用方传入，缺省由 main.py 提供。
"""
import hashlib
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone

MAX_FILE = 2 * 1024 * 1024
TEXT_EXTS = {
    ".txt", ".md", ".csv", ".tsv", ".json", ".tex", ".xml",
    ".html", ".htm", ".yaml", ".yml", ".rst", ".bib", ".jsonl",
}
PDF_EXT = ".pdf"

# 受控词表：避免自由文本堆砌，便于下游程序比对与统计。
RELATION_TYPES = {
    "asserts", "reports", "finds", "shows", "measures", "compares",
    "predicts", "proposes", "defines", "describes", "infers", "cites",
    "negates", "not_reported", "conflict", "quantifies", "applies",
    "correlates", "causes",
}
SUPPORT_LEVELS = {"direct", "indirect", "unsupported", "not_reported"}
CONFIDENCE_LEVELS = {"high", "medium", "low", "unknown"}
EVIDENCE_TYPES = {"quote", "table", "figure", "equation", "composite", "none"}

# 标准 Nanopublication 主结构：无论契约是否存在都输出。
CANONICAL_MAIN = ("assertions", "evidence_map", "answer_summary")

# 保留键：契约里若出现同名键，不回填以免覆盖运行态元信息。
RESERVED_KEYS = {
    "case_id", "status", "sources", "uncertainty", "change_log",
    "errors", "degradations", "pending_human", "runtime",
    "assertions", "evidence_map", "answer_summary",
}

DEFAULT_PATHS = {"input": "/input", "output": "/app/output", "work": "/app/work"}


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def norm(s):
    """归一化空白：用于引文比对与内容去重。"""
    return re.sub(r"\s+", " ", (s or "").strip())


# --------------------------------------------------------------------------
# 输入发现与容错读取
# --------------------------------------------------------------------------
def read_text(path, max_bytes=MAX_FILE):
    """UTF-8-sig 优先、多编码降级读取；返回 (text, enc) 或 (None, reason)。"""
    try:
        if os.path.getsize(path) > max_bytes:
            return None, "size_exceeded"
    except OSError:
        return None, "stat_failed"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read(), enc
        except (UnicodeDecodeError, ValueError):
            continue
        except OSError:
            return None, "read_failed"
    return None, "decode_failed"


def read_json(path):
    """坏 JSON 降级：返回 (obj, None) 或 (None, err)。"""
    text, reason = read_text(path)
    if text is None:
        return None, "read_failed:" + reason
    try:
        return json.loads(text), None
    except json.JSONDecodeError as e:
        return None, "bad_json:" + str(e)


def deep_find(obj, keys):
    """递归查找 dict/list 中首个匹配键（大小写不敏感）。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and k.lower() in keys:
                return v, k
        for v in obj.values():
            found = deep_find(v, keys)
            if found[0] is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = deep_find(item, keys)
            if found[0] is not None:
                return found
    return None, None


def find_case_id(case):
    if isinstance(case, dict):
        for k in ("case_id", "caseId", "caseid"):
            if isinstance(case.get(k), str) and case[k]:
                return case[k]
        for k, v in case.items():
            if k.lower() == "case" and isinstance(v, dict):
                cid = find_case_id(v)
                if cid:
                    return cid
        cid = case.get("id")
        if isinstance(cid, str) and cid:
            return cid
    return None


def find_output_contract(case):
    raw, _ = deep_find(case, {"output_contract", "outputcontract"})
    return raw


def normalize_contract(raw):
    """把契约规范化为 {field: {type: ...}}，接受 dict / list / 字符串。"""
    fields = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, dict):
                fields[str(k)] = v
            elif isinstance(v, str):
                fields[str(k)] = {"type": v}
            else:
                fields[str(k)] = {"type": "string"}
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                fields[item] = {"type": "string"}
            elif isinstance(item, dict):
                name = item.get("name") or item.get("field") or item.get("key")
                if name:
                    fields[str(name)] = item
    return fields


def default_for(spec):
    spec = spec or {}
    t = str(spec.get("type", "")).lower()
    if t in ("array", "list") or "items" in spec:
        return []
    if t in ("object", "dict", "map"):
        return {}
    return None


def scan_input(root):
    manifest = {"root": root, "case_files": [], "task_files": [],
                "materials": [], "warnings": []}
    if not os.path.isdir(root):
        manifest["warnings"].append({"reason": "input_dir_missing"})
        return manifest
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root).replace("\\", "/")
            low = fn.lower()
            if low == "case.json":
                manifest["case_files"].append(rel)
                continue
            if low in ("task.md", "task.txt"):
                manifest["task_files"].append(rel)
                continue
            try:
                if os.path.getsize(full) > MAX_FILE:
                    manifest["warnings"].append(
                        {"file": rel, "reason": "size_exceeded"})
                    continue
            except OSError:
                manifest["warnings"].append({"file": rel, "reason": "stat_failed"})
                continue
            if low.endswith(PDF_EXT) or os.path.splitext(low)[1].lower() in TEXT_EXTS:
                manifest["materials"].append(rel)
    return manifest


# --------------------------------------------------------------------------
# plan 中间表示
# --------------------------------------------------------------------------
def build_plan(case, manifest):
    case_id = find_case_id(case) or "unknown-case"
    raw_contract = find_output_contract(case)
    contract_fields = normalize_contract(raw_contract) if raw_contract else {}
    return {
        "schema_version": "2.0.0",
        "case_id": case_id,
        "target_mode": "contract" if contract_fields else "canonical",
        "contract_fields": contract_fields,
        "canonical_main": list(CANONICAL_MAIN),
        "relation_types": sorted(RELATION_TYPES),
        "support_levels": sorted(SUPPORT_LEVELS),
        "confidence_levels": sorted(CONFIDENCE_LEVELS),
        "evidence_types": sorted(EVIDENCE_TYPES),
        "materials": list(manifest.get("materials", [])),
        "warnings": list(manifest.get("warnings", [])),
    }


# --------------------------------------------------------------------------
# 结果骨架与持久化
# --------------------------------------------------------------------------
def build_skeleton(plan):
    result = {"case_id": plan.get("case_id"), "status": "partial"}
    for name, spec in plan.get("contract_fields", {}).items():
        if name in RESERVED_KEYS:
            continue
        result[name] = default_for(spec)
    # 标准主结构：总是存在。
    for name in CANONICAL_MAIN:
        if name == "answer_summary":
            result.setdefault(name, None)
        else:
            result.setdefault(name, [])
    result["sources"] = []
    result["uncertainty"] = []
    result["errors"] = []
    result["degradations"] = []
    result["pending_human"] = []
    result["change_log"] = [{
        "ts": utcnow(), "step": "skeleton", "action": "partial_skeleton_written",
        "note": "先落盘的合法骨架；后续步骤增量回填并改 status",
    }]
    return result


def write_json_atomic(path, obj):
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def append_change(result, step, action, note):
    result.setdefault("change_log", []).append({
        "ts": utcnow(), "step": step, "action": action, "note": note,
    })


# --------------------------------------------------------------------------
# 证据语料索引
# --------------------------------------------------------------------------
PARA_RE = re.compile(r"[^\n]+(?:\n[^\n]+)*")


def _iter_pages(text):
    start = 0
    idx = 1
    pos = text.find("\f")
    while pos != -1:
        yield idx, text[start:pos], start
        start = pos + 1
        idx += 1
        pos = text.find("\f", start)
    yield idx, text[start:], start


def segment_text(relpath, text):
    """把文本切成分页、分段的最小证据单元，生成稳定 locator。"""
    segments = []
    global_idx = 0
    for page_idx, page_text, page_base in _iter_pages(text):
        para_local = 0
        for m in PARA_RE.finditer(page_text):
            para = m.group(0).strip()
            if not para:
                continue
            para_local += 1
            global_idx += 1
            segments.append({
                "locator": "%s#p%d.par%d" % (relpath, page_idx, para_local),
                "file": relpath,
                "page": page_idx,
                "para": para_local,
                "seg_id": global_idx,
                "char_start": page_base + m.start(),
                "char_end": page_base + m.end(),
                "text": para,
            })
    return segments


def _extract_pdf_text(path):
    """尝试用 pdftotext 抽文本；缺失或失败返回 (None, reason)。"""
    try:
        proc = subprocess.run(
            ["pdftotext", "-layout", path, "-"],
            capture_output=True, text=True, timeout=120)
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout, None
        return None, "pdftotext_rc=%d" % proc.returncode
    except FileNotFoundError:
        return None, "pdftotext_missing"
    except Exception as exc:  # noqa: BLE001
        return None, "pdftotext_error:%s" % exc


def build_corpus(manifest):
    corpus, degradations = [], []
    for rel in manifest.get("materials", []):
        full = os.path.join(manifest["root"], rel)
        low = rel.lower()
        if low.endswith(PDF_EXT):
            text, err = _extract_pdf_text(full)
            if text is None:
                degradations.append(
                    {"file": rel, "reason": "pdf_text_unavailable", "detail": err})
                continue
            corpus.extend(segment_text(rel, text))
        else:
            if os.path.splitext(low)[1].lower() not in TEXT_EXTS:
                continue
            text, reason = read_text(full)
            if text is None:
                degradations.append(
                    {"file": rel, "reason": "read_failed:" + reason})
                continue
            corpus.extend(segment_text(rel, text))
    return corpus, degradations


def find_quote_in_corpus(quote, corpus):
    if not quote:
        return None
    q = norm(quote)
    if not q:
        return None
    for seg in corpus:
        if q in norm(seg["text"]):
            return seg
    ql = q.lower()
    for seg in corpus:
        if ql in norm(seg["text"]).lower():
            return seg
    return None


def find_seg_by_locator(locator, corpus):
    for seg in corpus:
        if seg.get("locator") == locator:
            return seg
    return None


# --------------------------------------------------------------------------
# 断言规范化 / lint / 去重 / 冲突
# --------------------------------------------------------------------------
def content_key(text, subject, relation, obj):
    return "\x1f".join([norm(text), norm(subject), norm(relation), norm(obj)])


def assertion_id(text, subject, relation, obj, source_id):
    key = content_key(text, subject, relation, obj) + "\x1f" + norm(source_id)
    return "a-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _pick(raw, names):
    for n in names:
        if raw.get(n):
            return str(raw.get(n)).strip()
    return ""


def normalize_assertion(raw, idx):
    if not isinstance(raw, dict):
        return None, ["not_a_dict"]
    text = str(raw.get("text") or "").strip()
    if not text:
        return None, ["missing_text"]
    a = {
        "text": text,
        "subject": _pick(raw, ("subject", "s", "subj")),
        "relation": _pick(raw, ("relation", "predicate", "r", "rel")),
        "object": _pick(raw, ("object", "o", "obj")),
        "scope": _pick(raw, ("scope", "condition", "qualifier")),
        "relation_type": "",
        "support_level": "",
        "confidence": "",
        "evidence": {},
        "source_id": _pick(raw, ("source_id", "source", "src")),
    }
    rt = _pick(raw, ("relation_type",)).lower()
    a["relation_type"] = rt if rt in RELATION_TYPES else (rt or "asserts")
    sl = _pick(raw, ("support_level",)).lower()
    a["support_level"] = sl if sl in SUPPORT_LEVELS else "not_reported"
    cf = _pick(raw, ("confidence",)).lower()
    a["confidence"] = cf if cf in CONFIDENCE_LEVELS else "unknown"
    ev = raw.get("evidence")
    if isinstance(ev, dict):
        a["evidence"] = {
            "quote": str(ev.get("quote") or "").strip(),
            "locator": str(ev.get("locator") or "").strip(),
            "evidence_type": str(ev.get("evidence_type") or "quote").strip(),
        }
    else:
        a["evidence"] = {"quote": "", "locator": "", "evidence_type": "none"}
    if a["evidence"]["evidence_type"] not in EVIDENCE_TYPES:
        a["evidence"]["evidence_type"] = "quote"
    return a, []


def lint_assertion(a, corpus):
    """内容级质量检查：返回告警列表，不阻止输出。"""
    warns = []
    if not a["subject"]:
        warns.append("missing_subject")
    if not a["object"] and a["relation_type"] not in ("not_reported", "conflict"):
        warns.append("missing_object")
    if a["evidence"]["evidence_type"] != "none" and not a["evidence"]["quote"]:
        warns.append("missing_quote")
    if a["source_id"] == "":
        warns.append("missing_source")
    # 置信度与证据强度一致性。
    if a["support_level"] in ("direct", "indirect") and a["confidence"] == "low":
        warns.append("confidence_inconsistent")
    if a["support_level"] in ("unsupported", "not_reported") and a["confidence"] == "high":
        warns.append("confidence_inconsistent")
    # 原子性启发式：检测并列 / 转折 / 因果连词残留。
    text = a["text"]
    if re.search(r"并且|同时|此外|以及|但是|然而|因此|所以|；| and | but | whereas | while | therefore ", text):
        warns.append("possible_compound_claim")
    # 引文是否真实落在语料中。
    quote = a["evidence"].get("quote", "")
    if quote:
        loc = a["evidence"].get("locator", "")
        seg = None
        if loc:
            seg = find_seg_by_locator(loc, corpus)
        if seg is None and quote:
            seg = find_quote_in_corpus(quote, corpus)
        if seg is None:
            warns.append("quote_not_verified")
            a["evidence"]["locator_verified"] = False
        else:
            a["evidence"]["locator_verified"] = True
            if not a["evidence"].get("locator"):
                a["evidence"]["locator"] = seg["locator"]
    return warns


def detect_conflicts(assertions):
    groups = {}
    conflicts = {}
    for a in assertions:
        if not a["subject"] or not a["relation"]:
            continue
        key = (norm(a["subject"]), norm(a["relation"]))
        groups.setdefault(key, []).append(a)
    for key, items in groups.items():
        objs = sorted({norm(i["object"]) for i in items if i["object"]})
        if len(items) > 1 and len(objs) > 1:
            for i in items:
                conflicts[i["assertion_id"]] = {
                    "type": "source_conflict",
                    "subject": key[0],
                    "relation": key[1],
                    "objects": objs,
                    "note": "同一主体与关系存在多个不同客体，全部保留并标记冲突",
                }
    return conflicts


def merge_pool(result, pool, corpus, plan):
    seen_exact = set()
    seen_content = {}
    added = 0
    skipped = 0
    for idx, raw in enumerate(pool):
        a, pre_warns = normalize_assertion(raw, idx)
        if a is None:
            result.setdefault("degradations", []).append({
                "assertion_index": idx, "reasons": pre_warns})
            skipped += 1
            continue
        warns = list(pre_warns) + lint_assertion(a, corpus)
        a["lint"] = warns
        a["assertion_id"] = assertion_id(
            a["text"], a["subject"], a["relation"], a["object"], a["source_id"])
        ck = content_key(a["text"], a["subject"], a["relation"], a["object"])
        exact = (ck, a["source_id"])
        if exact in seen_exact:
            result.setdefault("degradations", []).append({
                "assertion_id": a["assertion_id"], "reason": "duplicate_assertion"})
            skipped += 1
            continue
        seen_exact.add(exact)
        if ck in seen_content:
            other = seen_content[ck]
            if other["source_id"] and other["source_id"] != a["source_id"]:
                other.setdefault("corroborated_by", [])
                a.setdefault("corroborated_by", [])
                if a["source_id"] not in other["corroborated_by"]:
                    other["corroborated_by"].append(a["source_id"])
                if other["source_id"] not in a["corroborated_by"]:
                    a["corroborated_by"].append(other["source_id"])
        else:
            seen_content[ck] = a
        result.setdefault("assertions", []).append(a)
        added += 1
    # 冲突标记。
    for aid, note in detect_conflicts(result.get("assertions", [])).items():
        for a in result["assertions"]:
            if a["assertion_id"] == aid:
                a["source_conflict"] = True
        result.setdefault("uncertainty", []).append(note)
    # 重建证据映射（紧凑、供快速检索）。
    result["evidence_map"] = [
        {
            "assertion_id": a["assertion_id"],
            "source_id": a["source_id"],
            "locator": a["evidence"].get("locator", ""),
            "quote": a["evidence"].get("quote", ""),
            "support_level": a["support_level"],
        }
        for a in result.get("assertions", [])
    ]
    return added, skipped


# --------------------------------------------------------------------------
# 校验 / 状态判定 / 报告
# --------------------------------------------------------------------------
def validate_result(result, plan):
    errors, warnings = [], []
    if not isinstance(result, dict):
        return False, ["result_not_a_dict"], []
    if not result.get("case_id"):
        errors.append("missing_case_id")
    if not result.get("status"):
        errors.append("missing_status")
    contract_fields = plan.get("contract_fields", {})
    for name in contract_fields:
        if name in RESERVED_KEYS:
            continue
        if name not in result:
            errors.append("missing_contract_field:%s" % name)
    if "assertions" not in result:
        errors.append("missing_assertions")
    for a in result.get("assertions", []):
        if not a.get("assertion_id"):
            warnings.append("assertion_without_id")
        if not a.get("text"):
            warnings.append("assertion_without_text")
    return (not errors), errors, warnings


def decide_status(result, plan):
    errors = result.get("errors", [])
    degradations = result.get("degradations", [])
    assertions = result.get("assertions", [])
    if errors and not assertions and not result.get("sources"):
        return "input_error"
    if not assertions and not result.get("sources"):
        return "insufficient_evidence"
    if not errors and not degradations:
        return "ok"
    return "partial"


def build_report(result, plan):
    lines = ["# Nanopublication 提取报告", ""]
    lines.append("- case_id: %s" % result.get("case_id"))
    lines.append("- status: %s" % result.get("status"))
    lines.append("- target_mode: %s" % plan.get("target_mode"))
    lines.append("- assertions: %d" % len(result.get("assertions", [])))
    lines.append("- sources: %d" % len(result.get("sources", [])))
    dist = {}
    for a in result.get("assertions", []):
        dist[a.get("support_level", "not_reported")] = \
            dist.get(a.get("support_level", "not_reported"), 0) + 1
    lines.append("- support_level 分布: " +
                 ", ".join("%s=%d" % (k, v) for k, v in sorted(dist.items())))
    lines.append("")
    lines.append("## 证据强度与缺口")
    lines.append("")
    gaps = list(result.get("uncertainty", [])) + list(result.get("degradations", []))
    if gaps:
        for g in gaps[:20]:
            if isinstance(g, dict):
                lines.append("- %s" % (g.get("note") or g.get("reason") or json.dumps(g, ensure_ascii=False)))
            else:
                lines.append("- %s" % g)
    else:
        lines.append("- 未记录到明确缺口。")
    lines.append("")
    lines.append("## 人工复核要点")
    lines.append("")
    for p in result.get("pending_human", [])[:20]:
        lines.append("- %s" % p)
    if not result.get("pending_human"):
        lines.append("- 无。")
    lines.append("")
    lines.append("> 本报告由脚本生成，与 result.json 同源；具体断言与逐字证据以 result.json 为准。")
    return "\n".join(lines) + "\n"


def finalize(result, plan, corpus=None):
    result["status"] = decide_status(result, plan)
    # answer_summary：人读摘要，不替代结构化主产物。
    n = len(result.get("assertions", []))
    result["answer_summary"] = (
        "提取 %d 条断言，绑定 %d 条证据索引，来源 %d 项；状态 %s。"
        % (n, len(result.get("evidence_map", [])),
           len(result.get("sources", [])), result["status"]))
    append_change(result, "finalize", "status_decided",
                  "status=%s; assertions=%d" % (result["status"], n))
    return result


# --------------------------------------------------------------------------
# 持久化辅助
# --------------------------------------------------------------------------
def load_manifest(work):
    path = os.path.join(work, "input_manifest.json")
    if os.path.isfile(path):
        obj, err = read_json(path)
        if obj is not None:
            return obj
    return {"root": None, "case_files": [], "task_files": [],
            "materials": [], "warnings": [{"reason": "manifest_missing"}]}


def save_manifest(work, manifest):
    os.makedirs(work, exist_ok=True)
    write_json_atomic(os.path.join(work, "input_manifest.json"), manifest)


def load_plan(work):
    obj, err = read_json(os.path.join(work, "plan.json"))
    if obj is None:
        return {"case_id": "unknown-case", "contract_fields": {},
                "canonical_main": list(CANONICAL_MAIN), "materials": []}
    return obj


def save_plan(work, plan):
    os.makedirs(work, exist_ok=True)
    write_json_atomic(os.path.join(work, "plan.json"), plan)


def load_corpus(work):
    path = os.path.join(work, "evidence_corpus.jsonl")
    corpus = []
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    corpus.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return corpus


def save_corpus(work, corpus):
    os.makedirs(work, exist_ok=True)
    path = os.path.join(work, "evidence_corpus.jsonl")
    with open(path, "w", encoding="utf-8") as f:
        for seg in corpus:
            f.write(json.dumps(seg, ensure_ascii=False) + "\n")


def load_result(output):
    obj, err = read_json(os.path.join(output, "result.json"))
    return obj


def save_result(output, result):
    os.makedirs(output, exist_ok=True)
    write_json_atomic(os.path.join(output, "result.json"), result)


def load_pool(path):
    pool = []
    if not os.path.isfile(path):
        return pool
    with open(path, "r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip().lstrip("\ufeff")
            if not line:
                continue
            try:
                pool.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return pool
