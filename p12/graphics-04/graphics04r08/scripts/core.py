#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — 科研图表文字修正与中英双语排版 Skill 的实现库。

设计原则：
- 只用 Python 标准库；SVG 用 xml.etree 解析；导出经 subprocess 调用外部
  渲染器（rsvg-convert / inkscape / cairosvg / ImageMagick）。
- 所有外部命令经 subprocess 调用时使用 DEVNULL 输出，避免依赖管道捕获
  （在受限 Windows 环境下管道捕获会被 EPERM 拒绝）；成功与否以退出码 +
  产物文件存在性判定。
- 找不到渲染器时如实降级，不伪造 PNG/PDF。
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import xml.sax.saxutils as saxutils

SVG_NS = "http://www.w3.org/2000/svg"
MAX_FILE_BYTES = 2 * 1024 * 1024
MATERIAL_EXTS = {
    ".svg", ".png", ".jpg", ".jpeg", ".pdf", ".csv", ".tsv",
    ".json", ".txt", ".md", ".gif", ".webp", ".tif", ".tiff",
}
KNOWN_STATUS = {"complete", "partial", "failed", "ok",
                "insufficient_evidence", "input_error"}

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
LATIN_RE = re.compile(r"[A-Za-z]")


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_dirs(*dirs):
    for d in dirs:
        if d:
            os.makedirs(d, exist_ok=True)


def read_text(path):
    """按多编码容错读取文本；失败返回空串。"""
    if not path or not os.path.exists(path):
        return ""
    raw = None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
        except OSError:
            return ""
    return ""


def read_json(path):
    """容错读取 JSON；坏 JSON / 坏编码返回 None。"""
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (ValueError, UnicodeError, OSError):
        try:
            return json.loads(read_text(path))
        except (ValueError, TypeError):
            return None


def save_text(path, s):
    ensure_dirs(os.path.dirname(os.path.abspath(path)) or ".")
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)) or ".",
                               suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(s)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save_json(path, obj):
    save_text(path, json.dumps(obj, ensure_ascii=False, indent=2))


def _local_name(tag):
    return tag.split("}")[-1] if "}" in tag else tag


def _run(cmd, timeout=180):
    """运行外部命令，不捕获管道输出；返回 (ok, stdout, stderr, returncode)。"""
    try:
        p = subprocess.run(cmd, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=timeout)
        return p.returncode == 0, "", "", p.returncode
    except FileNotFoundError:
        return False, "", "命令未找到: %s" % (cmd[0] if cmd else ""), -1
    except subprocess.TimeoutExpired:
        return False, "", "超时", -2
    except Exception as exc:  # pragma: no cover
        return False, "", str(exc), -3


# --------------------------------------------------------------------------- #
# 输入发现与案例扫描
# --------------------------------------------------------------------------- #
def discover_inputs(input_dir):
    """发现 case.json / task.md 与材料文件；不假设固定文件名。"""
    case_path, task_path = None, None
    materials, warnings = [], []
    if not os.path.isdir(input_dir):
        return None, None, [], ["输入目录不存在: %s" % input_dir]

    names = [n for n in os.listdir(input_dir)
             if os.path.isfile(os.path.join(input_dir, n))]
    for n in sorted(names):
        low = n.lower()
        if low == "case.json":
            case_path = os.path.join(input_dir, n)
        elif low in ("task.md", "task.txt", "readme.md"):
            task_path = os.path.join(input_dir, n)

    # 若没有 case.json，则找带案例特征的 json（case_id/output_contract/task）。
    if case_path is None:
        for n in sorted(names):
            if not n.lower().endswith(".json"):
                continue
            p = os.path.join(input_dir, n)
            obj = read_json(p)
            if isinstance(obj, dict) and (
                    obj.get("case_id") or obj.get("output_contract")
                    or obj.get("task") or obj.get("challenge_id")):
                case_path = p
                break
    if task_path is None:
        for n in sorted(names):
            if n.lower() in ("task.md", "task.txt"):
                task_path = os.path.join(input_dir, n)
                break

    for n in sorted(names):
        p = os.path.join(input_dir, n)
        if p in (case_path, task_path):
            continue
        ext = os.path.splitext(n)[1].lower()
        if ext not in MATERIAL_EXTS:
            continue
        try:
            sz = os.path.getsize(p)
        except OSError:
            sz = 0
        if sz > MAX_FILE_BYTES:
            warnings.append("跳过超大文件(>2MB): %s (%d B)" % (n, sz))
            continue
        materials.append(p)
    return case_path, task_path, materials, warnings


def _walk_obj(obj, fn):
    if isinstance(obj, dict):
        fn(obj)
        for v in obj.values():
            _walk_obj(v, fn)
    elif isinstance(obj, list):
        for x in obj:
            _walk_obj(x, fn)


def refs_from_case(obj):
    """从 case.json 收集材料文件引用（路径/文件名）。"""
    refs = []

    def _collect(o):
        for k, v in o.items():
            lk = k.lower()
            if isinstance(v, str) and ("file" in lk or "path" in lk or "material" in lk):
                refs.append(v)
            elif isinstance(v, list) and ("file" in lk or "material" in lk):
                refs.extend(str(x) for x in v if isinstance(x, str))

    _walk_obj(obj if isinstance(obj, dict) else {}, _collect)
    return sorted(set(refs))


def contract_keys_from(obj):
    """提取 output_contract 要求的顶层字段名（兼容 dict/list/嵌套 schema）。"""
    keys = []
    if not isinstance(obj, dict):
        return keys
    oc = obj.get("output_contract")
    if isinstance(oc, dict):
        keys.extend(k for k in oc.keys())
        for k in ("fields", "required", "required_fields"):
            v = oc.get(k)
            if isinstance(v, list):
                for it in v:
                    if isinstance(it, str):
                        keys.append(it)
                    elif isinstance(it, dict) and it.get("name"):
                        keys.append(it["name"])
            elif isinstance(v, dict):
                keys.extend(v.keys())
    elif isinstance(oc, list):
        for it in oc:
            if isinstance(it, str):
                keys.append(it)
            elif isinstance(it, dict) and it.get("name"):
                keys.append(it["name"])
    for k in ("required_outputs", "required_fields", "output_fields"):
        v = obj.get(k)
        if isinstance(v, list):
            keys.extend(str(x) for x in v if isinstance(x, str))
    return sorted(set(keys))


def scan_case(case_path, task_path):
    summary = {"case_id": "unknown", "task_text": "", "contract_keys": [],
               "material_refs": [], "raw_keys": []}
    if case_path and os.path.exists(case_path):
        obj = read_json(case_path) or {}
        if isinstance(obj, dict):
            summary["raw_keys"] = sorted(obj.keys())
            for k in ("case_id", "id", "challenge_id", "caseId", "case"):
                if obj.get(k):
                    summary["case_id"] = str(obj[k])
                    break
            summary["contract_keys"] = contract_keys_from(obj)
            summary["material_refs"] = refs_from_case(obj)
            for k in ("task", "description", "instructions", "prompt", "goal"):
                v = obj.get(k)
                if isinstance(v, str) and v.strip():
                    summary["task_text"] += v.strip() + "\n"
    if task_path and os.path.exists(task_path):
        t = read_text(task_path)
        if t:
            summary["task_text"] = (summary["task_text"] + "\n" + t).strip()
    return summary


# --------------------------------------------------------------------------- #
# 结果骨架
# --------------------------------------------------------------------------- #
BASE_FIELDS = [
    "case_id", "status", "primary_outputs", "editable_source_files",
    "export_files", "provenance", "corrections", "bilingual_pairs",
    "evidence_map", "checks", "sources", "uncertainty", "pending_human",
    "errors", "degradations", "change_log", "runtime",
]


def make_skeleton(summary, now):
    cid = summary.get("case_id") or "unknown"
    res = {
        "case_id": cid,
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "provenance": [],
        "corrections": [],
        "bilingual_pairs": [],
        "evidence_map": [],
        "checks": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"time": now, "action": "scaffold",
                        "detail": "落盘 partial 骨架"}],
        "runtime": {
            "started_at": now,
            "contract_keys": summary.get("contract_keys", []),
            "contract_note": "output_contract 字段已回填；缺值以 null/[] 表示",
        },
    }
    for k in summary.get("contract_keys", []):
        if k not in res:
            res[k] = None
    return res


# --------------------------------------------------------------------------- #
# SVG 文本盘点
# --------------------------------------------------------------------------- #
PANEL_RE = re.compile(r"^\(?\s*[a-zA-Z]\s*\)?$")
NUM_RE = re.compile(r"^-?\d+(\.\d+)?\s*(%|‰|°|℃|µ|μ|m|k|M|×|x)?$")


def guess_role(text):
    s = (text or "").strip()
    if not s:
        return "empty"
    if PANEL_RE.match(s) and len(s) <= 3:
        return "panel"
    if re.search(r"(图|Fig\.?|Figure|FIG\.?)", s, re.I):
        return "caption"
    if NUM_RE.match(s):
        return "tick"
    if "/" in s and len(s) <= 40 and (LATIN_RE.search(s) or CJK_RE.search(s)):
        return "axis_label"
    if len(s) >= 24:
        return "caption" if (CJK_RE.search(s) or re.search(r"Fig|Figure", s, re.I)) \
            else "annotation"
    return "label"


def svg_text_inventory(svg_path):
    tree = ET.parse(svg_path)
    root = tree.getroot()
    texts = []

    def walk(node):
        tag = _local_name(node.tag)
        if tag in ("title", "desc", "defs", "metadata", "clipPath", "mask",
                   "pattern", "marker", "style"):
            return
        if tag == "text":
            raw = "".join(node.itertext()).strip()
            ident = node.get("id") or "text@%s,%s" % (node.get("x"), node.get("y"))
            texts.append({
                "id": ident,
                "text": raw,
                "role": guess_role(raw),
                "x": node.get("x"),
                "y": node.get("y"),
                "empty": not raw,
                "font_size": node.get("font-size"),
                "font_family": node.get("font-family"),
                "attrs": dict(node.attrib),
            })
            return
        for c in list(node):
            walk(c)

    walk(root)
    dims = {"width": root.get("width"), "height": root.get("height"),
            "viewBox": root.get("viewBox")}
    return texts, dims


def svg_px_size(dims):
    """从 width/height/viewBox 解析像素尺寸；失败回退 1600x1000。"""
    dims = dims or {}

    def _px(s):
        if not s:
            return None
        s = str(s).strip()
        m = re.match(r"^([0-9.]+)\s*(px)?$", s, re.I)
        if m:
            return float(m.group(1))
        m = re.match(r"^([0-9.]+)\s*(cm|mm|in|pt)$", s, re.I)
        if m:
            v = float(m.group(1))
            u = m.group(2).lower()
            return {"cm": v * 96 / 2.54, "mm": v * 96 / 25.4,
                    "in": v * 96, "pt": v * 96 / 72}[u]
        return None

    w, h = _px(dims.get("width")), _px(dims.get("height"))
    if w and h:
        return int(w), int(h)
    vb = (dims.get("viewBox") or "").replace(",", " ").split()
    if len(vb) >= 4:
        try:
            return int(float(vb[2])), int(float(vb[3]))
        except (ValueError, TypeError):
            pass
    return 1600, 1000


def render_svg(spec, out_path):
    """把 figure_spec.json 渲染为分层可编辑 SVG。

    支持两层：data-layer（几何）、text-layer（可编辑文字）。文字可带 runs
    以渲染上下标（baseline_shift=sub/super）。用于「无源 SVG，需从数据/OCR
    结果重建」的场景；改 spec 重跑即可重绘。
    """
    if not isinstance(spec, dict):
        raise ValueError("spec 必须是 JSON 对象")
    width = int(spec.get("width") or 800)
    height = int(spec.get("height") or 500)
    font = spec.get("font_family") or "Arial, 'Noto Sans CJK SC', sans-serif"
    bg = spec.get("background")

    def esc(v):
        return saxutils.escape(str(v))

    def attr(**kw):
        out = []
        for k, v in kw.items():
            if v is None or v == "":
                continue
            out.append('%s="%s"' % (k, esc(v)))
        return " " + " ".join(out) if out else ""

    lines = ['<?xml version="1.0" encoding="UTF-8"?>']
    lines.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d"'
                 ' viewBox="0 0 %d %d" font-family="%s">'
                 % (width, height, width, height, esc(font)))
    if bg:
        lines.append('<rect id="background" width="100%" height="100%" fill="%s"/>'
                     % esc(bg))
    lines.append('<!-- data layer -->')
    lines.append('<g id="data-layer">')
    for el in spec.get("elements", []):
        if not isinstance(el, dict):
            continue
        t = el.get("type")
        eid = el.get("id") or ""
        if t == "rect":
            lines.append('<rect%s%s/>' % (attr(id=eid), attr(
                x=el.get("x", 0), y=el.get("y", 0),
                width=el.get("w", el.get("width", 0)),
                height=el.get("h", el.get("height", 0)),
                fill=el.get("fill", "none"), stroke=el.get("stroke"),
                **{"stroke-width": el.get("stroke_width")})))
        elif t == "line":
            lines.append('<line%s%s/>' % (attr(id=eid), attr(
                x1=el.get("x1"), y1=el.get("y1"),
                x2=el.get("x2"), y2=el.get("y2"),
                stroke=el.get("stroke", "#000000"),
                **{"stroke-width": el.get("stroke_width")})))
        elif t == "circle":
            lines.append('<circle%s%s/>' % (attr(id=eid), attr(
                cx=el.get("cx"), cy=el.get("cy"), r=el.get("r"),
                fill=el.get("fill", "none"), stroke=el.get("stroke"),
                **{"stroke-width": el.get("stroke_width")})))
        elif t == "path":
            lines.append('<path%s%s/>' % (attr(id=eid), attr(
                d=el.get("d"), fill=el.get("fill", "none"),
                stroke=el.get("stroke", "#000000"),
                **{"stroke-width": el.get("stroke_width")})))
    lines.append('</g>')
    lines.append('<!-- editable text layer -->')
    lines.append('<g id="text-layer">')
    for el in spec.get("elements", []):
        if not isinstance(el, dict) or el.get("type") != "text":
            continue
        eid = el.get("id") or ""
        fs = el.get("font_size") or el.get("font-size") or 14
        anchor = el.get("anchor") or el.get("text-anchor")
        fill = el.get("fill") or "#000000"
        weight = el.get("weight") or el.get("font-weight")
        runs = el.get("runs")
        base = attr(id=eid, x=el.get("x", 0), y=el.get("y", 0),
                    **{"font-size": fs}, fill=fill, **{"text-anchor": anchor},
                    **{"font-weight": weight})
        if isinstance(runs, list) and runs:
            inner = []
            for r in runs:
                if not isinstance(r, dict):
                    continue
                a = attr(**{"baseline-shift": r.get("baseline_shift")
                            or r.get("baseline-shift")},
                          **{"font-size": r.get("font_size")},
                          fill=r.get("fill"))
                inner.append('<tspan%s>%s</tspan>' % (a, esc(r.get("text", ""))))
            lines.append('<text%s>%s</text>' % (base, "".join(inner)))
        else:
            lines.append('<text%s>%s</text>' % (base, esc(el.get("text", ""))))
    lines.append('</g>')
    lines.append('</svg>')
    ensure_dirs(os.path.dirname(os.path.abspath(out_path)) or ".")
    save_text(out_path, "\n".join(lines) + "\n")
    return out_path


# --------------------------------------------------------------------------- #
# 规则自检
# --------------------------------------------------------------------------- #
TYPO_PATTERNS = [
    (r"\buM\b", "单位疑似错误：uM 应为 µM（微摩尔/升）"),
    (r"\bCO2\b", "下标疑似缺失：CO2 应写作 CO₂"),
    (r"\bH2O\b", "下标疑似缺失：H2O 应写作 H₂O"),
    (r"\bO2\b", "下标疑似缺失：O2 应写作 O₂"),
    (r"(?<![0-9×])x\s*10", "科学计数法：x 应为 ×，指数应为上标（如 ×10⁶）"),
    (r"\bmg/ml\b", "单位大小写不规范：mg/ml 应为 mg/mL"),
    (r"(?<![A-Za-z])ml\b", "单位大小写疑似不规范：ml 应为 mL"),
    (r"°\s*C", "温度单位空格：° C 应写作 °C"),
    (r"\bFig\.?\s*\d", "图题缩写：如期刊要求全称，应统一为 Figure"),
]
CHEM_SUB_RE = re.compile(r"\b[A-Za-z]+[0-9]+[A-Za-z0-9]*\b")


def _mk(rule_id, rule, status, message, detail):
    return {"id": rule_id, "rule": rule, "status": status,
            "message": message, "detail": detail}


def _detect_frame(svg_path, dims):
    try:
        tree = ET.parse(svg_path)
        root = tree.getroot()
    except Exception:
        return []
    vb_w, vb_h = svg_px_size(dims)
    hits = []
    for el in root.iter():
        if _local_name(el.tag) != "rect":
            continue
        try:
            x = float(el.get("x", 0) or 0)
            y = float(el.get("y", 0) or 0)
            w = float(el.get("width", 0) or 0)
            h = float(el.get("height", 0) or 0)
        except (TypeError, ValueError):
            continue
        fill = (el.get("fill") or "").strip().lower()
        stroke = (el.get("stroke") or "").strip()
        if fill in ("", "none") and stroke and w > 0.8 * vb_w and h > 0.8 * vb_h:
            hits.append(el.get("id") or "rect@%g,%g" % (x, y))
    return hits


def check_svg_rules(svg_path, inventory, dims):
    texts = inventory.get("texts", []) if isinstance(inventory, dict) else []
    if not isinstance(texts, list):
        texts = []
    checks = []

    empties = [t.get("id") for t in texts if t.get("empty")]
    checks.append(_mk("R-EMPTY", "空文本",
                      "pass" if not empties else "warn",
                      "发现 %d 个空 <text> 元素" % len(empties) if empties
                      else "无空文本", empties))

    typo_hits = []
    for t in texts:
        txt = t.get("text", "")
        for pat, msg in TYPO_PATTERNS:
            for m in re.finditer(pat, txt):
                typo_hits.append({"element": t.get("id"), "match": m.group(0),
                                  "message": msg})
    for t in texts:
        txt = t.get("text", "")
        for m in CHEM_SUB_RE.finditer(txt):
            tok = m.group(0)
            if re.search(r"[A-Za-z][0-9]", tok):
                typo_hits.append({"element": t.get("id"), "match": tok,
                                  "message": "数字下标疑似缺失（化学式/离子式应使用下标）"})
    # 去重：同一元素同一匹配串保留首条（更具体的规则优先）
    seen_hits, dedup = set(), []
    for h in typo_hits:
        key = (h["element"], h["match"])
        if key in seen_hits:
            continue
        seen_hits.add(key)
        dedup.append(h)
    typo_hits = dedup
    checks.append(_mk("R-TYPO", "拼写/单位/上下标",
                      "warn" if typo_hits else "pass",
                      "发现 %d 处疑似不规范" % len(typo_hits) if typo_hits
                      else "未发现疑似不规范", typo_hits[:20]))

    captions = [t for t in texts if t.get("role") == "caption"]
    cap_miss = []
    for t in captions:
        txt = t.get("text", "")
        has_cjk = bool(CJK_RE.search(txt))
        latin_words = re.findall(r"[A-Za-z]{2,}", txt)
        if has_cjk and len(latin_words) < 3:
            cap_miss.append({"element": t.get("id"), "text": txt,
                             "note": "仅中文(拉丁词不足)，可能缺英文对照"})
        elif not has_cjk and len(latin_words) >= 3:
            cap_miss.append({"element": t.get("id"), "text": txt,
                             "note": "仅英文，可能缺中文对照"})
    checks.append(_mk("R-BILING-CAPTION", "图题/图注中英对照",
                      "pass" if not cap_miss else "warn",
                      "有 %d 处图题/图注可能未双语" % len(cap_miss) if cap_miss
                      else "图题/图注具备中英对照", cap_miss))

    axes = [t for t in texts if t.get("role") == "axis_label"]
    ax_miss = [{"element": t.get("id"), "text": t.get("text")}
               for t in axes if "/" not in t.get("text", "")]
    checks.append(_mk("R-AXIS-UNIT", "坐标轴 物理量/单位",
                      "pass" if not ax_miss else "warn",
                      "有 %d 个坐标轴标签缺少 名称/单位 分隔符" % len(ax_miss)
                      if ax_miss else "坐标轴含 物理量/单位", ax_miss))

    frame = _detect_frame(svg_path, dims)
    checks.append(_mk("R-FRAME", "曲线图无外框",
                      "warn" if frame else "manual",
                      "检测到疑似外框: %s" % ",".join(frame) if frame
                      else "未自动检测到外框（需人工确认是否有完整边框）", frame))

    fams = sorted({t.get("font_family") for t in texts if t.get("font_family")})
    checks.append(_mk("R-FONT", "字体一致性",
                      "pass" if len(fams) <= 1 else "warn",
                      "字体族: %s" % (",".join(fams) if fams else "未在 <text> 上显式指定"),
                      fams))

    panels = [t for t in texts if t.get("role") == "panel"]
    cases = [t.get("text", "").strip().lstrip("(").rstrip(")").strip()
             for t in panels]
    mixed = len({c.isupper() for c in cases if c}) > 1
    checks.append(_mk("R-PANEL", "面板字母一致",
                      "pass" if not mixed else "warn",
                      "面板字母大小写不一致: %s" % ",".join(sorted(set(cases)))
                      if mixed else ("面板字母一致" if cases else "未发现面板字母"),
                      sorted(set(cases))))
    return checks


# --------------------------------------------------------------------------- #
# PDF / 栅格辅助
# --------------------------------------------------------------------------- #
def pdf_to_text(path):
    if not shutil.which("pdftotext"):
        return None, "无 pdftotext"
    fd, tmp = tempfile.mkstemp(suffix=".txt")
    os.close(fd)
    try:
        ok, _, _, _ = _run(["pdftotext", "-layout", path, tmp], timeout=120)
        if not ok:
            return None, "pdftotext 失败"
        return read_text(tmp), "pdftotext"
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


# --------------------------------------------------------------------------- #
# 导出（SVG -> PNG/PDF）
# --------------------------------------------------------------------------- #
def _python_has(mod):
    ok, _, _, _ = _run([sys.executable, "-c", "import %s" % mod], timeout=60)
    return ok


def _export_rsvg(svg, png, pdf, w, h):
    ok_png, _, _, _ = _run(["rsvg-convert", "-w", str(w), "-h", str(h),
                            "-o", png, svg], timeout=180)
    ok_pdf, _, _, _ = _run(["rsvg-convert", "-f", "pdf", "-o", pdf, svg],
                           timeout=180)
    return ok_png and os.path.exists(png), ok_pdf and os.path.exists(pdf)


def _export_inkscape(svg, png, pdf, w, h):
    ok_png, _, _, _ = _run(["inkscape", svg, "--export-filename=" + png,
                            "--export-width=" + str(w),
                            "--export-height=" + str(h)], timeout=180)
    if not ok_png:
        ok_png, _, _, _ = _run(["inkscape", "-z", svg, "-e", png,
                                "-w", str(w), "-h", str(h)], timeout=180)
    ok_pdf, _, _, _ = _run(["inkscape", svg, "--export-filename=" + pdf],
                           timeout=180)
    return ok_png and os.path.exists(png), ok_pdf and os.path.exists(pdf)


def _export_cairosvg(svg, png, pdf, w, h):
    code = ("import cairosvg;"
            "cairosvg.svg2png(url=%r, write_to=%r, output_width=%d, output_height=%d);"
            "cairosvg.svg2pdf(url=%r, write_to=%r)")
    cmd = [sys.executable, "-c", code % (svg, png, w, h, svg, pdf)]
    ok, _, _, _ = _run(cmd, timeout=180)
    return ok and os.path.exists(png), ok and os.path.exists(pdf)


def _export_magick(bin_name, svg, png, pdf, w, h):
    ok_png, _, _, _ = _run([bin_name, "-density", "300", svg,
                            "-resize", "%dx%d" % (w, h), png], timeout=180)
    ok_pdf, _, _, _ = _run([bin_name, svg, pdf], timeout=180)
    return ok_png and os.path.exists(png), ok_pdf and os.path.exists(pdf)


def export_svg(svg_path, out_dir, work):
    """尝试多渲染器导出 PNG/PDF；失败如实记录，不伪造产物。"""
    ensure_dirs(out_dir, work)
    records = []
    if not os.path.exists(svg_path):
        records.append({"path": os.path.basename(svg_path) + ".png",
                        "format": "png", "status": "failed",
                        "reason": "SVG 不存在: %s" % svg_path})
        records.append({"path": os.path.basename(svg_path) + ".pdf",
                        "format": "pdf", "status": "failed",
                        "reason": "SVG 不存在: %s" % svg_path})
        return records

    dims = {}
    try:
        tree = ET.parse(svg_path)
        root = tree.getroot()
        dims = {"width": root.get("width"), "height": root.get("height"),
                "viewBox": root.get("viewBox")}
    except Exception:
        pass
    w, h = svg_px_size(dims)
    basename = os.path.splitext(os.path.basename(svg_path))[0]
    png_path = os.path.join(out_dir, basename + ".png")
    pdf_path = os.path.join(out_dir, basename + ".pdf")

    tools = []
    if shutil.which("rsvg-convert"):
        tools.append(("rsvg-convert", _export_rsvg))
    if shutil.which("inkscape"):
        tools.append(("inkscape", _export_inkscape))
    if _python_has("cairosvg"):
        tools.append(("cairosvg", _export_cairosvg))
    for b in ("magick", "convert"):
        if shutil.which(b):
            tools.append((b, lambda s, p, f, W, H, B=b: _export_magick(B, s, p, f, W, H)))
            break

    if not tools:
        records.append({"path": basename + ".png", "format": "png",
                        "status": "failed",
                        "reason": "无可用渲染器(rsvg-convert/inkscape/cairosvg/magick)"})
        records.append({"path": basename + ".pdf", "format": "pdf",
                        "status": "failed",
                        "reason": "无可用渲染器"})
        return records

    png_done, pdf_done = False, False
    png_tool, pdf_tool = None, None
    for name, fn in tools:
        if png_done:
            break
        try:
            ok, _ = fn(svg_path, png_path, pdf_path, w, h)
        except Exception as exc:
            ok = False
        if ok:
            png_done, png_tool = True, name
    if not png_done:
        # 独立再试 PDF 导出器（有的工具只支持 PDF）
        pass
    for name, fn in tools:
        if pdf_done:
            break
        try:
            _, ok = fn(svg_path, png_path, pdf_path, w, h)
        except Exception:
            ok = False
        if ok:
            pdf_done, pdf_tool = True, name

    records.append({
        "path": basename + ".png", "format": "png",
        "status": "ok" if png_done else "failed",
        "width_px": w if png_done else None,
        "height_px": h if png_done else None,
        "dpi": 96 if png_done else None,
        "color_space": "RGB" if png_done else None,
        "font_check": "rasterized" if png_done else None,
        "tool": png_tool,
        "note": "96 dpi 为渲染器默认（CSS px）；期刊 300 dpi 需按物理尺寸放大重导"
                if png_done else "PNG 导出失败",
    })
    records.append({
        "path": basename + ".pdf", "format": "pdf",
        "status": "ok" if pdf_done else "failed",
        "tool": pdf_tool,
        "font_check": "embedded-or-path (renderer-dependent)" if pdf_done else None,
        "note": "" if pdf_done else "PDF 导出失败",
    })
    save_json(os.path.join(work, "export_records.json"),
              {"svg": svg_path, "records": records, "time": now_iso()})
    return records


# --------------------------------------------------------------------------- #
# 校验
# --------------------------------------------------------------------------- #
def _check_file_format(path, issues, warnings):
    try:
        if path.lower().endswith(".svg"):
            ET.parse(path)
        elif path.lower().endswith(".png"):
            with open(path, "rb") as f:
                if f.read(8) != b"\x89PNG\r\n\x1a\n":
                    issues.append("PNG 头不合法: %s" % path)
        elif path.lower().endswith(".pdf"):
            with open(path, "rb") as f:
                if not f.read(5).startswith(b"%PDF-"):
                    issues.append("PDF 头不合法: %s" % path)
    except Exception as exc:
        issues.append("产物无法解析: %s (%s)" % (path, exc))


def validate_result(result_path, output_dir):
    issues, warnings = [], []
    if not os.path.exists(result_path):
        return ["result.json 不存在"], []
    res = read_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 不是 JSON 对象"], []
    for k in ("case_id", "status"):
        if not res.get(k):
            issues.append("缺少字段或为空: %s" % k)
    if res.get("status") not in KNOWN_STATUS:
        warnings.append("status 非标准取值: %r" % res.get("status"))
    for k in (res.get("runtime", {}) or {}).get("contract_keys", []):
        if k not in res:
            issues.append("output_contract 字段缺失: %s" % k)
    for group in ("primary_outputs", "editable_source_files", "export_files"):
        for item in (res.get(group) or []):
            if not isinstance(item, dict) or not item.get("path"):
                continue
            # 导出失败的记录只要求带 reason，不要求文件存在
            if group == "export_files" and item.get("status") == "failed":
                continue
            p = item["path"]
            if p.lower().startswith(("http://", "https://")):
                continue
            full = p if os.path.isabs(p) else os.path.join(output_dir, p)
            if not os.path.exists(full):
                issues.append("%s 文件不存在: %s" % (group, p))
            else:
                _check_file_format(full, issues, warnings)
    for ev in (res.get("evidence_map") or []):
        if isinstance(ev, dict):
            if not ev.get("quote"):
                issues.append("evidence_map 缺 quote: %s" % ev.get("id", "?"))
            if not ev.get("locator"):
                issues.append("evidence_map 缺 locator: %s" % ev.get("id", "?"))
    return issues, warnings


# --------------------------------------------------------------------------- #
# 合并收尾
# --------------------------------------------------------------------------- #
def merge_result(result_path, edit_log, inventory, checks, work, output_dir):
    res = read_json(result_path) or {}
    if not isinstance(res, dict):
        res = {}
    now = now_iso()
    edit = read_json(edit_log) if edit_log and os.path.exists(edit_log) else {}
    if not isinstance(edit, dict):
        edit = {}
    corrections = edit.get("corrections") or []
    bilingual = edit.get("bilingual_pairs") or []
    extra_evidence = edit.get("evidence_map") or []
    inv = read_json(inventory) if inventory and os.path.exists(inventory) else {}
    chk = read_json(checks) if checks and os.path.exists(checks) else {}
    exp_rec = read_json(os.path.join(work, "export_records.json")) if work else {}
    ext = read_json(os.path.join(work, "extraction_report.json")) if work else {}

    evidence, seen = [], set()
    for e in extra_evidence:
        if isinstance(e, dict):
            evidence.append(e)
            if e.get("id"):
                seen.add(e["id"])

    def _ensure_ev(eid, claim_kind, claim, source_ref, locator, quote, status,
                   basis, maps_to, notes):
        if not eid:
            eid = "ev_%d" % (len(evidence) + 1)
        if eid not in seen:
            seen.add(eid)
            evidence.append({
                "id": eid, "claim_kind": claim_kind, "claim": claim,
                "source_ref": source_ref or "",
                "locator": locator or {},
                "quote": quote or "",
                "status": status or "confirmed",
                "basis": basis or "text",
                "maps_to": maps_to or [],
                "notes": notes or "",
            })
        return eid

    for c in corrections:
        if not isinstance(c, dict):
            continue
        eid = c.get("evidence_id")
        eid = _ensure_ev(eid, "correction",
                         "%s → %s" % (c.get("before", ""), c.get("after", "")),
                         c.get("source_ref"),
                         c.get("locator") or {"element": c.get("element", "")},
                         c.get("quote") or c.get("before") or "",
                         c.get("status"), c.get("basis"),
                         [c["element"]] if c.get("element") else [], c.get("notes"))
        c["evidence_id"] = eid
    for b in bilingual:
        if not isinstance(b, dict):
            continue
        eid = b.get("evidence_id")
        eid = _ensure_ev(eid, "bilingual",
                         "%s ↔ %s" % (b.get("zh", ""), b.get("en", "")),
                         b.get("source_ref"),
                         b.get("locator") or {"element": b.get("element", "")},
                         b.get("quote") or b.get("zh") or "",
                         b.get("status"), b.get("basis"),
                         [b["element"]] if b.get("element") else [], b.get("notes"))
        b["evidence_id"] = eid

    provenance = []
    for c in corrections:
        provenance.append({
            "element": c.get("element", ""), "kind": "text_correction",
            "evidence_id": c.get("evidence_id", ""),
            "source_ref": c.get("source_ref", ""),
            "mapping": "%s → %s" % (c.get("before", ""), c.get("after", "")),
            "version": "v1",
            "confirmed": c.get("status") in (None, "confirmed"),
        })
    for b in bilingual:
        provenance.append({
            "element": b.get("element", ""), "kind": "bilingual",
            "evidence_id": b.get("evidence_id", ""),
            "source_ref": b.get("source_ref", ""),
            "mapping": "%s ↔ %s" % (b.get("zh", ""), b.get("en", "")),
            "version": "v1",
            "confirmed": b.get("status") in (None, "confirmed"),
        })

    sources = []
    for m in ((ext.get("materials") if isinstance(ext, dict) else []) or []):
        if isinstance(m, dict):
            sources.append({"ref": m.get("rel") or m.get("path", ""),
                            "path": m.get("path", ""), "locator": "",
                            "used_for": m.get("kind", "材料")})

    checks_list = chk.get("checks", []) if isinstance(chk, dict) else []
    failures = chk.get("failures", []) if isinstance(chk, dict) else []

    svgs = []
    if output_dir and os.path.isdir(output_dir):
        for name in sorted(os.listdir(output_dir)):
            if name.lower().endswith(".svg"):
                svgs.append(os.path.join(output_dir, name))
    editable = [{"path": os.path.basename(p), "kind": "svg", "layers": True,
                 "editable_text": True, "note": ""} for p in svgs]
    primary = [{"path": os.path.basename(p), "kind": "svg"} for p in svgs]

    export_files = []
    for rec in ((exp_rec.get("records") if isinstance(exp_rec, dict) else []) or []):
        if isinstance(rec, dict):
            r = dict(rec)
            if r.get("path") and os.path.isabs(r["path"]):
                r["path"] = os.path.basename(r["path"])
            export_files.append(r)

    res["case_id"] = res.get("case_id") or "unknown"
    res["primary_outputs"] = primary
    res["editable_source_files"] = editable
    res["export_files"] = export_files
    res["provenance"] = provenance
    res["corrections"] = corrections
    res["bilingual_pairs"] = bilingual
    res["evidence_map"] = evidence
    res["checks"] = checks_list
    res["sources"] = sources

    has_work = bool(corrections or bilingual or editable or export_files)
    if failures:
        res["status"] = "partial"
    elif has_work:
        res["status"] = "complete"
    else:
        res["status"] = "partial"
    if export_files and all(r.get("status") == "failed"
                            for r in export_files if isinstance(r, dict)):
        res["status"] = "partial"
        res.setdefault("degradations", [])
        res["degradations"].append({
            "item": "export", "reason": "全部导出失败",
            "impact": "无可用 PNG/PDF", "mitigation": "安装 rsvg-convert/inkscape 后重导"})

    res.setdefault("change_log", [])
    res["change_log"].append({"time": now, "action": "merge",
                              "detail": "合并修正/双语/溯源/导出记录"})
    for k in (res.get("runtime", {}) or {}).get("contract_keys", []):
        if k not in res:
            res[k] = []
    save_json(result_path, res)
    return res
