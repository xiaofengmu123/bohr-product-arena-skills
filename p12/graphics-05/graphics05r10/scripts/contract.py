#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""contract.py — 契约优先层。

职责：
1. 容错地发现 /input 下的 case.json / task.md 与材料文件；
2. 解析 case.json，回显 output_contract 的全部键（不改名、不删键）；
3. 生成合法的 result.json 骨架（status=partial），供 init 在 3 分钟内落盘。

设计取舍（与线性 pipeline 的差异）：本层把「输出契约回显」作为第 0 步，
后续所有步骤都以这里发现的字段清单（runtime.case_keys）为准；未知键被保留
并用类型匹配的占位符填充，校验器据此逐键核对，缺键即报错。
"""

import datetime
import json
import os

# 常见材料扩展名（含数据文件与图稿图像）
MATERIAL_EXTS = {
    ".pdf", ".png", ".jpg", ".jpeg", ".svg", ".csv", ".txt", ".md",
    ".xlsx", ".xls", ".json", ".xy", ".dat", ".asc", ".raw",
    ".tif", ".tiff", ".bmp", ".webp",
}

# 默认结果字段；output_contract 里额外的键会被回显并叠加进来。
DEFAULT_FIELDS = {
    "case_id": "unknown",
    "status": "partial",
    "primary_outputs": [],
    "editable_source_files": [],
    "export_files": [],
    "provenance": [],
    "evidence_map": [],
    "sources": [],
    "uncertainty": [],
    "pending_human": [],
    "errors": [],
    "degradations": [],
    "change_log": [],
    "runtime": {},
}

CONTRACT_KEY_CANDIDATES = (
    "output_contract", "outputContract", "outputs", "contract", "deliverables",
)

CASE_ID_KEYS = ("case_id", "caseId", "id", "challenge_id", "challengeId")


def now_iso():
    """返回 UTC ISO8601 时间串（秒级）。"""
    return datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def load_json(path):
    """容错读取 JSON：utf-8-sig / utf-8 / gb18030 依次尝试，失败返回 None。"""
    if not path or not os.path.exists(path):
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            with open(path, "r", encoding=enc) as fh:
                text = fh.read()
            if not text.strip():
                return None
            return json.loads(text)
        except (UnicodeDecodeError, json.JSONDecodeError, OSError):
            continue
    return None


def load_text(path, max_bytes=2 * 1024 * 1024):
    """容错读取文本；超限或不可解码时返回 (None, 原因)。"""
    if not path or not os.path.exists(path):
        return None, "missing"
    try:
        size = os.path.getsize(path)
    except OSError:
        size = 0
    if size > max_bytes:
        return None, "too_large(%d bytes)" % size
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), None
        except (UnicodeDecodeError, OSError):
            continue
    return None, "undecodable"


def save_json(path, obj):
    """写 JSON（ensure_ascii=False，缩进 2），先建目录。"""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    return path


def discover_inputs(input_dir):
    """扫描输入目录，返回 (case_path, task_path, materials, warnings)。"""
    input_dir = input_dir or "/input"
    case_path, task_path = None, None
    materials, warnings = [], []
    if not os.path.isdir(input_dir):
        return None, None, [], ["输入目录不存在: %s" % input_dir]
    try:
        names = sorted(os.listdir(input_dir))
    except OSError as exc:
        return None, None, [], ["无法列举输入目录: %s" % exc]
    for name in names:
        if name.startswith("."):
            continue
        path = os.path.join(input_dir, name)
        if not os.path.isfile(path):
            continue
        low = name.lower()
        if low == "case.json":
            case_path = path
        elif low == "task.md":
            task_path = path
        elif os.path.splitext(low)[1] in MATERIAL_EXTS:
            materials.append(path)
    if case_path is None:
        warnings.append("未找到 case.json")
    if task_path is None:
        warnings.append("未找到 task.md")
    return case_path, task_path, materials, warnings


def extract_case_id(case):
    """从 case.json 提取案例标识；失败返回 unknown。"""
    if not isinstance(case, dict):
        return "unknown"
    for key in CASE_ID_KEYS:
        value = case.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (int, float)):
            return str(value)
    return "unknown"


def extract_contract(case):
    """提取 output_contract：返回 {found, keys, raw}。"""
    if not isinstance(case, dict):
        return {"found": False, "keys": [], "raw": None}
    raw = None
    for key in CONTRACT_KEY_CANDIDATES:
        if key in case and case[key] is not None:
            raw = case[key]
            break
    if isinstance(raw, dict):
        keys = sorted(raw.keys())
    elif isinstance(raw, list):
        keys = sorted({k for item in raw if isinstance(item, dict) for k in item})
    else:
        keys = []
    return {"found": raw is not None, "keys": keys, "raw": raw}


def _placeholder(value):
    """给契约值生成类型匹配的占位符：dict 递归回显子键，list 空数组，标量 null/''。"""
    if isinstance(value, dict):
        return {k: _placeholder(v) for k, v in value.items()}
    if isinstance(value, list):
        return []
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return None
    return ""


def read_task_summary(task_path):
    """读 task.md，返回截断摘要（无副作用）。"""
    if not task_path:
        return ""
    text, err = load_text(task_path)
    if err or not text:
        return ""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return "\n".join(lines[:40])


def build_skeleton(case, task_path, case_path, materials, warnings, started_at=None):
    """构造 result.json 骨架：回显契约 + 默认字段 + 诚实的 uncertainty。"""
    started_at = started_at or now_iso()
    contract = extract_contract(case)
    case_id = extract_case_id(case)
    result = dict(DEFAULT_FIELDS)
    result["case_id"] = case_id
    result["runtime"] = {
        "started_at": started_at,
        "case_keys": contract["keys"],
        "contract_found": contract["found"],
        "materials": [os.path.basename(m) for m in materials],
        "warnings": list(warnings),
        "task_summary": read_task_summary(task_path),
    }
    # 回显 output_contract 里尚未出现的键，保持原键名、不删除
    if isinstance(contract["raw"], dict):
        for key, value in contract["raw"].items():
            if key not in result:
                result[key] = _placeholder(value)
    result["change_log"].append({
        "time": started_at,
        "action": "init",
        "detail": ("初始化 result.json 骨架；contract_found=%s，回显字段 %d 个，"
                   "材料 %d 个" % (contract["found"], len(contract["keys"]),
                                   len(materials))),
    })
    if not contract["found"]:
        result["uncertainty"].append({
            "item": "output_contract",
            "reason": "case.json 未声明 output_contract（或键名非预期）",
            "impact": "无法确知必填字段，按本包默认契约输出",
            "mitigation": "已回填默认字段并记录 case_keys，等待契约补全",
        })
    if case_id == "unknown":
        result["uncertainty"].append({
            "item": "case_id",
            "reason": "case.json 未提供案例标识",
            "impact": "无法关联评测案例",
            "mitigation": "补足 case_id 后重跑 init",
        })
    if not materials:
        result["uncertainty"].append({
            "item": "materials",
            "reason": "输入目录未发现材料文件",
            "impact": "无可审计的图稿/数据，status 保持 partial",
            "mitigation": "补齐材料后重跑 audit",
        })
    if warnings:
        for w in warnings:
            result["uncertainty"].append({
                "item": "input", "reason": w,
                "impact": "部分输入缺失", "mitigation": "补齐后重跑",
            })
    if case_path is None and not os.path.isdir(os.path.dirname(case_path or "/input")):
        result["errors"].append("输入目录不可访问，无法回显契约")
    return result


def build_workbook_skeleton(case, task_path, case_path, materials, warnings,
                            started_at=None):
    """构造 workbook.json 骨架：contract/audit/data_summary/plan 四个视图。"""
    started_at = started_at or now_iso()
    contract = extract_contract(case)
    return {
        "version": "3.0.0",
        "case_id": extract_case_id(case),
        "contract": {
            "found": contract["found"],
            "keys": contract["keys"],
            "raw": contract["raw"] if isinstance(contract["raw"], dict) else {},
        },
        "sources": [],
        "data_summary": {"materials": [os.path.basename(m) for m in materials],
                         "numeric_series": [], "images": []},
        "audit": {"checks": [], "xrd_rule_version": "1.0"},
        "plan": {
            "size": {"width": 1600, "height": 1000},
            "xaxis": {"label": "2θ (degree)", "min": None, "max": None},
            "yaxis": {"label": "Intensity (a.u.)"},
            "series": [],
            "annotations": [],
            "legend": [],
            "title": "",
            "notes": [],
        },
        "runtime": {"started_at": started_at, "warnings": list(warnings)},
    }


if __name__ == "__main__":
    # 无参数直接运行：打印帮助式说明，退出 0，便于人工快速检查本层可用。
    print("contract.py 是契约优先层，供 main.py init/audit 调用；"
          "请使用 python scripts/main.py --help 查看子命令。")
