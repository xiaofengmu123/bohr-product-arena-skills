#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — XRD 图稿自查与修复的核心实现（仅 Python 标准库）。

本模块承载四类职责：
  1) 输入发现与容错解析（case.json / task.md / 材料文件，坏编码坏 JSON 降级）
  2) output_contract 的逐字段回填（本版强化点：不丢键、不改名、不删未知字段）
  3) XRD 数据解析与自查（2θ/强度列、峰检出、异常扫描、轴标签核对）
  4) 可编辑 SVG 渲染、导出、契约校验与 change_log 增量合并

所有函数保持确定性：无随机数、无时间依赖布局（除 now_iso 时间戳）。
"""
import io
import json
import math
import os
import re
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------

ALLOWED_STATUS = {"complete", "partial", "failed", "insufficient_evidence",
                  "input_error", "ok"}

SERIES_PALETTE = ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd",
                  "#8c564b", "#17becf", "#e377c2"]


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_text(path, size_cap=2 * 1024 * 1024):
    """按 utf-8-sig 读取文本；坏编码降级为 latin-1，超限跳过并返回 None。"""
    if not os.path.exists(path):
        return None
    if os.path.getsize(path) > size_cap:
        return None
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
        except OSError:
            return None
    return None


def load_json(path):
    """容错读 JSON：BOM/坏编码/坏内容均返回 {} 或 [] 而不是抛异常。"""
    text = read_text(path)
    if text is None:
        return None
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        # 尝试去掉 UTF-8 BOM 再解析
        try:
            return json.loads(text.lstrip("\ufeff"))
        except (ValueError, TypeError):
            return None


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    return path


def _esc(text):
    """XML 文本/属性转义。"""
    if text is None:
        return ""
    return (str(text).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


# ---------------------------------------------------------------------------
# 输入发现与 case 读取
# ---------------------------------------------------------------------------

def discover_inputs(root):
    """扫描输入目录，返回 (case_path, task_path, materials, warnings)。"""
    case_path = task_path = None
    materials = []
    warnings = []
    if not os.path.isdir(root):
        return None, None, [], ["输入目录不存在: %s" % root]
    for name in sorted(os.listdir(root)):
        full = os.path.join(root, name)
        if os.path.isdir(full):
            continue
        low = name.lower()
        if low == "case.json":
            case_path = full
        elif low == "task.md":
            task_path = full
        else:
            materials.append(full)
    if case_path is None:
        warnings.append("未找到 /input/case.json")
    if task_path is None:
        warnings.append("未找到 /input/task.md")
    return case_path, task_path, materials, warnings


def extract_contract(raw_case):
    """从 case.json 中稳健抽取 output_contract，兼容多种常见形态。

    返回统一规范化的 dict：{field_name: {"required": bool, "type": str, "note": str}}。
    支持：JSON-schema 式（properties）、字段映射式、字段名列表、列表[dict]。
    """
    if not isinstance(raw_case, dict):
        return {}
    oc = raw_case.get("output_contract", raw_case.get("outputContract"))
    out = {}
    if isinstance(oc, dict):
        props = oc.get("properties", oc)
        if isinstance(props, dict):
            for key, spec in props.items():
                if isinstance(spec, dict):
                    out[key] = {
                        "required": bool(spec.get("required", False)),
                        "type": spec.get("type", "any"),
                        "note": str(spec.get("description", spec.get("note", ""))),
                    }
                else:
                    out[key] = {"required": False, "type": "any", "note": ""}
    elif isinstance(oc, list):
        for item in oc:
            if isinstance(item, str):
                out[item] = {"required": True, "type": "any", "note": ""}
            elif isinstance(item, dict):
                name = item.get("name", item.get("field", item.get("key")))
                if name:
                    out[str(name)] = {
                        "required": bool(item.get("required", True)),
                        "type": item.get("type", "any"),
                        "note": str(item.get("description", item.get("note", ""))),
                    }
    return out


def read_case(root):
    """读取 case.json，返回 {case_id, contract, raw, warnings}。"""
    case_path, task_path, materials, warnings = discover_inputs(root)
    raw = load_json(case_path) if case_path else None
    if not isinstance(raw, dict):
        raw = {}
        warnings.append("case.json 缺失、为空或不可解析")
    case_id = (raw.get("case_id") or raw.get("id") or raw.get("challenge_id")
               or "unknown")
    contract = extract_contract(raw)
    return {"case_id": str(case_id), "contract": contract, "raw": raw,
            "materials": materials, "warnings": warnings,
            "case_path": case_path, "task_path": task_path}


# ---------------------------------------------------------------------------
# 结果骨架与 output_contract 逐字段回填
# ---------------------------------------------------------------------------

def default_value_for_type(tname):
    t = (tname or "any").lower()
    if t in ("array", "list"):
        return []
    if t in ("object", "dict", "map"):
        return {}
    if t in ("number", "integer", "float", "int"):
        return None
    if t in ("boolean", "bool"):
        return None
    if t in ("string", "str"):
        return ""
    return None


def apply_contract(contract, result):
    """把 output_contract 的全部字段逐一对齐进 result。

    规则：不丢键、不改名、不删未知字段。缺值用类型化默认值（string->""，
    array->[]，object->{}，number/bool->null）；已有值原样保留。返回缺失字段清单。
    """
    missing = []
    for field, spec in contract.items():
        if field not in result:
            result[field] = default_value_for_type(spec.get("type"))
            missing.append(field)
    return missing


def make_skeleton(case_info, started_at):
    """构造 status=partial 的最小合法结果骨架（前 3 分钟内必须落盘一次）。"""
    result = {
        "case_id": case_info["case_id"],
        "status": "partial",
        "change_log": [{
            "time": started_at,
            "action": "scaffold",
            "detail": "落盘 partial 结果骨架；等待后续增量改进",
        }],
    }
    # 先按 output_contract 原样回填全部键，保证即使后续阶段失败也不缺字段
    missing = apply_contract(case_info["contract"], result)
    # 通用富化字段（评分项），数组先置空，后续阶段增量填充
    for key, val in {
        "primary_outputs": [], "editable_source_files": [],
        "sources": [], "uncertainty": [], "pending_human": [], "errors": [],
        "degradations": [], "evidence_map": [], "provenance": [],
    }.items():
        if key not in result:
            result[key] = val
    result["runtime"] = {
        "started_at": started_at,
        "case_keys": sorted(case_info["raw"].keys()) if isinstance(case_info["raw"], dict) else [],
        "contract_fields": list(case_info["contract"].keys()),
        "missing_contract_fields": missing,
    }
    if case_info["warnings"]:
        for w in case_info["warnings"]:
            result["uncertainty"].append({
                "item": "input", "reason": w, "impact": "可能影响后续抽取",
                "mitigation": "检查 /input 目录后重跑",
            })
    return result


def append_change_log(result, action, detail):
    log = result.setdefault("change_log", [])
    if not isinstance(log, list):
        log = []
        result["change_log"] = log
    log.append({"time": now_iso(), "action": action, "detail": detail})
    return result


def load_or_skeleton(result_path, case_info):
    if os.path.exists(result_path):
        existing = load_json(result_path)
        if isinstance(existing, dict):
            return existing
    res = make_skeleton(case_info, now_iso())
    save_json(result_path, res)
    return res


# ---------------------------------------------------------------------------
# XRD 数据解析与自查
# ---------------------------------------------------------------------------

def _is_numeric(token):
    try:
        float(token)
        return True
    except (ValueError, TypeError):
        return False


def _split_line(line):
    """按逗号/分号/制表符/空白拆分一行，返回 token 列表。"""
    line = line.strip()
    if not line:
        return []
    if "," in line:
        return [t.strip() for t in line.split(",")]
    if ";" in line:
        return [t.strip() for t in line.split(";")]
    if "\t" in line:
        return [t.strip() for t in line.split("\t")]
    return line.split()


def parse_xy(path):
    """解析两列/多列 2θ-强度文本数据，返回 (x, y, meta)。

    自动跳过表头/注释行，识别分隔符，取前两个数值列为 (x, y)。
    不抛异常；失败返回 (None, None, meta) 并把原因写入 meta["error"]。
    """
    meta = {"path": path, "n_header": 0, "delimiter": None, "n_points": 0,
            "error": None, "columns": None}
    text = read_text(path)
    if text is None:
        meta["error"] = "文件过大或不可读"
        return None, None, meta
    x, y = [], []
    header = 0
    for raw in text.splitlines():
        tokens = _split_line(raw)
        if not tokens:
            continue
        numeric = [_is_numeric(t) for t in tokens]
        nnum = sum(numeric)
        if nnum < 2:
            header += 1
            continue
        # 首个数值列对 x，第二列对 y
        idx = [i for i, ok in enumerate(numeric) if ok]
        try:
            xv = float(tokens[idx[0]])
            yv = float(tokens[idx[1]])
        except (ValueError, IndexError):
            header += 1
            continue
        x.append(xv)
        y.append(yv)
    meta["n_header"] = header
    meta["n_points"] = len(x)
    meta["columns"] = "x,y" if len(x) else None
    if not x:
        meta["error"] = "未解析到两列数值数据"
        return None, None, meta
    return x, y, meta


def _merge_close_peaks(peaks, x, y, min_dist_deg=0.5):
    """把 2θ 距离过近的峰合并，保留强度更高者。"""
    if not peaks:
        return []
    merged = []
    for i in peaks:
        if merged and abs(x[i] - x[merged[-1]]) < min_dist_deg:
            prev = merged[-1]
            if y[i] > y[prev]:
                merged[-1] = i
        else:
            merged.append(i)
    return merged


def detect_peaks(x, y, min_prominence_frac=0.03, min_distance_deg=0.3):
    """在 (x, y) 上检出局部极大值（峰顶），返回 [index, ...]。

    阈值 = 全局最大值的 min_prominence_frac，最小峰间距 = min_distance_deg。
    """
    n = len(y)
    if n < 3:
        return []
    ymax = max(y)
    if ymax <= 0:
        return []
    threshold = ymax * min_prominence_frac
    raw = []
    for i in range(1, n - 1):
        if y[i] >= threshold and y[i] >= y[i - 1] and y[i] > y[i + 1]:
            raw.append(i)
        elif y[i] >= threshold and y[i] >= y[i - 1] and y[i] == y[i + 1]:
            # 平台：取平台中心靠前
            raw.append(i)
    return _merge_close_peaks(raw, x, y, min_distance_deg)


def check_xrd_data(x, y, meta):
    """对解析出的 XRD 数据做逐项自查，返回 issues 列表。

    每项含 severity / code / message / locator / quote / evidence_id。
    严重级别：error（必改）、warning（建议）、info（提示）。
    """
    issues = []
    n = len(x)
    path = meta.get("path", "")
    ev = 0

    def add(sev, code, msg, locator, quote):
        nonlocal ev
        ev += 1
        issues.append({
            "severity": sev, "code": code, "message": msg,
            "locator": {"file": os.path.basename(path), "where": locator},
            "quote": quote, "evidence_id": "ev_%03d" % ev,
        })

    if n < 3:
        add("error", "xrd_too_few_points", "数据点过少，无法成图", "whole file", "")
        return issues

    # 1) x 单调性
    strictly = all(x[i] < x[i + 1] for i in range(n - 1))
    monotonic = all(x[i] <= x[i + 1] for i in range(n - 1))
    if not monotonic:
        add("error", "x_not_monotonic", "2θ 列未按升序排列，需排序后再绘图",
            "column x", "首行 x=%.4f" % x[0])
    elif not strictly:
        add("warning", "x_duplicates", "2θ 列存在重复值",
            "column x", "存在重复 2θ 值")

    # 2) 负强度
    neg = [i for i, v in enumerate(y) if v < 0]
    if neg:
        add("error", "negative_intensity", "强度存在负值（%d 个点）" % len(neg),
            "column y, index=%d" % neg[0], "y[%d]=%.6g" % (neg[0], y[neg[0]]))

    # 3) 长零平台
    zero_run = best = 0
    for v in y:
        zero_run = zero_run + 1 if v == 0 else 0
        best = max(best, zero_run)
    if best >= max(20, int(0.05 * n)):
        add("warning", "zero_plateau", "存在长段零强度平台，疑似采集异常或删改",
            "column y", "连续零值 %d 点" % best)

    # 4) 单点尖刺（比左右邻域高很多）
    for i in range(1, n - 1):
        if y[i] > 0 and y[i] > 3 * max(y[i - 1], y[i + 1], 1e-9):
            add("warning", "spike", "疑似单点尖刺（电子噪声/坏点）",
                "index=%d" % i, "y[%d]=%.6g" % (i, y[i]))
            break

    # 5) 2θ 量程合理性
    x0, x1 = min(x), max(x)
    if x1 - x0 > 180 or x0 < -1 or x1 > 200:
        add("warning", "x_range_odd", "2θ 量程异常（%.2f–%.2f）" % (x0, x1),
            "column x", "min=%.4f max=%.4f" % (x0, x1))
    elif x1 - x0 < 2:
        add("warning", "x_range_narrow", "2θ 量程过窄（%.2f–%.2f）" % (x0, x1),
            "column x", "min=%.4f max=%.4f" % (x0, x1))

    # 6) 点数
    if n > 200000:
        add("info", "too_many_points", "数据点过多，成图将降采样",
            "whole file", "n=%d" % n)

    # 7) 峰检出（为图面标注与 hkl 核对服务）
    peaks = detect_peaks(x, y)
    if not peaks:
        add("info", "no_peaks", "未检出显著衍射峰（可能为无定型或背景）",
            "whole file", "")
    return issues, peaks


# ---------------------------------------------------------------------------
# SVG 渲染（可编辑、分层、带证据互指）
# ---------------------------------------------------------------------------

def _downsample(x, y, limit=2000):
    n = len(x)
    if n <= limit:
        return x, y
    step = n / float(limit)
    xs, ys = [], []
    for k in range(limit):
        i = min(n - 1, int(round(k * step)))
        xs.append(x[i])
        ys.append(y[i])
    return xs, ys


def _ticks(lo, hi, n_ticks=6):
    if hi <= lo:
        return [lo]
    span = hi - lo
    step = span / float(n_ticks)
    mag = 10 ** math.floor(math.log10(step))
    for mult in (1, 2, 2.5, 5, 10):
        if step / mag <= mult:
            step = mult * mag
            break
    out = []
    v = math.ceil(lo / step) * step
    while v <= hi + 1e-9:
        out.append(v)
        v += step
    return out


def render_xrd_svg(spec, out_path):
    """把 figure_spec 渲染为分层可编辑 SVG。

    spec 结构：
      figure.{width,height,title,xlabel,ylabel}
      series[]: {id,label,kind:"line"|"sticks",color,x[],y[],offset,peaks[]}
      peaks[]（series 内）: {pos,hkl,intensity}
      evidence[]: {element,evidence_id,source_ref}
    """
    fig = spec.get("figure", {})
    W = int(fig.get("width", 1600))
    H = int(fig.get("height", 1000))
    title = fig.get("title", "")
    xlabel = fig.get("xlabel", "2θ / degree")
    ylabel = fig.get("ylabel", "Intensity / a.u.")
    ml, mr, mt, mb = 130, 70, 90, 120
    plot_w, plot_h = W - ml - mr, H - mt - mb

    series = spec.get("series", [])
    evidence = spec.get("evidence", [])

    # 计算 x / y 全局范围
    all_x, all_y = [], []
    for s in series:
        if s.get("kind") == "sticks":
            for p in s.get("peaks", []):
                all_x.append(float(p.get("pos", 0)))
                all_y.append(float(p.get("intensity", 1)))
        else:
            xs = s.get("x") or []
            ys = s.get("y") or []
            all_x.extend(xs)
            all_y.extend(ys)
    xmin = min(all_x) if all_x else 0.0
    xmax = max(all_x) if all_x else 10.0
    if xmax == xmin:
        xmax = xmin + 10.0
    ymin = min(all_y) if all_y else 0.0
    ymax = max(all_y) if all_y else 1.0
    if ymax == ymin:
        ymax = ymin + 1.0
    # y 下界对强度通常取 0（除非有负值）
    if ymin > 0:
        ymin = 0.0

    def sx(v):
        return ml + (v - xmin) / (xmax - xmin) * plot_w

    def sy(v):
        return mt + (ymax - v) / (ymax - ymin) * plot_h

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" font-family="Arial, Helvetica, sans-serif">'
                 % (W, H, W, H))
    parts.append('<!-- XRD figure: editable vector source. data-evidence-id links '
                 'elements to evidence_map. -->')
    parts.append('<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (W, H))

    if title:
        parts.append('<text x="%d" y="40" text-anchor="middle" '
                     'font-size="30" font-weight="bold" fill="#111111">%s</text>'
                     % (W // 2, _esc(title)))

    # 图面背景与边框
    parts.append('<g id="plot-frame">')
    parts.append('<rect x="%d" y="%d" width="%d" height="%d" fill="#ffffff" '
                 'stroke="#333333" stroke-width="2"/>' % (ml, mt, plot_w, plot_h))
    parts.append('</g>')

    # 网格
    parts.append('<g id="grid" stroke="#d8d8d8" stroke-width="1">')
    for t in _ticks(xmin, xmax, 8):
        parts.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d"/>'
                     % (sx(t), mt, sx(t), mt + plot_h))
    for t in _ticks(ymin, ymax, 6):
        parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>'
                     % (ml, sy(t), ml + plot_w, sy(t)))
    parts.append('</g>')

    # 坐标轴刻度与标签
    parts.append('<g id="axes" fill="#111111" font-size="24">')
    for t in _ticks(xmin, xmax, 8):
        parts.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" '
                     'stroke="#333333" stroke-width="1.5"/>'
                     % (sx(t), mt + plot_h, sx(t), mt + plot_h + 8))
        parts.append('<text x="%.1f" y="%d" text-anchor="middle">%s</text>'
                     % (sx(t), mt + plot_h + 38, _fmt(t)))
    for t in _ticks(ymin, ymax, 6):
        parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" '
                     'stroke="#333333" stroke-width="1.5"/>'
                     % (ml, sy(t), ml - 8, sy(t)))
        parts.append('<text x="%d" y="%.1f" text-anchor="end">%s</text>'
                     % (ml - 14, sy(t) + 8, _fmt(t)))
    parts.append('<text x="%d" y="%d" text-anchor="middle" font-size="28" '
                 'font-weight="bold">%s</text>'
                 % (ml + plot_w // 2, H - 40, _esc(xlabel)))
    parts.append('<text x="38" y="%d" text-anchor="middle" font-size="28" '
                 'font-weight="bold" transform="rotate(-90 38 %d)">%s</text>'
                 % (mt + plot_h // 2, mt + plot_h // 2, _esc(ylabel)))
    parts.append('</g>')

    # 序列与证据互指
    ev_map = {}
    for e in evidence:
        ev_map[str(e.get("element"))] = e
    for idx, s in enumerate(series):
        color = s.get("color") or SERIES_PALETTE[idx % len(SERIES_PALETTE)]
        sid = _esc(s.get("id", "s%d" % idx))
        ev = ev_map.get(s.get("id"), {})
        evid = _esc(ev.get("evidence_id", ""))
        sref = _esc(ev.get("source_ref", ""))
        attrs = ' id="%s"' % sid
        if evid:
            attrs += ' data-evidence-id="%s"' % evid
        if sref:
            attrs += ' data-source-ref="%s"' % sref
        parts.append('<g%s>' % attrs)
        if s.get("kind") == "sticks":
            for p in s.get("peaks", []):
                px = sx(float(p.get("pos", 0)))
                py0 = mt + plot_h
                py1 = sy(float(p.get("intensity", 1)))
                parts.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                             'stroke="%s" stroke-width="2.5"/>' % (px, py0, px, py1, color))
                if p.get("hkl"):
                    parts.append('<text x="%.1f" y="%.1f" text-anchor="middle" '
                                 'font-size="20" fill="%s">%s</text>'
                                 % (px, py1 - 8, color, _esc(str(p["hkl"]))))
        else:
            xs, ys = _downsample(s.get("x") or [], s.get("y") or [], 2000)
            if xs:
                pts = " ".join("%.2f,%.2f" % (sx(v), sy(w)) for v, w in zip(xs, ys))
                parts.append('<polyline points="%s" fill="none" stroke="%s" '
                             'stroke-width="2.5" stroke-linejoin="round" '
                             'stroke-linecap="round"/>' % (pts, color))
            for pk in s.get("peaks", []):
                px = sx(float(pk.get("pos", 0)))
                py = sy(float(pk.get("intensity", 1)))
                parts.append('<circle cx="%.1f" cy="%.1f" r="5" fill="%s"/>'
                             % (px, py, color))
                if pk.get("hkl"):
                    parts.append('<text x="%.1f" y="%.1f" text-anchor="middle" '
                                 'font-size="20" fill="%s">%s</text>'
                                 % (px, py - 14, color, _esc(str(pk["hkl"]))))
        parts.append('</g>')

    # 图例（与 series 同源，逐项一致）
    legend = spec.get("legend", {})
    if legend.get("show", True) and series:
        lx = ml + plot_w - 20
        ly = mt + 20
        parts.append('<g id="legend" font-size="22" fill="#111111">')
        parts.append('<rect x="%d" y="%d" width="0" height="0" fill="none"/>'
                     % (lx, ly))
        n_items = len([s for s in series if s.get("label")])
        box_h = n_items * 36 + 30
        parts.append('<rect x="%d" y="%d" width="320" height="%d" fill="#ffffff" '
                     'fill-opacity="0.9" stroke="#999999"/>' % (lx - 320, ly, box_h))
        for i, s in enumerate(series):
            label = s.get("label")
            if not label:
                continue
            color = s.get("color") or SERIES_PALETTE[i % len(SERIES_PALETTE)]
            yy = ly + 28 + i * 36
            parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" '
                         'stroke-width="3"/>' % (lx - 300, yy, lx - 250, yy, color))
            parts.append('<text x="%d" y="%d">%s</text>'
                         % (lx - 238, yy + 7, _esc(str(label))))
        parts.append('</g>')

    parts.append('</svg>')
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(parts))
    return out_path


def _fmt(v):
    if v == int(v):
        return str(int(v))
    return ("%.4g" % v)


def svg_inventory(path):
    """校验 SVG 可解析并统计图元，返回 dict。"""
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        n_el = sum(1 for _ in root.iter())
        n_ev = len(root.findall(".//*[@data-evidence-id]"))
        return {"parseable": True, "elements": n_el,
                "evidence_links": n_ev, "root_tag": root.tag}
    except (ET.ParseError, OSError) as exc:
        return {"parseable": False, "error": str(exc), "elements": 0,
                "evidence_links": 0, "root_tag": None}


# ---------------------------------------------------------------------------
# 导出（SVG -> PNG/PDF，诚实降级）
# ---------------------------------------------------------------------------

def _find_exporter():
    """按优先级探测可用的矢量/位图导出器，返回 (tool, cmd 列表) 或 (None, [])。

    探测要求 exit code 为 0（Windows 上 `convert` 可能指向系统磁盘转换工具，
    其 `-version` 返回非零，必须排除）。
    """
    candidates = [
        ("rsvg-convert", ["rsvg-convert", "--version"]),
        ("inkscape", ["inkscape", "--version"]),
        ("magick", ["magick", "-version"]),
        ("convert", ["convert", "-version"]),
    ]
    for tool, probe in candidates:
        try:
            cp = subprocess.run(probe, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, check=False, timeout=10)
            if cp.returncode == 0:
                return tool, probe
        except (OSError, subprocess.SubprocessError):
            continue
    return None, []


def export_svg(svg, out_dir, work_dir):
    """尝试导出 PNG/PDF，返回 records；失败时如实记录 failed+reason，不伪造。"""
    records = []
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    tool, _probe = _find_exporter()
    base = os.path.splitext(os.path.basename(svg))[0]

    def attempt(fmt, cmd):
        dest = os.path.join(out_dir, "%s.%s" % (base, fmt))
        try:
            cp = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=120)
            if cp.returncode == 0 and os.path.exists(dest):
                return {"path": "%s.%s" % (base, fmt), "format": fmt,
                        "tool": tool, "status": "ok", "bytes": os.path.getsize(dest)}
            return {"path": "%s.%s" % (base, fmt), "format": fmt, "tool": tool,
                    "status": "failed", "reason": "exit=%d" % cp.returncode}
        except (OSError, subprocess.SubprocessError) as exc:
            return {"path": "%s.%s" % (base, fmt), "format": fmt, "tool": tool,
                    "status": "failed", "reason": str(exc)}

    if tool is None:
        for fmt in ("png", "pdf"):
            records.append({"path": "%s.%s" % (base, fmt), "format": fmt,
                            "tool": None, "status": "failed",
                            "reason": "无可用导出器（rsvg-convert/inkscape/magick）"})
        return records

    if tool in ("rsvg-convert", "magick", "convert"):
        records.append(attempt("png", [tool, "-d", "300", "-w", "1600",
                                       svg, os.path.join(out_dir, base + ".png")]))
        records.append(attempt("pdf", [tool, svg, os.path.join(out_dir, base + ".pdf")]))
    else:  # inkscape
        records.append(attempt("png", ["inkscape", svg, "--export-type=png",
                                       "--export-filename",
                                       os.path.join(out_dir, base + ".png"),
                                       "--export-dpi=300"]))
        records.append(attempt("pdf", ["inkscape", svg, "--export-type=pdf",
                                       "--export-filename",
                                       os.path.join(out_dir, base + ".pdf")]))
    return records


# ---------------------------------------------------------------------------
# 契约校验
# ---------------------------------------------------------------------------

def validate_result(result_path, output_dir):
    """校验 result.json 契约与产物存在性，返回 (errors, warnings)。"""
    errors, warnings = [], []
    res = load_json(result_path)
    if not isinstance(res, dict):
        errors.append("result.json 缺失或不可解析: %s" % result_path)
        return errors, warnings
    if not res.get("case_id"):
        warnings.append("case_id 为空")
    if res.get("status") not in ALLOWED_STATUS:
        errors.append("status 非法: %r（允许 %s）" % (res.get("status"),
                                                    "/".join(ALLOWED_STATUS)))
    if "change_log" not in res or not isinstance(res.get("change_log"), list):
        errors.append("缺少 change_log（数组）")
    else:
        for entry in res["change_log"]:
            if not isinstance(entry, dict) or "time" not in entry \
                    or "action" not in entry or "detail" not in entry:
                errors.append("change_log 条目缺 time/action/detail 之一")
                break
    for key in ("sources", "uncertainty", "pending_human"):
        if key not in res:
            errors.append("缺少字段: %s" % key)
    # output_contract 字段完整性（若 result 记录了 contract_fields）
    contract_fields = (res.get("runtime") or {}).get("contract_fields", [])
    for f in contract_fields:
        if f not in res:
            errors.append("output_contract 字段缺失: %s" % f)
    # 产物存在性：primary_outputs / editable_source_files / export_files
    for key in ("primary_outputs", "editable_source_files", "export_files"):
        if key in res:
            for item in res[key] or []:
                p = item.get("path") if isinstance(item, dict) else None
                if p and not os.path.exists(os.path.join(output_dir, p)):
                    warnings.append("产物路径不存在: %s" % p)
    return errors, warnings


# ---------------------------------------------------------------------------
# 合并（evidence / provenance / change_log 增量）
# ---------------------------------------------------------------------------

def merge_result(result_path, evidence_path, spec_path, work_dir):
    """把 evidence_map / figure_spec 合并进 result.json，追加 change_log。"""
    res = load_json(result_path)
    if not isinstance(res, dict):
        return {"status": "failed", "errors": ["result.json 不可解析"]}
    evidence = load_json(evidence_path) or {}
    spec = load_json(spec_path) or {}
    if isinstance(evidence, dict):
        em = evidence.get("evidence_map", [])
        prov = evidence.get("provenance", [])
    else:
        em, prov = [], []
    res.setdefault("evidence_map", [])
    if isinstance(res.get("evidence_map"), list) and em:
        res["evidence_map"] = em
    res.setdefault("provenance", [])
    if isinstance(res.get("provenance"), list) and prov:
        res["provenance"] = prov
    # sources 汇总
    if "sources" not in res:
        res["sources"] = []
    if isinstance(spec, dict):
        for s in spec.get("series", []):
            ref = s.get("source_ref")
            if ref and not any(x.get("ref") == ref for x in res["sources"]):
                res["sources"].append({"ref": ref, "path": s.get("source_path", ""),
                                       "locator": s.get("locator", ""),
                                       "used_for": s.get("used_for", "XRD 数据系列")})
    append_change_log(res, "merge", "合并 evidence_map(%d) 与 provenance(%d) 到 result.json"
                      % (len(em), len(prov)))
    # 状态：全部导出成功 -> complete，否则 partial
    exports = res.get("export_files", [])
    if exports and all(e.get("status") == "ok" for e in exports):
        res["status"] = "complete"
    else:
        res["status"] = res.get("status", "partial")
    save_json(result_path, res)
    return res
