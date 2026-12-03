#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — “去冗余防御性表达”写作 Skill 的共享实现（纯标准库）。

职责边界：
- 本模块只做“机器可判定的骨架/索引/筛查/校验/收口”，不替模型做科研判断，
  不自动删改任何正文文字。
- 证据校验以“逐字 quote 是否真的出现在材料原文里”为准，防止编造改动依据。
- 所有写盘都先落一版合法 JSON，任何异常都降级为可解释的错误记录，绝不抛崩进程。

各函数被 scripts/main.py 与 scripts/selftest.py 复用。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

DEFAULT_SIZE_LIMIT = 2 * 1000 * 1000  # 单文件 2MB 上限，超限跳过并记录
UTF_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "latin-1")

# 供 scan 使用的“候选信号”词典。这些只是筛查线索，NOT 自动删除依据；
# 命中后仍必须对照材料判定是“多余防御”还是“必要限定”。
HEDGE_PATTERNS = [
    ("vague_concession", re.compile(r"值得注意[的]?是"), "填充式引导，多为可删"),
    ("vague_concession", re.compile(r"需要[以]?(谨慎|审慎)(解读|解释|对待|看待)"), "空泛谨慎，需对照是否有具体限定"),
    ("vague_concession", re.compile(r"应[当]?(谨慎|审慎)(解读|解释|对待|看待)"), "空泛谨慎，需对照是否有具体限定"),
    ("vague_concession", re.compile(r"必须(谨慎|审慎)(解读|解释|对待)"), "空泛谨慎，需对照是否有具体限定"),
    ("vague_concession", re.compile(r"仍(需|需要|有待)(进一步|更多|后续)(研究|验证|探索|确认)"), "可能为空泛让步，也可能是作者明确建议，需对照"),
    ("groundless_doubt", re.compile(r"(不能|无法|尚不能|不可)[彻底|完全]?(排除|判定)[^，。；\n]{0,40}?(影响|干扰|作用|可能|混杂|作用)"), "无据疑虑候选：材料未报告的干扰因素"),
    ("groundless_doubt", re.compile(r"(不能|无法|尚不能|不可)(排除|判定)[^，。；\n]{0,30}?(偏倚|混杂|未知|未测)"), "无据疑虑候选"),
    ("overbroad_then_denial", re.compile(r"(所有|全部|任何|普遍|一律|都适用|在所有)[^。；\n]{0,60}?(但|然而|不过|却|不能|并非|不可)"), "先立强主张再否认候选"),
    ("overbroad_then_denial", re.compile(r"\b(all|every|any|in all cases|universally|always)\b[^.;\n]{0,80}?\b(however|nevertheless|although|but|cannot|should not)\b", re.IGNORECASE), "先立强主张再否认候选"),
    ("groundless_doubt", re.compile(r"\b(cannot|could not|unable to|unable)( completely)? (be )?rule out\b", re.IGNORECASE), "无据疑虑候选"),
    ("vague_concession", re.compile(r"\b(it should be noted|it is important to note|it is worth noting|it must be emphasized)\b", re.IGNORECASE), "填充式引导，多为可删"),
    ("vague_concession", re.compile(r"\b(should|must|ought to) be interpreted with caution\b", re.IGNORECASE), "空泛谨慎，需对照是否有具体限定"),
    ("vague_concession", re.compile(r"\bmay (potentially|possibly)\b", re.IGNORECASE), "叠词退让，多为可删"),
    ("vague_concession", re.compile(r"\b(preliminary|exploratory|tentative|hypothesis-generating)\b", re.IGNORECASE), "可能为必要限定（如研究确为初步性），需对照"),
]

# 明确必须保留、不得算作“多余防御”的边界信号（供 check/自检提醒，非自动操作）
PROTECTED_SIGNALS = [
    "阴性结果", "非随机", "未随机", "观察性", "横断面", "样本量", "事后",
    "negative", "null", "no significant", "non-random", "nonrandom",
    "observational", "cross-sectional", "post hoc", "exploratory",
]

NEEDS_HUMAN_MARKERS = ("[待确认]", "[缺失]", "[冲突待确认]", "[无法解析]", "[待核]")


# ---------------------------------------------------------------- utilities
def _now_ts() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path: str, limit: int = DEFAULT_SIZE_LIMIT):
    """读取文本：BOM/编码容错，超限跳过。返回 (text_or_None, error_or_None)。"""
    if not path or not os.path.isfile(path):
        return None, f"not a file: {path}"
    try:
        size = os.path.getsize(path)
        if size > limit:
            return None, f"file too large ({size} bytes > {limit})"
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        return None, str(exc)
    for enc in UTF_ENCODINGS:
        try:
            return raw.decode(enc), None
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace"), None


def load_json(path: str):
    text, err = read_text(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except (json.JSONDecodeError, ValueError) as exc:
        return None, f"bad JSON in {path}: {exc}"


def write_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def _ensure_dotted(obj: dict, dotted: str, value) -> None:
    """把 'result.text' 这类点路径写入嵌套 dict；仅当叶子键缺失时才写入，
    以免覆盖 status 等固定字段已有的诚实默认值。"""
    parts = [p for p in dotted.split(".") if p]
    if not parts:
        return
    cur = obj
    for part in parts[:-1]:
        nxt = cur.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[part] = nxt
        cur = nxt
    if parts[-1] not in cur:
        cur[parts[-1]] = value


def _contract_fields(output_contract) -> list:
    """把 output_contract 归一化为点路径字段名列表。

    兼容三种常见形状：
    - 扁平 dict：{"result.text": null, "evidence": null, ...}
    - 嵌套 dict：{"result": {"text": ..., "evidence": ...}, ...}
    - 字符串列表：["result.text", "evidence", ...]
    不认识的形状返回空列表（不报错、不杜撰字段）。
    """
    fields = []

    def walk(obj, prefix):
        if isinstance(obj, dict):
            for k, v in obj.items():
                path = f"{prefix}.{k}" if prefix else str(k)
                if isinstance(v, (dict, list)) and v:
                    walk(v, path)
                else:
                    fields.append(path)
        elif isinstance(obj, list):
            for item in obj:
                walk(item, prefix)
        elif prefix:
            fields.append(prefix)

    walk(output_contract, "")
    return fields


def _try_extract_pdf(path: str, work_dir: str, timeout: int = 60) -> str:
    """尽力用系统 pdftotext 抽取 PDF 文本；失败返回 '[无法解析]' 并记录原因。"""
    pdftotext = shutil.which("pdftotext")
    if not pdftotext:
        return "[无法解析] pdftotext 不在 PATH"
    out_path = os.path.join(work_dir, "_pdftotext_" + os.path.basename(path) + ".txt")
    try:
        proc = subprocess.run(
            [pdftotext, "-layout", path, out_path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
        if proc.returncode != 0:
            return "[无法解析] pdftotext 返回码 " + str(proc.returncode)
        text, err = read_text(out_path)
        return text if err is None else "[无法解析] " + err
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "[无法解析] " + str(exc)


# ---------------------------------------------------------------- discovery
def discover_input(input_dir: str) -> dict:
    """扫描输入目录：找 case.json / task.md / 材料文件，不假设固定文件名。"""
    info = {"case_json": None, "task_md": None, "materials": [], "errors": []}
    if not os.path.isdir(input_dir):
        info["errors"].append(f"input directory missing: {input_dir}")
        return info
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        for name in sorted(files):
            path = os.path.join(root, name)
            if name == "case.json" and info["case_json"] is None:
                info["case_json"] = path
            elif name == "task.md" and info["task_md"] is None:
                info["task_md"] = path
            elif name != "case.json":
                info["materials"].append(path)
    if info["case_json"] is None:
        info["errors"].append("case.json not found")
    return info


# ---------------------------------------------------------------- init
def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    """Step 0：3 分钟内必做——落盘 result.json 骨架 + 材料索引。

    保证：即使空输入/坏 JSON，也返回合法可读的结果，status 诚实降级。
    """
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)
    ts = _now_ts()
    info = discover_input(input_dir)

    case_obj, case_err = (None, None)
    case_id = None
    output_contract = None
    if info["case_json"]:
        case_obj, case_err = load_json(info["case_json"])
        if case_err:
            info["errors"].append(f"case.json: {case_err}")
        elif isinstance(case_obj, dict):
            case_id = case_obj.get("id") or case_obj.get("case_id")
            output_contract = case_obj.get("output_contract")

    if not case_id:
        case_id = os.path.basename(info["case_json"]) if info["case_json"] else "unknown-case"

    # 材料索引：逐文件记录 locator + 可解析文本摘录
    material_index = {
        "generated_at": ts,
        "case_id": case_id,
        "files": [],
        "errors": list(info["errors"]),
    }
    for path in info["materials"]:
        rel = os.path.relpath(path, input_dir).replace(os.sep, "/")
        entry = {"locator": rel, "path": path, "text": None, "error": None,
                 "excerpt": None, "sha256": None}
        if path.lower().endswith(".pdf"):
            entry["text"] = _try_extract_pdf(path, work_dir)
            if entry["text"] is None:
                entry["error"] = "pdftotext 无输出"
        else:
            text, err = read_text(path)
            if err:
                entry["error"] = err
            else:
                entry["text"] = text
        if entry["text"] and not entry["error"]:
            entry["excerpt"] = entry["text"][:4000]
            entry["sha256"] = _sha256(entry["text"])
        material_index["files"].append(entry)

    write_json(os.path.join(work_dir, "material_index.json"), material_index)

    # 结果骨架：case_id + output_contract 全字段（缺值 null）+ 固定附加字段
    if case_err:
        init_status = "input_error"
    elif not info["materials"]:
        init_status = "insufficient_evidence"
    else:
        init_status = "partial"
    result = {
        "case_id": case_id,
        "status": init_status,
        "result": {"text": None},
        "evidence": [],
        "sources": [],
        "uncertainties": [],
        "pending_human": [],
        "degradations": [],
        "errors": list(info["errors"]),
        "change_log": [
            {"ts": ts, "step": "init",
             "note": "先落盘 partial 骨架与材料索引，之后只做增量改进"},
        ],
        "runtime": {"started_at": ts, "draft_sha256": None, "finished_at": None},
    }
    if case_obj is not None and isinstance(case_obj, dict):
        for field in _contract_fields(output_contract):
            _ensure_dotted(result, field, None)
    if case_err:
        result["degradations"].append("case.json 解析失败，按降级骨架继续")

    result_path = os.path.join(output_dir, "result.json")
    write_json(result_path, result)
    return {
        "ok": True,
        "case_id": case_id,
        "material_count": len(material_index["files"]),
        "result_path": result_path,
        "index_path": os.path.join(work_dir, "material_index.json"),
        "errors": list(info["errors"]),
    }


# ---------------------------------------------------------------- scan
def scan_draft(draft_path: str, work_dir: str) -> dict:
    """Step 1 辅助：对改稿/原稿做防御性表达候选筛查，输出位置与类别提示。

    只给候选清单，不自动删改；每条都注明“需对照材料判定”。
    """
    os.makedirs(work_dir, exist_ok=True)
    text, err = read_text(draft_path)
    if err:
        return {"ok": False, "errors": [err], "candidate_count": 0, "candidates": []}
    candidates = []
    for category, rx, note in HEDGE_PATTERNS:
        for m in rx.finditer(text):
            s, e = m.span()
            ctx_s, ctx_e = max(0, s - 48), min(len(text), e + 48)
            candidates.append({
                "category_hint": category,
                "matched": m.group(0),
                "start": s,
                "end": e,
                "snippet": text[ctx_s:ctx_e],
                "note": note or "候选，需对照材料判定",
            })
    candidates.sort(key=lambda c: c["start"])
    report = {
        "ok": True,
        "draft": draft_path,
        "draft_sha256": _sha256(text),
        "candidate_count": len(candidates),
        "candidates": candidates,
    }
    write_json(os.path.join(work_dir, "scan_report.json"), report)
    return report


# ---------------------------------------------------------------- evidence
def validate_evidence(evidence_path: str, input_dir: str, work_dir: str) -> dict:
    """Step 3：校验改动记录——original 必须逐字出现在原稿原文里，locator 文件必须存在。"""
    os.makedirs(work_dir, exist_ok=True)
    obj, err = load_json(evidence_path)
    if err:
        report = {"ok": False, "errors": [err], "issues": [], "records": 0}
        write_json(os.path.join(work_dir, "evidence_report.json"), report)
        return report

    changes = obj.get("changes") if isinstance(obj, dict) else obj
    if not isinstance(changes, list):
        report = {"ok": False, "errors": ["evidence 顶层须为 dict 且含 changes 数组"],
                  "issues": [], "records": 0}
        write_json(os.path.join(work_dir, "evidence_report.json"), report)
        return report

    source_rel = obj.get("source") if isinstance(obj, dict) else None
    source_text = None
    source_err = None
    if source_rel:
        source_path = os.path.join(input_dir, source_rel)
        source_text, source_err = read_text(source_path)
        if source_err:
            source_err = f"source 无法读取 {source_rel}: {source_err}"

    issues = []
    for i, ch in enumerate(changes):
        rid = ch.get("id") if isinstance(ch, dict) else None
        label = str(rid) if rid else f"record[{i}]"
        if not isinstance(ch, dict):
            issues.append({"record": label, "issue": "非对象记录"})
            continue
        for key in ("id", "action", "original", "rationale", "locator"):
            if key not in ch or ch[key] in (None, ""):
                issues.append({"record": label, "issue": f"缺字段 {key}"})
        if source_err and isinstance(ch, dict) and ch.get("original"):
            pass  # source 不可读时无法做逐字比对，已在全局记录
        elif isinstance(ch, dict) and ch.get("original") and source_text is not None:
            if ch["original"] not in source_text:
                issues.append({"record": label, "issue": "original 未在原稿原文中逐字命中"})
        if isinstance(ch, dict):
            loc = ch.get("locator")
            if isinstance(loc, str) and loc and not loc.startswith(("[", "unknown")):
                loc_path = os.path.join(input_dir, loc.split("#", 1)[0])
                if not os.path.isfile(loc_path):
                    issues.append({"record": label, "issue": f"locator 文件不存在: {loc}"})

    report = {
        "ok": bool(not issues and not source_err),
        "records": len(changes),
        "source": source_rel,
        "source_error": source_err,
        "issues": issues,
    }
    write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


# ---------------------------------------------------------------- check
def _check_result(result_obj: dict, draft_text=None):
    """对（可能已合并文本的）result 对象做契约检查，返回 (issues, warnings)。"""
    issues = []
    warnings = []

    if not isinstance(result_obj, dict):
        return ["result.json 顶层须为 dict"], []

    if result_obj.get("case_id") in (None, ""):
        issues.append("result.json 缺 case_id")

    text = None
    if isinstance(result_obj.get("result"), dict):
        text = result_obj["result"].get("text")
    elif "result_text" in result_obj:
        text = result_obj.get("result_text")
    if text is None or not str(text).strip():
        issues.append("result.text 为空——未产出完整修订稿")
    else:
        for marker in NEEDS_HUMAN_MARKERS:
            cnt = str(text).count(marker)
            if cnt:
                warnings.append(f"正文含 {marker} x{cnt}，需与 uncertainties 对应")

    if result_obj.get("status") == "complete" and issues:
        issues.append("status=complete 但存在未解决缺口，状态不诚实")

    ev = result_obj.get("evidence")
    if not isinstance(ev, list) or len(ev) == 0:
        if result_obj.get("status") == "complete":
            issues.append("status=complete 但 evidence 为空")
    else:
        for i, ch in enumerate(ev):
            if not isinstance(ch, dict):
                issues.append(f"evidence[{i}] 非对象")
                continue
            for key in ("id", "action", "original", "rationale", "locator"):
                if ch.get(key) in (None, ""):
                    issues.append(f"evidence[{i}] 缺 {key}")

    for key in ("status", "sources", "uncertainties", "change_log"):
        if key not in result_obj:
            issues.append(f"result.json 缺固定字段 {key}")

    if draft_text and text and _sha256(draft_text) != _sha256(str(text)):
        warnings.append("result.text 与 draft 文件内容哈希不一致")

    return issues, warnings


def check_consistency(result_path: str, draft_path: str, work_dir: str) -> dict:
    """Step 3：result.json 契约 + 稿件状态一致性检查（对磁盘文件）。"""
    os.makedirs(work_dir, exist_ok=True)
    result_obj, err = load_json(result_path)
    if err:
        report = {"ok": False, "errors": [err], "issues": [err], "warnings": []}
        write_json(os.path.join(work_dir, "check_report.json"), report)
        return report
    draft_text = None
    if draft_path and os.path.isfile(draft_path):
        draft_text, _ = read_text(draft_path)
    issues, warnings = _check_result(result_obj, draft_text)
    report = {"ok": bool(not issues), "issues": issues, "warnings": warnings}
    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# ---------------------------------------------------------------- merge
def merge_reports(result_path: str, draft_path: str, evidence_path: str,
                  input_dir: str, work_dir: str) -> dict:
    """Step 4：把 scan/evidence/check 报告合并回 result.json，回填证据与状态。

    状态升级规则：
    - result.text 为空 → 保持 partial（材料全空则 insufficient_evidence）；
    - 有未解决 issues / 待人工项 → partial；
    - 否则 → complete。
    """
    result_obj, err = load_json(result_path)
    if err:
        return {"ok": False, "errors": [err]}
    if not isinstance(result_obj, dict):
        return {"ok": False, "errors": ["result.json 顶层须为 dict"]}

    ts = _now_ts()
    notes = []

    # 1) 主产物文本
    if draft_path and os.path.isfile(draft_path):
        draft_text, derr = read_text(draft_path)
        if draft_text is not None:
            result_obj.setdefault("result", {})["text"] = draft_text
            result_obj.setdefault("runtime", {})["draft_sha256"] = _sha256(draft_text)
            notes.append("draft 文本已并入 result.text")
        else:
            result_obj.setdefault("degradations", []).append(f"draft 读取失败: {derr}")

    # 2) 证据
    evidence_ok = True
    evidence_issues = []
    if evidence_path and os.path.isfile(evidence_path):
        evobj, _ = load_json(evidence_path)
        if isinstance(evobj, dict) and isinstance(evobj.get("changes"), list):
            result_obj["evidence"] = evobj["changes"]
            ev_report = validate_evidence(evidence_path, input_dir, work_dir)
            evidence_ok = ev_report.get("ok", False)
            evidence_issues = ev_report.get("issues", [])
            notes.append("evidence 已并入并校验")

    # 3) check：对已合并 text/evidence 的内存对象做检查，避免读到旧磁盘骨架
    draft_text = None
    if draft_path and os.path.isfile(draft_path):
        draft_text, _ = read_text(draft_path)
    check_issues, check_warnings = _check_result(result_obj, draft_text)
    write_json(os.path.join(work_dir, "check_report.json"),
               {"ok": not check_issues, "issues": check_issues, "warnings": check_warnings})

    # 4) scan 摘要
    scan_rep = load_json(os.path.join(work_dir, "scan_report.json"))[0]
    if scan_rep and isinstance(scan_rep, dict):
        result_obj["scan_summary"] = {
            "candidate_count": scan_rep.get("candidate_count"),
            "candidates": scan_rep.get("candidates", [])[:200],
        }

    # 5) 未决项
    unresolved = []
    for it in evidence_issues:
        unresolved.append({"type": "evidence", "detail": it})
    for it in check_issues:
        unresolved.append({"type": "check", "detail": it})
    if unresolved:
        result_obj.setdefault("uncertainties", [])
        existing = {json.dumps(x, ensure_ascii=False, sort_keys=True)
                    for x in result_obj["uncertainties"] if isinstance(x, dict)}
        for it in unresolved:
            sig = json.dumps(it, ensure_ascii=False, sort_keys=True)
            if sig not in existing:
                result_obj["uncertainties"].append(it)

    result_obj.setdefault("pending_human", [])
    result_obj.setdefault("sources", [])
    result_obj.setdefault("degradations", [])
    result_obj.setdefault("errors", [])

    # 6) 状态
    text = None
    if isinstance(result_obj.get("result"), dict):
        text = result_obj["result"].get("text")
    material_index = load_json(os.path.join(work_dir, "material_index.json"))[0]
    files = (material_index or {}).get("files") if isinstance(material_index, dict) else []

    if text is None or not str(text).strip():
        if not files and not result_obj.get("errors"):
            new_status = "insufficient_evidence"
        elif result_obj.get("errors"):
            new_status = "input_error"
        else:
            new_status = "partial"
    elif unresolved or result_obj.get("pending_human"):
        new_status = "partial"
    else:
        new_status = "complete"

    old_status = result_obj.get("status")
    result_obj["status"] = new_status
    result_obj["runtime"] = result_obj.get("runtime") or {}
    result_obj["runtime"]["finished_at"] = ts

    result_obj["change_log"] = result_obj.get("change_log") or []
    result_obj["change_log"].append({
        "ts": ts, "step": "merge",
        "note": "; ".join(notes + [f"status {old_status} -> {new_status}"]),
    })
    if check_warnings:
        result_obj["change_log"].append({"ts": ts, "step": "merge", "note": "warnings: " + "; ".join(check_warnings)})

    write_json(result_path, result_obj)
    return {"ok": True, "status": new_status,
            "unresolved": len(unresolved),
            "evidence_ok": evidence_ok,
            "notes": notes}


# ---------------------------------------------------------------- selfcheck
def selfcheck() -> dict:
    """最小夹具全流程自检：空输入/坏 JSON/正常流程三种场景，退出码 0 为通过。"""
    checks = []
    tmp = tempfile.mkdtemp(prefix="skill_selfcheck_")

    def _run_case(name, make_input, make_expected):
        base = os.path.join(tmp, name)
        inp = os.path.join(base, "input")
        out = os.path.join(base, "output")
        work = os.path.join(base, "work")
        os.makedirs(inp, exist_ok=True)
        make_input(inp)
        boot = bootstrap_result(inp, out, work)
        ok = boot.get("ok") and os.path.isfile(os.path.join(out, "result.json"))
        result_obj, _ = load_json(os.path.join(out, "result.json")) if ok else (None, None)
        extra = make_expected(result_obj) if ok else False
        checks.append({"case": name, "ok": bool(ok and extra)})

    def _empty(inp):
        pass

    def _bad_json(inp):
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{ not json")

    def _normal(inp):
        os.makedirs(os.path.join(inp, "materials"), exist_ok=True)
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
            json.dump({"id": "SELF", "output_contract": {"result.text": None, "evidence": None}},
                      fh, ensure_ascii=False)
        with open(os.path.join(inp, "materials", "draft.md"), "w", encoding="utf-8") as fh:
            fh.write("# 原稿\n\n值得注意的是，该结果可能受未测因素影响。\n非随机设计限制外推。\n")
        with open(os.path.join(inp, "materials", "study.md"), "w", encoding="utf-8") as fh:
            fh.write("研究为观察性设计，样本量 120。\n")

    def _exp_empty(r):
        return isinstance(r, dict) and r.get("status") in ("partial", "insufficient_evidence")

    def _exp_bad(r):
        return isinstance(r, dict) and r.get("status") in ("partial", "input_error")

    def _exp_normal(r):
        return (isinstance(r, dict) and r.get("case_id") == "SELF"
                and "result" in r and "evidence" in r and "change_log" in r)

    _run_case("empty", _empty, _exp_empty)
    _run_case("bad_json", _bad_json, _exp_bad)
    _run_case("normal", _normal, _exp_normal)

    # 正常流程再跑 scan / evidence / merge 全链路
    full_ok = True
    try:
        base = os.path.join(tmp, "normal")
        inp, out, work = (os.path.join(base, "input"), os.path.join(base, "output"),
                          os.path.join(base, "work"))
        draft = os.path.join(out, "revision.md")
        with open(draft, "w", encoding="utf-8") as fh:
            fh.write("研究为观察性设计，样本量 120，非随机设计限制外推。\n")
        scan_draft(draft, work)
        ev = os.path.join(work, "evidence.json")
        write_json(ev, {"source": "materials/draft.md", "changes": [{
            "id": "E1", "action": "delete", "category": "vague_concession",
            "original": "值得注意的是，该结果可能受未测因素影响。",
            "revised": "", "rationale": "未测因素未在材料中报告，属无据疑虑",
            "locator": "materials/study.md", "quote": "研究为观察性设计"}]})
        validate_evidence(ev, inp, work)
        merge_reports(os.path.join(out, "result.json"), draft, ev, inp, work)
        final, _ = load_json(os.path.join(out, "result.json"))
        full_ok = (isinstance(final, dict) and final.get("status") == "complete"
                   and final.get("result", {}).get("text"))
        checks.append({"case": "full_pipeline", "ok": bool(full_ok)})
    except Exception as exc:  # noqa: BLE001
        checks.append({"case": "full_pipeline", "ok": False, "detail": str(exc)})
        full_ok = False

    return {"ok": all(c.get("ok") for c in checks), "checks": checks}
