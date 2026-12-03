#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""editcore.py — 科研 SVG 的“外科式”局部编辑引擎（仅标准库）。

架构取舍（与“先抽取实体、再按 spec 整图重绘”不同）：
  既有可编辑源文件被当作唯一权威版本。每次改动被表达为若干「原子编辑操作
  (edit op)」，只替换目标元素的最小文本区间，随后用「不变量摘要」核对未被
  指令触及的元素内容保持不变。引擎不重排命名空间、不重写缩进、不整图重绘。

对外接口：
  parse_inventory(svg_text) -> dict            只读元素清单
  is_wellformed(svg_text) -> (ok, err)         良构性检查
  apply_plan(svg_text, ops) -> (new_text, errors)   原子应用编辑计划
  target_ids(ops) -> set                       计划声明的目标/新增 id
  verify_invariants(before, after, targets) -> dict  未改动内容核对
  compare_digests(before, after) -> dict       元素级语义差异
  build_unified_diff(a, b) -> str              统一 diff 文本
"""

import difflib
import re
import xml.etree.ElementTree as ET

# 参与语义摘要的属性：这些属性承载科学内容与视觉编码，改动需被识别。
_KEY_ATTRS = (
    "fill", "stroke", "stroke-width", "stroke-dasharray", "marker-end",
    "marker-start", "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r",
    "width", "height", "transform", "d", "points", "font-size",
    "font-family", "font-weight", "text-anchor", "class", "opacity",
)


def _escape_text(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _escape_attr(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;")
             .replace(">", "&gt;").replace('"', "&quot;"))


def _tag_end(text, lt):
    """从 '<' 开始，返回配对的 '>' 偏移；正确处理单双引号内出现的 '>'。"""
    i = lt + 1
    n = len(text)
    quote = None
    while i < n:
        c = text[i]
        if quote:
            if c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c == ">":
            return i
        i += 1
    return -1


def _attr_value(open_tag, name):
    m = re.search(r'(?:\s|^)' + re.escape(name) + r'\s*=\s*"([^"]*)"', open_tag)
    if m:
        return m.group(1)
    m = re.search(r'(?:\s|^)' + re.escape(name) + r"\s*=\s*'([^']*)'", open_tag)
    if m:
        return m.group(1)
    return None


def _open_tag_of(text, tag, elem_id):
    """定位 <tag ... id="elem_id" ...>，返回 (start, end_after_gt, open_tag)。"""
    tag_re = re.compile(r"<" + re.escape(tag) + r"(?=[\s/>])", re.IGNORECASE)
    for m in tag_re.finditer(text):
        lt = m.start()
        gt = _tag_end(text, lt)
        if gt == -1:
            continue
        open_tag = text[lt:gt + 1]
        if _attr_value(open_tag, "id") == elem_id:
            return (lt, gt + 1, open_tag)
    return None


def element_span(text, tag, elem_id):
    """返回元素在文本中的 [start, end) 字节区间（含子元素），找不到返回 None。"""
    om = _open_tag_of(text, tag, elem_id)
    if om is None:
        return None
    start, open_end, open_tag = om
    if open_tag.rstrip().endswith("/>"):
        return (start, open_end)
    i = open_end
    depth = 1
    n = len(text)
    while i < n:
        lt = text.find("<", i)
        if lt == -1:
            break
        if text.startswith("<!--", lt):
            j = text.find("-->", lt)
            i = (j + 3) if j != -1 else n
            continue
        if text.startswith("<![CDATA[", lt):
            j = text.find("]]>", lt)
            i = (j + 3) if j != -1 else n
            continue
        if text[lt + 1] == "/":
            m = re.match(r"</\s*([\w:.-]+)", text[lt:])
            name = m.group(1) if m else ""
            gt = text.find(">", lt)
            i = (gt + 1) if gt != -1 else lt + 2
            if name == tag:
                depth -= 1
                if depth == 0:
                    return (start, i)
            continue
        m = re.match(r"<\s*([\w:.-]+)", text[lt:])
        if not m:
            gt = text.find(">", lt)
            i = (gt + 1) if gt != -1 else lt + 1
            continue
        name = m.group(1)
        gt = _tag_end(text, lt)
        if gt == -1:
            i = lt + 1
            continue
        is_self_close = text[gt - 1] == "/"
        if name == tag and not is_self_close:
            depth += 1
        i = gt + 1
    return (start, open_end)  # 未找到配平闭合，退回仅开标签


def _write_attr(open_tag, attr, value):
    esc = _escape_attr(value)
    m = re.search(r'\b' + re.escape(attr) + r'\s*=\s*("[^"]*"|\'[^\']*\')', open_tag)
    if m:
        return open_tag[:m.start()] + attr + '="' + esc + '"' + open_tag[m.end():]
    if open_tag.rstrip().endswith("/>"):
        pos = open_tag.rfind("/>")
        return open_tag[:pos] + ' ' + attr + '="' + esc + '"' + open_tag[pos:]
    pos = open_tag.rfind(">")
    return open_tag[:pos] + ' ' + attr + '="' + esc + '"' + open_tag[pos:]


def _check_precond(current, old, tag, eid, what):
    if old is not None and current is not None and current.strip() != str(old).strip():
        return ("前置条件不符: %s#%s %s 当前=%r 期望=%r" %
                (tag, eid, what, current, old))
    return None


# ---------------------------------------------------------------- 原子操作

def apply_op(svg_text, op):
    """对 svg_text 应用单个 edit op；成功返回 (new_text, None)，失败返回 (原文本, 错误)。"""
    kind = op.get("op")
    tgt = op.get("target") or {}
    tag = tgt.get("tag")
    eid = tgt.get("id")
    old = op.get("old")

    if kind == "set_attr":
        if not tag or not eid:
            return svg_text, "set_attr 需要 target.tag 与 target.id"
        om = _open_tag_of(svg_text, tag, eid)
        if om is None:
            return svg_text, "未找到目标 %s#%s" % (tag, eid)
        open_tag = om[2]
        attr = op.get("attr")
        value = op.get("value")
        if not attr or value is None:
            return svg_text, "set_attr 需要 attr 与 value"
        err = _check_precond(_attr_value(open_tag, attr), old, tag, eid, attr)
        if err:
            return svg_text, err
        new_open = _write_attr(open_tag, attr, value)
        return svg_text[:om[0]] + new_open + svg_text[om[1]:], None

    if kind == "set_text":
        if not tag or not eid:
            return svg_text, "set_text 需要 target.tag 与 target.id"
        span = element_span(svg_text, tag, eid)
        if span is None:
            return svg_text, "未找到目标 %s#%s" % (tag, eid)
        start, end = span
        open_gt = _tag_end(svg_text, start)
        if open_gt == -1:
            return svg_text, "无法定位开标签结尾"
        close_start = svg_text.rfind("<", start + 1, end)
        if close_start == -1:
            return svg_text, "无法定位闭合标签"
        inner = svg_text[open_gt + 1:close_start]
        err = _check_precond(inner, old, tag, eid, "text")
        if err:
            return svg_text, err
        if "<" in inner:
            return svg_text, ("目标元素含子元素，set_text 仅用于叶子文本节点；"
                              "请改为定位到内部 tspan/text 或使用 insert/remove")
        value = op.get("value", "")
        return (svg_text[:open_gt + 1] + _escape_text(str(value)) +
                svg_text[close_start:], None)

    if kind == "remove":
        if not tag or not eid:
            return svg_text, "remove 需要 target.tag 与 target.id"
        span = element_span(svg_text, tag, eid)
        if span is None:
            return svg_text, "未找到目标 %s#%s" % (tag, eid)
        return svg_text[:span[0]] + svg_text[span[1]:], None

    if kind == "insert_after":
        if not tag or not eid:
            return svg_text, "insert_after 需要 target.tag 与 target.id"
        span = element_span(svg_text, tag, eid)
        if span is None:
            return svg_text, "未找到目标 %s#%s" % (tag, eid)
        frag = op.get("fragment") or ""
        if not frag.strip():
            return svg_text, "insert_after 需要非空 fragment"
        ok, err = _fragment_wellformed(frag)
        if not ok:
            return svg_text, "insert_after fragment 不是良构 XML: %s" % err
        return svg_text[:span[1]] + "\n" + frag + svg_text[span[1]:], None

    if kind == "replace_global":
        old_s = op.get("old")
        new_s = op.get("new")
        if old_s is None or new_s is None:
            return svg_text, "replace_global 需要 old 与 new"
        want = op.get("count")
        n = svg_text.count(old_s)
        if want is not None and n != int(want):
            return svg_text, "替换次数不符: 期望 %s 实际 %s" % (want, n)
        new_text = svg_text.replace(old_s, new_s)
        if new_text == svg_text:
            return svg_text, "replace_global 未产生任何替换"
        return new_text, None

    return svg_text, "未知 op 类型: %s" % kind


def _fragment_wellformed(frag):
    try:
        ET.fromstring("<g xmlns='http://www.w3.org/2000/svg'>" + frag + "</g>")
        return True, None
    except ET.ParseError as e:
        return False, str(e)


def apply_plan(svg_text, ops):
    """原子应用整个编辑计划：任一操作失败则整体回退，返回 (原文, 错误列表)。"""
    if not isinstance(ops, list):
        return svg_text, ["edit_plan.ops 必须是数组"]
    cur = svg_text
    for i, op in enumerate(ops):
        nxt, err = apply_op(cur, op)
        if err:
            return svg_text, ["op[%d] %s 失败: %s" % (i, op.get("op"), err)]
        cur = nxt
    return cur, []


def target_ids(ops):
    ids = set()
    for op in ops or []:
        t = op.get("target") or {}
        if t.get("id"):
            ids.add(t["id"])
        for a in (op.get("adds_ids") or []):
            ids.add(a)
    return ids


# ---------------------------------------------------------------- 解析与摘要

def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _sanitize(svg_text):
    t = re.sub(r"<!DOCTYPE[^>]*>", "", svg_text, flags=re.I | re.S)
    t = re.sub(r"<!--.*?-->", "", t, flags=re.S)
    t = re.sub(r"<\?.*?\?>", "", t, flags=re.S)
    # 仅替换会导致 XML 解析失败的裸命名实体（未知实体名）
    t = re.sub(r"&(?!amp;|lt;|gt;|quot;|apos;|#)[A-Za-z][A-Za-z0-9]*;", "&amp;", t)
    return t


def _root(svg_text):
    return ET.fromstring(_sanitize(svg_text))


def is_wellformed(svg_text):
    try:
        _root(svg_text)
        return True, None
    except ET.ParseError as e:
        return False, str(e)


def parse_inventory(svg_text):
    """只读元素清单：tag、id、渲染文本、直接文本与关键属性。"""
    try:
        root = _root(svg_text)
    except ET.ParseError as e:
        return {"ok": False, "error": "XML 解析失败: %s" % e,
                "element_count": 0, "elements": []}
    elems = []
    for elem in root.iter():
        tag = _local(elem.tag)
        eid = elem.get("id")
        rendered = "".join(elem.itertext()).strip()
        direct = (elem.text or "").strip()
        attrs = {_local(k): v for k, v in elem.attrib.items()
                 if _local(k) in _KEY_ATTRS or _local(k) == "id"}
        elems.append({"tag": tag, "id": eid, "text": rendered,
                      "direct_text": direct, "attrs": attrs})
    return {"ok": True, "error": None, "element_count": len(elems),
            "elements": elems}


def _sig(e):
    attrs = tuple(sorted((k, v) for k, v in (e.get("attrs") or {}).items()))
    return (e.get("tag"), e.get("direct_text"), attrs)


def compare_digests(before_elems, after_elems):
    """按 id 对齐（无 id 按内容寻址），返回 changed/removed/added/unchanged。"""
    b_id = {e["id"]: e for e in before_elems if e.get("id")}
    a_id = {e["id"]: e for e in after_elems if e.get("id")}
    changed, removed, added = [], [], []
    matched = set()
    for eid, be in b_id.items():
        ae = a_id.get(eid)
        if ae is None:
            removed.append({"id": eid, "tag": be["tag"]})
        else:
            matched.add(eid)
            if _sig(be) != _sig(ae):
                changed.append({"id": eid, "tag": be["tag"],
                                "before": be["attrs"], "after": ae["attrs"]})
    for eid, ae in a_id.items():
        if eid not in matched:
            added.append({"id": eid, "tag": ae["tag"]})
    b_no = [e for e in before_elems if not e.get("id")]
    a_no = [e for e in after_elems if not e.get("id")]
    used = [False] * len(a_no)
    for be in b_no:
        bs = _sig(be)
        j = None
        for k, ae in enumerate(a_no):
            if not used[k] and _sig(ae) == bs:
                j = k
                break
        if j is None:
            removed.append({"id": None, "tag": be["tag"],
                            "text": (be.get("text") or "")[:40]})
        else:
            used[j] = True
    for k, ae in enumerate(a_no):
        if not used[k]:
            added.append({"id": None, "tag": ae["tag"],
                          "text": (ae.get("text") or "")[:40]})
    unchanged = len(before_elems) - len(changed) - len(removed)
    return {"changed": changed, "removed": removed, "added": added,
            "unchanged": max(0, unchanged)}


def verify_invariants(before_text, after_text, targets, protected=(), global_scope=False):
    """核对 patch 后 SVG 良构，且未被声明的元素内容保持不变。

    判定规则：
      - protected 中的 id 只要发生 changed/removed 即视为 collateral；
      - 非全局计划下，changed/removed 的 id 必须出现在 targets 中；
      - 全局计划（含 replace_global）允许非 protected 元素发生 changed，
        但 removed 仍需声明目标，added 仍需声明 adds_ids；
      - 无 id 的新增/删除元素默认视为 collateral。
    """
    ok, err = is_wellformed(after_text)
    if not ok:
        return {"ok": False, "error": "patch 后 SVG 不再是良构 XML: %s" % err,
                "changed": [], "removed": [], "added": [], "unchanged": 0,
                "collateral": []}
    b_inv = parse_inventory(before_text)
    a_inv = parse_inventory(after_text)
    cmp = compare_digests(b_inv.get("elements", []), a_inv.get("elements", []))
    protected = set(protected or ())
    targets = set(targets or ())
    collateral = []
    for c in cmp["changed"]:
        cid = c.get("id")
        if cid and cid in protected:
            collateral.append({"kind": "changed", "reason": "protected", **c})
        elif (not global_scope) and (cid is None or cid not in targets):
            collateral.append({"kind": "changed", "reason": "undeclared", **c})
    for c in cmp["removed"]:
        cid = c.get("id")
        if cid and cid in protected:
            collateral.append({"kind": "removed", "reason": "protected", **c})
        elif cid is None or cid not in targets:
            collateral.append({"kind": "removed", "reason": "undeclared", **c})
    for c in cmp["added"]:
        cid = c.get("id")
        if cid is None or cid not in targets:
            collateral.append({"kind": "added", "reason": "undeclared", **c})
    ok = len(collateral) == 0
    return {"ok": ok, "error": None if ok else "存在未声明为目标的改动",
            "changed": cmp["changed"], "removed": cmp["removed"],
            "added": cmp["added"], "unchanged": cmp["unchanged"],
            "collateral": collateral}


def build_unified_diff(a_text, b_text, a_label="before", b_label="after"):
    a_lines = a_text.splitlines(keepends=True)
    b_lines = b_text.splitlines(keepends=True)
    return "".join(difflib.unified_diff(a_lines, b_lines,
                                        fromfile=a_label, tofile=b_label))


def describe_op(op):
    """把原子操作转成人类可读的一句话（写入 provenance / change_log）。"""
    kind = op.get("op")
    tgt = op.get("target") or {}
    ref = (tgt.get("id") or tgt.get("tag") or "")
    if kind == "set_attr":
        return "%s#%s: %s %s -> %s" % (tgt.get("tag", ""), ref,
                                       op.get("attr", ""), op.get("old", "?"),
                                       op.get("value", "?"))
    if kind == "set_text":
        return "%s#%s: 文本 %r -> %r" % (tgt.get("tag", ""), ref,
                                         op.get("old", "?"), op.get("value", "?"))
    if kind == "remove":
        return "%s#%s: 删除该元素" % (tgt.get("tag", ""), ref)
    if kind == "insert_after":
        return "%s#%s: 在其后插入片段" % (tgt.get("tag", ""), ref)
    if kind == "replace_global":
        return "全局替换 %r -> %r" % (op.get("old", "?"), op.get("new", "?"))
    return kind
