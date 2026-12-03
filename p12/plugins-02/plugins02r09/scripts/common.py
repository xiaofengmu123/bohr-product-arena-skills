"""科研协作插件题目的共享工具库（仅标准库）。

职责：
- 容错地发现并读取 /input 下的材料（case.json、task.md、其他材料文件）
- 解析 JSON / 文本，容忍 BOM、坏编码、坏 JSON
- 推断 case_id、场景、协作成员
- 抽取证据片段（locator + 逐字 quote）
- 提供稳定的写入工具（utf-8、原子性、缺省目录）
"""

import json
import os
import re
import time
import hashlib

MAX_FILE_BYTES = 2 * 1024 * 1024          # 单文件 2MB 上限，超限跳过
MAX_QUOTE = 400                            # 证据逐字片段最长字符数
TEXT_EXT = {".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".gif", ".svg", ".pdf"}


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def read_bytes(path):
    """读取文件原始字节；超过上限返回 None。"""
    try:
        size = os.path.getsize(path)
    except OSError:
        return None, "unreadable"
    if size > MAX_FILE_BYTES:
        return None, "too_large(%d bytes)" % size
    try:
        with open(path, "rb") as fh:
            return fh.read(), None
    except OSError as exc:
        return None, str(exc)


def read_text(path):
    """以 utf-8-sig 读取文本，坏字节以 U+FFFD 替换，绝不抛异常。"""
    raw, err = read_bytes(path)
    if raw is None:
        return None, err
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), None
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace"), "decoded_with_replacement"


def read_json(path):
    """读取并解析 JSON；BOM/坏 JSON 都降级为 (None, error)。"""
    text, err = read_text(path)
    if text is None:
        return None, err
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return None, "bad_json:%s" % exc
    except Exception as exc:  # noqa: BLE001
        return None, "parse_error:%s" % exc


def stable_id(value):
    """把任意键值规范为稳定的字符串 ID。"""
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return hashlib.sha1(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]
    return str(value).strip()


def quote_snippet(text, limit=MAX_QUOTE):
    """把文本截成可放进 evidence_map 的逐字片段。"""
    if text is None:
        return ""
    text = str(text)
    if len(text) <= limit:
        return text
    return text[:limit] + "…"


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)
    return path


def write_text(path, text):
    """写 UTF-8 文本（BOM 不添加；中文在 Windows 下也不会被误写为 ANSI）。"""
    ensure_dir(os.path.dirname(path) or ".")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)
    return path


def write_json(path, obj):
    return write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def list_files(root):
    """递归列出 root 下的文件（相对路径），返回 [(rel, abs)]。"""
    out = []
    if not os.path.isdir(root):
        return out
    for base, _dirs, names in os.walk(root):
        for name in names:
            abs_path = os.path.join(base, name)
            rel = os.path.relpath(abs_path, root)
            out.append((rel.replace(os.sep, "/"), abs_path))
    out.sort()
    return out


def is_text_rel(rel):
    return os.path.splitext(rel)[1].lower() in TEXT_EXT


def is_image_rel(rel):
    return os.path.splitext(rel)[1].lower() in IMAGE_EXT


def load_input(input_dir):
    """发现并读取输入目录。返回 dict：
    case_id, task, case, contract, materials, errors, degradations
    """
    errors, degradations = [], []
    task = None
    case = None
    contract = None
    materials = []

    files = list_files(input_dir)
    for rel, abs_path in files:
        low = rel.lower()
        if low.endswith("task.md"):
            text, err = read_text(abs_path)
            if err:
                degradations.append({"file": rel, "issue": err})
            task = text
            materials.append({"rel": rel, "kind": "task", "data": text, "error": err})
            continue
        if low.endswith("case.json"):
            data, err = read_json(abs_path)
            if err:
                degradations.append({"file": rel, "issue": err})
                # 坏 JSON 也要保留原文，供人工检查
                raw_text, _ = read_text(abs_path)
                case = {"_raw": raw_text, "_error": err}
            else:
                case = data
            materials.append({"rel": rel, "kind": "case", "data": case, "error": err})
            continue
        # 其他文本材料
        if is_text_rel(rel):
            data, err = read_text(abs_path)
            if err:
                degradations.append({"file": rel, "issue": err})
            materials.append({"rel": rel, "kind": "material_text", "data": data, "error": err})
            continue
        # 图片材料只登记，不读取内容（由 Agent/后续脚本按需查看）
        if is_image_rel(rel):
            materials.append({"rel": rel, "kind": "material_image", "data": None, "error": None})
            continue
        degradations.append({"file": rel, "issue": "unknown_file_type_skipped"})

    if files and task is None and not any(m["kind"] == "case" for m in materials):
        degradations.append({"file": "*", "issue": "no_task_or_case_among_present_files"})

    # case_id：优先 case.id / case.case_id，其次 challenge_id，再次 task.md 里的 challenge_id，最后目录名
    case_id = _extract_case_id(case, task, input_dir)

    # output_contract：优先 case.json 的 output_contract，其次 task.md 显式段落，缺省 None
    contract = _extract_contract(case, task)

    return {
        "case_id": case_id,
        "task": task,
        "case": case,
        "contract": contract,
        "materials": materials,
        "errors": errors,
        "degradations": degradations,
    }


def _extract_case_id(case, task, input_dir):
    if isinstance(case, dict):
        for key in ("id", "case_id", "challenge_id", "challengeId", "armiId", "armi_id"):
            if isinstance(case.get(key), str) and case[key]:
                return case[key]
    if isinstance(task, str):
        m = re.search(r"challenge_id[：:]\s*`?([A-Za-z0-9._-]+)`?", task)
        if m:
            return m.group(1)
        m = re.search(r"challenge-([A-Za-z0-9_-]+)", task)
        if m:
            return m.group(0)
    return "collab-" + os.path.basename(os.path.abspath(input_dir)) or "collab"


def _extract_contract(case, task):
    if isinstance(case, dict):
        for key in ("output_contract", "outputContract"):
            if isinstance(case.get(key), dict):
                return case[key]
    if isinstance(task, str):
        m = re.search(r"输出契约|output_contract|outputContract", task, re.IGNORECASE)
        if m:
            # 只返回一个提示，具体字段由 Agent 判定；这里不伪造字段
            return {"__noted_in_task__": True}
    return None


def pick(obj, keys, default=None):
    """从 dict 中按顺序取第一个非空值。"""
    if not isinstance(obj, dict):
        return default
    for key in keys:
        if key in obj and obj[key] not in (None, "", [], {}):
            return obj[key]
    return default


def member_keys(obj):
    """尝试从 dict 里识别『成员/评审者』键名，返回 [(label, value)]。"""
    if not isinstance(obj, dict):
        return []
    labels = ("member", "成员", "reviewer", "评审", "author", "作者", "person", "user",
              "screener", "researcher", "student", "peer")
    out = []
    for key, value in obj.items():
        if not isinstance(key, str):
            continue
        kl = key.lower()
        if any(lb in kl for lb in labels):
            out.append((key, value))
    return out
