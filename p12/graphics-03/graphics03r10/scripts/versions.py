#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""versions.py — 连续版本保护与工作区持久化（仅标准库）。

职责：
  1. 维护 /app/work 下的版本工作区（original/versions/diffs/patches）；
  2. 每次成功 patch 后提交一个不可变的快照，写入 journal.json；
  3. 生成相邻版本之间的统一 diff；
  4. 支持按版本号检出（回滚）；
  5. 提供可复用的小工具（读/写 JSON 与文本、时间戳、文件摘要）。

版本号：v000 固定为只读原始基线；此后每次 patch 递增 v001、v002 …。
原始输入永不覆盖：全部修改都发生在副本上（copy-on-write）。
"""

import difflib
import hashlib
import json
import os
import shutil
from datetime import datetime, timezone


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def read_text_safe(path, max_bytes=2 * 1024 * 1024):
    if not os.path.exists(path):
        return None, "文件不存在: %s" % path
    try:
        if os.path.getsize(path) > max_bytes:
            return None, "文件超过 %d 字节，跳过: %s" % (max_bytes, path)
        with open(path, "r", encoding="utf-8-sig") as f:
            return f.read(), None
    except Exception as e:
        return None, str(e)


def write_text(path, text):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read_json_safe(path):
    if not os.path.exists(path):
        return None, "文件不存在: %s" % path
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f), None
    except Exception as e:
        return None, str(e)


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- 工作区

def ensure_work(work):
    for d in ("original", "versions", "diffs", "patches"):
        os.makedirs(os.path.join(work, d), exist_ok=True)
    return work


def journal_path(work):
    return os.path.join(work, "journal.json")


def load_journal(work):
    j, _ = read_json_safe(journal_path(work))
    if not isinstance(j, dict):
        return {"versions": [], "current": None}
    return j


def save_journal(work, journal):
    save_json(journal_path(work), journal)


def snap_dir(work, vnum):
    return os.path.join(work, "versions", vnum)


def snapshot_path(work, vnum):
    return os.path.join(snap_dir(work, vnum), "figure.svg")


def _next_version(journal):
    seqs = [v.get("seq", -1) for v in journal.get("versions", [])]
    seq = (max(seqs) + 1) if seqs else 0
    return seq, "v%03d" % seq


def commit_version(work, src_path, parent, message, ops=None, evidence_refs=None):
    """把 src_path 复制为不可变快照并登记进 journal；返回 (entry, journal)。"""
    ensure_work(work)
    journal = load_journal(work)
    seq, vnum = _next_version(journal)
    dst = snapshot_path(work, vnum)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src_path, dst)
    diff_text = ""
    if parent:
        p_src = snapshot_path(work, parent)
        if os.path.exists(p_src):
            a, _ = read_text_safe(p_src)
            b, _ = read_text_safe(dst)
            diff_text = "".join(difflib.unified_diff(
                a.splitlines(keepends=True), b.splitlines(keepends=True),
                fromfile=parent, tofile=vnum))
            diff_path = os.path.join(work, "diffs", "%s-%s.diff" % (parent, vnum))
            write_text(diff_path, diff_text)
    entry = {
        "version": vnum,
        "seq": seq,
        "parent": parent,
        "time": now_iso(),
        "message": message or "",
        "ops": ops or [],
        "evidence_refs": evidence_refs or [],
        "snapshot": dst,
        "sha256": sha256_file(dst),
    }
    journal["versions"].append(entry)
    journal["current"] = vnum
    save_journal(work, journal)
    return entry, journal


def diff_between(work, v_from, v_to):
    a, _ = read_text_safe(snapshot_path(work, v_from))
    b, _ = read_text_safe(snapshot_path(work, v_to))
    if a is None or b is None:
        return ""
    return "".join(difflib.unified_diff(
        a.splitlines(keepends=True), b.splitlines(keepends=True),
        fromfile=v_from, tofile=v_to))


def history_summary(work):
    """供 result.json 使用的精简版本历史。"""
    journal = load_journal(work)
    return [{
        "version": v.get("version"),
        "parent": v.get("parent"),
        "time": v.get("time"),
        "message": v.get("message"),
        "op_count": len(v.get("ops", [])),
        "evidence_refs": v.get("evidence_refs", []),
        "sha256": v.get("sha256"),
    } for v in journal.get("versions", [])]


def checkout(work, target_version, dst_path):
    """检出指定版本的快照到 dst_path（不自动提交，由调用方决定是否 commit）。"""
    src = snapshot_path(work, target_version)
    if not os.path.exists(src):
        return False, "不存在版本快照: %s" % target_version
    shutil.copy2(src, dst_path)
    return True, None
