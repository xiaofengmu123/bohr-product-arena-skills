# -*- coding: utf-8 -*-
"""common.py — 个人科研插件 Skill 的共享工具（仅 Python 标准库）。

职责边界：
  * 输入发现与鲁棒读取（不假设固定文件名/键名）；
  * 证据定位与逐字片段抽取；
  * 结果骨架、确定性落盘、状态判定所需的机械步骤。

本文件不做业务判断，不编造结论。需要"理解材料"的内容由调用 Agent 完成，
脚本只保证：坏输入不崩溃、契约字段不缺失、证据可回指、重复运行结果一致。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import time

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"
MAX_FILE_BYTES = 2 * 1024 * 1024
TEXT_EXTS = {".md", ".txt", ".json", ".jsonl", ".csv", ".tsv", ".yaml",
             ".yml", ".tex", ".bib", ".log", ".xml", ".html"}


def utcnow_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_dir(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path


def read_bytes(path: str, max_bytes: int = MAX_FILE_BYTES):
    """读取原始字节；超大或读取失败返回 (None, error)。"""
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return None, "stat_failed:%s" % exc
    if size > max_bytes:
        return None, "too_large:%d>%d" % (size, max_bytes)
    try:
        with open(path, "rb") as fh:
            return fh.read(), None
    except OSError as exc:
        return None, "read_failed:%s" % exc


def decode_text(raw: bytes):
    """按 utf-8-sig -> utf-8 -> gbk(replace) -> latin-1(replace) 降级解码。"""
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return raw.decode(enc), enc, False
        except UnicodeDecodeError:
            continue
    try:
        return raw.decode("gbk", errors="replace"), "gbk(replace)", True
    except Exception:
        return raw.decode("latin-1", errors="replace"), "latin-1(replace)", True


def read_text(path: str, max_bytes: int = MAX_FILE_BYTES):
    """返回 (text, error, encoding, degraded)。error 非 None 时 text 为 None。"""
    raw, err = read_bytes(path, max_bytes)
    if err:
        return None, err, None, None
    text, enc, degraded = decode_text(raw)
    return text, None, enc, degraded


def _strip_json_comments(text: str) -> str:
    cleaned = re.sub(r"^\s*//.*$|^\s*#.*$", "", text, flags=re.MULTILINE)
    cleaned = re.sub(r"/\*.*?\*/", "", cleaned, flags=re.DOTALL)
    cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
    return cleaned


def load_json_loose(path: str, max_bytes: int = MAX_FILE_BYTES):
    """鲁棒读取 JSON：容忍 BOM、行注释、块注释、尾随逗号。失败返回 (None, error)。"""
    text, err, _enc, _deg = read_text(path, max_bytes)
    if err:
        return None, err
    text = text.lstrip("\ufeff")
    try:
        return json.loads(text), None
    except json.JSONDecodeError:
        pass
    try:
        return json.loads(_strip_json_comments(text)), None
    except json.JSONDecodeError as exc:
        return None, "json_parse_failed:%s" % exc


def dump_json(path: str, obj) -> str:
    """确定性落盘：sort_keys=True、utf-8、临时文件 + os.replace 原子替换。"""
    ensure_dir(os.path.dirname(path) if os.path.dirname(path) else ".")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)
    return path


def write_text(path: str, content: str) -> str:
    ensure_dir(os.path.dirname(path) if os.path.dirname(path) else ".")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.replace(tmp, path)
    return path


def rel_path(root: str, path: str) -> str:
    try:
        return os.path.relpath(path, root).replace(os.sep, "/")
    except ValueError:
        return os.path.basename(path)


def stable_id(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:16]


def discover_inputs(input_dir: str):
    """扫描输入目录（浅层递归一层），返回 (items, errors, degradations)。

    item = {path, rel, name, size, kind}；kind ∈ {case, task, material, other}。
    """
    items, errors, degradations = [], [], []
    if not os.path.isdir(input_dir):
        return [], ["input_dir_missing:%s" % input_dir], []
    try:
        top = sorted(os.listdir(input_dir))
    except OSError as exc:
        return [], ["listdir_failed:%s" % exc], []

    def add(p: str, rel: str):
        name = os.path.basename(p)
        if name.startswith("."):
            return
        if not os.path.isfile(p):
            return
        try:
            size = os.path.getsize(p)
        except OSError:
            return
        lower = name.lower()
        if lower == "case.json":
            kind = "case"
        elif lower in ("task.md", "task.txt"):
            kind = "task"
        elif lower.startswith("materials") or "/materials/" in "/" + rel.replace(os.sep, "/"):
            kind = "material"
        elif os.path.splitext(lower)[1] in TEXT_EXTS:
            kind = "material"
        else:
            kind = "other"
        items.append({"path": p, "rel": rel, "name": name, "size": size, "kind": kind})
        if size > MAX_FILE_BYTES:
            degradations.append("skip_too_large:%s(%dB)" % (rel, size))

    for name in top:
        p = os.path.join(input_dir, name)
        if os.path.isdir(p):
            try:
                subs = sorted(os.listdir(p))
            except OSError:
                continue
            for sub in subs:
                sp = os.path.join(p, sub)
                if os.path.isfile(sp):
                    add(sp, rel_path(input_dir, sp))
        else:
            add(p, rel_path(input_dir, p))
    return items, errors, degradations


def load_case_and_task(input_dir: str):
    """读取 case.json 与 task.md，返回 (case_obj, task_text, meta, errors, degradations)。

    meta = {case_id, challenge_id, title, has_contract, contract}。
    """
    items, errors, degradations = discover_inputs(input_dir)
    case_obj, task_text = None, None
    case_path, task_path = None, None
    for it in items:
        if it["kind"] == "case" and case_path is None:
            case_path = it["path"]
        if it["kind"] == "task" and task_path is None:
            task_path = it["path"]

    if case_path:
        obj, err = load_json_loose(case_path)
        if err:
            errors.append("case_json:%s" % err)
            degradations.append("case_json_unreadable:%s" % err)
        else:
            case_obj = obj if isinstance(obj, dict) else None
            if case_obj is None:
                errors.append("case_json_not_object")

    if task_path:
        text, err, enc, degraded = read_text(task_path)
        if err:
            errors.append("task_read:%s" % err)
            degradations.append("task_unreadable:%s" % err)
        else:
            task_text = text
            if degraded:
                degradations.append("task_encoding_degraded:%s" % enc)

    # 元信息与契约
    contract = None
    if isinstance(case_obj, dict):
        for key in ("output_contract", "outputContract", "contract"):
            if isinstance(case_obj.get(key), dict):
                contract = case_obj[key]
                break
    case_id = None
    if isinstance(case_obj, dict):
        case_id = case_obj.get("case_id") or case_obj.get("id") or case_obj.get("challenge_id")
    challenge_id = None
    if isinstance(case_obj, dict):
        challenge_id = case_obj.get("challenge_id") or case_obj.get("id")
    if not case_id:
        basis = (task_text or "") + json.dumps(case_obj or {}, ensure_ascii=False, sort_keys=True)
        case_id = "derived-" + stable_id(basis)
    title = None
    if isinstance(case_obj, dict):
        title = case_obj.get("title") or case_obj.get("title_zh")
    meta = {
        "case_id": case_id,
        "challenge_id": challenge_id,
        "title": title,
        "has_contract": contract is not None,
        "contract": contract or {},
        "case_path": rel_path(input_dir, case_path) if case_path else None,
        "task_path": rel_path(input_dir, task_path) if task_path else None,
    }
    return case_obj, task_text, meta, errors, degradations


def split_blocks(text: str, source_rel: str, max_block: int = 4000):
    """按空行切段，返回候选证据列表 [{source, locator, quote, char_count}]。"""
    blocks = []
    lines = text.splitlines()
    cur, start = [], 1
    for i, line in enumerate(lines, 1):
        if not line.strip():
            if cur:
                blocks.append(_make_block(cur, start, i - 1, source_rel, max_block))
                cur, start = [], i + 1
        else:
            cur.append(line.rstrip())
    if cur:
        blocks.append(_make_block(cur, start, len(lines), source_rel, max_block))
    return blocks


def _make_block(cur, start, end, source_rel, max_block):
    quote = "\n".join(cur).strip()
    if len(quote) > max_block:
        quote = quote[:max_block]
    loc = "%s#L%d" % (source_rel, start) if start == end else "%s#L%d-L%d" % (source_rel, start, end)
    return {"source": source_rel, "locator": loc, "quote": quote, "char_count": len(quote)}


def extract_evidence_candidates(input_dir: str, work_dir: str):
    """从材料文本抽取段落级候选证据，写 work/evidence_candidates.json。

    返回 (candidates, errors, degradations)。
    """
    items, errors, degradations = discover_inputs(input_dir)
    candidates, sources = [], {}
    for it in items:
        if it["kind"] != "material":
            continue
        text, err, enc, degraded = read_text(it["path"])
        if err:
            degradations.append("material_unreadable:%s:%s" % (it["rel"], err))
            continue
        if degraded:
            degradations.append("material_encoding_degraded:%s:%s" % (it["rel"], enc))
        candidates.extend(split_blocks(text, it["rel"]))
        sources[it["rel"]] = {"name": it["name"], "size": it["size"], "encoding": enc}
    out = {
        "generated_at": utcnow_iso(),
        "candidate_count": len(candidates),
        "candidates": candidates,
        "sources": sources,
    }
    dump_json(os.path.join(work_dir, "evidence_candidates.json"), out)
    return candidates, errors, degradations


def load_source_texts(input_dir: str):
    """加载全部材料文本，返回 {rel: text}，供证据逐字校验。"""
    items, _e, _d = discover_inputs(input_dir)
    texts = {}
    for it in items:
        if it["kind"] != "material":
            continue
        text, err, _enc, _deg = read_text(it["path"])
        if err is None and text is not None:
            texts[it["rel"]] = text
    return texts


def normalize_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def parse_locator(loc: str):
    """解析 'path#L3' / 'path#L3-L5' / 'path'，返回 (path, start, end)。"""
    m = re.match(r"^(.*?)(?:#L(\d+)(?:-L?(\d+))?)?$", (loc or "").strip())
    if not m:
        return (loc or "").strip(), None, None
    path = m.group(1).strip()
    start = int(m.group(2)) if m.group(2) else None
    end = int(m.group(3)) if m.group(3) else start
    return path, start, end


def verify_quote(source_text: str, quote: str) -> bool:
    """逐字校验：归一化空白后，quote 必须是 source 的子串。"""
    return normalize_ws(quote) in normalize_ws(source_text)


def load_work_json(work_dir: str, name: str):
    p = os.path.join(work_dir, name)
    if not os.path.isfile(p):
        return None
    obj, err = load_json_loose(p)
    if err:
        return {"_error": err}
    return obj
