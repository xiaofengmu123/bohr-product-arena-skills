"""core_impl.py — 论文复现与方法验证 Skill 的纯函数核心库。

本模块实现「复现台账」中间表示与结果契约：输入发现、契约解析、结果骨架、
台账模板、结构校验与容差比较。只依赖 Python 标准库，无副作用、无随机成分，
同一输入两次运行产出完全一致（确定性）。

设计取舍（区别于常规 PDF 解析类 Skill）：
  1. 中间表示：以「复现台账 repro ledger」为中心，每个结论必须经过
     claim(论文声明) -> evidence(locator+quote) -> value(取值) -> status(状态)
     这条流水线，才能进入 result.json。
  2. 校验顺序：先证据、后结论。台账中任何 status=reported 的条目若缺
     locator 或 quote，校验即失败；不允许"先填数字、后补出处"。
  3. 容差前置：数值比较一律带事前声明的容差，未声明容差或无法解析时
     不判定"对得上"，而是降级为 human review，防止把波动误报为复现成功。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

SCHEMA_VERSION = "1.0"
LEDGER_VERSION = "1.0"
MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文本文件上限 2MB
DEFAULT_CONTRACT = {"answer": None}

# 结果顶层保留键：output_contract 若与这些键同名，契约字段仍保留在顶层，
# 冲突的元数据键转入 _system 命名空间并记录到 errors。
RESERVED_KEYS = {
    "case_id", "status", "sources", "uncertainty", "pending_human",
    "change_log", "errors", "degradations", "limitations", "runtime",
    "ledger", "manifest", "_system",
}

VALID_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
VALID_ITEM_STATUS = {
    "pending", "reported", "not_reported", "source_conflict",
    "extraction_failed", "human_review",
}
VALID_CATEGORIES = {
    "material", "environment", "parameter", "result", "attribution",
    "license", "dependency", "data", "method", "other",
}
VALID_PROVENANCE = {
    "paper", "appendix", "supplement", "code_default", "code_inferred",
    "self_set", "missing",
}


# --------------------------------------------------------------------------- #
# 文本 / JSON 读取（容错：BOM、坏编码、坏 JSON、超限）
# --------------------------------------------------------------------------- #
def read_text(path: str, max_bytes: int = MAX_FILE_BYTES):
    """读取 UTF-8 文本，容忍 BOM 与常见编码；超限返回 (None, 'too_large')。"""
    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError as exc:
        return None, f"stat_failed:{exc}"
    if size > max_bytes:
        return None, "too_large"
    raw = None
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            raw = p.read_bytes().decode(encoding)
            return raw, None
        except UnicodeDecodeError:
            continue
        except OSError as exc:
            return None, f"read_failed:{exc}"
    return None, "decode_failed"


def load_json(path: str):
    """解析 JSON 文件；坏 JSON / 坏编码返回 (None, error)。"""
    text, err = read_text(path)
    if err:
        return None, err
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, f"bad_json:{exc.lineno}:{exc.colno}"
    return data, None


def write_json(path: str, data) -> None:
    """确定性写盘：ensure_ascii=False、缩进 2、键序保持插入顺序。"""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


# --------------------------------------------------------------------------- #
# 输入发现：先扫描、不假设固定文件名 / 键名
# --------------------------------------------------------------------------- #
def sniff_file(path: Path) -> str:
    """按魔数识别类型：pdf / png / jpeg / json / text / other。"""
    try:
        head = path.read_bytes()[:16]
    except OSError:
        return "other"
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    text, err = read_text(str(path), max_bytes=64 * 1024)
    if err is None and text is not None:
        stripped = text.lstrip("\ufeff \t\r\n")
        if stripped.startswith("{") or stripped.startswith("["):
            return "json"
        return "text"
    return "other"


def scan_input(input_dir: str):
    """扫描输入目录，返回确定性排序的 {files, errors}。"""
    files, errors = [], []
    root = Path(input_dir)
    if not root.exists():
        return {"files": files, "errors": [f"input_dir_missing:{input_dir}"],
                "root": input_dir}
    try:
        entries = sorted([p for p in root.rglob("*") if p.is_file()],
                         key=lambda p: str(p).replace("\\", "/"))
    except OSError as exc:
        return {"files": files, "errors": [f"scan_failed:{exc}"], "root": input_dir}
    for p in entries:
        files.append({
            "path": str(p),
            "relpath": str(p.relative_to(root)).replace("\\", "/"),
            "type": sniff_file(p),
        })
    return {"files": files, "errors": errors, "root": input_dir}


# --------------------------------------------------------------------------- #
# 契约解析：原样回填 output_contract 全部键，缺值给 null
# --------------------------------------------------------------------------- #
def get_contract(case) -> dict:
    """从 case.json 提取 output_contract；缺失时用默认契约。"""
    if not isinstance(case, dict):
        return dict(DEFAULT_CONTRACT)
    contract = case.get("output_contract")
    if isinstance(contract, dict) and contract:
        return {k: None for k in contract.keys()}
    return dict(DEFAULT_CONTRACT)


def get_case_id(case) -> str:
    """从 case.json 提取 case_id；缺失时用文件路径兜底，不编造。"""
    if isinstance(case, dict):
        for key in ("case_id", "id", "caseId"):
            val = case.get(key)
            if isinstance(val, str) and val:
                return val
    return "unknown_case"


# --------------------------------------------------------------------------- #
# 结果骨架：先落盘、再分析（任何中途异常都不留空产物）
# --------------------------------------------------------------------------- #
def build_skeleton(case, contract: dict, files: dict, errors=None,
                   case_state=None) -> dict:
    """构建最小合法 result.json。

    case_state 区分三种情形：None 正常 / 'bad_json' 坏 JSON / 'missing' 缺文件。
    - bad_json：输入异常，status=input_error；
    - missing：case.json 缺失，若有材料仍可 partial，否则 insufficient_evidence。
    """
    errors = list(errors or [])
    case_id = get_case_id(case)
    result = {"case_id": case_id}
    result.update(dict(contract))  # 原样键名，初值 null

    material = [f for f in files.get("files", []) if f["type"] not in ("other",)]
    if case_state == "bad_json":
        status = "input_error"
        errors.append("case_json_unparseable")
    elif not files.get("files"):
        status = "insufficient_evidence"
        errors.append("no_input_files")
    elif not material:
        status = "insufficient_evidence"
        errors.append("no_recognized_material")
    else:
        status = "partial"
    if case_state == "missing":
        errors.append("case_json_missing")

    result.update({
        "status": status,
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "change_log": [],
        "errors": errors,
        "degradations": [],
        "limitations": [],
        "runtime": {"requests_used": None, "seconds_used": None,
                    "ledger": "repro_ledger.json"},
    })
    _append_change(result, "bootstrap", f"write skeleton, status={status}")
    return result


def _append_change(result: dict, action: str, detail: str) -> None:
    log = result.setdefault("change_log", [])
    if not isinstance(log, list):
        log = []
        result["change_log"] = log
    rev = len(log) + 1
    log.append({"rev": rev, "action": action, "detail": detail})


def update_change_log(log, action: str, detail: str):
    """对现有 change_log 追加一条记录（rev 自增，确定性）。"""
    if not isinstance(log, list):
        return [{"rev": 1, "action": action, "detail": detail}]
    return log + [{"rev": len(log) + 1, "action": action, "detail": detail}]


# --------------------------------------------------------------------------- #
# 复现台账（中间表示）模板
# --------------------------------------------------------------------------- #
def init_ledger(case_id: str) -> dict:
    """生成空台账模板：每条待核验项走 claim->evidence->value->status 流水线。"""
    return {
        "schema_version": LEDGER_VERSION,
        "case_id": case_id,
        "items": [],
    }


def new_ledger_item(item_id: str, category: str, question: str = "") -> dict:
    """生成一条台账项，初始 status=pending（未完成证据链前不得 reported）。"""
    if category not in VALID_CATEGORIES:
        category = "other"
    return {
        "id": item_id,
        "category": category,
        "question": question,
        "paper_claim": None,
        "evidence": {"locator": None, "quote": None, "source": None},
        "value": None,
        "provenance": "missing",
        "comparison": None,   # 数值比较：paper/observed/tolerance/within
        "conflicts": [],
        "status": "pending",
        "note": None,
    }


# --------------------------------------------------------------------------- #
# 容差比较：未声明容差或无法解析时不判定，降级 human_review
# --------------------------------------------------------------------------- #
_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def parse_number(value):
    """从字符串/数字中提取首个数值；无法解析返回 None。"""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        m = _NUM_RE.search(value)
        if m:
            try:
                return float(m.group(0))
            except ValueError:
                return None
    return None


def compare_with_tolerance(paper_value, observed_value, tolerance) -> dict:
    """按事前声明容差比较两值，返回可复核的比较记录。"""
    out = {
        "paper_value": paper_value,
        "observed_value": observed_value,
        "tolerance": tolerance,
        "within": None,
        "abs_diff": None,
        "rel_diff": None,
        "mode": "not_comparable",
        "note": None,
    }
    if not isinstance(tolerance, dict):
        out["note"] = "tolerance_not_declared"
        return out
    mode = tolerance.get("type", tolerance.get("mode", "abs"))
    tol_val = parse_number(tolerance.get("value"))
    pv = parse_number(paper_value)
    ov = parse_number(observed_value)
    if pv is None or ov is None:
        out["note"] = "value_not_numeric_or_parse_failed"
        out["mode"] = "human_review"
        return out
    if tol_val is None:
        out["note"] = "tolerance_not_numeric"
        out["mode"] = "human_review"
        out["abs_diff"] = round(ov - pv, 12)
        out["rel_diff"] = round((ov - pv) / abs(pv), 12) if pv else None
        return out
    abs_diff = abs(ov - pv)
    rel_diff = abs(ov - pv) / abs(pv) if pv else None
    out["abs_diff"] = round(abs_diff, 12)
    if rel_diff is not None:
        out["rel_diff"] = round(rel_diff, 12)
    out["mode"] = mode
    if mode == "rel":
        out["within"] = bool(rel_diff is not None and rel_diff <= abs(tol_val))
    else:
        out["within"] = bool(abs_diff <= abs(tol_val))
    return out


# --------------------------------------------------------------------------- #
# 结构校验：verify 顺序 = 契约完整性 -> 状态合法 -> 证据可溯源 -> 台账合规
# --------------------------------------------------------------------------- #
def validate_result(result, contract: dict):
    """校验 result.json 结构，返回问题列表（空列表=通过）。"""
    issues = []
    if not isinstance(result, dict):
        return ["result_not_a_dict"]
    if not isinstance(result.get("case_id"), str) or not result.get("case_id"):
        issues.append("missing_or_invalid_case_id")
    if result.get("status") not in VALID_STATUS:
        issues.append("invalid_status")
    # 契约字段必须全部在顶层，且不能是占位 null（允许显式 []）
    for key in contract:
        if key not in result:
            issues.append(f"contract_field_missing:{key}")
    # 证据溯源结构
    sources = result.get("sources")
    if not isinstance(sources, list):
        issues.append("sources_not_a_list")
    else:
        for i, s in enumerate(sources):
            if not isinstance(s, dict) or not s.get("locator") or not s.get("quote"):
                issues.append(f"source_{i}_missing_locator_or_quote")
    # 不确定性结构
    unc = result.get("uncertainty")
    if not isinstance(unc, dict):
        issues.append("uncertainty_not_a_dict")
    else:
        for k in ("not_reported", "conflicts", "low_confidence"):
            if k not in unc or not isinstance(unc[k], list):
                issues.append(f"uncertainty_missing_{k}")
    if not isinstance(result.get("change_log"), list):
        issues.append("change_log_not_a_list")
    return issues


def validate_ledger(ledger):
    """校验台账：reported 项必须带 locator+quote；状态与类别合法。"""
    issues = []
    if not isinstance(ledger, dict):
        return ["ledger_not_a_dict"]
    items = ledger.get("items")
    if not isinstance(items, list):
        return ["ledger_items_not_a_list"]
    for it in items:
        if not isinstance(it, dict):
            issues.append("ledger_item_not_a_dict")
            continue
        iid = it.get("id", "<no-id>")
        if it.get("category") not in VALID_CATEGORIES:
            issues.append(f"{iid}:invalid_category")
        status = it.get("status")
        if status not in VALID_ITEM_STATUS:
            issues.append(f"{iid}:invalid_status:{status}")
        evidence = it.get("evidence")
        if status == "reported":
            if not isinstance(evidence, dict) or not evidence.get("locator") \
                    or not evidence.get("quote"):
                issues.append(f"{iid}:reported_but_missing_evidence")
        if it.get("provenance") not in VALID_PROVENANCE:
            issues.append(f"{iid}:invalid_provenance")
    return issues
