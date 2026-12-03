#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研图稿文字修正与中英双语排版 Skill 的实现层（纯标准库）。

设计取向（与图元抽取型包的区别）：本包把“图面上的每一个文字元素”作为一等对象，
走「提取 → 计划 → 成图」三段式中间表示：

  text_inventory.json  提取态：图上实际有什么字、坐标、样式、稳定 locator
  plan.json            决策态：每处文字要修正/翻译/加双语对照/保持，附 evidence_id
  figure_model.json    终态：改完后每处文字的最终内容与语言对，供复核与重绘

所有可编辑操作只改 <text>/<tspan> 的文本层，不重画图形元素；每个改动都写回
data-evidence-id / data-source-ref，实现图元与证据互指。
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

# --------------------------------------------------------------------------
# 常量
# --------------------------------------------------------------------------
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件 2MB 上限，超限跳过并记录

DEFAULT_CONTRACT_KEYS = [
    "case_id", "primary_outputs", "editable_source_files", "export_files",
    "provenance", "evidence_map", "sources", "uncertainty",
    "pending_human", "errors", "degradations", "change_log", "runtime",
]

# 这些字段默认给空数组而不是 null，避免下游读取报错
LIST_FIELDS = {
    "primary_outputs", "editable_source_files", "export_files", "provenance",
    "evidence_map", "sources", "uncertainty", "pending_human", "errors",
    "degradations", "change_log", "annotations", "items", "materials",
}

RASTER_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".gif"}
VECTOR_EXTS = {".svg", ".svgz"}
DOC_EXTS = {".pdf", ".md", ".txt", ".csv", ".tsv", ".json", ".yaml", ".yml"}


def now_iso():
    """UTC ISO8601 时间戳（含时区），异常时降级为本地时间。"""
    try:
        return datetime.datetime.now(datetime.timezone.utc).isoformat()
    except Exception:
        return datetime.datetime.now().isoformat()


# --------------------------------------------------------------------------
# 基础 IO：坏编码/坏 JSON/写盘失败都要能降级，不崩溃
# --------------------------------------------------------------------------
def read_text(path, limit=MAX_FILE_BYTES):
    """按 utf-8-sig 优先读取，失败再试常见编码；超限返回 None。"""
    if not os.path.exists(path):
        return None
    try:
        if os.path.getsize(path) > limit:
            return None
    except OSError:
        pass
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
        except OSError:
            return None
    return None


def load_json(path):
    """容错读取 JSON；文件缺失/坏 JSON 返回 None，不抛异常。"""
    if not path or not os.path.exists(path):
        return None
    text = read_text(path)
    if text is None:
        return None
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        # 去掉可能的 BOM 后再试一次
        try:
            return json.loads(text.lstrip("\ufeff"))
        except (ValueError, TypeError):
            return None


def save_json(path, data):
    """原子化写 JSON：先写临时文件再替换，写盘失败返回 False。"""
    try:
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


# --------------------------------------------------------------------------
# 输入发现：不假设固定文件名/键名
# --------------------------------------------------------------------------
def discover_inputs(input_dir):
    """扫描输入目录，返回 (case_path, task_path, materials, warnings)。"""
    case_path, task_path = None, None
    materials, warnings = [], []
    if not os.path.isdir(input_dir):
        return case_path, task_path, materials, ["输入目录不存在: %s" % input_dir]
    try:
        entries = sorted(os.listdir(input_dir))
    except OSError as exc:
        return case_path, task_path, materials, ["无法列举输入目录: %s" % exc]
    for name in entries:
        full = os.path.join(input_dir, name)
        if os.path.isdir(full):
            continue
        low = name.lower()
        if low == "case.json":
            case_path = full
        elif low == "task.md":
            task_path = full
        elif low in ("resources.yaml", "environment.yaml", "challenge.json"):
            # 非案例材料，仅作参考；不纳入主材料清单
            continue
        else:
            ext = os.path.splitext(low)[1]
            try:
                size = os.path.getsize(full)
            except OSError:
                continue
            if size > MAX_FILE_BYTES:
                warnings.append("跳过超限文件(%d>%d): %s" % (size, MAX_FILE_BYTES, name))
                continue
            if ext in VECTOR_EXTS or ext in RASTER_EXTS or ext in DOC_EXTS:
                materials.append(full)
    return case_path, task_path, materials, warnings


def find_output_contract(case_data):
    """在 case.json 中定位 output_contract；找不到返回 None。

    兼容三种写法：顶层 output_contract、嵌套的 {..:"output_contract":{..}}、
    以及字段值本身就是列表/字典的情况。
    """
    if not isinstance(case_data, dict):
        return None
    for key in ("output_contract", "outputContract", "output_schema"):
        if key in case_data and isinstance(case_data[key], dict):
            return case_data[key]
    # 递归一层，处理 {"task": {"output_contract": {...}}} 之类结构
    for value in case_data.values():
        if isinstance(value, dict):
            found = find_output_contract(value)
            if found is not None:
                return found
    return None


def contract_keys(case_data):
    """返回题目要求的全部字段名；未知时退回本包默认字段集。"""
    contract = find_output_contract(case_data)
    if contract:
        return list(contract.keys())
    return list(DEFAULT_CONTRACT_KEYS)


def resolve_case_id(case_data):
    for key in ("case_id", "caseId", "id", "armiId", "challenge_id"):
        if isinstance(case_data, dict) and case_data.get(key):
            val = case_data[key]
            if isinstance(val, (str, int)):
                return str(val)
    return "unknown"


def scan_case_and_task(case_path, task_path):
    """汇总案例标识、契约字段与任务摘要（只做机器可读的摘要，不解析题面内容）。"""
    summary = {
        "case_id": "unknown",
        "case_keys": [],
        "contract_keys": [],
        "task_note": "",
        "warnings": [],
    }
    case_data = load_json(case_path) if case_path else None
    if isinstance(case_data, dict):
        summary["case_id"] = resolve_case_id(case_data)
        summary["case_keys"] = sorted(k for k in case_data.keys())
        summary["contract_keys"] = contract_keys(case_data)
    else:
        summary["warnings"].append("case.json 缺失或不可解析")
    if task_path and os.path.exists(task_path):
        text = read_text(task_path)
        if text:
            # 只保留前 1200 字符作为摘要，避免把大段题面塞进 result
            summary["task_note"] = text[:1200]
    return summary


def make_skeleton(summary, started_at=None):
    """构造一版合法的 partial 结果骨架。

    result.json = 题目 output_contract 全部字段（缺省 null/[]） + 本包标准字段。
    字段名不去重、不删未知键，缺值用 null/[] 显式占位。
    """
    case_id = summary.get("case_id", "unknown")
    keys = summary.get("contract_keys") or list(DEFAULT_CONTRACT_KEYS)
    res = {}
    for key in keys:
        if key == "case_id":
            res[key] = case_id
        elif key in LIST_FIELDS or key.endswith("s") or key.endswith("_files"):
            res[key] = []
        elif key == "runtime":
            res[key] = {"started_at": started_at or now_iso(), "case_keys": summary.get("case_keys", [])}
        else:
            res[key] = None
    # 本包增补字段，保证最低可复核信息不缺席
    if "case_id" not in res:
        res["case_id"] = case_id
    if "status" not in res:
        res["status"] = "partial"
    res.setdefault("sources", [])
    res.setdefault("uncertainty", [])
    res.setdefault("change_log", [])
    res.setdefault("errors", [])
    res.setdefault("degradations", [])
    res.setdefault("pending_human", [])
    res.setdefault("primary_outputs", [])
    res.setdefault("editable_source_files", [])
    res.setdefault("export_files", [])
    res.setdefault("provenance", [])
    res.setdefault("evidence_map", [])
    res.setdefault("runtime", {
        "started_at": started_at or now_iso(),
        "case_keys": summary.get("case_keys", []),
    })
    res["change_log"].append({
        "time": now_iso(),
        "action": "scaffold",
        "detail": "写入 partial 结果骨架；契约字段 %d 个" % len(keys),
    })
    return res


# --------------------------------------------------------------------------
# SVG 文本提取
# --------------------------------------------------------------------------
def _local_tag(tag):
    return tag.split("}", 1)[-1]


def _all_text_elements(root):
    """按文档顺序返回所有 <text> 元素（含命名空间）。"""
    out = []
    for el in root.iter():
        if _local_tag(el.tag) == "text":
            out.append(el)
    return out


def _text_content(el):
    parts = []
    if el.text:
        parts.append(el.text)
    for child in list(el):
        parts.append(_text_content(child))
        if child.tail:
            parts.append(child.tail)
    return "".join(parts)


def _first_attr(el, *names, default=""):
    for name in names:
        val = el.get(name)
        if val not in (None, ""):
            return val
    return default


def _doc_order_path(el, root):
    """生成稳定的 locator：svg 内 <text> 的文档序索引。"""
    idx = _all_text_elements(root).index(el)
    return "svg#text[%d]" % idx


def extract_svg_texts(svg_path):
    """提取 SVG 全部文字元素为 inventory 列表；解析失败返回 None。"""
    try:
        tree = ET.parse(svg_path)
    except (ET.ParseError, OSError) as exc:
        return None, "SVG 解析失败: %s" % exc
    root = tree.getroot()
    items = []
    for idx, el in enumerate(_all_text_elements(root)):
        content = _text_content(el)
        if not content.strip():
            continue
        items.append({
            "index": idx,
            "id": _first_attr(el, "id", "data-text-id") or ("ft-%d" % idx),
            "content": content,
            "x": _first_attr(el, "x"),
            "y": _first_attr(el, "y"),
            "dx": _first_attr(el, "dx"),
            "dy": _first_attr(el, "dy"),
            "font_family": _first_attr(el, "font-family", "style"),
            "font_size": _first_attr(el, "font-size"),
            "fill": _first_attr(el, "fill"),
            "text_anchor": _first_attr(el, "text-anchor"),
            "has_tspan": any(_local_tag(c.tag) == "tspan" for c in list(el)),
            "locator": "%s#%s" % (os.path.basename(svg_path), idx),
        })
    return items, None


# --------------------------------------------------------------------------
# 计划模板（model 命令）：把提取结果转成可编辑 plan.json
# --------------------------------------------------------------------------
def build_plan_template(inventory, case_id):
    edits = []
    for it in inventory:
        edits.append({
            "id": it["id"],
            "index": it["index"],
            "locator": it["locator"],
            "old_text": it["content"],
            "new_text": it["content"],
            "action": "keep",
            "translation": None,
            "bilingual": None,
            "evidence_id": None,
            "reason": "",
            "status": "not_reported",
            "keep_symbol": False,
        })
    return {
        "schema_version": "1.0.0",
        "case_id": case_id,
        "mode": "correct_and_bilingual",
        "protected": ["TP53", "AKT", "EGFR", "BRCA1", "PCR", "IgG", "MAPK"],
        "edits": edits,
    }


# --------------------------------------------------------------------------
# 应用编辑（apply 命令）：只改文本层，不改图形
# --------------------------------------------------------------------------
def _set_full_text(el, new_text):
    """替换元素文本：清空子元素，保留 <text> 自身的位置/样式属性。"""
    for child in list(el):
        el.remove(child)
    el.text = new_text


def _new_text_element(parent_el, text, x, y, font_size, fill, anchor,
                      scale, dy_offset):
    """在 parent_el 的命名空间下创建新 <text> 元素。"""
    el = ET.Element("{%s}text" % SVG_NS)
    if x not in (None, ""):
        el.set("x", str(x))
    if y not in (None, ""):
        try:
            el.set("y", str(float(y) + float(dy_offset)))
        except (TypeError, ValueError):
            el.set("y", str(y))
    if anchor:
        el.set("text-anchor", anchor)
    if fill:
        el.set("fill", fill)
    try:
        fs = float(font_size) * float(scale)
        el.set("font-size", "%g" % fs)
    except (TypeError, ValueError):
        if font_size:
            el.set("font-size", font_size)
    el.text = text
    return el


def _append_translation(parent, el, translation, bilingual):
    cfg = bilingual or {}
    x = _first_attr(el, "x")
    y = _first_attr(el, "y")
    font_size = _first_attr(el, "font-size") or "12"
    anchor = _first_attr(el, "text-anchor")
    fill = cfg.get("fill", "#555555")
    scale = float(cfg.get("font_scale", 0.85))
    direction = cfg.get("stack", "below")
    try:
        fs = float(font_size)
    except (TypeError, ValueError):
        fs = 12.0
    dy = fs * 1.5 if direction == "below" else -fs * 1.5
    if cfg.get("stack") == "above":
        dy = -dy
    new_el = _new_text_element(parent, translation, x, y, font_size, fill,
                               anchor, scale, dy)
    # 插入到原元素之后，保持图面层级
    try:
        siblings = list(parent)
        pos = siblings.index(el)
        parent.insert(pos + 1, new_el)
    except ValueError:
        parent.append(new_el)
    return new_el


def _resolve_target(text_elements, edit):
    """按 index → id → old_text 顺序定位目标 <text> 元素。"""
    idx = edit.get("index")
    if isinstance(idx, int) and 0 <= idx < len(text_elements):
        return text_elements[idx]
    target_id = edit.get("id")
    if target_id:
        for el in text_elements:
            if el.get("id") == target_id:
                return el
    old = edit.get("old_text")
    if old:
        for el in text_elements:
            if _text_content(el).strip() == str(old).strip():
                return el
    return None


def apply_svg_edits(svg_path, plan, out_path, work_dir):
    """把 plan.json 的 edits 应用到 SVG，写新文件并产出 figure_model.json。"""
    if not os.path.exists(svg_path):
        return {"ok": False, "error": "源图不存在: %s" % svg_path, "out": out_path}
    try:
        tree = ET.parse(svg_path)
    except (ET.ParseError, OSError) as exc:
        return {"ok": False, "error": "SVG 解析失败: %s" % exc, "out": out_path}
    root = tree.getroot()
    text_elements = _all_text_elements(root)
    edits = plan.get("edits", []) if isinstance(plan, dict) else []
    applied, missing = [], []
    final_model = []
    for edit in edits:
        el = _resolve_target(text_elements, edit)
        if el is None:
            missing.append({"id": edit.get("id"), "old_text": edit.get("old_text")})
            continue
        action = edit.get("action", "keep")
        old_text = _text_content(el)
        new_text = edit.get("new_text") or old_text
        translation = None
        if isinstance(edit.get("bilingual"), dict):
            translation = edit["bilingual"].get("text")
        if not translation:
            translation = edit.get("translation")
        if action in ("replace", "correct"):
            _set_full_text(el, new_text)
        elif action == "translate":
            if translation:
                _set_full_text(el, translation)
                new_text = translation
        elif action == "append_bilingual":
            if translation:
                _append_translation(root if el is root else _parent_of(root, el),
                                    el, translation, edit.get("bilingual") or {})
        elif action == "keep":
            pass
        evid = edit.get("evidence_id")
        if evid:
            el.set("data-evidence-id", str(evid))
        src = edit.get("source_ref")
        if src:
            el.set("data-source-ref", str(src))
        applied.append({"id": edit.get("id"), "index": edit.get("index"),
                        "action": action, "ok": True})
        final_model.append({
            "id": edit.get("id"),
            "index": edit.get("index"),
            "old_text": old_text,
            "new_text": new_text,
            "translation": translation,
            "langs": [("zh" if any('\u4e00' <= ch <= '\u9fff' for ch in old_text) else "en"),
                      (("en" if translation and not any('\u4e00' <= ch <= '\u9fff' for ch in str(translation)) else "zh")
                       if translation else None)],
            "action": action,
            "evidence_id": evid,
        })
    try:
        parent = os.path.dirname(os.path.abspath(out_path))
        os.makedirs(parent, exist_ok=True)
        tree.write(out_path, encoding="utf-8", xml_declaration=True)
    except OSError as exc:
        return {"ok": False, "error": "写 SVG 失败: %s" % exc, "out": out_path,
                "applied": applied, "missing": missing}
    model_path = os.path.join(work_dir, "figure_model.json")
    save_json(model_path, {
        "schema_version": "1.0.0",
        "case_id": plan.get("case_id", "unknown") if isinstance(plan, dict) else "unknown",
        "source_figure": os.path.basename(svg_path),
        "mode": plan.get("mode", "correct_and_bilingual") if isinstance(plan, dict) else "",
        "protected": plan.get("protected", []) if isinstance(plan, dict) else [],
        "texts": final_model,
        "applied_count": len(applied),
        "missing_count": len(missing),
    })
    return {"ok": True, "out": out_path, "applied": applied, "missing": missing,
            "figure_model": model_path}


def _parent_of(root, el):
    for parent in root.iter():
        if el in list(parent):
            return parent
    return root


# --------------------------------------------------------------------------
# 导出：优先可用的外部渲染器，全部失败则诚实标 failed
# --------------------------------------------------------------------------
def svg_dimensions(svg_path):
    """读取 SVG 的像素尺寸；读不到就 None。"""
    try:
        tree = ET.parse(svg_path)
    except (ET.ParseError, OSError):
        return None, None
    root = tree.getroot()
    w = root.get("width")
    h = root.get("height")
    if not w and root.get("viewBox"):
        parts = root.get("viewBox").split()
        if len(parts) == 4:
            return _px(parts[2]), _px(parts[3])
    return _px(w), _px(h)


def _px(value):
    if not value:
        return None
    try:
        s = str(value).lower().replace("px", "").strip()
        return float(s)
    except ValueError:
        return None


def _which(tool):
    return shutil.which(tool)


def _run(cmd, timeout=120):
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, b"", str(exc).encode("utf-8", "replace")


def _try_png(svg_path, out_path, width, height, dpi):
    """依次尝试 rsvg-convert / inkscape / ImageMagick / chromium。"""
    scale = max(1.0, float(dpi) / 96.0)
    w = int(round(width * scale)) if width else None
    h = int(round(height * scale)) if height else None
    candidates = []
    if _which("rsvg-convert"):
        cmd = ["rsvg-convert", "-f", "png", "-o", out_path]
        if w:
            cmd += ["-w", str(w)]
        if h:
            cmd += ["-h", str(h)]
        cmd.append(svg_path)
        candidates.append(("rsvg-convert", cmd))
    if _which("inkscape"):
        # 兼容 inkscape 1.x 的 --export-filename 与旧版 --export-png
        cmd = ["inkscape", svg_path, "--export-filename=%s" % out_path]
        if w:
            cmd.append("--export-width=%d" % w)
        if h:
            cmd.append("--export-height=%d" % h)
        candidates.append(("inkscape", cmd))
    if _which("magick"):
        candidates.append(("magick", ["magick", "-density", str(dpi), "-background",
                                      "none", svg_path, out_path]))
    elif _which("convert"):
        candidates.append(("convert", ["convert", "-density", str(dpi),
                                       "-background", "none", svg_path, out_path]))
    if _which("chromium"):
        candidates.append(("chromium", ["chromium", "--headless", "--disable-gpu",
                                        "--no-sandbox", "--screenshot=%s" % out_path,
                                        "--window-size=%s,%s" % (w or 1600, h or 1000),
                                        "file://" + os.path.abspath(svg_path)]))
    elif _which("google-chrome"):
        candidates.append(("google-chrome", ["google-chrome", "--headless",
                                             "--disable-gpu", "--no-sandbox",
                                             "--screenshot=%s" % out_path,
                                             "--window-size=%s,%s" % (w or 1600, h or 1000),
                                             "file://" + os.path.abspath(svg_path)]))
    for tool, cmd in candidates:
        code, _out, _err = _run(cmd)
        if code == 0 and os.path.exists(out_path):
            return tool
    return None


def _try_pdf(svg_path, out_path):
    candidates = []
    if _which("rsvg-convert"):
        candidates.append(("rsvg-convert", ["rsvg-convert", "-f", "pdf", "-o",
                                            out_path, svg_path]))
    if _which("inkscape"):
        candidates.append(("inkscape", ["inkscape", svg_path,
                                        "--export-filename=%s" % out_path]))
    if _which("chromium"):
        candidates.append(("chromium", ["chromium", "--headless", "--disable-gpu",
                                        "--no-sandbox", "--print-to-pdf=%s" % out_path,
                                        "file://" + os.path.abspath(svg_path)]))
    for tool, cmd in candidates:
        code, _out, _err = _run(cmd)
        if code == 0 and os.path.exists(out_path):
            return tool
    return None


def export_svg(svg_path, out_dir, work_dir, dpi=300):
    """导出 PNG 与 PDF，逐项记录成功工具/失败原因。"""
    records = []
    width, height = svg_dimensions(svg_path)
    png_path = os.path.join(out_dir, os.path.splitext(os.path.basename(svg_path))[0] + ".png")
    pdf_path = os.path.join(out_dir, os.path.splitext(os.path.basename(svg_path))[0] + ".pdf")
    png_tool = _try_png(svg_path, png_path, width or 1600, height or 1000, dpi)
    if png_tool:
        records.append({"path": os.path.basename(png_path), "format": "png",
                        "width_px": int(round((width or 1600) * max(1.0, dpi / 96.0))),
                        "height_px": int(round((height or 1000) * max(1.0, dpi / 96.0))),
                        "dpi": dpi, "color_space": "RGB",
                        "font_check": "rasterized", "tool": png_tool,
                        "status": "ok", "note": ""})
    else:
        records.append({"path": os.path.basename(png_path), "format": "png",
                        "status": "failed", "tool": None,
                        "note": "无可用渲染器(rsvg-convert/inkscape/magick/chromium)"})
    pdf_tool = _try_pdf(svg_path, pdf_path)
    if pdf_tool:
        records.append({"path": os.path.basename(pdf_path), "format": "pdf",
                        "status": "ok", "tool": pdf_tool,
                        "font_check": "not_verified", "note": "矢量 PDF，字体嵌入未校验"})
    else:
        records.append({"path": os.path.basename(pdf_path), "format": "pdf",
                        "status": "failed", "tool": None,
                        "note": "无可用渲染器生成 PDF"})
    return records


# --------------------------------------------------------------------------
# 校验（validate 命令）：契约字段 + 产物可打开性
# --------------------------------------------------------------------------
def _svg_ok(path):
    try:
        ET.parse(path)
        return True, ""
    except (ET.ParseError, OSError) as exc:
        return False, str(exc)


def _png_ok(path):
    try:
        with open(path, "rb") as fh:
            return fh.read(8).startswith(b"\x89PNG\r\n\x1a\n"), ""
    except OSError as exc:
        return False, str(exc)


def _pdf_ok(path):
    try:
        with open(path, "rb") as fh:
            return fh.read(5).startswith(b"%PDF-"), ""
    except OSError as exc:
        return False, str(exc)


def validate_result(result_path, output_dir):
    """校验 result.json 与产物；返回 (errors, warnings)。"""
    errors, warnings = [], []
    if not os.path.exists(result_path):
        return ["result.json 不存在: %s" % result_path], []
    res = load_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 不可解析"], []
    for key in ("case_id", "status"):
        if key not in res or res[key] in (None, ""):
            errors.append("result.json 缺字段: %s" % key)
    for group in ("primary_outputs", "editable_source_files", "export_files"):
        items = res.get(group) or []
        for item in items:
            if not isinstance(item, dict) or not item.get("path"):
                errors.append("%s 项缺 path: %s" % (group, item))
                continue
            p = item["path"]
            full = p if os.path.isabs(p) else os.path.join(output_dir, p)
            if not os.path.exists(full):
                errors.append("产物不存在: %s" % p)
                continue
            if p.lower().endswith(".svg"):
                ok, msg = _svg_ok(full)
                if not ok:
                    errors.append("SVG 无法解析 %s: %s" % (p, msg))
            elif p.lower().endswith(".png"):
                ok, msg = _png_ok(full)
                if not ok:
                    errors.append("PNG 损坏 %s: %s" % (p, msg))
            elif p.lower().endswith(".pdf"):
                ok, msg = _pdf_ok(full)
                if not ok:
                    errors.append("PDF 损坏 %s: %s" % (p, msg))
    if res.get("status") == "complete":
        # 声称完成时，必须至少有一个成功产物
        has_ok = any((res.get(g) or []) for g in ("primary_outputs", "editable_source_files"))
        if not has_ok:
            warnings.append("status=complete 但未列出主产物")
    return errors, warnings


# --------------------------------------------------------------------------
# 合并（merge 命令）：把计划/模型/证据写回 result.json
# --------------------------------------------------------------------------
def merge_result(result_path, plan_path, model_path, evidence_path, work_dir):
    res = load_json(result_path) or {}
    plan = load_json(plan_path) if plan_path else None
    model = load_json(model_path) if model_path else None
    evidence = load_json(evidence_path) if evidence_path else None

    if isinstance(plan, dict):
        for edit in plan.get("edits", []):
            action = edit.get("action", "keep")
            if action == "keep" and not edit.get("evidence_id"):
                continue
            res.setdefault("provenance", []).append({
                "element": edit.get("id") or edit.get("locator"),
                "kind": "text_edit",
                "evidence_id": edit.get("evidence_id"),
                "source_ref": edit.get("source_ref") or edit.get("locator"),
                "mapping": "%s: %s -> %s" % (action, edit.get("old_text", ""),
                                             edit.get("new_text", "") or edit.get("translation", "")),
                "version": "v1",
                "confirmed": edit.get("status") == "confirmed",
            })
        if plan.get("protected"):
            res.setdefault("protected_symbols", []).extend(plan["protected"])
    if isinstance(evidence, dict):
        for item in evidence.get("items", evidence.get("evidence_map", [])):
            res.setdefault("evidence_map", []).append(item)
    elif isinstance(evidence, list):
        res.setdefault("evidence_map", []).extend(evidence)
    if isinstance(model, dict):
        res["intermediate_artifacts"] = [
            {"path": os.path.relpath(plan_path, work_dir) if plan_path else None,
             "kind": "plan"},
            {"path": os.path.relpath(model_path, work_dir) if model_path else None,
             "kind": "figure_model"},
        ]
    # 去重 evidence_map 与 provenance
    for key in ("evidence_map", "provenance"):
        if key in res:
            seen, out = set(), []
            for item in res[key]:
                sig = json.dumps(item, ensure_ascii=False, sort_keys=True)
                if sig not in seen:
                    seen.add(sig)
                    out.append(item)
            res[key] = out
    res["status"] = res.get("status", "partial")
    res.setdefault("change_log", []).append({
        "time": now_iso(),
        "action": "merge",
        "detail": "provenance=%d evidence=%d" % (len(res.get("provenance", [])),
                                                len(res.get("evidence_map", []))),
    })
    return res
