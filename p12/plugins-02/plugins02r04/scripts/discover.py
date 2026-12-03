# -*- coding: utf-8 -*-
"""输入发现与容错解析（仅标准库，Python 3.8+）。

原则：先发现、再假设。不假定固定文件名或键名；坏 JSON / 坏编码 / 超大文件
一律降级记录，绝不因单个材料崩溃。同一输入两次运行结果一致（文件按名排序、
文章与判定按 id 排序、无随机性）。
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

MAX_FILE_BYTES = 2 * 1024 * 1024
TEXT_SUFFIXES = (".json", ".jsonl", ".csv", ".tsv", ".md", ".txt", ".markdown", ".yaml", ".yml")

# ---------------- 判定词表 ----------------
INCLUDE_EXACT = {
    "include", "includes", "included", "yes", "y", "keep", "kept", "retain",
    "relevant", "pass", "accept", "保留", "留", "留用", "纳入", "入选", "通过",
    "采用", "取", "收", "in",
}
EXCLUDE_EXACT = {
    "exclude", "excludes", "excluded", "no", "n", "reject", "rejected",
    "drop", "dropped", "remove", "removed", "irrelevant", "fail", "排除",
    "剔除", "不纳入", "拒绝", "舍", "去", "弃", "out", "decline",
}
UNCERTAIN_EXACT = {
    "maybe", "uncertain", "unsure", "undecided", "possible", "pending",
    "待定", "存疑", "不确定", "再议", "候选", "看情况", "unclear", "tbd",
}
EXCLUDE_SUBSTR = ("排除", "剔除", "不纳入", "exclude", "reject", "not include", "irrelevant", "不要", "不含")
UNCERTAIN_SUBSTR = ("待定", "存疑", "不确定", "再议", "候选", "看情况", "uncertain", "maybe", "unsure", "待讨论")
INCLUDE_SUBSTR = ("保留", "留用", "纳入", "入选", "通过", "采用", "include", "relevant", "收下")

ID_KEYS = ("id", "article_id", "paper_id", "ref_id", "doc_id", "number", "num",
           "no", "key", "ref", "doi", "编号", "文献编号", "文献号", "序号")
TITLE_KEYS = ("title", "标题", "题目", "篇名")
ABSTRACT_KEYS = ("abstract", "abstract_text", "摘要", "内容摘要")
MEMBER_KEYS = ("member", "reviewer", "screener", "rater", "judge", "author",
               "who", "name", "成员", "评审人", "筛选人", "研究者", "判读人", "记录人")
DECISION_KEYS = ("decision", "judgment", "judgement", "verdict", "screening",
                 "screening_result", "screening_decision", "screened",
                 "结论", "决定", "判定", "筛选结果", "筛选结论", "是否纳入", "是否保留")
REASON_KEYS = ("reason", "note", "notes", "comment", "comments", "rationale",
               "justification", "理由", "备注", "说明", "依据", "批注")
STRUCTURAL_KEYS = {"decisions", "records", "screenings", "reviews", "entries",
                   "items", "articles", "papers", "corpus", "references",
                   "results", "data", "rows", "judgments", "notes", "documents",
                   "list", "output_contract", "scoring", "figuredata", "figures"}

DECISION_LABEL = {
    "include": "纳入", "exclude": "排除", "uncertain": "待定",
    "missing": "未记录", "unknown": "未识别", "no_decisions": "未筛选",
}


class Discovery:
    """一次扫描的中间结果。"""

    def __init__(self) -> None:
        self.meta: Dict[str, Any] = {}
        self.articles: List[Dict[str, Any]] = []
        self.record_tuples: List[Tuple[Optional[str], Dict[str, Any]]] = []
        self.records: List[Dict[str, Any]] = []
        self.sources: List[Dict[str, Any]] = []
        self.errors: List[str] = []
        self.degradations: List[str] = []


# ---------------- 基础工具 ----------------
def read_text_robust(path: str) -> Tuple[str, List[str]]:
    """按 utf-8-sig / utf-8 / gb18030 / latin-1 依次尝试解码。"""
    deg: List[str] = []
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as exc:
        return "", ["无法读取 %s: %s" % (path, exc)]
    if len(raw) > MAX_FILE_BYTES:
        return "", ["跳过 %s: 超过 %d 字节" % (path, MAX_FILE_BYTES)]
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), deg
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace"), ["%s: 编码无法识别，已替换" % path]


def normalize_decision(raw: Any) -> str:
    """把任意判定值归一化为 include/exclude/uncertain/unknown。"""
    if raw is None:
        return "unknown"
    s = str(raw).strip()
    low = s.lower()
    key = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", low)
    if key in INCLUDE_EXACT:
        return "include"
    if key in EXCLUDE_EXACT:
        return "exclude"
    if key in UNCERTAIN_EXACT:
        return "uncertain"
    if any(w in low for w in EXCLUDE_SUBSTR):
        return "exclude"
    if any(w in low for w in UNCERTAIN_SUBSTR):
        return "uncertain"
    if any(w in low for w in INCLUDE_SUBSTR):
        return "include"
    return "unknown"


def _first_str(d: Dict[str, Any], keys: Tuple[str, ...]) -> Optional[str]:
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return str(d[k]).strip()
    return None


def _id_of(d: Dict[str, Any]) -> Optional[str]:
    return _first_str(d, ID_KEYS)


def _has_key(d: Dict[str, Any], keys: Tuple[str, ...]) -> bool:
    return any(k in d for k in keys)


def _jsonpath(path: Tuple[Any, ...], fname: str) -> str:
    seg = "/".join(str(p) for p in path)
    return ("%s#%s" % (fname, seg)) if seg else fname


# ---------------- JSON ----------------
def _looks_like_id_article_map(node: Dict[str, Any]) -> bool:
    """dict 的值是否都是含摘要/标题的文献对象（id -> article 映射）。"""
    if not node:
        return False
    for v in node.values():
        if not isinstance(v, dict):
            return False
        if not (_first_str(v, ABSTRACT_KEYS) or _first_str(v, TITLE_KEYS)):
            return False
    return True


def extract_articles_json(obj: Any, fname: str) -> List[Dict[str, Any]]:
    """递归找出所有含摘要（或列表内「标题+编号」）的文献条目。"""
    out: List[Dict[str, Any]] = []
    seen = set()

    def add(aid: str, title: str, abstract: str, path: Tuple[Any, ...]) -> None:
        key = (aid or "", abstract[:40] if abstract else title[:40])
        if key not in seen:
            seen.add(key)
            out.append({"id": aid or "", "title": title or "", "abstract": abstract or "",
                        "file": fname, "source": _jsonpath(path, fname)})

    def walk(node: Any, path: Tuple[Any, ...], in_list: bool) -> None:
        if isinstance(node, dict):
            abstract = _first_str(node, ABSTRACT_KEYS)
            title = _first_str(node, TITLE_KEYS) or ""
            has_decision = _has_key(node, DECISION_KEYS)
            if abstract and not has_decision:
                add(_id_of(node) or "", title, abstract, path)
            elif in_list and title and not has_decision and _id_of(node):
                add(_id_of(node) or "", title, "", path)
            elif _looks_like_id_article_map(node):
                for k, v in node.items():
                    add(str(k).strip(), _first_str(v, TITLE_KEYS) or "",
                        _first_str(v, ABSTRACT_KEYS) or "", path + (k,))
                return  # 已按映射整表提取，避免递归重复计数
            for k, v in node.items():
                walk(v, path + (k,), isinstance(v, list))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, path + (i,), True)

    walk(obj, (), False)
    return out


def _looks_like_id_decision_map(node: Dict[str, Any]) -> bool:
    """dict 的值是否像判定字符串（id -> decision 映射）。"""
    if not node:
        return False
    known = 0
    for v in node.values():
        if not isinstance(v, (str, int, float, bool)):
            return False
        if normalize_decision(v) != "unknown":
            known += 1
    return known > 0


def _looks_like_id_decision_row_map(node: Dict[str, Any]) -> bool:
    """dict 的值是否都是含判定字段的对象（id -> {decision, reason} 映射）。"""
    if not node:
        return False
    for v in node.values():
        if not isinstance(v, dict) or not _has_key(v, DECISION_KEYS):
            return False
    return True


def _is_decision_container(x: Any) -> bool:
    return (isinstance(x, list) and bool(x)
            and all(isinstance(e, dict) and (_has_key(e, DECISION_KEYS) or _looks_like_id_decision_map(e)) for e in x))


def _is_member_key_candidate(k: str, v: Any) -> bool:
    if k.lower() in STRUCTURAL_KEYS:
        return False
    if isinstance(v, list):
        return _is_decision_container(v)
    if isinstance(v, dict):
        if (_looks_like_id_decision_map(v) or _looks_like_id_decision_row_map(v)
                or _has_key(v, DECISION_KEYS)):
            return True
        return any(_is_decision_container(x) for x in v.values())
    return False


def _decision_row(d: Dict[str, Any], path: Tuple[Any, ...], fname: str) -> Dict[str, Any]:
    raw = None
    for k in DECISION_KEYS:
        if k in d and d[k] not in (None, ""):
            raw = d[k]
            break
    if raw is None:
        for k in ("include", "exclude"):
            if k in d and isinstance(d[k], bool) and d[k]:
                raw = k
                break
    reason = _first_str(d, REASON_KEYS) or ""
    aid = _id_of(d) or ""
    return {
        "article_id": aid,
        "decision": normalize_decision(raw),
        "raw": "" if raw is None else str(raw),
        "reason": reason,
        "locator": _jsonpath(path, fname),
        "quote": reason if reason else ("" if raw is None else str(raw)),
        "file": fname,
    }


def extract_records_json(obj: Any, fname: str) -> List[Tuple[Optional[str], Dict[str, Any]]]:
    """递归找出判定条目，尽量还原判定人（member）上下文。"""
    out: List[Tuple[Optional[str], Dict[str, Any]]] = []

    def walk(node: Any, path: Tuple[Any, ...], member: Optional[str]) -> None:
        if isinstance(node, dict):
            m = _first_str(node, MEMBER_KEYS)
            cur = m if m is not None else member
            if _has_key(node, DECISION_KEYS) and _id_of(node) is not None:
                out.append((cur, _decision_row(node, path, fname)))
            elif cur is not None and not _has_key(node, DECISION_KEYS):
                if _looks_like_id_decision_row_map(node):
                    for k, v in node.items():
                        d = _decision_row(v, path + (k,), fname)
                        d["article_id"] = str(k).strip()
                        out.append((cur, d))
                elif _looks_like_id_decision_map(node):
                    for k, v in node.items():
                        nd = normalize_decision(v)
                        if nd != "unknown":
                            out.append((cur, {
                                "article_id": str(k).strip(), "decision": nd, "raw": str(v),
                                "reason": "", "locator": _jsonpath(path + (k,), fname),
                                "quote": str(v), "file": fname,
                            }))
            for k, v in node.items():
                child = str(k) if (cur is None and _is_member_key_candidate(k, v)) else cur
                walk(v, path + (k,), child)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, path + (i,), member)

    walk(obj, (), None)
    return out


# ---------------- CSV ----------------
def _hasc(header: List[str], keys: Tuple[str, ...]) -> int:
    for i, h in enumerate(header):
        hl = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", h.strip().lower())
        for k in keys:
            if re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", k.lower()) == hl:
                return i
    return -1


def _parse_csv(text: str, rel: str, disc: Discovery) -> None:
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",\t;|")
    except csv.Error:
        dialect = csv.excel
    try:
        rows = list(csv.reader(io.StringIO(text), dialect))
    except csv.Error as exc:
        disc.errors.append("无法解析 CSV %s: %s" % (rel, exc))
        return
    rows = [r for r in rows if any((c or "").strip() for c in r)]
    if not rows:
        return
    header = [str(c).strip() for c in rows[0]]
    data = rows[1:]
    disc.sources.append({"file": rel, "type": "csv", "rows": len(data)})

    id_col = _hasc(header, ID_KEYS)
    title_col = _hasc(header, TITLE_KEYS)
    abstract_col = _hasc(header, ABSTRACT_KEYS)
    member_col = _hasc(header, MEMBER_KEYS)
    decision_col = _hasc(header, DECISION_KEYS)
    if decision_col < 0:
        decision_col = _hasc(header, ("include", "exclude"))
    reason_col = _hasc(header, REASON_KEYS)

    for ri, row in enumerate(data, 2):
        cells = [str(c).strip() for c in row]
        cells = cells + [""] * (len(header) - len(cells))
        if id_col >= 0 and abstract_col >= 0:
            aid = cells[id_col]
            if aid:
                disc.articles.append({
                    "id": aid, "title": cells[title_col] if title_col >= 0 else "",
                    "abstract": cells[abstract_col] if abstract_col >= 0 else "",
                    "file": rel, "source": "%s:%d" % (rel, ri),
                })
        if id_col >= 0 and decision_col >= 0:
            raw = cells[decision_col]
            member = cells[member_col] if member_col >= 0 else None
            disc.record_tuples.append((member, {
                "article_id": cells[id_col], "decision": normalize_decision(raw), "raw": raw,
                "reason": cells[reason_col] if reason_col >= 0 else "",
                "locator": "%s:%d" % (rel, ri),
                "quote": (cells[reason_col] if reason_col >= 0 and cells[reason_col] else raw),
                "file": rel,
            }))


# ---------------- 文本 / Markdown ----------------
def _parse_md_table(table_lines: List[str], rel: str, disc: Discovery) -> None:
    def split_row(ln: str) -> List[str]:
        return [c.strip() for c in ln.strip().strip("|").split("|")]

    header = split_row(table_lines[0])
    if not header:
        return
    data_lines = [ln for ln in table_lines[1:] if not re.match(r"^[\s|\-:]+$", ln)]
    id_col = _hasc(header, ID_KEYS)
    title_col = _hasc(header, TITLE_KEYS)
    abstract_col = _hasc(header, ABSTRACT_KEYS)
    member_col = _hasc(header, MEMBER_KEYS)
    decision_col = _hasc(header, DECISION_KEYS)
    if decision_col < 0:
        decision_col = _hasc(header, ("include", "exclude"))
    reason_col = _hasc(header, REASON_KEYS)
    for ln in data_lines:
        cells = split_row(ln)
        cells = cells + [""] * (len(header) - len(cells))
        if id_col >= 0 and abstract_col >= 0 and cells[id_col]:
            disc.articles.append({
                "id": cells[id_col], "title": cells[title_col] if title_col >= 0 else "",
                "abstract": cells[abstract_col] if abstract_col >= 0 else "",
                "file": rel, "source": rel,
            })
        if id_col >= 0 and decision_col >= 0 and cells[id_col]:
            raw = cells[decision_col]
            member = cells[member_col] if member_col >= 0 else None
            disc.record_tuples.append((member, {
                "article_id": cells[id_col], "decision": normalize_decision(raw), "raw": raw,
                "reason": cells[reason_col] if reason_col >= 0 else "",
                "locator": rel,
                "quote": (cells[reason_col] if reason_col >= 0 and cells[reason_col] else raw),
                "file": rel,
            }))


def _guess_id(left: str) -> Optional[str]:
    """只把形似编号的 token 当作文献编号，避免把中文正文误判为编号。"""
    if not left:
        return None
    tok = left.rstrip(":：-— ").split()[-1]
    tok = tok.strip("[]()「」'\"")
    tok = tok.rstrip(".,;。，；")
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:#\-]{0,63}", tok):
        return tok
    return None


def _parse_text(text: str, rel: str, disc: Discovery) -> None:
    lines = text.splitlines()
    disc.sources.append({"file": rel, "type": "text", "lines": len(lines)})
    table_lines = [ln for ln in lines if ln.strip().startswith("|")]
    if len(table_lines) >= 2:
        _parse_md_table(table_lines, rel, disc)
    dec_re = re.compile(
        r"(include|exclude|yes|no|maybe|uncertain|保留|排除|剔除|纳入|待定|存疑|不确定|留用|采用|通过)",
        re.I)
    for i, ln in enumerate(lines, 1):
        s = ln.strip()
        if not s or s.startswith("#") or s.startswith("|"):
            continue
        m = re.match(r"^[\-*•＋+>]+\s*(.+)$", s)
        body = m.group(1) if m else s
        dm = dec_re.search(body)
        if not dm:
            continue
        nd = normalize_decision(dm.group(1))
        if nd == "unknown":
            continue
        left = body[:dm.start()].strip()
        right = body[dm.end():].strip().lstrip(":：-— ").strip()
        aid = _guess_id(left)
        if aid is None:
            continue
        disc.record_tuples.append((None, {
            "article_id": aid, "decision": nd, "raw": dm.group(1), "reason": right,
            "locator": "%s:%d" % (rel, i), "quote": right or dm.group(1), "file": rel,
        }))


# ---------------- 元数据 ----------------
def _extract_meta_obj(obj: Any, rel: str, disc: Discovery) -> None:
    if not isinstance(obj, dict):
        return
    for k in ("case_id", "challenge_id", "armiId", "benchmarkId", "id"):
        if k in obj and obj[k] not in (None, ""):
            disc.meta.setdefault("case_id", str(obj[k]).strip())
            break
    if "title" in obj and isinstance(obj["title"], str) and obj["title"].strip():
        disc.meta.setdefault("title", obj["title"].strip())
    for k in ("members", "collaborators", "reviewers", "screeners"):
        if k in obj and isinstance(obj[k], list):
            vals = [str(x) for x in obj[k] if x not in (None, "")]
            if vals:
                disc.meta.setdefault("members", vals)


def _extract_meta_text(text: str, rel: str, disc: Discovery) -> None:
    m = re.search(r"(?:challenge_id|case_id)\s*[:：]\s*([A-Za-z0-9._-]+)", text)
    if m and "case_id" not in disc.meta:
        disc.meta.setdefault("case_id", m.group(1))


# ---------------- 主入口 ----------------
def _scan_file(full: str, rel: str, disc: Discovery) -> None:
    ext = os.path.splitext(full)[1].lower()
    if ext not in TEXT_SUFFIXES:
        return
    try:
        if os.path.getsize(full) > MAX_FILE_BYTES:
            disc.degradations.append("跳过 %s: 超过 %d 字节" % (rel, MAX_FILE_BYTES))
            return
    except OSError:
        return
    text, deg = read_text_robust(full)
    disc.degradations.extend(deg)
    if not text:
        return
    if ext == ".json":
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            disc.errors.append("坏 JSON %s: %s" % (rel, exc))
            disc.degradations.append("坏 JSON %s，已跳过结构化解析" % rel)
            _extract_meta_text(text, rel, disc)
            return
        disc.sources.append({"file": rel, "type": "json"})
        _extract_meta_obj(obj, rel, disc)
        disc.articles.extend(extract_articles_json(obj, rel))
        disc.record_tuples.extend(extract_records_json(obj, rel))
    elif ext == ".jsonl":
        for ln in text.splitlines():
            ln = ln.strip()
            if not ln:
                continue
            try:
                obj = json.loads(ln)
            except json.JSONDecodeError as exc:
                disc.errors.append("坏 JSONL 行 %s: %s" % (rel, exc))
                continue
            disc.articles.extend(extract_articles_json(obj, rel))
            disc.record_tuples.extend(extract_records_json(obj, rel))
            _extract_meta_obj(obj, rel, disc)
    elif ext in (".csv", ".tsv"):
        _parse_csv(text, rel, disc)
        _extract_meta_text(text, rel, disc)
    else:
        _parse_text(text, rel, disc)
        _extract_meta_text(text, rel, disc)


def finalize(disc: Discovery) -> Discovery:
    """按成员归组判定、按 id 去重、推导来源角色，得到确定顺序。"""
    by: Dict[str, List[Dict[str, Any]]] = {}
    order: List[str] = []
    for member, d in disc.record_tuples:
        m = (member or "未署名筛选者").strip()
        if m not in by:
            by[m] = []
            order.append(m)
        by[m].append(d)

    disc.records = []
    for m in order:
        decs: Dict[str, Dict[str, Any]] = {}
        for d in by[m]:
            aid = d["article_id"]
            if aid in decs:
                disc.degradations.append("%s 对文献 %s 有重复判定，保留后一条" % (m, aid))
            decs[aid] = d
        srcs = sorted({d["file"] for d in decs.values()})
        disc.records.append({
            "member": m, "source": ", ".join(srcs),
            "decisions": sorted(decs.values(), key=lambda x: x["article_id"]),
        })

    art_map: Dict[str, Dict[str, Any]] = {}
    for a in disc.articles:
        key = a["id"] or a["title"] or a["abstract"][:40]
        art_map.setdefault(key, a)
    disc.articles = sorted(art_map.values(), key=lambda a: (a["id"], a["title"], a["abstract"]))

    article_files = {a["file"] for a in disc.articles}
    record_files = set()
    for r in disc.records:
        for d in r["decisions"]:
            record_files.add(d["file"])
    for s in disc.sources:
        roles = []
        if s["file"] in article_files:
            roles.append("corpus")
        if s["file"] in record_files:
            roles.append("screening")
        if s["file"].lower() in ("case.json", "task.md"):
            roles.append("metadata")
        s["role"] = ",".join(roles) if roles else "context"

    if not disc.meta.get("members"):
        disc.meta["members"] = [r["member"] for r in disc.records]
    disc.meta.setdefault("case_id", "")
    disc.meta.setdefault("title", "")
    return disc


def discover(input_dir: str) -> Discovery:
    disc = Discovery()
    if not os.path.isdir(input_dir):
        disc.errors.append("输入目录不存在: %s" % input_dir)
        return disc
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        files.sort()
        for fn in files:
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, input_dir)
            _scan_file(full, rel, disc)
    return finalize(disc)
