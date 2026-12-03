#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Nanopublication Skill 核心实现（仅依赖 Python 标准库）。

把"重活"从 main.py 拆出来，使 main.py 保持精简。职责：
  discover —— 扫描 /input，发现 case.json、task.md 与全部材料，写 input_manifest.json
  skeleton —— 读取 output_contract，先落盘一版合法 result.json（status=partial）
  index    —— 把材料切成带稳定 locator 的证据语料，写 evidence_corpus.jsonl
  validate —— 校验 result.json 的结构完整性、契约回填与证据定位可追溯性
  merge    —— 把分批产出的部分结果安全合入 result.json（按 id 合并/去重）
  selftest —— 用合成输入自检降级路径，验证全链路与异常处理

所有函数对坏输入都返回可解释的结果而不是抛异常；写盘失败降级为最小合法产物。
"""
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

MAX_FILE = 2 * 1024 * 1024  # 单材料文件 2MB 上限，超限跳过并记录
TEXT_EXTS = {
    ".txt", ".md", ".csv", ".tsv", ".json", ".tex", ".xml",
    ".html", ".htm", ".yaml", ".yml", ".rst", ".bib", ".jsonl",
}
PDF_EXT = ".pdf"

# 契约缺省回退：题目要求的 Nanopublication 标准结构
CANONICAL_CONTRACT = {
    "assertions": {"type": "array", "description": "原子断言列表，每条含断言主体/关系/对象、证据、来源"},
    "evidence_map": {"type": "array", "description": "断言到证据的映射（如证据未并入 assertions）"},
    "answer_summary": {"type": "string", "description": "人类可读的结论摘要"},
}

# 这些键由本 Skill 统一管理，不参与契约回填
RESERVED_KEYS = {
    "case_id", "status", "sources", "uncertainty", "limitations",
    "change_log", "errors", "degradations", "pending_human", "runtime",
}

STATUSES = {"ok", "partial", "insufficient_evidence", "input_error"}

SUPPORT_LEVELS = {
    "supported", "partially_supported", "unsupported",
    "not_reported", "conflicting",
}

RELATION_TYPES = {
    "affirms", "quantifies", "compares", "causally_relates",
    "identifies", "associates", "predicts", "reports", "locates",
}

EVIDENCE_TYPES = {"direct", "indirect", "contextual", "none"}

LOCATOR_RE = re.compile(r"^(.+?)#(p\d+\.par\d+|par\d+|L\d+)$")


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# 容错读取
# ---------------------------------------------------------------------------
def read_text(path, max_bytes=MAX_FILE):
    """UTF-8-sig 容错读取；超限/失败返回 (None, reason)。"""
    try:
        if os.path.getsize(path) > max_bytes:
            return None, "size_exceeded"
    except OSError:
        return None, "stat_failed"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), enc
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
    except json.JSONDecodeError as exc:
        return None, "bad_json:" + str(exc)


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)


def write_json(path, obj):
    """原子写 JSON：先写临时文件再替换，避免中途损坏。失败时降级为最小对象。"""
    ensure_dir(os.path.dirname(path))
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True, None
    except OSError as exc:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return False, "write_failed:" + str(exc)


def write_jsonl(path, rows):
    """逐行追加写 JSONL（语料按稳定顺序生成，保证确定性）。"""
    ensure_dir(os.path.dirname(path))
    try:
        with open(path, "w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        return True, None
    except OSError as exc:
        return False, "write_failed:" + str(exc)


# ---------------------------------------------------------------------------
# 契约解析
# ---------------------------------------------------------------------------
def deep_find(obj, keys):
    """递归查找 dict/list 中首个匹配键（大小写不敏感），返回 (值, 实际键名)。"""
    if isinstance(obj, dict):
        for key, val in obj.items():
            if key.lower() in keys:
                return val, key
        for val in obj.values():
            found = deep_find(val, keys)
            if found[0] is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = deep_find(item, keys)
            if found[0] is not None:
                return found
    return None, None


def find_case_id(case):
    """从 case.json 中稳健地定位 case_id。"""
    if isinstance(case, dict):
        for key in ("case_id", "caseId", "caseid"):
            val = case.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        for key, val in case.items():
            if key.lower() == "case" and isinstance(val, dict):
                cid = find_case_id(val)
                if cid:
                    return cid
        val = case.get("id")
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def find_output_contract(case):
    raw, _ = deep_find(case, {"output_contract", "outputcontract"})
    return raw


def normalize_contract(raw):
    """把任意形态的契约规范化为 {field: {type: str}}。"""
    fields = {}
    if isinstance(raw, dict):
        for key, val in raw.items():
            if isinstance(val, dict):
                fields[key] = val
            elif isinstance(val, str):
                fields[key] = {"type": val}
            else:
                fields[key] = {"type": "string"}
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                fields[item] = {"type": "string"}
            elif isinstance(item, dict):
                name = item.get("name") or item.get("field") or item.get("key")
                if name:
                    fields[name] = item
    return fields


def default_for(spec):
    spec = spec or {}
    t = str(spec.get("type", "")).lower()
    if t in ("array", "list") or "items" in spec:
        return []
    if t in ("object", "dict", "map"):
        return {}
    return None


# ---------------------------------------------------------------------------
# discover
# ---------------------------------------------------------------------------
def scan_input(root):
    manifest = {
        "root": root,
        "case_files": [],
        "task_files": [],
        "materials": [],
        "warnings": [],
    }
    if not os.path.isdir(root):
        manifest["warnings"].append({"reason": "input_dir_missing", "path": root})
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
                    manifest["warnings"].append({"file": rel, "reason": "size_exceeded"})
                    continue
            except OSError:
                manifest["warnings"].append({"file": rel, "reason": "stat_failed"})
                continue
            if low.endswith(PDF_EXT) or os.path.splitext(low)[1] in TEXT_EXTS:
                manifest["materials"].append(rel)
    return manifest


def discover(input_dir, work_dir):
    manifest = scan_input(input_dir)
    ok, err = write_json(os.path.join(work_dir, "input_manifest.json"), manifest)
    if not ok:
        print("[discover] 警告：清单写盘失败：%s" % err, file=sys.stderr)
        return 1
    print("[discover] case=%d task=%d materials=%d warnings=%d" % (
        len(manifest["case_files"]), len(manifest["task_files"]),
        len(manifest["materials"]), len(manifest["warnings"])))
    for w in manifest["warnings"]:
        print("[discover] warning: %s" % json.dumps(w, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------------------
# skeleton
# ---------------------------------------------------------------------------
def build_skeleton(case_id, contract):
    result = {"case_id": case_id or "", "status": "partial"}
    for key, spec in contract.items():
        if key in RESERVED_KEYS:
            continue
        result[key] = default_for(spec)
    # 契约没有 assertions 类字段时，回退到标准 Nanopublication 结构
    if not any(k.lower().startswith("assert") or k.lower().startswith("claim")
               for k in contract):
        for key, spec in CANONICAL_CONTRACT.items():
            result[key] = default_for(spec)
    result["sources"] = []
    result["uncertainty"] = []
    result["limitations"] = []
    result["errors"] = []
    result["degradations"] = []
    result["pending_human"] = []
    result["change_log"] = [{
        "ts": utcnow(),
        "step": "skeleton",
        "action": "partial_skeleton_written",
        "note": "先落盘的合法骨架；分析完成后回填并改 status",
    }]
    result["runtime"] = {"python": sys.version.split()[0]}
    return result


def skeleton(input_dir, output_dir):
    manifest = scan_input(input_dir)
    case_path = os.path.join(input_dir, manifest["case_files"][0]) \
        if manifest["case_files"] else None

    result = None
    degradations = []
    errors = []

    if case_path is None or not os.path.isfile(case_path):
        result = build_skeleton("", {})
        result["status"] = "insufficient_evidence"
        errors.append("case_json_missing")
        degradations.append({"reason": "case_json_missing", "note": "未找到 /input/case.json"})
    else:
        case, err = read_json(case_path)
        if case is None:
            result = build_skeleton("", {})
            result["status"] = "input_error"
            errors.append(err)
            degradations.append({"reason": err, "note": "case.json 无法解析"})
        else:
            cid = find_case_id(case)
            contract = normalize_contract(find_output_contract(case))
            result = build_skeleton(cid, contract)
            result["change_log"].append({
                "ts": utcnow(), "step": "skeleton", "action": "contract_backfilled",
                "note": "output_contract 共 %d 个字段，未知字段原样保留" % len(contract),
            })
            if not contract:
                degradations.append({
                    "reason": "output_contract_missing",
                    "note": "未发现 output_contract，已回退标准结构 assertions/evidence_map/answer_summary",
                })

    result["errors"] = errors
    result["degradations"] = degradations
    ok, werr = write_json(os.path.join(output_dir, "result.json"), result)
    if not ok:
        minimal = {"case_id": "", "status": "input_error", "errors": [werr]}
        write_json(os.path.join(output_dir, "result.json"), minimal)
        print("[skeleton] 写盘失败，已写最小合法产物：%s" % werr, file=sys.stderr)
        return 1
    print("[skeleton] result.json 已落盘 status=%s case_id=%r" %
          (result["status"], result["case_id"]))
    return 0


# ---------------------------------------------------------------------------
# index：PDF/文本 -> 稳定 locator 的证据语料
# ---------------------------------------------------------------------------
def _split_paragraphs(text):
    """按空行切段并裁剪；段落连续编号，保证确定性。"""
    blocks = re.split(r"\n\s*\n", text)
    paras = []
    for block in blocks:
        cleaned = block.strip()
        if not cleaned:
            continue
        paras.append(cleaned)
    return paras


def _pdftotext(path):
    """尝试用 pdftotext 抽取文本，返回 (text, reason)。"""
    for args in (["pdftotext", "-layout", path, "-"],
                 ["pdftotext", path, "-"]):
        try:
            proc = subprocess.run(args, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=120)
        except FileNotFoundError:
            return None, "pdftotext_not_available"
        except subprocess.TimeoutExpired:
            return None, "pdftotext_timeout"
        except OSError as exc:
            return None, "pdftotext_failed:" + str(exc)
        if proc.returncode == 0 and proc.stdout and proc.stdout.strip():
            return proc.stdout, None
    return None, "no_text_layer"


def _index_text_material(path, rel, source_id, corpus, warnings):
    text, reason = read_text(path)
    if text is None:
        warnings.append({"file": rel, "reason": reason})
        return
    for idx, para in enumerate(_split_paragraphs(text), start=1):
        corpus.append({
            "source_id": source_id, "file": rel, "kind": "text",
            "locator": "%s#par%d" % (rel, idx),
            "text": para,
        })


def _index_pdf_material(path, rel, source_id, corpus, warnings, degradations):
    text, reason = _pdftotext(path)
    if text is None:
        degradations.append({"file": rel, "reason": reason,
                             "note": "无文本层或抽取失败，正文未进入语料；请改用平台 PDF/OCR 工具并按页定位"})
        corpus.append({
            "source_id": source_id, "file": rel, "kind": "pdf",
            "locator": None, "text": "", "extraction_failed": reason,
        })
        warnings.append({"file": rel, "reason": reason})
        return
    pages = text.split("\f")
    for pno, page in enumerate(pages, start=1):
        paras = _split_paragraphs(page)
        if not paras:
            continue
        for idx, para in enumerate(paras, start=1):
            corpus.append({
                "source_id": source_id, "file": rel, "kind": "pdf",
                "page": pno, "para": idx,
                "locator": "%s#p%d.par%d" % (rel, pno, idx),
                "text": para,
            })


def index(input_dir, work_dir):
    manifest = scan_input(input_dir)
    corpus = []
    warnings = []
    degradations = []
    src_counter = 1
    for rel in manifest["materials"]:
        full = os.path.join(input_dir, rel)
        if not os.path.isfile(full):
            warnings.append({"file": rel, "reason": "missing"})
            continue
        source_id = "src%03d" % src_counter
        src_counter += 1
        low = rel.lower()
        if low.endswith(PDF_EXT):
            _index_pdf_material(full, rel, source_id, corpus, warnings, degradations)
        else:
            _index_text_material(full, rel, source_id, corpus, warnings)
    ok, err = write_jsonl(os.path.join(work_dir, "evidence_corpus.jsonl"), corpus)
    if not ok:
        print("[index] 语料写盘失败：%s" % err, file=sys.stderr)
        return 1
    summary = {
        "paragraph_count": len([c for c in corpus if c.get("locator")]),
        "material_count": len(manifest["materials"]),
        "degradations": degradations,
        "warnings": warnings,
    }
    write_json(os.path.join(work_dir, "evidence_index.json"), summary)
    print("[index] 语料段落=%d 材料=%d 降级=%d" % (
        summary["paragraph_count"], summary["material_count"], len(degradations)))
    for d in degradations:
        print("[index] degradation: %s" % json.dumps(d, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------------------
# merge：分批结果安全合入
# ---------------------------------------------------------------------------
def _item_id(item, field):
    for key in ("id", "assertion_id", "source_id", "uncertainty_id",
                "limitation_id"):
        if isinstance(item, dict) and isinstance(item.get(key), str) and item[key]:
            return key, item[key]
    return None, None


# merge 时由脚本统一管理、不允许外部覆盖的键
MERGE_SKIP = {"case_id", "status", "change_log", "errors",
              "degradations", "runtime"}


def merge_into(current, partial):
    """把 partial 的顶层键合入 current。列表按 id 合并/去重，其余覆盖。

    允许合入：assertions、sources、uncertainty、limitations、pending_human、
    契约字段与 answer_summary/evidence_map；case_id/status/change_log 等由脚本管理。
    """
    if not isinstance(partial, dict):
        return current
    for key, val in partial.items():
        if key in MERGE_SKIP:
            continue
        if key == "assertions" and isinstance(val, list) and \
                isinstance(current.get(key), list):
            merged = {a.get("assertion_id"): a for a in current[key]
                      if isinstance(a, dict) and a.get("assertion_id")}
            for item in val:
                if isinstance(item, dict) and item.get("assertion_id"):
                    merged[item["assertion_id"]] = item
            current[key] = [merged[k] for k in sorted(merged)]
        elif isinstance(val, list) and isinstance(current.get(key), list):
            # 有 id 的列表项按 id 去重合并，否则整体覆盖
            if val and all(isinstance(i, dict) and _item_id(i, key)[0] for i in val):
                merged = {}
                for i in current[key]:
                    _, iid = _item_id(i, key)
                    if iid:
                        merged[iid] = i
                for i in val:
                    _, iid = _item_id(i, key)
                    merged[iid] = i
                current[key] = list(merged.values())
            else:
                current[key] = val
        else:
            current[key] = val
    return current


def merge(partial_path, output_dir):
    result, err = read_json(os.path.join(output_dir, "result.json"))
    if result is None:
        print("[merge] result.json 不存在或不可解析：%s" % err, file=sys.stderr)
        return 1
    partial, err = read_json(partial_path)
    if partial is None:
        print("[merge] partial 不可解析：%s" % err, file=sys.stderr)
        return 1
    before = sum(len(result.get(k, [])) if isinstance(result.get(k), list) else 0
                 for k in ("assertions", "sources", "uncertainty"))
    result = merge_into(result, partial)
    result["change_log"].append({
        "ts": utcnow(), "step": "merge", "action": "partial_merged",
        "note": "合入 %s" % os.path.basename(partial_path),
    })
    ok, werr = write_json(os.path.join(output_dir, "result.json"), result)
    if not ok:
        print("[merge] 写盘失败：%s" % werr, file=sys.stderr)
        return 1
    after = sum(len(result.get(k, [])) if isinstance(result.get(k), list) else 0
                for k in ("assertions", "sources", "uncertainty"))
    print("[merge] 已合入，列表条目 %d -> %d" % (before, after))
    return 0


# ---------------------------------------------------------------------------
# validate：结构完整性 + 契约回填 + 证据可追溯
# ---------------------------------------------------------------------------
def find_assertions_list(result):
    """定位断言列表：优先顶层 assertions，其次契约里明显是断言数组的字段。"""
    for key in ("assertions", "claims"):
        val = result.get(key)
        if isinstance(val, list):
            return val, key
    for key, val in result.items():
        if key in RESERVED_KEYS or not isinstance(val, list):
            continue
        if ("assert" in key.lower() or "claim" in key.lower()) and val:
            if all(isinstance(i, dict) for i in val):
                return val, key
    return [], None


def _assertion_issues(assertion, idx, locator_set):
    issues = []
    if not isinstance(assertion, dict):
        return ["assertion[%d] 非对象" % idx]
    if not (assertion.get("assertion_id") or assertion.get("id")):
        issues.append("assertion[%d] 缺 assertion_id" % idx)
    if not isinstance(assertion.get("text"), str) or not assertion["text"].strip():
        issues.append("assertion[%d] 缺 text" % idx)
    for f in ("relation", "relation_type"):
        if assertion.get(f) and assertion.get(f) not in RELATION_TYPES:
            issues.append("assertion[%d] 关系类型不在受控词表：%s"
                          % (idx, assertion.get(f)))
    ev = assertion.get("evidence")
    if not isinstance(ev, dict):
        issues.append("assertion[%d] 缺 evidence 对象" % idx)
    else:
        if not isinstance(ev.get("quote"), str) or not ev["quote"].strip():
            issues.append("assertion[%d] evidence 缺逐字 quote" % idx)
        loc = ev.get("locator")
        if not isinstance(loc, str) or not LOCATOR_RE.match(loc):
            issues.append("assertion[%d] evidence.locator 缺失或格式不符：%r" % (idx, loc))
        elif locator_set and loc not in locator_set:
            issues.append("assertion[%d] evidence.locator 不在语料中（可能为图表/页级定位）：%s"
                          % (idx, loc))
    sl = assertion.get("support_level")
    if sl and sl not in SUPPORT_LEVELS:
        issues.append("assertion[%d] support_level 不在受控词表：%s" % (idx, sl))
    if not assertion.get("source"):
        issues.append("assertion[%d] 缺 source（应指向 sources 里的 source_id）" % idx)
    return issues


def validate(input_dir, output_dir, work_dir):
    result_path = os.path.join(output_dir, "result.json")
    result, err = read_json(result_path)
    if result is None:
        print("[validate] 硬错误：result.json 不可读：%s" % err)
        return 1
    if not isinstance(result, dict):
        print("[validate] 硬错误：result.json 顶层不是对象")
        return 1

    issues = []
    locator_set = set()
    corpus_path = os.path.join(work_dir, "evidence_corpus.jsonl")
    if os.path.isfile(corpus_path):
        try:
            with open(corpus_path, "r", encoding="utf-8") as fh:
                for line in fh:
                    row = json.loads(line)
                    if row.get("locator"):
                        locator_set.add(row["locator"])
        except (OSError, json.JSONDecodeError):
            pass

    if not isinstance(result.get("case_id"), str) or not result["case_id"].strip():
        issues.append("缺 case_id")
    if result.get("status") not in STATUSES:
        issues.append("status 不在 {ok|partial|insufficient_evidence|input_error}")
    for key in ("sources", "uncertainty", "change_log", "errors",
                "degradations", "pending_human"):
        if key not in result:
            issues.append("缺保留字段 %s" % key)

    # 契约回填检查
    manifest = scan_input(input_dir)
    contract = {}
    if manifest["case_files"]:
        case, cerr = read_json(os.path.join(input_dir, manifest["case_files"][0]))
        if case is not None:
            contract = normalize_contract(find_output_contract(case))
    for key in contract:
        if key not in result:
            issues.append("output_contract 字段未回填：%s" % key)

    # 断言逐条检查
    assertions, _key = find_assertions_list(result)
    a_issues = []
    for i, a in enumerate(assertions):
        a_issues.extend(_assertion_issues(a, i, locator_set))
    issues.extend(a_issues)

    report = {
        "result": result_path,
        "assertion_count": len(assertions),
        "contract_field_count": len(contract),
        "locator_index_count": len(locator_set),
        "issues": issues,
        "summary": "hard_fail" if issues else "ok",
    }
    # 硬性门槛：case_id + status 必须达标，否则判失败
    hard = any("缺 case_id" == i or i.startswith("status ") for i in issues)
    write_json(os.path.join(output_dir, "validation_report.json"), report)
    print("[validate] 断言=%d 契约字段=%d 定位索引=%d 问题=%d" % (
        report["assertion_count"], report["contract_field_count"],
        report["locator_index_count"], len(issues)))
    for i in issues:
        print("[validate] issue: %s" % i)
    return 1 if hard else 0


# ---------------------------------------------------------------------------
# selftest：合成输入自检降级路径
# ---------------------------------------------------------------------------
def _write(path, text):
    ensure_dir(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def selftest(root):
    """在临时目录构造 6 个场景，断言全链路与降级路径。"""
    import tempfile
    import shutil

    tmp = tempfile.mkdtemp(prefix="nano_selftest_")
    checks = []

    def record(name, cond, detail=""):
        checks.append((name, bool(cond), detail))

    try:
        # 场景 1：空输入目录
        d1 = os.path.join(tmp, "empty")
        ensure_dir(d1)
        discover(d1, os.path.join(tmp, "w1"))
        skeleton(d1, os.path.join(tmp, "o1"))
        r1, _ = read_json(os.path.join(tmp, "o1", "result.json"))
        record("空目录 skeleton 落盘", r1 is not None and r1.get("status") == "insufficient_evidence",
               "status=%s" % (r1.get("status") if r1 else None))

        # 场景 2：坏 JSON case.json
        d2 = os.path.join(tmp, "badjson")
        ensure_dir(d2)
        _write(os.path.join(d2, "case.json"), "{not valid json")
        skeleton(d2, os.path.join(tmp, "o2"))
        r2, _ = read_json(os.path.join(tmp, "o2", "result.json"))
        record("坏 JSON 降级 input_error", r2 is not None and r2.get("status") == "input_error")

        # 场景 3：缺 output_contract 回退标准结构
        d3 = os.path.join(tmp, "nocontract")
        ensure_dir(d3)
        _write(os.path.join(d3, "case.json"),
               json.dumps({"case_id": "case-001", "task": "test"}))
        skeleton(d3, os.path.join(tmp, "o3"))
        r3, _ = read_json(os.path.join(tmp, "o3", "result.json"))
        record("缺契约回退标准结构",
               r3 is not None and "assertions" in r3 and "evidence_map" in r3
               and "answer_summary" in r3)

        # 场景 4：有契约，全部字段原样回填（含未知键）
        d4 = os.path.join(tmp, "contract")
        ensure_dir(d4)
        contract = {"conclusion": {"type": "string"}, "items": {"type": "array"},
                    "unknown_extra": {"type": "object"}}
        _write(os.path.join(d4, "case.json"),
               json.dumps({"case_id": "case-002", "output_contract": contract}))
        skeleton(d4, os.path.join(tmp, "o4"))
        r4, _ = read_json(os.path.join(tmp, "o4", "result.json"))
        ok4 = r4 is not None and r4["conclusion"] is None and r4["items"] == [] \
            and r4["unknown_extra"] == {}
        record("契约字段原样回填", ok4)

        # 场景 5：文本材料索引
        d5 = os.path.join(tmp, "text")
        ensure_dir(d5)
        _write(os.path.join(d5, "case.json"), json.dumps({"case_id": "c3"}))
        _write(os.path.join(d5, "note.txt"), "第一段。\n\n第二段。\n\n第三段。")
        discover(d5, os.path.join(tmp, "w5"))
        index(d5, os.path.join(tmp, "w5"))
        cpath = os.path.join(tmp, "w5", "evidence_corpus.jsonl")
        n = sum(1 for _ in open(cpath, encoding="utf-8")) if os.path.isfile(cpath) else 0
        record("文本材料切段索引", n == 3, "paragraphs=%d" % n)

        # 场景 6：无文本层 PDF 降级不崩溃
        d6 = os.path.join(tmp, "pdf")
        ensure_dir(d6)
        _write(os.path.join(d6, "case.json"), json.dumps({"case_id": "c4"}))
        _write(os.path.join(d6, "scan.pdf"), "%PDF-1.4\nfakepdfcontent")
        discover(d6, os.path.join(tmp, "w6"))
        index(d6, os.path.join(tmp, "w6"))
        idx, _ = read_json(os.path.join(tmp, "w6", "evidence_index.json"))
        record("无文本层 PDF 降级", idx is not None and len(idx.get("degradations", [])) >= 1)

        # 场景 7：validate 好骨架退出 0；缺 result 退出非 0
        code_ok = validate(d3, os.path.join(tmp, "o3"), os.path.join(tmp, "w3"))
        code_missing = validate(os.path.join(tmp, "nomissing"), os.path.join(tmp, "o_missing"),
                                os.path.join(tmp, "w_missing"))
        record("validate 好产物退出 0", code_ok == 0, "code=%d" % code_ok)
        record("validate 缺产物退出非 0", code_missing != 0, "code=%d" % code_missing)

        # 场景 8：merge 按 id 去重合并
        d8 = os.path.join(tmp, "merge")
        ensure_dir(d8)
        _write(os.path.join(d8, "case.json"), json.dumps({"case_id": "c5"}))
        skeleton(d8, os.path.join(tmp, "o8"))
        partial = {"assertions": [
            {"assertion_id": "a1", "text": "x"},
            {"assertion_id": "a1", "text": "x-updated"},
            {"assertion_id": "a2", "text": "y"},
        ],
            "sources": [{"source_id": "src001", "title": "T"}],
            "uncertainty": [{"uncertainty_id": "u1", "type": "not_reported"}]}
        p = os.path.join(tmp, "p8.json")
        _write(p, json.dumps(partial))
        merge(p, os.path.join(tmp, "o8"))
        r8, _ = read_json(os.path.join(tmp, "o8", "result.json"))
        ids = [a["assertion_id"] for a in r8.get("assertions", [])]
        ok8 = ids == ["a1", "a2"] and r8["assertions"][0]["text"] == "x-updated" \
            and r8["sources"][0]["source_id"] == "src001" \
            and r8["uncertainty"][0]["uncertainty_id"] == "u1"
        record("merge 按 id 去重并合入 sources/uncertainty", ok8)

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for _, ok, _ in checks if ok)
    print("[selftest] %d/%d 通过" % (passed, len(checks)))
    for name, ok, detail in checks:
        print("[selftest] %s %s %s" % ("PASS" if ok else "FAIL", name, detail))
    return 0 if passed == len(checks) else 1
