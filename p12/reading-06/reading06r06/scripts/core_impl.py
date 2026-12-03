# -*- coding: utf-8 -*-
"""core_impl.py - 论文复现与方法验证 Skill 的核心实现（仅标准库，确定性）。

本模块不访问网络、不运行论文代码、不伪造任何运行结果。它只负责四件事：
  1) 容错扫描 /input，读取 case.json 与 task.md，识别材料；
  2) 落盘 result.json 骨架与结构化中间产物（plan.json / evidence_map.json）；
  3) 提供确定性工具函数：容差比较、参数来源分类、差异归因规范化、证据校验；
  4) 校验 result.json，并确定性生成 report.md / comparison_table.csv /
     parameter_table.csv 等可复核产物。

中间表示与可复核（本版核心取舍）：
  plan.json → parameter_table.json + environment_snapshot.json
            → comparison_table.json → attribution.json → 复现结论，
  evidence_map.json 是贯穿全程的逐字证据仓库（locator + quote）。
  result.json 由这些中间产物组装而成，每个数值都能回到证据原文。

确定性约定：同一输入同一脚本处理下，reproduction / artifacts / sources /
uncertainty / limitations 等“科学内容”必须逐字节一致；仅 runtime 与
change_log 允许含时间戳。content_hash() 只对确定性子集取哈希。
"""
import csv
import hashlib
import io
import json
import os
import re
import sys
import unicodedata
from datetime import datetime, timezone

DEFAULT_MAX_BYTES = int(os.environ.get("REPRO_MAX_BYTES", "2000000"))

STATUS_VALUES = ("ok", "partial", "insufficient_evidence", "input_error")

# 复现结论分级（讲得清：给他人可独立复核的分级结论）。
REPRO_GRADES = ("reproducible", "partially_reproducible",
                "not_reproducible", "not_assessed")

# 参数取值依据分类（跑得对：区分论文给出/代码推断/自行设定/未报告）。
PARAM_BASIS_VALUES = ("paper_explicit", "code_inferred", "self_set",
                      "not_reported")

# 差异归因分类（讲得清：差异落到具体原因）。
ATTRIBUTION_CAUSES = ("environment", "data", "implementation",
                      "paper_insufficient", "eval_script",
                      "numeric_fluctuation", "unknown")

# 结果比较口径（对得上：明确比较口径与容差）。
COMPARISON_BASIS_VALUES = ("same_data_same_eval", "same_data_diff_eval",
                           "diff_data_same_eval", "diff_data_diff_eval",
                           "unreported")

DIFFERENCE_KINDS = ("numeric_fluctuation", "methodical", "unreported")

# 材料定位状态（找得齐：缺失项显式登记而不是默默跳过）。
MATERIAL_STATUS_VALUES = ("located", "missing", "needs_application",
                          "unverified")

SEVEN_STAGES = ("material_location", "environment", "parameters", "code_run",
                "comparison", "attribution", "conclusion")

# 结果中会随时间变化的字段，确定性哈希时排除。
VOLATILE_KEYS = ("runtime", "change_log")

# 标准顶层 schema；output_contract 若显式给出其它键，会原样回填到顶层。
STANDARD_TOP_LEVEL = {
    "case_id": None,
    "status": "partial",
    "reproduction": {
        "scope": None,
        "grade": "not_assessed",
        "conclusion": None,
        "seven_stage": {s: {} for s in SEVEN_STAGES},
    },
    "artifacts": {
        "plan": {},
        "parameter_table": [],
        "environment_snapshot": {},
        "comparison_table": [],
        "attribution": [],
        "evidence_map": [],
    },
    "sources": [],
    "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
    "pending_human": [],
    "limitations": [],
    "errors": [],
    "degradations": [],
    "change_log": [],
    "runtime": {"started_at": None, "seconds": 0, "model_requests": 0},
}

# ---------------------------------------------------------------------------
# 容错 IO
# ---------------------------------------------------------------------------
def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_text_tolerant(path, max_bytes=DEFAULT_MAX_BYTES):
    """读取文本，返回 dict：ok/text/encoding/error/skipped/bytes。"""
    out = {"ok": False, "text": "", "encoding": None, "error": None,
           "skipped": False, "bytes": 0}
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        out["error"] = str(exc)
        return out
    out["bytes"] = size
    if size > max_bytes:
        out["skipped"] = True
        out["error"] = "exceeds max_bytes=%d" % max_bytes
        return out
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        out["error"] = str(exc)
        return out
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            out["text"] = raw.decode(enc)
            out["encoding"] = enc
            out["ok"] = True
            return out
        except (UnicodeDecodeError, LookupError):
            continue
    out["text"] = raw.decode("utf-8", errors="replace")
    out["encoding"] = "utf-8(replace)"
    out["ok"] = True
    return out


def _magic_pdf(path):
    try:
        with open(path, "rb") as fh:
            return fh.read(5).startswith(b"%PDF-")
    except OSError:
        return False


def _classify_file(name, rel, path=None):
    ext = os.path.splitext(name)[1].lower()
    if ext == ".pdf":
        return "pdf"
    if path and _magic_pdf(path):
        return "pdf"
    return {
        ".json": "json", ".csv": "csv", ".tsv": "tsv", ".txt": "text",
        ".md": "markdown", ".yaml": "yaml", ".yml": "yaml", ".py": "python",
        ".sh": "shell", ".toml": "toml", ".cfg": "config", ".ipynb": "notebook",
        ".bib": "bibtex", ".xml": "xml", ".log": "log",
    }.get(ext, "other")


def scan_input_dir(input_dir):
    """递归发现输入文件，区分 case/task/materials。返回 dict。"""
    found = {"case_file": None, "task_file": None, "materials": [], "all": []}
    if not input_dir or not os.path.isdir(input_dir):
        return found
    for root, _dirs, files in os.walk(input_dir):
        for name in sorted(files):
            full = os.path.join(root, name)
            rel = os.path.relpath(full, input_dir).replace(os.sep, "/")
            try:
                size = os.path.getsize(full)
            except OSError:
                size = 0
            kind = _classify_file(name, rel, full)
            entry = {"path": full, "rel": rel, "size": size, "kind": kind}
            found["all"].append(entry)
            low = name.lower()
            if low == "case.json" and found["case_file"] is None:
                found["case_file"] = full
            elif low == "task.md" and found["task_file"] is None:
                found["task_file"] = full
            elif low not in ("case.json", "task.md"):
                found["materials"].append(entry)
    return found


# ---------------------------------------------------------------------------
# 输入元数据与 output_contract
# ---------------------------------------------------------------------------
def load_case_meta(case_path):
    """容错读取 case.json。返回 (meta_dict, errors, degradations)。"""
    meta, errors, degradations = {}, [], []
    if not case_path or not os.path.isfile(case_path):
        errors.append("case.json 不存在: %s" % (case_path or "<none>"))
        return meta, errors, degradations
    rd = read_text_tolerant(case_path)
    if not rd["ok"]:
        errors.append("case.json 读取失败: %s" % rd["error"])
        return meta, errors, degradations
    if rd["encoding"] in ("gb18030", "latin-1", "utf-8(replace)"):
        degradations.append("case.json 编码回退为 %s" % rd["encoding"])
    try:
        meta = json.loads(rd["text"])
    except json.JSONDecodeError as exc:
        errors.append("case.json 不是合法 JSON: %s" % exc)
        return {}, errors, degradations
    if not isinstance(meta, dict):
        errors.append("case.json 顶层不是对象")
        return {}, errors, degradations
    return meta, errors, degradations


def extract_case_id(meta, task_text, input_dir):
    """按优先级取 case_id：case.json > task.md 文本 > 目录名。"""
    for key in ("case_id", "caseId", "id", "challenge_id", "challengeId"):
        if isinstance(meta.get(key), str) and meta.get(key).strip():
            return meta[key].strip()
    m = re.search(
        r"(?:case[_-]?id|challenge[_-]?id)\s*[:=]\s*[`'\"]?([A-Za-z0-9._-]+)",
        task_text or "", re.I)
    if m:
        return m.group(1)
    base = os.path.basename(os.path.abspath(input_dir or ""))
    if base:
        return "case:" + base
    return "case:unknown"


def default_contract():
    """无显式 output_contract 时的缺省契约（对应题目“阅读结果+证据+状态”）。"""
    return {
        "answer": None,           # 复现结论与分级（主结果）
        "evidence_records": [],   # 逐条 locator+quote 证据
        "unreported": [],         # 未报告/无法判断项
    }


def default_for_spec(spec):
    if isinstance(spec, dict):
        if "default" in spec:
            return json.loads(json.dumps(spec["default"]))
        spec = str(spec.get("type", "")).lower()
    if isinstance(spec, str):
        typ = spec.lower().strip()
        if typ in ("list", "array"):
            return []
        if typ in ("dict", "object", "map"):
            return {}
        if typ in ("int", "float", "number", "str", "string", "text"):
            return None
        if typ in ("bool", "boolean"):
            return False
        return None
    if isinstance(spec, list):
        return []
    if isinstance(spec, (int, float)):
        return None
    if isinstance(spec, bool):
        return False
    return None


def extract_output_contract(meta):
    """提取题目 output_contract 的全部字段；缺值填 null/[]，保留未知键。"""
    raw = meta.get("output_contract")
    contract = {}
    if isinstance(raw, dict):
        for key, spec in raw.items():
            contract[key] = default_for_spec(spec)
    if not contract:
        contract = default_contract()
    return contract, (raw if isinstance(raw, dict) else {})


# ---------------------------------------------------------------------------
# 中间产物骨架
# ---------------------------------------------------------------------------
def build_plan_skeleton(case_id, scope=None, research_question=None):
    """plan.json 骨架：复现计划 + 最小复现路径 + 材料清单 + 事前容差。"""
    return {
        "case_id": case_id,
        "scope": scope,
        "research_question": research_question,
        "declared_tolerance": {"abs": None, "rel": None},
        "minimal_path": [],
        "materials": [],
        "missing": [],
        "change_log": [],
    }


def build_evidence_skeleton(case_id):
    return {"case_id": case_id, "records": []}


def build_skeleton(case_id, contract, status="partial", scope=None,
                   research_question=None):
    result = json.loads(json.dumps(STANDARD_TOP_LEVEL))
    result["case_id"] = case_id
    result["status"] = status if status in STATUS_VALUES else "partial"
    result["reproduction"]["scope"] = scope
    result["reproduction"]["conclusion"] = research_question or None
    for key, value in contract.items():
        result[key] = value
    result["runtime"]["started_at"] = _now_iso()
    result["change_log"] = [{
        "time": _now_iso(),
        "content": "bootstrap 写入合法 partial 骨架（%s）" % status,
        "reason": "Step 0 先落盘，保证任何后续异常都不留空文件",
    }]
    return result


def write_json(path, obj):
    """写 JSON：稳定键序 + ensure_ascii=False + 末尾换行。"""
    text = json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def write_json_min(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def bootstrap(input_dir, output_dir, work_dir):
    """Step 0：扫描输入、读 case.json、落盘 result.json 骨架与中间产物。

    始终以退出码 0 结束；写盘失败时打印最小合法 JSON 到 stdout。
    """
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    scan = scan_input_dir(input_dir)
    task_text = ""
    if scan["task_file"]:
        rd = read_text_tolerant(scan["task_file"])
        task_text = rd["text"] if rd["ok"] else ""

    meta, errors, degradations = load_case_meta(scan["case_file"])
    case_id = extract_case_id(meta, task_text, input_dir)
    contract, raw_contract = extract_output_contract(meta)

    scope = None
    rq = None
    for key in ("scope", "research_question", "question", "task"):
        if isinstance(meta.get(key), str) and meta.get(key).strip():
            if key in ("scope",):
                scope = meta[key].strip()
            else:
                rq = meta[key].strip()
            break

    status = "insufficient_evidence" if (not scan["materials"] and not task_text) else "partial"
    result = build_skeleton(case_id, contract, status=status, scope=scope,
                            research_question=rq)
    if raw_contract:
        result["output_contract"] = raw_contract
    if errors:
        result["errors"].extend(errors)
        if scan["case_file"]:
            result["status"] = "input_error"
    if degradations:
        result["degradations"].extend(degradations)

    plan = build_plan_skeleton(case_id, scope=scope, research_question=rq)
    evidence = build_evidence_skeleton(case_id)

    state = {
        "case_id": case_id,
        "input_dir": input_dir,
        "case_file": scan["case_file"],
        "task_file": scan["task_file"],
        "materials": scan["materials"],
        "scope": scope,
        "research_question": rq,
        "model_requests_used": 0,
        "started_at": _now_iso(),
        "last_updated": _now_iso(),
        "errors": errors,
        "degradations": degradations,
    }

    result_path = os.path.join(output_dir, "result.json")
    plan_path = os.path.join(work_dir, "plan.json")
    evidence_path = os.path.join(work_dir, "evidence_map.json")
    state_path = os.path.join(work_dir, "state.json")
    try:
        write_json(result_path, result)
        write_json(plan_path, plan)
        write_json(evidence_path, evidence)
        write_json(state_path, state)
    except OSError as exc:
        print(write_json_min(build_skeleton(case_id, contract, status="input_error")))
        print("write_error: %s" % exc, file=sys.stderr)
        return 0
    print("bootstrap ok: case_id=%s status=%s materials=%d"
          % (case_id, result["status"], len(scan["materials"])))
    return 0


# ---------------------------------------------------------------------------
# 确定性工具函数（供 Agent 在 Step 1–3 内调用，减少人工核对条目数）
# ---------------------------------------------------------------------------
def _to_float(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f


def compare_metric(paper_value, reproduced_value, abs_tol=None, rel_tol=None,
                   eps=1e-9):
    """容差比较：返回偏差、相对偏差与是否在容差内。

    结果 json 可序列化；abs_tol/rel_tol 若同时给出则须同时满足。
    """
    pf = _to_float(paper_value)
    rf = _to_float(reproduced_value)
    if pf is None or rf is None:
        return {"paper": paper_value, "reproduced": reproduced_value,
                "deviation_abs": None, "deviation_rel": None,
                "abs_tol": abs_tol, "rel_tol": rel_tol,
                "within_tolerance": None, "note": "value_missing_or_non_numeric"}
    dev_abs = rf - pf
    dev_rel = dev_abs / max(abs(pf), eps)
    checks = []
    at = _to_float(abs_tol)
    rt = _to_float(rel_tol)
    if at is not None:
        checks.append(abs(dev_abs) <= at)
    if rt is not None:
        checks.append(abs(dev_rel) <= rt)
    within = all(checks) if checks else None
    return {"paper": pf, "reproduced": rf,
            "deviation_abs": round(dev_abs, 12),
            "deviation_rel": round(dev_rel, 12),
            "abs_tol": at, "rel_tol": rt,
            "within_tolerance": within}


def classify_param_basis(paper_value, code_default):
    """参数来源分类：论文明确给出 / 代码推断 / 未报告，并标记冲突。"""
    p_given = paper_value not in (None, "")
    c_given = code_default not in (None, "")
    if p_given and c_given:
        same = str(paper_value) == str(code_default)
        conflict = None if same else {
            "kind": "paper_vs_code",
            "paper": paper_value, "code": code_default,
        }
        return {"basis": "paper_explicit", "conflict": conflict,
                "note": "论文与代码一致" if same else "论文与代码冲突，须说明取值依据"}
    if p_given:
        return {"basis": "paper_explicit", "conflict": None,
                "note": "仅论文给出"}
    if c_given:
        return {"basis": "code_inferred", "conflict": None,
                "note": "仅代码默认值，按代码推断"}
    return {"basis": "not_reported", "conflict": None,
            "note": "论文与代码均未给出"}


def normalize_enum(value, allowed, default):
    if value is None:
        return default
    v = str(value).strip().lower()
    return v if v in allowed else default


def normalize_material_status(value):
    return normalize_enum(value, MATERIAL_STATUS_VALUES, "unverified")


def normalize_grade(value):
    return normalize_enum(value, REPRO_GRADES, "not_assessed")


def normalize_attribution_cause(value):
    return normalize_enum(value, ATTRIBUTION_CAUSES, "unknown")


def normalize_comparison_basis(value):
    return normalize_enum(value, COMPARISON_BASIS_VALUES, "unreported")


def normalize_difference_kind(value):
    return normalize_enum(value, DIFFERENCE_KINDS, "unreported")


def make_source(locator, quote, kind=None, url=None, meta=None):
    src = {"locator": locator, "quote": quote}
    if kind:
        src["kind"] = kind
    if url:
        src["url"] = url
    if isinstance(meta, dict) and meta:
        src["meta"] = meta
    return src


def make_evidence(evidence_id, locator, quote, kind=None, used_by=None):
    rec = {"id": evidence_id, "locator": locator, "quote": quote,
           "kind": kind or "text", "used_by": used_by or []}
    return rec


def validate_evidence_records(records):
    """校验证据仓库：每条必须有 id/locator/逐字 quote，id 唯一。"""
    problems = []
    seen = set()
    for i, rec in enumerate(records or []):
        if not isinstance(rec, dict):
            problems.append("evidence_map.records[%d] 不是对象" % i)
            continue
        rid = rec.get("id")
        if not rid:
            problems.append("evidence_map.records[%d] 缺少 id" % i)
        elif rid in seen:
            problems.append("证据 id 重复: %r" % rid)
        else:
            seen.add(rid)
        if not rec.get("locator"):
            problems.append("证据 %r 缺少 locator" % (rid or i))
        if not rec.get("quote"):
            problems.append("证据 %r 缺少逐字 quote" % (rid or i))
    return problems


def append_change_log(result, content, reason):
    log = result.setdefault("change_log", [])
    log.append({"time": _now_iso(), "content": content, "reason": reason})
    return result


def add_uncertainty(result, utype, detail, status="open"):
    slot = result.setdefault("uncertainty", {})
    if not isinstance(slot, dict):
        slot = {"not_reported": [], "conflicts": [], "low_confidence": []}
        result["uncertainty"] = slot
    bucket = slot.setdefault(utype, [])
    item = {"detail": detail, "status": status}
    if item not in bucket:
        bucket.append(item)
    return result


# ---------------------------------------------------------------------------
# 校验 / 哈希
# ---------------------------------------------------------------------------
def validate_result(result):
    """返回问题列表；空列表表示合法。"""
    problems = []
    if not isinstance(result, dict):
        return ["result 不是 JSON 对象"]
    if not result.get("case_id"):
        problems.append("缺少 case_id")
    if result.get("status") not in STATUS_VALUES:
        problems.append("status 非法: %r" % result.get("status"))
    for key in ("sources", "uncertainty", "change_log", "pending_human",
                "limitations", "errors", "degradations", "reproduction",
                "artifacts", "runtime"):
        if key not in result:
            problems.append("缺少字段 %s" % key)
    repro = result.get("reproduction")
    if isinstance(repro, dict):
        if repro.get("grade") not in REPRO_GRADES:
            problems.append("reproduction.grade 非法: %r" % repro.get("grade"))
        stages = repro.get("seven_stage")
        if not isinstance(stages, dict):
            problems.append("reproduction.seven_stage 不是对象")
        else:
            for s in SEVEN_STAGES:
                if s not in stages:
                    problems.append("seven_stage 缺环节 %s" % s)
    arts = result.get("artifacts")
    if isinstance(arts, dict):
        for key in ("parameter_table", "comparison_table", "attribution",
                    "evidence_map"):
            if not isinstance(arts.get(key), list):
                problems.append("artifacts.%s 不是列表" % key)
        problems.extend(validate_evidence_records(arts.get("evidence_map")))
    # 每个 sources 条目必须有 locator + quote。
    for i, s in enumerate(result.get("sources") or []):
        if not isinstance(s, dict) or not s.get("locator") or not s.get("quote"):
            problems.append("sources[%d] 缺少 locator/quote" % i)
    return problems


def deterministic_subset(result):
    """去掉 volatile 字段后的确定性子集。"""
    return {k: v for k, v in result.items() if k not in VOLATILE_KEYS}


def content_hash(result):
    payload = json.dumps(deterministic_subset(result), sort_keys=True,
                         ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


# ---------------------------------------------------------------------------
# 产物生成（report / csv）
# ---------------------------------------------------------------------------
def load_result(output_dir):
    rd = read_text_tolerant(os.path.join(output_dir, "result.json"))
    if not rd["ok"]:
        return None, [rd["error"]]
    try:
        return json.loads(rd["text"]), []
    except json.JSONDecodeError as exc:
        return None, [str(exc)]


def _fmt(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "是" if v else "否"
    return str(v)


def _sources_lines(sources):
    lines = []
    for s in sources or []:
        if isinstance(s, dict):
            lines.append("- [%s] %s" % (s.get("locator", "?"), s.get("quote", "")))
    return lines


def _write_comparison_csv(path, rows):
    cols = ["metric", "paper_value", "reproduced_value", "abs_tol", "rel_tol",
            "deviation_abs", "deviation_rel", "within_tolerance",
            "comparison_basis", "difference_kind"]
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in sorted(rows, key=lambda x: str(x.get("metric", ""))):
            w.writerow([r.get("metric", ""), _fmt(r.get("paper_value")),
                        _fmt(r.get("reproduced_value")), _fmt(r.get("abs_tol")),
                        _fmt(r.get("rel_tol")), _fmt(r.get("deviation_abs")),
                        _fmt(r.get("deviation_rel")),
                        _fmt(r.get("within_tolerance")),
                        r.get("comparison_basis", ""),
                        r.get("difference_kind", "")])


def _write_parameter_csv(path, rows):
    cols = ["name", "paper_value", "code_default", "chosen_value", "basis",
            "conflict", "paper_locator", "paper_quote"]
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in sorted(rows, key=lambda x: str(x.get("name", ""))):
            conflict = ""
            if isinstance(r.get("conflict"), dict):
                conflict = "%s: %s != %s" % (r["conflict"].get("kind", ""),
                                             r["conflict"].get("paper", ""),
                                             r["conflict"].get("code", ""))
            w.writerow([r.get("name", ""), _fmt(r.get("paper_value")),
                        _fmt(r.get("code_default")), _fmt(r.get("chosen_value")),
                        r.get("basis", ""), conflict,
                        r.get("paper_locator", ""), r.get("paper_quote", "")])


def _write_report(path, result, problems):
    repro = result.get("reproduction") or {}
    arts = result.get("artifacts") or {}
    stages = repro.get("seven_stage") or {}
    lines = [
        "# 论文复现与方法验证 复核报告",
        "",
        "- case_id: `%s`" % result.get("case_id"),
        "- status: `%s`" % result.get("status"),
        "- 复现子场景: %s" % (repro.get("scope") or "（未声明）"),
        "- 复现分级: `%s`" % repro.get("grade"),
        "- 确定性内容哈希: `%s`" % content_hash(result),
        "",
        "> 本报告由 `scripts/main.py finalize` 确定性生成；生成时刻见 result.json.runtime。",
        "",
        "## 1. 复现结论",
        "",
        str(repro.get("conclusion") or "（未给出）"),
        "",
        "## 2. 材料清单（plan.json.materials）",
        "",
    ]
    plan = arts.get("plan") or {}
    materials = plan.get("materials") or []
    for m in materials:
        if not isinstance(m, dict):
            continue
        lines.append("- [%s] %s — 来源: %s — 版本: %s"
                     % (m.get("status", "?"), m.get("item", "?"),
                        m.get("source", "?"), m.get("version", "?")))
        if m.get("locator"):
            lines.append("  - 定位: %s" % m["locator"])
    missing = plan.get("missing") or []
    if missing:
        lines += ["", "显式登记的缺失项：", ""]
        for x in missing:
            lines.append("- %s" % x)
    lines += ["", "## 3. 参数复原表（parameter_table）", ""]
    params = arts.get("parameter_table") or []
    if params:
        lines.append("| 参数 | 论文值 | 代码默认 | 采用值 | 依据 | 冲突 |")
        lines.append("|---|---|---|---|---|---|")
        for r in params:
            if not isinstance(r, dict):
                continue
            conflict = ""
            if isinstance(r.get("conflict"), dict):
                conflict = r["conflict"].get("kind", "")
            lines.append("| %s | %s | %s | %s | %s | %s |"
                         % (_fmt(r.get("name")), _fmt(r.get("paper_value")),
                            _fmt(r.get("code_default")), _fmt(r.get("chosen_value")),
                            r.get("basis", ""), conflict))
    else:
        lines.append("（未填）")
    lines += ["", "## 4. 结果比较表（comparison_table）", ""]
    comp = arts.get("comparison_table") or []
    if comp:
        lines.append("| 指标 | 论文值 | 复现值 | 绝对偏差 | 相对偏差 | 容差内 | 口径 |")
        lines.append("|---|---|---|---|---|---|---|")
        for r in comp:
            if not isinstance(r, dict):
                continue
            lines.append("| %s | %s | %s | %s | %s | %s | %s |"
                         % (_fmt(r.get("metric")), _fmt(r.get("paper_value")),
                            _fmt(r.get("reproduced_value")),
                            _fmt(r.get("deviation_abs")),
                            _fmt(r.get("deviation_rel")),
                            _fmt(r.get("within_tolerance")),
                            r.get("comparison_basis", "")))
    else:
        lines.append("（未填）")
    lines += ["", "## 5. 差异归因（attribution）", ""]
    for a in arts.get("attribution") or []:
        if not isinstance(a, dict):
            continue
        lines.append("- %s：偏差 %s → 原因 `%s`（置信 %s）"
                     % (_fmt(a.get("metric")), _fmt(a.get("deviation_abs")),
                        a.get("cause", "unknown"), a.get("confidence", "?")))
        if a.get("reason"):
            lines.append("  - %s" % a["reason"])
    lines += ["", "## 6. 证据与状态", ""]
    for rec in arts.get("evidence_map") or []:
        if isinstance(rec, dict):
            lines.append("- `%s` [%s] %s" % (rec.get("id"), rec.get("locator"),
                                             rec.get("quote", "")))
    for item in result.get("limitations", []):
        lines.append("- limitation: %s" % item)
    for item in result.get("pending_human", []):
        lines.append("- pending_human: %s" % item)
    uc = result.get("uncertainty") or {}
    for bucket in ("not_reported", "conflicts", "low_confidence"):
        for item in uc.get(bucket, []) or []:
            if isinstance(item, dict):
                lines.append("- uncertainty[%s]: %s" % (bucket, item.get("detail")))
            else:
                lines.append("- uncertainty[%s]: %s" % (bucket, item))
    for item in result.get("errors", []):
        lines.append("- error: %s" % item)
    for item in result.get("degradations", []):
        lines.append("- degradation: %s" % item)
    if problems:
        lines += ["", "## 7. 校验问题", ""]
        for p in problems:
            lines.append("- %s" % p)
    lines.append("")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


def finalize(output_dir, work_dir=None):
    """读 result.json，校验并生成 report.md / comparison_table.csv / parameter_table.csv。"""
    os.makedirs(output_dir, exist_ok=True)
    result, problems = load_result(output_dir)
    if result is None:
        print("finalize error: %s" % "; ".join(problems))
        return 1
    problems = validate_result(result)
    arts = result.get("artifacts") or {}
    _write_report(os.path.join(output_dir, "report.md"), result, problems)
    _write_comparison_csv(os.path.join(output_dir, "comparison_table.csv"),
                          arts.get("comparison_table") or [])
    _write_parameter_csv(os.path.join(output_dir, "parameter_table.csv"),
                         arts.get("parameter_table") or [])
    if problems:
        print("finalize warn: %d validation problems (result.json 仍已落盘)" % len(problems))
        return 0
    print("finalize ok: hash=%s grade=%s"
          % (content_hash(result), (result.get("reproduction") or {}).get("grade")))
    return 0


# ---------------------------------------------------------------------------
# CLI 子命令
# ---------------------------------------------------------------------------
def cmd_bootstrap(args):
    return bootstrap(args.input, args.output, args.work)


def cmd_finalize(args):
    return finalize(args.output, args.work)


def cmd_verify(args):
    result, problems = load_result(args.output)
    if result is None:
        print("verify error: %s" % "; ".join(problems), file=sys.stderr)
        return 1
    problems = validate_result(result)
    if problems:
        for p in problems:
            print("verify problem: %s" % p, file=sys.stderr)
        print("verify failed: %d problems" % len(problems), file=sys.stderr)
        return 1
    print("verify ok: case_id=%s status=%s hash=%s"
          % (result.get("case_id"), result.get("status"), content_hash(result)))
    return 0


def cmd_util(args):
    if args.util_command == "compare":
        out = compare_metric(args.paper, args.reproduced, args.abs_tol,
                             args.rel_tol)
        print(json.dumps(out, ensure_ascii=False, sort_keys=True))
        return 0
    if args.util_command == "classify-param":
        out = classify_param_basis(args.paper, args.code)
        print(json.dumps(out, ensure_ascii=False, sort_keys=True))
        return 0
    print("unknown util command: %s" % args.util_command, file=sys.stderr)
    return 2
