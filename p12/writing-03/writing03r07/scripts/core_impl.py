#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研写作·保真改写 Skill 的共享实现（纯标准库）。

职责边界（本文件不生成任何科研内容）：
1. 输入发现与容错读取：BOM、坏编码、坏 JSON、超大文件、缺参数、缺目录；
2. DOCX 解析：用 zipfile + XML 提取段落、黄色高亮、E01—E08 编号目标段与逐字原文；
3. 骨架落盘：case_profile.json（段落级材料索引）+ result.json 骨架；
4. 保真核对与一致性校验：逐段覆盖、原文 quote、锁定段、状态一致；
5. 最小夹具自检：空输入 / 坏 JSON / 缺目录 / 超大文件 / 证据回读。

所有函数只做提取、校验与落盘，绝不补造事实、引文或改稿内容。
"""
from __future__ import annotations

import io
import json
import os
import re
import time
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = "{%s}" % W_NS

MAX_FILE_BYTES = 2 * 1024 * 1024   # 单文件 2MB 上限，超限跳过并记录
MAX_PARAGRAPHS = 20000             # 段落数上限，防超大文档
MAX_QUOTE_CHARS = 2000             # quote 进入 JSON 时的截断长度

TARGET_RE = re.compile(r"\bE(\d{2})\b")

REQUIRED_FIXED = ("E01", "E02", "E03", "E04", "E05", "E06", "E07", "E08")
PUBLIC_EXTRA = ("E09",)

STATUSES = ("complete", "partial", "insufficient_evidence", "input_error", "failed")


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# 容错读取 / 落盘
# ---------------------------------------------------------------------------
def read_text_safe(path: str, max_bytes: int = MAX_FILE_BYTES):
    """容错读文本：utf-8-sig → utf-8 → latin-1 兜底；超限返回错误标记，不抛异常。"""
    if not path:
        return None, "no_path"
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return None, "stat_failed:%s" % exc
    if size > max_bytes:
        return None, "oversize:%d>%d" % (size, max_bytes)
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        return None, "read_failed:%s" % exc
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return raw.decode(enc), None
        except UnicodeDecodeError:
            continue
    try:
        return raw.decode("latin-1"), None
    except Exception as exc:  # noqa: BLE001 - 兜底，绝不崩溃
        return None, "decode_failed:%s" % exc


def load_json_safe(path: str):
    text, err = read_text_safe(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except Exception as exc:  # noqa: BLE001
        return None, "bad_json:%s" % exc


def write_json(path: str, obj) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    return path


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------
def discover_input(input_dir: str):
    """扫描输入目录，按类型归类文件；目录缺失时返回空清单 + 错误标记。"""
    files = {"case": [], "task": [], "docx": [], "other": []}
    if not os.path.isdir(input_dir):
        return files, "input_dir_missing"
    for root, _dirs, names in os.walk(input_dir):
        for name in names:
            full = os.path.join(root, name)
            lower = name.lower()
            if lower in ("case.json", "input.json") or lower.endswith(".case.json"):
                files["case"].append(full)
            elif lower in ("task.md", "task-instruction.txt", "output-requirements.md"):
                files["task"].append(full)
            elif lower.endswith(".docx"):
                files["docx"].append(full)
            else:
                files["other"].append(full)
    return files, None


# ---------------------------------------------------------------------------
# DOCX 解析
# ---------------------------------------------------------------------------
def extract_docx(path: str):
    """解析 word/document.xml，返回 (段落列表, 错误)。段落含 index/text/highlighted。"""
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            if "word/document.xml" not in names:
                return None, "docx_missing_document_xml"
            data = zf.read("word/document.xml")
    except Exception as exc:  # noqa: BLE001
        return None, "docx_unreadable:%s" % exc
    try:
        root = ET.fromstring(data)
    except Exception as exc:  # noqa: BLE001
        return None, "docx_xml_error:%s" % exc

    paragraphs = []
    for i, p in enumerate(root.iter(W + "p")):
        if i >= MAX_PARAGRAPHS:
            return paragraphs, "docx_truncated:%d_paragraphs" % MAX_PARAGRAPHS
        parts = []
        highlighted = False
        for r in p.iter(W + "r"):
            rpr = r.find(W + "rPr")
            if rpr is not None:
                hl = rpr.find(W + "highlight")
                if hl is not None:
                    val = (hl.get(W + "val") or "").strip().lower()
                    if val in ("yellow", "ffff00"):
                        highlighted = True
            for t in r.iter(W + "t"):
                if t.text:
                    parts.append(t.text)
        paragraphs.append({
            "index": i,
            "text": "".join(parts).strip(),
            "highlighted": highlighted,
        })
    return paragraphs, None


def detect_targets(paragraphs):
    """从段落中识别 E01—E19 编号；返回目标段列表（marker/num/paragraph_index/quote）。"""
    targets = []
    for p in paragraphs:
        seen = set()
        for m in TARGET_RE.finditer(p.get("text", "")):
            num = int(m.group(1))
            if 1 <= num <= 20:
                marker = "E%02d" % num
                if marker not in seen:
                    seen.add(marker)
                    targets.append({
                        "marker": marker,
                        "num": num,
                        "paragraph_index": p["index"],
                        "quote": p["text"],
                        "highlighted": p.get("highlighted", False),
                    })
    return targets


# ---------------------------------------------------------------------------
# Step 0：骨架落盘
# ---------------------------------------------------------------------------
def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    t0 = time.time()
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)

    files, dis_err = discover_input(input_dir)
    degradations = [dis_err] if dis_err else []
    errors = []

    case_id = None
    case_meta = {}
    if files["case"]:
        path = files["case"][0]
        case_meta, err = load_json_safe(path)
        if err:
            errors.append({"file": path, "error": err})
            degradations.append("case.json unreadable: %s" % err)
        elif isinstance(case_meta, dict):
            for key in ("case_id", "id", "case", "name"):
                val = case_meta.get(key)
                if isinstance(val, str) and val.strip():
                    case_id = val.strip()
                    break
    if case_id is None:
        stem = os.path.basename(files["case"][0]) if files["case"] else os.path.basename(input_dir or "case")
        case_id = os.path.splitext(stem)[0]

    docx_docs = []
    for path in sorted(files["docx"]):
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        if size > MAX_FILE_BYTES:
            docx_docs.append({"path": path, "error": "oversize:%d>%d" % (size, MAX_FILE_BYTES), "paragraphs": [], "targets": []})
            degradations.append("docx oversize skipped: %s" % os.path.basename(path))
            continue
        paras, err = extract_docx(path)
        if err:
            docx_docs.append({"path": path, "error": err, "paragraphs": [], "targets": []})
            errors.append({"file": path, "error": err})
            degradations.append("docx unreadable: %s (%s)" % (os.path.basename(path), err))
            continue
        docx_docs.append({"path": path, "paragraphs": paras, "targets": detect_targets(paras), "error": None})

    all_markers = sorted({t["marker"] for d in docx_docs for t in d["targets"]})
    required = list(REQUIRED_FIXED)
    if any(m in all_markers for m in PUBLIC_EXTRA):
        required = list(REQUIRED_FIXED) + list(PUBLIC_EXTRA)

    if not files["case"] and not files["docx"] and not files["task"]:
        status = "insufficient_evidence"
    elif errors and not docx_docs:
        status = "input_error"
    else:
        status = "partial"

    profile = {
        "case_id": case_id,
        "input_dir": input_dir,
        "files": {k: [os.path.basename(p) for p in v] for k, v in files.items()},
        "required_targets": required,
        "docx": docx_docs,
        "targets": [t for d in docx_docs for t in d["targets"]],
        "degradations": degradations,
        "errors": errors,
        "created_at": now_iso(),
    }
    write_json(os.path.join(work_dir, "case_profile.json"), profile)

    result = {
        "case_id": case_id,
        "result": {},
        "evidence": [],
        "status": status,
        "uncertainties": [],
        "sources": [],
        "uncertainty": {"count": 0, "items": []},
        "pending_human": [],
        "change_log": [{"ts": now_iso(), "step": "init", "note": "result skeleton created"}],
        "errors": errors,
        "degradations": degradations,
        "runtime": {"seconds": round(time.time() - t0, 3)},
    }
    write_json(os.path.join(output_dir, "result.json"), result)
    return result


# ---------------------------------------------------------------------------
# 保真核对：解析 replacements.md 与逐段校验
# ---------------------------------------------------------------------------
def _kv_value(line: str) -> str:
    m = re.match(r"^\s*[-*]\s*\*\*[^*]+\*\*\s*[:：]\s*(.*)$", line)
    return m.group(1) if m else ""


def parse_draft_sections(text: str) -> dict:
    """解析 replacements.md：返回 {E0X: {quote, replacement, checklist}}。"""
    sections = {}
    cur = None
    collecting = None  # None | "quote" | "replacement"
    for line in (text or "").splitlines():
        m = re.match(r"^\s*##\s+(E\d{2})\s*$", line)
        if m:
            cur = m.group(1)
            sections[cur] = {"quote": [], "replacement": [], "checklist": False}
            collecting = None
            continue
        if cur is None:
            continue
        if re.match(r"^\s*[-*]\s*\*\*原文", line):
            collecting = "quote"
            sections[cur]["quote"].append(_kv_value(line))
            continue
        if re.match(r"^\s*[-*]\s*\*\*改写稿", line):
            collecting = "replacement"
            sections[cur]["replacement"].append(_kv_value(line))
            continue
        if re.match(r"^\s*[-*]\s*\*\*保真核对表", line):
            collecting = None
            sections[cur]["checklist"] = True
            continue
        if collecting == "quote" and line.strip():
            sections[cur]["quote"].append(line.strip())
        elif collecting == "replacement" and line.strip():
            sections[cur]["replacement"].append(line.strip())
    out = {}
    for key, val in sections.items():
        out[key] = {
            "quote": "\n".join(val["quote"]).strip(),
            "replacement": "\n".join(val["replacement"]).strip(),
            "checklist": bool(val["checklist"]),
        }
    return out


def validate_evidence(draft_path: str, profile_path: str, work_dir: str) -> dict:
    draft_text, draft_err = read_text_safe(draft_path)
    if draft_err:
        report = {"ok": False, "draft": draft_path, "required": [], "missing_targets": [], "issues": [draft_err]}
        write_json(os.path.join(work_dir, "evidence_report.json"), report)
        return report
    profile_obj, _ = load_json_safe(profile_path)
    profile = profile_obj if isinstance(profile_obj, dict) else {}
    required = profile.get("required_targets") or list(REQUIRED_FIXED)
    sections = parse_draft_sections(draft_text)

    issues = []
    missing = []
    for mk in required:
        sec = sections.get(mk)
        if sec is None:
            missing.append(mk)
            issues.append("missing section %s" % mk)
            continue
        if not sec["quote"]:
            issues.append("%s missing quote" % mk)
        if not sec["replacement"]:
            issues.append("%s missing replacement" % mk)
        if not sec["checklist"]:
            issues.append("%s missing checklist" % mk)

    # 锁定段越界：原文 quote 应存在于材料索引且替换稿不得完全等于原文（等于原文视为未改写，仅提示）
    index_texts = set()
    for t in profile.get("targets", []):
        index_texts.add(t.get("quote", "").strip())
    for mk, sec in sections.items():
        if sec["quote"] and sec["quote"].strip() not in index_texts:
            issues.append("%s quote not found verbatim in material index (locked-range risk)" % mk)

    report = {
        "ok": not issues,
        "draft": draft_path,
        "required": list(required),
        "missing_targets": missing,
        "issues": issues,
    }
    write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


def check_consistency(draft_path: str, profile_path: str, work_dir: str, result_path=None) -> dict:
    issues = []
    if result_path:
        obj, err = load_json_safe(result_path)
        if err:
            issues.append("result.json not legal: %s" % err)
        elif not isinstance(obj, dict):
            issues.append("result.json top-level not an object")
        else:
            for key in ("case_id", "result", "evidence", "status", "uncertainties"):
                if key not in obj:
                    issues.append("result.json missing key %s" % key)
            if obj.get("status") not in STATUSES:
                issues.append("bad status %r" % obj.get("status"))

    draft_text, draft_err = read_text_safe(draft_path)
    if draft_err:
        issues.append("draft unreadable: %s" % draft_err)
    else:
        sections = parse_draft_sections(draft_text)
        profile = {}
        if profile_path:
            profile_obj, _ = load_json_safe(profile_path)
            profile = profile_obj if isinstance(profile_obj, dict) else {}
        required = profile.get("required_targets") or list(REQUIRED_FIXED)
        for mk in required:
            if mk not in sections:
                issues.append("draft missing %s" % mk)
        for mk, sec in sections.items():
            if sec["replacement"] and "[待确认]" in sec["replacement"]:
                issues.append("%s has unresolved [待确认]" % mk)

    report = {"ok": not issues, "issues": issues}
    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# ---------------------------------------------------------------------------
# Step 4：合并报告回 result.json
# ---------------------------------------------------------------------------
def merge_reports(result_path: str, work_dir: str) -> dict:
    result_obj, _ = load_json_safe(result_path)
    if not isinstance(result_obj, dict):
        result_obj = {"case_id": "unknown", "status": "failed"}
    ev = load_json_safe(os.path.join(work_dir, "evidence_report.json"))[0] or {}
    chk = load_json_safe(os.path.join(work_dir, "check_report.json"))[0] or {}
    profile_obj, _ = load_json_safe(os.path.join(work_dir, "case_profile.json"))
    profile = profile_obj if isinstance(profile_obj, dict) else {}

    # 主结果与证据：从 replacements.md 回填，保证 result.json 自包含
    draft_path = os.path.join(os.path.dirname(os.path.abspath(result_path)), "replacements.md")
    draft_text, _ = read_text_safe(draft_path)
    sections = parse_draft_sections(draft_text or "")

    result_map = {}
    evidence = []
    for t in profile.get("targets", []):
        mk = t["marker"]
        sec = sections.get(mk, {})
        result_map[mk] = {
            "original": sec.get("quote") or t.get("quote", ""),
            "replacement": sec.get("replacement", ""),
            "locator": "paragraph_index:%d" % t["paragraph_index"],
        }
        evidence.append({
            "marker": mk,
            "locator": "paragraph_index:%d" % t["paragraph_index"],
            "original_quote": (t.get("quote", "") or "")[:MAX_QUOTE_CHARS],
            "revised": sec.get("replacement", ""),
            "status": "revised" if sec.get("replacement") else "missing",
        })
    result_obj["result"] = result_map
    result_obj["evidence"] = evidence

    sources = []
    for t in profile.get("targets", []):
        sources.append({
            "claim_id": t["marker"],
            "locator": "paragraph_index:%d" % t["paragraph_index"],
            "quote": (t.get("quote", "") or "")[:MAX_QUOTE_CHARS],
        })
    result_obj["sources"] = sources

    issues = list(ev.get("issues", [])) + list(chk.get("issues", []))
    un = list(result_obj.get("uncertainties") or [])
    for it in issues:
        un.append({"type": "unresolved", "detail": it, "source": "merge"})
    seen, un2 = set(), []
    for it in un:
        key = json.dumps(it, ensure_ascii=False, sort_keys=True)
        if key not in seen:
            seen.add(key)
            un2.append(it)
    result_obj["uncertainties"] = un2
    result_obj["uncertainty"] = {"count": len(un2), "items": un2}

    if not issues and ev.get("ok") and chk.get("ok"):
        result_obj["status"] = "complete"
    else:
        result_obj["status"] = result_obj.get("status") or "partial"

    result_obj.setdefault("change_log", []).append({
        "ts": now_iso(),
        "step": "merge",
        "note": "merged evidence/check; issues=%d; status=%s" % (len(issues), result_obj["status"]),
    })
    write_json(result_path, result_obj)
    return result_obj


# ---------------------------------------------------------------------------
# 最小夹具自检
# ---------------------------------------------------------------------------
def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _make_docx_bytes(paragraphs) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        parts = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
                 '<w:document xmlns:w="%s"><w:body>' % W_NS]
        for text, hl in paragraphs:
            hl_xml = '<w:rPr><w:highlight w:val="yellow"/></w:rPr>' if hl else ""
            parts.append('<w:p><w:r>%s<w:t xml:space="preserve">%s</w:t></w:r></w:p>'
                         % (hl_xml, _esc(text)))
        parts.append('</w:body></w:document>')
        zf.writestr("word/document.xml", "".join(parts))
    return buf.getvalue()


def selfcheck() -> dict:
    import tempfile
    checks = []
    base = tempfile.mkdtemp(prefix="skill_selftest_")

    def run_case(name, setup, expect_status=None):
        inp = os.path.join(base, name, "input")
        out = os.path.join(base, name, "output")
        work = os.path.join(base, name, "work")
        os.makedirs(inp, exist_ok=True)
        setup(inp)
        try:
            r = bootstrap_result(inp, out, work)
            detail = ""
            ok = True
            if expect_status and r.get("status") != expect_status:
                ok = False
                detail = "status %r != %r" % (r.get("status"), expect_status)
            # result.json 必须可读且合法
            obj, err = load_json_safe(os.path.join(out, "result.json"))
            if err or not isinstance(obj, dict):
                ok = False
                detail = "result.json not legal: %s" % err
            checks.append({"case": name, "ok": ok, "status": r.get("status"), "detail": detail})
        except Exception as exc:  # noqa: BLE001
            checks.append({"case": name, "ok": False, "status": None, "detail": "exception %r" % exc})

    run_case("empty_input", lambda d: None, "insufficient_evidence")

    def bad_json(d):
        with open(os.path.join(d, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{ this is not valid json")
    run_case("bad_json", bad_json, "input_error")

    def missing_dir(_d):
        pass
    # 输入目录不存在：直接调用，确保不崩溃
    try:
        r = bootstrap_result(os.path.join(base, "does_not_exist"),
                             os.path.join(base, "missing_out", "output"),
                             os.path.join(base, "missing_out", "work"))
        checks.append({"case": "missing_input_dir", "ok": r.get("status") == "insufficient_evidence",
                       "status": r.get("status"), "detail": ""})
    except Exception as exc:  # noqa: BLE001
        checks.append({"case": "missing_input_dir", "ok": False, "status": None, "detail": "exception %r" % exc})

    fixture_paras = [("E%02d 目标段落 %d。" % (i, i), True) for i in range(1, 9)]
    fixture_paras.insert(0, ("背景段落，不在编辑范围。", False))

    def valid_docx(d):
        with open(os.path.join(d, "case.json"), "w", encoding="utf-8") as fh:
            json.dump({"id": "C01"}, fh, ensure_ascii=False)
        with open(os.path.join(d, "C01.docx"), "wb") as fh:
            fh.write(_make_docx_bytes(fixture_paras))
    run_case("valid_docx", valid_docx, "partial")

    # 超大文件：read_text_safe 必须拒绝而非崩溃
    try:
        big = os.path.join(base, "big.txt")
        with open(big, "wb") as fh:
            fh.seek(MAX_FILE_BYTES + 10)
            fh.write(b"\0")
        _text, err = read_text_safe(big)
        checks.append({"case": "oversize_text", "ok": bool(err) and "oversize" in err,
                       "status": None, "detail": err or ""})
    except Exception as exc:  # noqa: BLE001
        checks.append({"case": "oversize_text", "ok": False, "status": None, "detail": "exception %r" % exc})

    # 证据回读：valid_docx 案例写一份八段草稿，验证 evidence/merge 全链路
    try:
        case_dir = os.path.join(base, "valid_docx")
        draft_path = os.path.join(case_dir, "output", "replacements.md")
        lines = []
        for i in range(1, 9):
            orig = "E%02d 目标段落 %d。" % (i, i)
            lines.append("## E%02d" % i)
            lines.append("- **原文**: %s" % orig)
            lines.append("- **改写稿**: 目标段落 %d。" % i)
            lines.append("- **保真核对表**:")
            lines.append("| 项 | 保留 |")
        with open(draft_path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
        work = os.path.join(case_dir, "work")
        rep = validate_evidence(draft_path, os.path.join(work, "case_profile.json"), work)
        chk = check_consistency(draft_path, os.path.join(work, "case_profile.json"), work,
                                result_path=os.path.join(case_dir, "output", "result.json"))
        merged = merge_reports(os.path.join(case_dir, "output", "result.json"), work)
        ok = bool(rep.get("ok")) and bool(chk.get("ok")) and merged.get("status") == "complete"
        checks.append({"case": "evidence_roundtrip", "ok": ok,
                       "status": merged.get("status"),
                       "detail": "" if ok else "rep=%s chk=%s" % (rep.get("issues"), chk.get("issues"))})
    except Exception as exc:  # noqa: BLE001
        checks.append({"case": "evidence_roundtrip", "ok": False, "status": None, "detail": "exception %r" % exc})

    return {"ok": all(c["ok"] for c in checks), "checks": checks}
