#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""输入发现、容错读取与证据抽取。

只依赖 Python 标准库。所有函数确定性执行：同一输入、同一运行顺序，
产出同一份证据列表。
"""
import hashlib
import json
import os
import re

DEFAULT_MAX_BYTES = 2 * 1024 * 1024  # 单文件上限 2MB
QUOTE_MAX_CHARS = 240               # 逐字摘录的最大长度
MAX_PARAS_PER_FILE = 40             # 每份材料最多抽取的段落数

# 被视为"题干/说明"的文件名（不当作科研材料）
_TASK_NAMES = {"task.md", "task.txt", "readme.md", "prompt.md", "prompt.txt"}


def stable_case_id(case, input_dir):
    """优先取 case.json 内的显式 id，否则用输入目录的确定性哈希。"""
    if isinstance(case, dict):
        for key in ("case_id", "id", "challenge_id", "challengeId"):
            value = case.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    digest = hashlib.sha1(os.path.abspath(input_dir).encode("utf-8")).hexdigest()
    return "case-" + digest[:12]


def read_text_safe(path, max_bytes=DEFAULT_MAX_BYTES):
    """按 utf-8-sig -> utf-8 -> latin-1 依次尝试，坏编码降级而不崩溃。"""
    errors = []
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return "", ["cannot stat {}: {}".format(path, exc)]
    if size > max_bytes:
        return "", ["skipped {}: {} bytes > {} limit".format(path, size, max_bytes)]

    text = None
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=encoding) as handle:
                text = handle.read()
            if encoding != "utf-8-sig":
                pass
            break
        except (UnicodeDecodeError, UnicodeError):
            continue
        except Exception as exc:  # 其他 IO 错误，记录后返回
            errors.append("read failed {} ({}): {}".format(path, encoding, exc))
            return "", errors
    if text is None:
        try:
            with open(path, "rb") as handle:
                text = handle.read().decode("latin-1")
            errors.append("decoded {} with latin-1 fallback".format(path))
        except Exception as exc:
            errors.append("read failed {}: {}".format(path, exc))
            return "", errors
    return text, errors


def parse_json_safe(text):
    """容错解析 JSON；失败时尝试截取首个平衡对象，仍失败返回 None。"""
    errors = []
    if not text:
        return None, ["empty text for JSON"]
    try:
        return json.loads(text), errors
    except ValueError as exc:
        errors.append("json parse: {}".format(exc))
    # 降级：定位第一个 '{' 与最后一个 '}' 之间的片段
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            return json.loads(text[start:end + 1]), errors
        except ValueError as exc:
            errors.append("salvage json parse: {}".format(exc))
    return None, errors


def _split_paragraphs(text):
    if not text:
        return []
    parts = re.split(r"\n\s*\n", text)
    out = []
    for part in parts:
        part = part.strip()
        if part:
            out.append(part)
    return out


def _quote(text):
    text = " ".join(text.split())
    if len(text) <= QUOTE_MAX_CHARS:
        return text
    return text[:QUOTE_MAX_CHARS].rstrip() + "…"


def extract_evidence(inv):
    """从材料与 case 抽取 (locator, quote) 证据项。"""
    items = []
    for mat in inv.get("materials", []):
        text = mat.get("text") or ""
        paras = _split_paragraphs(text)[:MAX_PARAS_PER_FILE]
        rel = mat.get("rel", mat.get("path", ""))
        for idx, para in enumerate(paras, start=1):
            items.append({
                "locator": "{}#p{}".format(rel, idx),
                "quote": _quote(para),
                "source": os.path.basename(rel),
                "kind": "paragraph",
            })
        # 若材料是 JSON，同时抽取标量字段作为结构化事实
        if rel.lower().endswith(".json"):
            obj, _ = parse_json_safe(text)
            if isinstance(obj, dict):
                for key in sorted(obj.keys()):
                    value = obj[key]
                    if value is None or isinstance(value, (dict, list)):
                        continue
                    items.append({
                        "locator": "{}#{}".format(rel, key),
                        "quote": "{}: {}".format(key, value),
                        "source": os.path.basename(rel),
                        "kind": "field",
                    })
    # case.json 中的文本字段也进入证据（便于溯源研究问题）
    case = inv.get("case")
    if isinstance(case, dict):
        for key in ("abstract", "content", "description", "task"):
            value = case.get(key)
            if isinstance(value, str) and value.strip():
                items.append({
                    "locator": "case.json#{}".format(key),
                    "quote": _quote(value),
                    "source": "case.json",
                    "kind": "case_field",
                })
    return items


def discover_inputs(input_dir):
    """扫描输入目录，识别 case.json / task.md / 材料，不假设固定文件名。"""
    out = {
        "input_dir": input_dir,
        "exists": os.path.isdir(input_dir),
        "case": None,
        "task": None,
        "task_path": None,
        "materials": [],
        "errors": [],
        "degradations": [],
    }
    if not out["exists"]:
        out["errors"].append("input directory not found: {}".format(input_dir))
        return out

    files = []
    for root, _dirs, names in os.walk(input_dir):
        for name in sorted(names):
            files.append(os.path.join(root, name))
    files.sort()

    for path in files:
        base = os.path.basename(path).lower()
        if base == "case.json":
            text, errs = read_text_safe(path)
            out["errors"].extend(errs)
            obj, jerrs = parse_json_safe(text)
            out["errors"].extend(jerrs)
            if isinstance(obj, dict):
                out["case"] = obj
            else:
                out["degradations"].append(
                    "{} is not a JSON object".format(_rel(path, input_dir)))
        elif base in _TASK_NAMES:
            text, errs = read_text_safe(path)
            out["errors"].extend(errs)
            out["task"] = text
            out["task_path"] = _rel(path, input_dir)
        else:
            text, errs = read_text_safe(path)
            out["errors"].extend(errs)
            out["materials"].append({
                "path": path,
                "rel": _rel(path, input_dir),
                "text": text,
                "errors": errs,
            })
    return out


def _rel(path, base):
    try:
        return os.path.relpath(path, base).replace(os.sep, "/")
    except ValueError:
        return path
