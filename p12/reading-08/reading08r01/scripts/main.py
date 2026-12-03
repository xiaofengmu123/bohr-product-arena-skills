#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Nanopublication 证据链运行时脚手架（仅标准库）。

子命令：discover 扫描输入；skeleton 落盘 partial 结果；index 建证据语料
（locator+哈希）；lookup 逐字引文反查 locator/偏移；validate 交叉核验（--fix 回填）。

缺省路径：--input /input --output /app/output --work /app/work；退出码 0=通过。
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

MAX_FILE = 2 * 1024 * 1024
TEXT_EXTS = {
    ".txt", ".md", ".csv", ".tsv", ".json", ".tex", ".xml",
    ".html", ".htm", ".yaml", ".yml", ".rst", ".bib", ".rtf",
}
PDF_EXT = ".pdf"
# 跳过自产运行时产物，防止 work/ 与 input/ 重叠时被误索引。
SKIP_BASENAMES = {
    "input_manifest.json", "evidence_corpus.jsonl", "sources.json",
    "file_index.json", "validation_report.json", "contract.json", "result.json",
}
RESERVED_KEYS = {
    "case_id", "status", "sources", "uncertainty", "pending_human",
    "change_log", "errors", "degradations", "runtime", "answer_summary",
    "assertions", "evidence_map",
}
STATUS_ENUM = {"ok", "partial", "insufficient_evidence", "input_error"}
RELATION_VOCAB = {
    "causes", "increases", "decreases", "inhibits", "activates", "regulates",
    "correlates", "part_of", "has_part", "is_a", "has_property", "located_in",
    "expresses", "binds", "interacts_with", "improves", "outperforms",
    "compares", "agrees_with", "contradicts", "measures", "states",
}
SUPPORT_VOCAB = {"direct", "indirect", "inferred", "corroborated",
                 "unsupported", "not_reported"}
EVIDENCE_TYPE_VOCAB = {"direct_quote", "table_cell", "figure", "formula",
                       "data_point", "cross_ref"}
SUPPORT_ROLE_VOCAB = {"primary", "corroborating", "context"}


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_hex(data):
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def make_id(prefix, *parts):
    payload = "|".join(str(p) for p in parts)
    return prefix + "-" + sha256_hex(payload)[:12]


def norm_ws(s):
    if s is None:
        return ""
    return re.sub(r"\s+", " ", s).strip()


def read_text(path, max_bytes=MAX_FILE):
    """UTF-8-sig 容错读取；返回 (text, enc) 或 (None, reason)。"""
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
    if not isinstance(case, dict):
        return None
    for k in ("case_id", "caseId", "caseid"):
        if isinstance(case.get(k), str) and case[k].strip():
            return case[k].strip()
    for k, v in case.items():
        if k.lower() in ("case", "task") and isinstance(v, dict):
            cid = find_case_id(v)
            if cid:
                return cid
    for k, v in case.items():
        if k.lower() in ("id", "challenge_id", "challengeid") and isinstance(v, str) and v.strip():
            return v.strip()
    return None


def find_output_contract(case):
    raw, _ = deep_find(case, {"output_contract", "outputcontract", "output_fields"})
    return raw


def normalize_contract(raw):
    """规范化为 {field: spec_dict}。支持 dict / list / 简单类型。"""
    fields = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, dict):
                fields[k] = v
            elif isinstance(v, str):
                fields[k] = {"type": v}
            else:
                fields[k] = {"type": "string"}
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                fields[item] = {"type": "string"}
            elif isinstance(item, dict):
                name = item.get("name") or item.get("field") or item.get("key")
                if name:
                    fields[name] = item
    return fields


def default_for_type(t):
    t = str(t or "").lower()
    if t in ("array", "list"):
        return []
    if t in ("object", "dict", "map"):
        return {}
    return None


def schema_default(spec):
    """把契约 spec 转成合法缺省值；未知嵌套尽量递归。"""
    if isinstance(spec, dict):
        t = str(spec.get("type", "")).lower()
        items = spec.get("items")
        props = spec.get("properties")
        fields = spec.get("fields")
        if t in ("array", "list") or items is not None:
            return []
        if t in ("object", "dict", "map"):
            if isinstance(props, dict):
                return {k: schema_default(v) for k, v in props.items()}
            if isinstance(fields, dict):
                return {k: schema_default(v) for k, v in fields.items()}
            return {}
        if isinstance(props, dict):
            return {k: schema_default(v) for k, v in props.items()}
        return default_for_type(t)
    if isinstance(spec, str):
        return default_for_type(spec)
    if isinstance(spec, list):
        return []
    return None


def build_skeleton(case_id, contract, note=None):
    result = {"case_id": case_id or "unknown", "status": "partial"}
    for k, spec in contract.items():
        if k in RESERVED_KEYS:
            continue
        result[k] = schema_default(spec)
    result["answer_summary"] = ""
    result["assertions"] = []
    result["evidence_map"] = []
    result["sources"] = []
    result["uncertainty"] = []
    result["pending_human"] = []
    result["errors"] = []
    result["degradations"] = []
    result["runtime"] = {"wall_seconds_budget": 900, "request_budget": 64}
    result["change_log"] = [{
        "ts": utcnow(),
        "step": "skeleton",
        "action": "partial_skeleton_written",
        "note": note or "先落盘合法骨架；分析完成后回填并改 status",
    }]
    return result


def scan_input(root):
    manifest = {"root": root, "case_files": [], "task_files": [],
                "materials": [], "warnings": []}
    if not os.path.isdir(root):
        manifest["warnings"].append({"reason": "input_dir_missing", "path": root})
        return manifest
    for dirpath, dirs, filenames in os.walk(root):
        dirs[:] = [d for d in dirs if d not in ("__pycache__",) and not d.startswith(".")]
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root).replace("\\", "/")
            low = fn.lower()
            if low in SKIP_BASENAMES or low.endswith(".tmp"):
                continue
            if low == "case.json":
                manifest["case_files"].append(rel)
                continue
            if low in ("task.md", "task.txt"):
                manifest["task_files"].append(rel)
                continue
            try:
                if os.path.getsize(full) > MAX_FILE:
                    manifest["warnings"].append({"file": rel, "reason": "size_exceeded"})
                    continue
            except OSError:
                manifest["warnings"].append({"file": rel, "reason": "stat_failed"})
                continue
            if low.endswith(PDF_EXT) or os.path.splitext(low)[1].lower() in TEXT_EXTS:
                manifest["materials"].append(rel)
    return manifest


def write_json(path, obj):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


# index

def _paragraphs_of_text(text):
    parts = re.split(r"\n\s*\n", text)
    out = []
    for p in parts:
        n = norm_ws(p)
        if n:
            out.append(n)
    return out


def extract_pdf(pdf_path, work_dir):
    """提取 PDF 文本：work/ 预提取层 → pdftotext → 同目录 .txt 兜底。"""
    base = os.path.basename(pdf_path)
    stem = os.path.splitext(pdf_path)[0]
    for cand in (os.path.join(work_dir, base + ".txt"),
                 os.path.join(work_dir, os.path.basename(stem) + ".txt")):
        if os.path.isfile(cand):
            t, _ = read_text(cand)
            if t and t.strip():
                return t, "pre_extracted:" + os.path.basename(cand)
    err = "extraction_failed"
    try:
        out = os.path.join(work_dir, base + ".txt")
        r = subprocess.run(
            ["pdftotext", "-layout", "-enc", "UTF-8", pdf_path, out],
            capture_output=True, text=True, timeout=180)
        if r.returncode == 0 and os.path.isfile(out) and os.path.getsize(out) > 0:
            t, _ = read_text(out)
            if t and t.strip():
                return t, "pdftotext"
        err = "pdftotext_failed:" + (r.stderr or "")[:120]
    except FileNotFoundError:
        err = "pdftotext_missing"
    except subprocess.TimeoutExpired:
        err = "pdftotext_timeout"
    except Exception as e:  # noqa: BLE001
        err = "pdftotext_error:" + str(e)[:120]
    for cand in (stem + ".txt", stem + ".md"):
        if os.path.isfile(cand):
            t, _ = read_text(cand)
            if t and t.strip():
                return t, "native_text:" + os.path.basename(cand)
    return None, err


def build_corpus(root, work_dir):
    manifest = scan_input(root)
    corpus = []
    sources = []
    spans_file = os.path.join(work_dir, "evidence_corpus.jsonl")
    sources_file = os.path.join(work_dir, "sources.json")
    index_file = os.path.join(work_dir, "file_index.json")
    os.makedirs(work_dir, exist_ok=True)

    for rel in manifest["materials"]:
        full = os.path.join(root, rel)
        low = rel.lower()
        rec = {
            "source_id": None, "file": rel, "file_sha256": None,
            "size_bytes": None, "type": None, "extraction": None,
            "locator_scheme": None, "title": None, "authors": None,
            "year": None, "doi": None, "venue": None, "version": None,
            "metadata_status": "pending_agent",
        }
        try:
            rec["size_bytes"] = os.path.getsize(full)
            rec["file_sha256"] = file_sha256(full)
        except OSError as e:
            rec["extraction"] = "failed:" + str(e)[:80]
            rec["source_id"] = make_id("S", rel, "unreadable")
            sources.append(rec)
            manifest["warnings"].append({"file": rel, "reason": "unreadable"})
            continue

        if low.endswith(PDF_EXT):
            rec["type"] = "pdf"
            text, method = extract_pdf(full, work_dir)
            if text is None:
                rec["extraction"] = "failed:" + method
                rec["locator_scheme"] = "unavailable"
                rec["source_id"] = make_id("S", rel, rec["file_sha256"])
                sources.append(rec)
                manifest["warnings"].append({"file": rel, "reason": "pdf_no_text:" + method})
                continue
            rec["extraction"] = method
            rec["locator_scheme"] = "page.paragraph"
            rec["source_id"] = make_id("S", rel, rec["file_sha256"])
            pages = text.split("\f")
            for pi, page_text in enumerate(pages, start=1):
                paras = _paragraphs_of_text(page_text)
                for qi, ptxt in enumerate(paras, start=1):
                    locator = rel + "#p%d.par%d" % (pi, qi)
                    corpus.append({
                        "span_id": make_id("SP", rec["source_id"], locator),
                        "source_id": rec["source_id"], "source_file": rel,
                        "locator": locator, "page": pi, "para": qi,
                        "text": ptxt, "sha256": sha256_hex(ptxt),
                    })
        else:
            rec["type"] = "text"
            t, enc = read_text(full)
            if t is None:
                rec["extraction"] = "failed:" + (enc or "read_error")
                rec["source_id"] = make_id("S", rel, rec["file_sha256"])
                sources.append(rec)
                continue
            rec["extraction"] = "native_text:" + enc
            rec["locator_scheme"] = "paragraph"
            rec["source_id"] = make_id("S", rel, rec["file_sha256"])
            for qi, ptxt in enumerate(_paragraphs_of_text(t), start=1):
                locator = rel + "#par%d" % qi
                corpus.append({
                    "span_id": make_id("SP", rec["source_id"], locator),
                    "source_id": rec["source_id"], "source_file": rel,
                    "locator": locator, "page": None, "para": qi,
                    "text": ptxt, "sha256": sha256_hex(ptxt),
                })
        sources.append(rec)

    with open(spans_file, "w", encoding="utf-8") as f:
        for sp in corpus:
            f.write(json.dumps(sp, ensure_ascii=False) + "\n")
    write_json(sources_file, sources)
    write_json(index_file, {
        "root": root,
        "span_count": len(corpus),
        "source_count": len(sources),
        "materials": manifest["materials"],
        "warnings": manifest["warnings"],
    })
    return corpus, sources, manifest


def load_corpus(work_dir):
    path = os.path.join(work_dir, "evidence_corpus.jsonl")
    spans = []
    if not os.path.isfile(path):
        return spans
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                spans.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return spans


def load_index_sources(work_dir):
    path = os.path.join(work_dir, "sources.json")
    if not os.path.isfile(path):
        return []
    obj, _ = read_json(path)
    if not isinstance(obj, list):
        return []
    return obj


def locate_quote(span_text, quote):
    # 定位逐字引文，支持省略号多片段；返回 (start, end, n_frags) 或 None。
    t = norm_ws(span_text)
    q = norm_ws(quote)
    if not q:
        return None
    if "…" in q or "..." in q:
        frags = [x for x in re.split(r"…|\.\.\.", q) if x.strip()]
        if not frags:
            return None
        pos = 0
        start = end = None
        for frag in frags:
            idx = t.find(norm_ws(frag), pos)
            if idx < 0:
                return None
            if start is None:
                start = idx
            end = idx + len(norm_ws(frag))
            pos = end
        return (start, end, len(frags))
    idx = t.find(q)
    if idx < 0:
        return None
    return (idx, idx + len(q), 1)


# validate

def _load_contract(work_dir, case):
    cpath = os.path.join(work_dir, "contract.json")
    if os.path.isfile(cpath):
        obj, err = read_json(cpath)
        if obj is not None and isinstance(obj, dict):
            return obj
    return normalize_contract(find_output_contract(case))


def _process_evidence(ev, spans, report, tag):
    """核验并回填一条证据记录，返回 (evidence_id, hard_error)；quote 未命中为警告。"""
    if not isinstance(ev, dict):
        report["errors"].append(tag + "_not_object")
        return None, True
    quote = ev.get("quote")
    if not isinstance(quote, str) or not quote.strip():
        report["errors"].append(tag + "_missing_quote")
        return None, True
    qnorm = norm_ws(quote)
    src_id = ev.get("source_id")
    matched = None
    candidates = [s for s in spans if src_id and s.get("source_id") == src_id] or spans
    for s in candidates:
        hit = locate_quote(s.get("text", ""), quote)
        if hit:
            matched = (s, hit)
            break
    if matched is None:
        report["warnings"].append(tag + "_quote_not_found")
        ev.setdefault("locator", None)
        ev.setdefault("char_offsets", [])
    else:
        s, (start, end, nfrag) = matched
        if not src_id:
            src_id = s["source_id"]
            ev["source_id"] = src_id
        ev["locator"] = s["locator"]
        ev["char_offsets"] = [start, end]
        if nfrag > 1:
            report["warnings"].append(tag + "_multi_fragment")
        if len(qnorm) > 400:
            report["warnings"].append(tag + "_over_broad")
    eid = make_id("E", src_id or "?", qnorm)
    ev["evidence_id"] = eid
    ev["quote_sha256"] = sha256_hex(qnorm)
    return eid, False


def validate_result(result, case, work_dir, do_fix):
    report = {"errors": [], "warnings": [], "fixes": []}
    hard = False

    if not isinstance(result, dict):
        report["errors"].append("result_is_not_object")
        return report, True

    cid = result.get("case_id")
    if not isinstance(cid, str) or not cid.strip():
        report["errors"].append("missing_case_id")
        hard = True
    elif cid == "unknown":
        report["warnings"].append("case_id_unknown")

    st = result.get("status")
    if st not in STATUS_ENUM:
        report["errors"].append("invalid_status:" + str(st))
        hard = True

    contract = _load_contract(work_dir, case)
    for k in contract:
        if k in RESERVED_KEYS:
            continue
        if k not in result:
            report["errors"].append("missing_contract_field:" + k)
            hard = True
            if do_fix:
                result[k] = schema_default(contract[k])
                report["fixes"].append("added_contract_field:" + k)

    spans = load_corpus(work_dir)
    assertions = result.get("assertions")
    if not isinstance(assertions, list):
        report["errors"].append("assertions_not_list")
        hard = True
        assertions = []

    # 阶段 1：断言规范化、分配确定性 ID、去重
    deduped = []
    seen_aids = set()
    for ai, a in enumerate(assertions):
        if not isinstance(a, dict):
            report["errors"].append("assertion[%d]_not_object" % ai)
            hard = True
            continue
        text = a.get("text")
        if not isinstance(text, str) or not text.strip():
            report["errors"].append("assertion[%d]_missing_text" % ai)
            hard = True
            continue
        rel = a.get("relation_type")
        if rel and rel not in RELATION_VOCAB:
            report["warnings"].append("assertion[%d]_unknown_relation_type:%s" % (ai, rel))
        sup = a.get("support_level")
        if sup and sup not in SUPPORT_VOCAB:
            report["warnings"].append("assertion[%d]_unknown_support_level:%s" % (ai, sup))
        conf = a.get("confidence")
        if conf is not None and (not isinstance(conf, (int, float)) or not (0 <= conf <= 1)):
            report["warnings"].append("assertion[%d]_confidence_out_of_range" % ai)
        want_aid = make_id(
            "A", norm_ws(text),
            a.get("subject") or "", rel or "",
            a.get("object") or "", "|".join(a.get("scope") or []))
        if do_fix and not a.get("assertion_id"):
            a["assertion_id"] = want_aid
            report["fixes"].append("assertion_id_backfilled:%d" % ai)
        aid = a.get("assertion_id") or want_aid
        if aid in seen_aids:
            report["warnings"].append("duplicate_assertion_dropped:%s" % aid)
            if do_fix:
                continue
        seen_aids.add(aid)
        deduped.append(a)
    if do_fix:
        result["assertions"] = deduped

    # 阶段 2：处理内联 evidence + 顶层 evidence_map，按 quote 去重
    evidence_by_id = {}
    assertion_eids = [[] for _ in deduped]
    for di, a in enumerate(deduped):
        inline = a.get("evidence")
        if isinstance(inline, list):
            for ei, ev in enumerate(inline):
                eid, hard_ev = _process_evidence(
                    ev, spans, report, "assertion[%d].evidence[%d]" % (di, ei))
                hard = hard or hard_ev
                if eid is None:
                    continue
                if eid not in evidence_by_id:
                    evidence_by_id[eid] = ev
                    ev["assertion_ids"] = []
                assertion_eids[di].append(eid)

    evmap = result.get("evidence_map")
    if not isinstance(evmap, list):
        report["warnings"].append("evidence_map_not_list")
        evmap = []
    top_aid_set = {a.get("assertion_id") for a in deduped if isinstance(a, dict)}
    for ei, ev in enumerate(evmap):
        eid, hard_ev = _process_evidence(ev, spans, report, "evidence_map[%d]" % ei)
        hard = hard or hard_ev
        if eid is None:
            continue
        if eid not in evidence_by_id:
            evidence_by_id[eid] = ev
            ev["assertion_ids"] = []
        rec = evidence_by_id[eid]
        given = ev.get("assertion_ids")
        if isinstance(given, list):
            for aid in given:
                if isinstance(aid, str) and aid in top_aid_set \
                        and aid not in rec.get("assertion_ids", []):
                    rec.setdefault("assertion_ids", []).append(aid)

    # 阶段 3：回填 evidence_ids/source_ids，建立证据反向引用
    for di, a in enumerate(deduped):
        explicit = [e for e in (a.get("evidence_ids") or []) if isinstance(e, str)]
        merged = []
        for e in explicit + assertion_eids[di]:
            if e not in merged:
                merged.append(e)
        valid_eids = [e for e in merged if e in evidence_by_id]
        if not valid_eids:
            report["warnings"].append("assertion[%d]_no_evidence" % di)
        aid = a.get("assertion_id")
        for e in valid_eids:
            rec = evidence_by_id[e]
            if aid and aid not in rec.get("assertion_ids", []):
                rec.setdefault("assertion_ids", []).append(aid)
        if do_fix:
            a["evidence_ids"] = valid_eids
            if a.get("source_ids") is None:
                srcs = []
                for e in valid_eids:
                    sid = evidence_by_id[e].get("source_id")
                    if sid and sid not in srcs:
                        srcs.append(sid)
                a["source_ids"] = srcs
        for e in explicit:
            if e not in evidence_by_id:
                report["warnings"].append("assertion[%d]_dangling_evidence:%s" % (di, e))

    # 阶段 4：写回 evidence_map
    if do_fix:
        final_evmap = [evidence_by_id[e] for e in sorted(evidence_by_id)]
        result["evidence_map"] = final_evmap
        report["fixes"].append("evidence_map_normalized:%d_records" % len(final_evmap))

    # 阶段 5：sources 完整性 + 回填 source_id/file_sha256
    sources = result.get("sources")
    if not isinstance(sources, list):
        report["errors"].append("sources_not_list")
        hard = True
    else:
        idx_by_file = {s.get("file"): s for s in load_index_sources(work_dir)
                       if isinstance(s, dict)}
        for si, s in enumerate(sources):
            if not isinstance(s, dict):
                report["errors"].append("source[%d]_not_object" % si)
                hard = True
                continue
            if s.get("source_id"):
                continue
            idx = idx_by_file.get(s.get("file"))
            if idx:
                if do_fix:
                    s["source_id"] = idx.get("source_id")
                    s["file_sha256"] = idx.get("file_sha256")
                    report["fixes"].append("source_backfilled:%d" % si)
                else:
                    report["warnings"].append("source[%d]_missing_source_id" % si)
            else:
                report["warnings"].append("source[%d]_missing_source_id" % si)

    return report, hard


def do_validate(args):
    obj, err = read_json(args.output_result)
    if obj is None:
        print("FATAL: cannot read result.json: %s" % err)
        return 2
    case = load_case(args)
    report, hard = validate_result(obj, case, args.work, args.fix)
    if args.fix:
        report["ts"] = utcnow()
        write_json(os.path.join(args.work, "validation_report.json"), report)
        obj["change_log"] = obj.get("change_log") or []
        if isinstance(obj["change_log"], list):
            obj["change_log"].append({
                "ts": utcnow(), "step": "validate", "action": "cross_check",
                "note": "errors=%d warnings=%d fixes=%d" % (
                    len(report["errors"]), len(report["warnings"]), len(report["fixes"])),
            })
        write_json(args.output_result, obj)
    else:
        write_json(os.path.join(args.work, "validation_report.json"), report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if hard else 0


def load_case(args):
    for cand in ("case.json",):
        p = os.path.join(args.input, cand)
        if os.path.isfile(p):
            obj, _ = read_json(p)
            if obj is not None:
                return obj
    return {}


# commands

def cmd_discover(args):
    manifest = scan_input(args.input)
    write_json(os.path.join(args.work, "input_manifest.json"), manifest)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


def cmd_skeleton(args):
    case = load_case(args)
    contract = normalize_contract(find_output_contract(case))
    cid = find_case_id(case)
    os.makedirs(args.work, exist_ok=True)
    write_json(os.path.join(args.work, "contract.json"), contract)
    result = build_skeleton(cid, contract)
    if not contract:
        result["degradations"].append({
            "reason": "output_contract_missing",
            "note": "回退到标准断言结构 assertions/evidence_map/answer_summary"})
    if cid is None:
        result["errors"].append({"reason": "case_id_missing", "note": "case.json 未提供可解析的 case_id"})
    try:
        write_json(args.output_result, result)
    except OSError as e:
        minimal = {"case_id": cid or "unknown", "status": "input_error",
                   "errors": [{"reason": "write_failed", "note": str(e)}]}
        try:
            write_json(args.output_result, minimal)
        except OSError:
            pass
        print(json.dumps(minimal, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_index(args):
    corpus, sources, manifest = build_corpus(args.input, args.work)
    print(json.dumps({
        "span_count": len(corpus), "source_count": len(sources),
        "materials": manifest["materials"], "warnings": manifest["warnings"],
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_lookup(args):
    spans = load_corpus(args.work)
    q = args.query
    matches = []
    for s in spans:
        hit = locate_quote(s.get("text", ""), q)
        if hit:
            start, end, nfrag = hit
            matches.append({
                "span_id": s["span_id"], "locator": s["locator"],
                "source_file": s["source_file"], "source_id": s["source_id"],
                "char_offsets": [start, end], "fragments": nfrag,
                "excerpt": s["text"][max(0, start - 30):min(len(s["text"]), end + 30)],
            })
    if args.top and len(matches) > args.top:
        matches = matches[:args.top]
    print(json.dumps(matches, ensure_ascii=False, indent=2))
    return 0


def add_common(sp):
    # SUPPRESS 默认值，使参数在子命令前后两种顺序都可用。
    sp.add_argument("--input", default=argparse.SUPPRESS, help="输入目录（默认 /input）")
    sp.add_argument("--output", default=argparse.SUPPRESS, help="输出目录（默认 /app/output）")
    sp.add_argument("--work", default=argparse.SUPPRESS, help="工作目录（默认 /app/work）")


def main(argv=None):
    p = argparse.ArgumentParser(prog="main.py",
                                description="Nanopublication 证据链运行时脚手架")
    p.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    p.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    p.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    sub = p.add_subparsers(dest="cmd")

    sp = sub.add_parser("discover", help="扫描输入目录写 manifest")
    add_common(sp)
    sp.set_defaults(func=cmd_discover)

    sp = sub.add_parser("skeleton", help="落盘 partial result.json 骨架")
    add_common(sp)
    sp.set_defaults(func=cmd_skeleton)

    sp = sub.add_parser("index", help="构建证据语料（locator+哈希）")
    add_common(sp)
    sp.set_defaults(func=cmd_index)

    sp = sub.add_parser("lookup", help="逐字引文反查 locator/偏移")
    add_common(sp)
    sp.add_argument("--query", required=True, help="要定位的逐字引文")
    sp.add_argument("--top", type=int, default=10, help="最多返回条数")
    sp.set_defaults(func=cmd_lookup)

    sp = sub.add_parser("validate", help="核验 result.json")
    add_common(sp)
    sp.add_argument("--fix", action="store_true", help="回填确定性 ID/哈希/偏移")
    sp.add_argument("--output-result", default=None,
                    help="result.json 路径（默认 <output>/result.json）")
    sp.set_defaults(func=do_validate)

    args = p.parse_args(argv)
    if args.cmd is None:
        p.print_help()
        return 0
    if getattr(args, "output_result", None) is None:
        args.output_result = os.path.join(args.output, "result.json")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
