# -*- coding: utf-8 -*-
"""科研协作插件生成 Skill 的安全 I/O、契约回填与证据溯源工具。

仅依赖 Python 标准库。所有读取都做编码/体积/损坏容错，任何错误都
以可记录的字符串返回而不是抛异常，保证主流程能继续并写出合法结果。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

MAX_FILE_BYTES = 2 * 1024 * 1024
TEXT_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "latin-1")

# 挑战无显式 output_contract 时，按交付要求回填的默认三件套。
DEFAULT_CONTRACT = {
    "plugin_files": None,
    "sample_and_usage_artifacts": None,
    "readme": None,
}

# 常见的契约/案例字段别名，避免对固定键名的假设。
CONTRACT_KEYS = (
    "output_contract", "outputContract", "output_schema", "outputSchema",
    "contract", "result_schema", "required_outputs",
)
CASE_ID_KEYS = ("case_id", "caseId", "challenge_id", "challengeId", "id")
ITEMS_KEYS = ("items", "records", "entries", "screening_results", "decisions",
              "figures", "data", "materials", "results")


class Material:
    """一份输入材料的读取结果：正文或失败原因，二者只取其一。"""

    __slots__ = ("path", "text", "error", "skipped")

    def __init__(self, path, text=None, error=None, skipped=False):
        self.path = str(path)
        self.text = text
        self.error = error
        self.skipped = skipped

    def ok(self):
        return self.text is not None


def read_text_safe(path):
    """读取文本：BOM/坏编码降级，超大文件跳过，均不抛异常。"""
    p = Path(path)
    if not p.exists():
        return Material(path, error="missing")
    try:
        size = p.stat().st_size
    except OSError as exc:
        return Material(path, error="stat_failed: %s" % exc)
    if size > MAX_FILE_BYTES:
        return Material(path, error="oversize(%d bytes)" % size, skipped=True)
    data = p.read_bytes()
    last_err = None
    for enc in TEXT_ENCODINGS:
        try:
            return Material(path, text=data.decode(enc))
        except (UnicodeDecodeError, LookupError) as exc:
            last_err = exc
    # 最后兜底：latin-1 永不失败，但内容可能含替换噪声，需在 degradations 标注。
    return Material(path, text=data.decode("latin-1", errors="replace"),
                    error="fallback_decode(%s)" % last_err)


def load_json_safe(path):
    """读取 JSON；损坏时返回 (None, [错误描述])，绝不崩溃。"""
    mat = read_text_safe(path)
    if not mat.ok():
        return None, [mat.error or "missing"]
    try:
        return json.loads(mat.text), []
    except json.JSONDecodeError as exc:
        return None, ["bad_json: %s" % exc]


def iter_input_files(input_dir):
    """遍历输入目录下可能含材料的文本/表格/JSON 文件（单层 + materials/ 单层）。"""
    root = Path(input_dir)
    if not root.exists():
        return
    seen = set()
    for p in sorted(root.iterdir()):
        if p.is_file() and p.suffix.lower() in {".md", ".json", ".csv", ".tsv", ".txt", ".yaml", ".yml"}:
            seen.add(p)
    materials = root / "materials"
    if materials.is_dir():
        for p in sorted(materials.iterdir()):
            if p.is_file():
                seen.add(p)
    for p in sorted(seen, key=lambda x: str(x)):
        yield p


def find_case_id(data):
    if isinstance(data, dict):
        for k in CASE_ID_KEYS:
            v = data.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
            if isinstance(v, int):
                return str(v)
    return None


def find_output_contract(data):
    if isinstance(data, dict):
        for k in CONTRACT_KEYS:
            v = data.get(k)
            if isinstance(v, dict) and v:
                return v
    return None


def find_items(data):
    """从 case.json 结构中提取条目列表（列表或 dict 都可）。"""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in ITEMS_KEYS:
            v = data.get(k)
            if isinstance(v, list):
                return v
            if isinstance(v, dict):
                # 形如 {"items": {"A1": {...}}} 的情况
                return list(v.values())
    return None


def _null_for(value):
    """按契约/结构递归填 null（数组填 []），不猜测具体值。"""
    if isinstance(value, dict):
        if value.get("type") == "array":
            return []
        if "type" in value:  # 类型描述符视为叶子，不再展开
            return None
        return {k: _null_for(v) for k, v in value.items()}
    if isinstance(value, list):
        return []
    return None


def echo_contract(contract):
    """回填契约键：有契约原样回填其键（缺值 null/[]），无契约用默认三件套。"""
    if isinstance(contract, dict) and contract:
        return {k: _null_for(v) for k, v in contract.items()}
    return dict(DEFAULT_CONTRACT)


def fill_contract_values(echoed, outputs, extra=None):
    """把已产出的路径/计数填回契约键；无法对应的键保持 null，不猜值。"""
    extra = extra or {}

    def guess(key):
        k = str(key).lower()
        if k in extra:
            return extra[k]
        if ("plugin" in k) or ("skill" in k):
            return outputs.get("plugin_skill")
        if "readme" in k:
            return outputs.get("readme")
        if ("evidence" in k) or ("map" in k):
            return outputs.get("evidence_map")
        if ("artifact" in k) or ("sample" in k) or ("usage" in k) or ("merged" in k) or ("table" in k):
            return outputs.get("artifact")
        return None

    filled = {}
    for k, v in echoed.items():
        filled[k] = guess(k)
        if filled[k] is None:
            filled[k] = v
    return filled


def _line_of(text, idx):
    return text.count("\n", 0, idx) + 1


def locate_and_quote(text, needle, rel_path, max_quote=240):
    """在文本中定位 needle，返回 (locator, 逐字引用片段)；找不到返回 (None, None)。"""
    if not text or not needle:
        return None, None
    idx = text.find(needle)
    if idx < 0:
        return None, None
    start = max(0, idx - 40)
    end = min(len(text), idx + len(needle) + 80)
    snippet = text[start:end].replace("\n", " ").strip()
    if len(snippet) > max_quote:
        snippet = snippet[:max_quote] + "…"
    return "%s#L%d" % (rel_path, _line_of(text, idx)), snippet


def canonical_decision(value):
    """把自由文本决策归一到 include/exclude/discuss；无法判断返回 None。"""
    if value is None:
        return None
    s = str(value).strip().lower()
    if s in {"include", "in", "yes", "y", "留", "纳入", "保留", "入选", "1",
             "true", "接受", "同意", "是", "√", "✓", "relevant", "相关"}:
        return "include"
    if s in {"exclude", "ex", "no", "n", "排除", "剔除", "不纳入", "0",
             "false", "拒绝", "否", "×", "✗", "irrelevant", "不相关"}:
        return "exclude"
    if s in {"discuss", "maybe", "unclear", "?", "讨论", "不确定", "待定", "存疑"}:
        return "discuss"
    return None


def kebab(name):
    """转 ASCII kebab-case（DSH 要求 name 为 kebab-case）。非 ASCII 字符被剥离。"""
    s = re.sub(r"[^0-9a-z]+", "-", str(name).strip().lower())
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return s or "research-collab-plugin"


PATTERN_SLUG = {
    "screening_merge": "collab-screening",
    "figure_review": "collab-figure-review",
    "handoff": "collab-handoff",
}


def plugin_name(title, pattern):
    """优先用标题的 ASCII kebab 形式，否则回退到模式化英文名。"""
    kb = kebab(title)
    if kb and kb != "research-collab-plugin":
        return kb
    return PATTERN_SLUG.get(pattern, "collab-handoff")


def now_iso():
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
