#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Nanopublication Skill 核心实现（仅依赖 Python 标准库）。

设计取向：**鲁棒性优先**。所有读取/解析/写盘路径都是防御式的：
  - 坏编码、坏 JSON、缺字段、超大文件、空目录、PDF 无文本层均降级而非崩溃；
  - 写盘一律原子化（临时文件 + os.replace），任何异常都会回退到最小合法 JSON；
  - 输出确定性：结果对象按固定键序构建，change_log 时间戳用预算偏移（T+000s）而非墙钟，
    因此同一输入重复运行得到字节级一致的主产物（`runtime` 中仅 started_at/finished_at
    两字段为墙钟，属可预期的唯一差异，selftest 会剥离后比对）。

本模块只提供纯函数与命令行无关的工具；CLI 入口在 main.py，自检在 selftest.py。
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections import OrderedDict

VERSION = "2.0.0"
MAX_FILE = 2 * 1024 * 1024  # 单材料文件大小上限，超限跳过并记录
MAX_PARA_CHARS = 1800        # 证据语料段落上限，超长按句边界再切分
PDF_EXTRACT_TIMEOUT = 120    # pdftotext 超时（秒）

TEXT_EXTS = {
    ".txt", ".md", ".csv", ".tsv", ".json", ".tex", ".xml",
    ".html", ".htm", ".yaml", ".yml", ".rst", ".bib", ".rtf",
}
PDF_EXT = ".pdf"
PARSER_DIR = ".parser"

ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}

# 契约缺省回退：题目要求的 Nanopublication 标准结构。
CANONICAL_CONTRACT = OrderedDict([
    ("assertions", {"type": "array",
                    "description": "原子断言列表；每条含 assertion_id/text/subject/predicate/object/"
                                   "scope/relation_type/support_level/confidence/source_id/evidence"}),
    ("evidence_map", {"type": "array",
                      "description": "断言到证据的显式映射（若不并入 assertions 内嵌 evidence）"}),
    ("answer_summary", {"type": "string",
                        "description": "人类可读的任务摘要，说明结论与证据强度"}),
])

# 保留键：契约字段不得覆盖，避免把 case_id/status 等顶掉。
RESERVED_KEYS = {
    "case_id", "status", "sources", "uncertainty", "change_log",
    "errors", "degradations", "pending_human", "runtime",
}


def utcnow():
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def norm_rel(path, base):
    """相对路径统一为正斜杠形式（跨平台确定性）。"""
    try:
        return os.path.relpath(path, base).replace("\\", "/")
    except ValueError:
        return os.path.basename(path)


def read_text(path, max_bytes=MAX_FILE):
    """UTF-8-sig 容错读取。返回 (text, enc) 或 (None, reason)。"""
    try:
        if os.path.getsize(path) > max_bytes:
            return None, "size_exceeded"
    except OSError:
        return None, "stat_failed"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc, newline="") as f:
                return f.read(), enc
        except (UnicodeDecodeError, ValueError):
            continue
        except OSError:
            return None, "read_failed"
    return None, "decode_failed"


def read_json(path, max_bytes=MAX_FILE):
    """坏 JSON 降级：返回 (obj, None) 或 (None, err)。"""
    text, reason = read_text(path, max_bytes)
    if text is None:
        return None, "read_failed:" + reason
    try:
        return json.loads(text), None
    except (json.JSONDecodeError, ValueError) as e:
        return None, "bad_json:" + str(e)


def deep_find(obj, keys):
    """递归查找 dict/list 中首个匹配键（大小写不敏感）。返回 (value, key)。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and k.lower() in keys:
                return v, k
        for v in obj.values():
            found, k = deep_find(v, keys)
            if found is not None:
                return found, k
    elif isinstance(obj, list):
        for item in obj:
            found, k = deep_find(item, keys)
            if found is not None:
                return found, k
    return None, None


def find_case_id(case):
    """从多种形态中取 case_id，取不到返回 None。"""
    if isinstance(case, dict):
        for k in ("case_id", "caseId", "caseid"):
            v = case.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
        for k, v in case.items():
            if k.lower() == "case" and isinstance(v, dict):
                cid = find_case_id(v)
                if cid:
                    return cid
        v = case.get("id")
        if isinstance(v, str) and v.strip():
            return v.strip()
        v = case.get("task_id")
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def find_output_contract(case):
    raw, _ = deep_find(case, {"output_contract", "outputcontract", "output_schema"})
    return raw


def _infer_type(spec):
    """把各种契约写法归一为可用的 type 标签。"""
    if isinstance(spec, dict):
        t = str(spec.get("type", "")).lower()
        if t:
            return t
        if "items" in spec or "item" in spec:
            return "array"
        return "string"
    if isinstance(spec, str):
        low = spec.lower()
        if re.search(r"\barray\b|\blist\b|\[\]", low):
            return "array"
        if re.search(r"\bobject\b|\bdict\b|\bmap\b|\{\}", low):
            return "object"
        if re.search(r"\bnumber\b|\bfloat\b|\bint\b|\binteger\b", low):
            return "number"
        if re.search(r"\bboolean\b|\bbool\b", low):
            return "boolean"
        return "string"
    return "string"


def normalize_contract(raw):
    """契约规范化为 {field: {type, description?}}；未知键原样保留，不改名不删。"""
    fields = OrderedDict()
    if isinstance(raw, dict):
        for k, v in raw.items():
            name = str(k)
            if isinstance(v, dict):
                spec = dict(v)
                if "type" not in spec:
                    spec["type"] = _infer_type(v)
                fields[name] = spec
            elif isinstance(v, str):
                fields[name] = {"type": _infer_type(v), "description": v}
            elif isinstance(v, list):
                fields[name] = {"type": "array", "description": "list"}
            else:
                fields[name] = {"type": "string"}
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                fields[item] = {"type": "string"}
            elif isinstance(item, dict):
                name = item.get("name") or item.get("field") or item.get("key")
                if name:
                    fields[str(name)] = dict(item)
    return fields


def default_for(spec):
    """契约字段缺省值：数组→[]，对象→{}，其余→null。"""
    spec = spec or {}
    t = str(spec.get("type", "")).lower()
    if t in ("array", "list") or "items" in spec:
        return []
    if t in ("object", "dict", "map"):
        return {}
    return None


def build_skeleton(case_id, contract, errors=None):
    """构建合法骨架（确定性键序）。case_id 先于契约字段，保留键按固定顺序。"""
    result = OrderedDict()
    result["case_id"] = case_id if case_id else "unknown"
    result["status"] = "input_error" if errors else "partial"
    for k, spec in (contract or {}).items():
        if k in RESERVED_KEYS:
            continue
        result[k] = default_for(spec)
    result["sources"] = []
    result["uncertainty"] = []
    result["pending_human"] = []
    result["errors"] = list(errors or [])
    result["degradations"] = []
    result["change_log"] = [{
        "ts": "T+000s",
        "step": "skeleton",
        "action": "partial_skeleton_written",
        "note": "先落盘的合法骨架；分析完成后回填并改 status",
    }]
    result["runtime"] = {"version": VERSION, "started_at": utcnow(), "finished_at": None}
    return result


def dumps(obj):
    """确定性 JSON 序列化：保留插入顺序、UTF-8 可读、末尾换行。"""
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def atomic_write_text(path, text):
    """原子写盘：同目录临时文件 + fsync + os.replace。失败返回 False。"""
    try:
        d = os.path.dirname(os.path.abspath(path))
        os.makedirs(d, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".tmp_", suffix=".part", dir=d)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            return True
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            return False
    except Exception:
        return False


def write_json_safely(path, obj, case_id="unknown"):
    """总兜底：优先写给定对象；任何失败都回退到最小合法 JSON。永不抛异常。"""
    if not atomic_write_text(path, dumps(obj)):
        minimal = OrderedDict([
            ("case_id", case_id or "unknown"),
            ("status", "input_error"),
            ("sources", []),
            ("uncertainty", []),
            ("pending_human", []),
            ("errors", ["result_write_failed"]),
            ("degradations", []),
            ("change_log", [{"ts": "T+000s", "step": "write_fallback",
                             "action": "minimal_json_written",
                             "note": "主写盘失败，回退最小合法产物"}]),
            ("runtime", {"version": VERSION, "started_at": utcnow(), "finished_at": None}),
        ])
        atomic_write_text(path, dumps(minimal))
        return minimal
    return obj


def scan_input(root, max_bytes=MAX_FILE):
    """扫描输入目录，不假设固定文件名。返回 manifest。"""
    manifest = {"root": root, "case_files": [], "task_files": [],
                "materials": [], "warnings": []}
    if not os.path.isdir(root):
        manifest["warnings"].append({"reason": "input_dir_missing"})
        return manifest
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = norm_rel(full, root)
            low = fn.lower()
            if low == "case.json":
                manifest["case_files"].append(rel)
                continue
            if low in ("task.md", "task.txt", "task.json"):
                manifest["task_files"].append(rel)
                continue
            try:
                if os.path.getsize(full) > max_bytes:
                    manifest["warnings"].append({"file": rel, "reason": "size_exceeded"})
                    continue
            except OSError:
                manifest["warnings"].append({"file": rel, "reason": "stat_failed"})
                continue
            if low.endswith(PDF_EXT) or os.path.splitext(low)[1].lower() in TEXT_EXTS:
                manifest["materials"].append(rel)
    return manifest


def _find_parser_jsonl(input_root, rel_pdf):
    """PDF 若存在 .parser/<stem>.jsonl 预解析文本则返回其路径。"""
    stem = os.path.splitext(os.path.basename(rel_pdf))[0]
    cand = os.path.join(input_root, PARSER_DIR, stem + ".jsonl")
    if os.path.isfile(cand):
        return cand
    return None


def _parser_text(jsonl_path, max_bytes=MAX_FILE):
    """从 .parser/*.jsonl 提取文本，各页以 \f 分隔；失败返回 (None, reason)。"""
    try:
        if os.path.getsize(jsonl_path) > max_bytes:
            return None, "size_exceeded"
        pages = []
        with open(jsonl_path, "r", encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                text, _ = deep_find(rec, {"text", "content", "page_text", "body"})
                if isinstance(text, str) and text.strip():
                    pages.append(text.strip())
        if not pages:
            return None, "empty_parser"
        return "\f".join(pages), None
    except (OSError, UnicodeDecodeError):
        return None, "parser_read_failed"


def extract_pdf_text(pdf_path, work_dir, input_root=None, rel_pdf=None):
    """PDF→文本：优先 .parser 预解析，其次 pdftotext。返回 (text, None) 或 (None, reason)。"""
    if input_root and rel_pdf:
        jp = _find_parser_jsonl(input_root, rel_pdf)
        if jp:
            text, reason = _parser_text(jp)
            if text is not None:
                return text, None
    tool = shutil.which("pdftotext")
    if not tool:
        return None, "pdftotext_missing"
    os.makedirs(work_dir, exist_ok=True)
    fd, out = tempfile.mkstemp(prefix="pdf_", suffix=".txt", dir=work_dir)
    os.close(fd)
    try:
        with open(out, "wb") as f:
            proc = subprocess.run(
                [tool, "-enc", "UTF-8", "-layout", pdf_path, out],
                stdout=f, stderr=subprocess.DEVNULL, timeout=PDF_EXTRACT_TIMEOUT)
        if proc.returncode != 0 or not os.path.isfile(out):
            return None, "pdftotext_failed"
        text, _ = read_text(out, MAX_FILE * 4)
        if text is None or not text.strip():
            return None, "pdf_no_text_layer"
        return text, None
    except (subprocess.TimeoutExpired, OSError):
        return None, "pdftotext_failed"
    finally:
        try:
            os.unlink(out)
        except OSError:
            pass


def _split_long(block, max_chars):
    """超长段按句边界切分，保持语义完整。"""
    if len(block) <= max_chars:
        return [block]
    pieces, buf = [], ""
    for m in re.finditer(r".*?(?<=[。.!?;；])\s+|.+$", block, flags=re.S):
        seg = m.group(0)
        if len(buf) + len(seg) > max_chars and buf:
            pieces.append(buf.strip())
            buf = seg
        else:
            buf += seg
    if buf.strip():
        pieces.append(buf.strip())
    return pieces


def chunk_text(text, page=1, max_chars=MAX_PARA_CHARS):
    """文本→段落列表（每段含 page/para/text）。空行分段，超长再切。"""
    paras = []
    idx = 0
    for block in re.split(r"\n\s*\n", text):
        block = block.strip()
        if not block:
            continue
        for piece in _split_long(block, max_chars):
            idx += 1
            paras.append({"page": page, "para": idx, "text": piece})
    return paras


def _locator(rel, page, para):
    """稳定定位符：relpath#p{page}.par{para}。"""
    return "%s#p%s.par%s" % (rel, page if page else 1, para)


def _make_record(rel, page, para, text, offset_start, offset_end):
    return {
        "locator": _locator(rel, page, para),
        "file": rel,
        "page": page,
        "para": para,
        "text": text,
        "char_start": offset_start,
        "char_end": offset_end,
    }


def build_evidence_index(manifest, input_root, work_dir, max_bytes=MAX_FILE):
    """把材料切成带稳定 locator 的证据语料。返回 (records, degradations)。"""
    records, degradations = [], []
    for rel in manifest.get("materials", []):
        full = os.path.join(input_root, rel)
        low = rel.lower()
        if low.endswith(PDF_EXT):
            text, reason = extract_pdf_text(full, work_dir, input_root, rel)
            if text is None:
                degradations.append({"file": rel, "reason": reason})
                continue
            offset = 0
            for page_idx, page_text in enumerate(text.split("\f"), 1):
                for par in chunk_text(page_text, page=page_idx):
                    start = offset
                    end = offset + len(par["text"])
                    records.append(_make_record(rel, par["page"], par["para"],
                                                par["text"], start, end))
                    offset = end
        else:
            text, reason = read_text(full, max_bytes)
            if text is None:
                degradations.append({"file": rel, "reason": reason})
                continue
            offset = 0
            for par in chunk_text(text, page=1):
                start = offset
                end = offset + len(par["text"])
                records.append(_make_record(rel, par["page"], par["para"],
                                            par["text"], start, end))
                offset = end
    return records, degradations


def deterministic_id(*parts):
    """由稳定字段生成确定性短 ID（无随机）。"""
    h = hashlib.md5("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return h[:10]


def validate_result(result, contract=None):
    """校验 result.json 结构与断言形态。返回 issues 列表（空=通过）。"""
    issues = []
    if not isinstance(result, dict):
        return ["result_not_object"]
    if not result.get("case_id"):
        issues.append("missing_case_id")
    if result.get("status") not in ALLOWED_STATUS:
        issues.append("invalid_status:%s" % result.get("status"))
    for k in (contract or {}):
        if k in RESERVED_KEYS:
            continue
        if k not in result:
            issues.append("missing_contract_field:" + k)
    for name in ("sources", "uncertainty", "pending_human", "errors",
                 "degradations", "change_log"):
        if name in result and not isinstance(result.get(name), list):
            issues.append("field_not_list:" + name)
    assertions = result.get("assertions")
    if isinstance(assertions, list):
        for i, a in enumerate(assertions):
            if not isinstance(a, dict):
                issues.append("assertion_%d_not_object" % i)
                continue
            for req in ("assertion_id", "text", "support_level", "confidence"):
                if not a.get(req):
                    issues.append("assertion_%d_missing_%s" % (i, req))
            ev = a.get("evidence")
            if not isinstance(ev, dict) or not ev.get("quote") or not ev.get("locator"):
                issues.append("assertion_%d_missing_evidence" % i)
    return issues


def build_report(result, issues, report_path):
    """由 result.json 生成确定性 report.md 摘要。"""
    n_assert = len(result.get("assertions", []) or [])
    n_src = len(result.get("sources", []) or [])
    n_unc = len(result.get("uncertainty", []) or [])
    lines = [
        "# 运行报告（自动生成，示例性摘要）",
        "",
        "- case_id: `%s`" % (result.get("case_id", "unknown")),
        "- status: `%s`" % (result.get("status", "unknown")),
        "- 断言数: %d" % n_assert,
        "- 来源数: %d" % n_src,
        "- 不确定项: %d" % n_unc,
        "- 校验问题: %d" % len(issues),
        "",
    ]
    if issues:
        lines.append("## 校验问题")
        lines.append("")
        for it in issues:
            lines.append("- `%s`" % it)
        lines.append("")
    if result.get("degradations"):
        lines.append("## 降级记录")
        lines.append("")
        for d in result["degradations"]:
            lines.append("- %s" % json.dumps(d, ensure_ascii=False))
        lines.append("")
    lines.append("> 本文件由 scripts/main.py validate 自动生成；断言级人工结论请在抽取步骤后覆盖本文件。")
    atomic_write_text(report_path, "\n".join(lines) + "\n")
