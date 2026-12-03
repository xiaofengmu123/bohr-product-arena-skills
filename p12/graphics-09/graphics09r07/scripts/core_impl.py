#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — curve-digitizer 的健壮实现（仅 Python 标准库）。

本文件承担全部实际逻辑，main.py 只做薄调度。设计取舍：
  1. 任何输入异常都不抛 traceback，而是记录到 errors/degradations 并继续。
  2. JSON 一律经 utf-8-sig 容错读取，坏编码/坏 JSON 只降级、不崩溃。
  3. 文本/二进制文件均设大小上限，超限跳过并写明原因。
  4. 所有写盘走「临时文件 + os.replace」，避免留下半截产物。
  5. SVG 渲染完全确定性：同一 figure_model.json 重复渲染结果逐字节一致。
"""

import datetime
import json
import os
import shutil
import struct
import subprocess
import tempfile

SCHEMA_VERSION = "3.0.0"

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff")
PDF_EXT = (".pdf",)
DATA_EXT = (".csv", ".tsv", ".txt", ".json", ".xlsx", ".xls", ".dat")

# 体积护栏：超限文件跳过并记录，避免超大输入拖垮运行
MAX_TEXT_BYTES = 2 * 1024 * 1024        # 2 MB
MAX_BINARY_BYTES = 200 * 1024 * 1024    # 200 MB

# 证据状态与结果状态（术语固定，便于机器复核）
EVIDENCE_STATUS = ("confirmed", "inferred", "pending_human", "conflict", "not_reported")
RESULT_STATUS = ("complete", "partial", "failed", "insufficient_evidence", "input_error")


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def now_iso():
    """返回带时区的 ISO8601 时间串（UTC）。"""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text_robust(path, max_bytes=MAX_TEXT_BYTES):
    """按 utf-8-sig 容错读取文本；返回 (text, error)。"""
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return None, "stat 失败: %s" % exc
    if size > max_bytes:
        return None, "文件超过 %d 字节上限，已跳过" % max_bytes
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            return fh.read(), None
    except Exception as exc:  # noqa: BLE001
        return None, "读取失败: %s" % exc


def load_json_robust(path, max_bytes=MAX_TEXT_BYTES):
    """容错加载 JSON；返回 (obj, error)。坏 JSON 不抛异常。"""
    text, err = read_text_robust(path, max_bytes)
    if err is not None:
        return None, err
    if text is None or not text.strip():
        return None, "文件为空"
    try:
        return json.loads(text), None
    except Exception as exc:  # noqa: BLE001
        return None, "JSON 解析失败: %s" % exc


def save_json(path, obj):
    """原子写 JSON；返回 (ok, error)。写盘失败不抛异常。"""
    try:
        d = os.path.dirname(os.path.abspath(path))
        os.makedirs(d, exist_ok=True)
        tmp = path + ".tmp-%d" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
        return True, None
    except Exception as exc:  # noqa: BLE001
        for candidate in (path + ".tmp-%d" % os.getpid(),):
            try:
                if os.path.exists(candidate):
                    os.unlink(candidate)
            except OSError:
                pass
        return False, str(exc)


def write_text(path, text):
    """原子写文本；返回 (ok, error)。"""
    try:
        d = os.path.dirname(os.path.abspath(path))
        os.makedirs(d, exist_ok=True)
        tmp = path + ".tmp-%d" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
        return True, None
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def _degradation(item, reason, impact, mitigation=""):
    return {"item": item, "reason": reason, "impact": impact, "mitigation": mitigation}


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------
def discover_inputs(input_dir):
    """扫描输入目录，返回 (case_path, task_path, materials, warnings)。

    不假设固定文件名/键名；坏文件、超限文件只记录警告。
    """
    warnings = []
    case_path = None
    task_path = None
    materials = []
    if not input_dir:
        input_dir = "/input"
    if not os.path.isdir(input_dir):
        warnings.append(_degradation(
            "input-dir", "输入目录不存在: %s" % input_dir,
            "无法发现任何材料", "确认挂载路径为 /input 后再运行"))
        return None, None, [], warnings
    try:
        names = sorted(os.listdir(input_dir))
    except OSError as exc:
        warnings.append(_degradation(
            "input-dir", "列出目录失败: %s" % exc,
            "无法发现任何材料", "确认目录可读"))
        return None, None, [], warnings
    for name in names:
        path = os.path.join(input_dir, name)
        if not os.path.isfile(path):
            continue
        low = name.lower()
        if low == "case.json":
            case_path = path
            continue
        if low == "task.md":
            task_path = path
            continue
        try:
            size = os.path.getsize(path)
        except OSError as exc:
            warnings.append(_degradation(
                name, "stat 失败: %s" % exc, "跳过该材料", "检查文件权限"))
            continue
        limit = MAX_BINARY_BYTES if low.endswith(IMAGE_EXT + PDF_EXT) else MAX_TEXT_BYTES
        if size > limit:
            warnings.append(_degradation(
                name, "文件 %d 字节超过上限 %d" % (size, limit), "跳过该材料",
                "压缩或裁剪后重试"))
            continue
        materials.append(path)
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    """读取 case.json 与 task.md，返回摘要 dict（含 output_contract 原始值）。"""
    summary = {
        "case_id": "unknown",
        "title": "",
        "task_text": "",
        "output_contract": None,
        "case_keys": [],
        "case_error": None,
        "task_error": None,
    }
    if case_path:
        obj, err = load_json_robust(case_path)
        if err is not None:
            summary["case_error"] = err
        elif isinstance(obj, dict):
            summary["case_id"] = obj.get("case_id") or obj.get("id") or "unknown"
            summary["title"] = obj.get("title") or obj.get("task") or ""
            summary["output_contract"] = obj.get("output_contract")
            summary["case_keys"] = sorted(str(k) for k in obj.keys())
            summary["task_text"] = obj.get("task") or obj.get("description") or ""
        elif isinstance(obj, list):
            summary["case_error"] = "case.json 是数组而非对象，无法确定案例"
        else:
            summary["case_error"] = "case.json 顶层类型为 %s" % type(obj).__name__
    if task_path:
        text, err = read_text_robust(task_path)
        if err is not None:
            summary["task_error"] = err
        else:
            if not summary.get("task_text"):
                summary["task_text"] = text
            if not summary.get("title"):
                for line in text.splitlines():
                    stripped = line.strip()
                    if stripped.startswith("#"):
                        summary["title"] = stripped.lstrip("#").strip()
                        break
    return summary


# ---------------------------------------------------------------------------
# 结果骨架 / 中间表示
# ---------------------------------------------------------------------------
def make_skeleton(summary, started):
    """构造合法的 partial 结果骨架。

    关键规则：题目 output_contract 的全部键必须原样保留（缺值 null），
    不改名、不删除未知键；随后增补本包字段。
    """
    contract = summary.get("output_contract")
    result = {}
    if isinstance(contract, dict):
        for key in contract:
            result[key] = None
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                result[item] = None
    case_id = summary.get("case_id") or "unknown"
    result["case_id"] = case_id
    result["status"] = "partial"

    standard = {
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "data_files": [],
        "intermediate_artifacts": [],
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"time": started, "action": "scaffold", "detail": "写入 partial 结果骨架"}],
        "runtime": {"started_at": started, "case_keys": summary.get("case_keys", [])},
        "digitization": {"n_curves": 0, "n_points": 0, "axis_residuals": []},
        "contract": contract,
    }
    for key, value in standard.items():
        if key not in result or result[key] is None:
            result[key] = value
    if summary.get("case_error"):
        result["errors"].append({"item": "case.json", "message": summary["case_error"]})
    if summary.get("task_error"):
        result["errors"].append({"item": "task.md", "message": summary["task_error"]})
    return result


def make_plan_skeleton(summary, image_meta):
    """写第一级中间表示：提取计划 plan.json。"""
    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": summary.get("case_id") or "unknown",
        "created_at": now_iso(),
        "source_image": image_meta or {},
        "steps": [
            {"id": "calibrate-axes", "status": "todo",
             "note": "每轴至少 2 个标定锚点（数据坐标 ↔ 像素坐标）", "evidence": []},
            {"id": "extract-curves", "status": "todo",
             "note": "每条曲线至少 2 个点，逐点记录像素与数据坐标", "evidence": []},
            {"id": "map-legend", "status": "todo",
             "note": "图例与曲线同源对应，逐字抄录图例文本", "evidence": []},
        ],
        "curves": [],
        "axis_notes": "",
        "uncertainty": [],
    }


def model_from_plan(plan):
    """从 plan 初始化第二级中间表示 figure_model.json（单一事实源）。"""
    plan = plan or {}
    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": plan.get("case_id") or "unknown",
        "created_at": now_iso(),
        "source": plan.get("source_image") or {},
        "canvas": {"width_px": 0, "height_px": 0, "unit": "px"},
        "axes": {
            "x": {"label": "", "unit": "", "scale": "linear", "calibration": [], "range": None},
            "y": {"label": "", "unit": "", "scale": "linear", "calibration": [], "range": None},
        },
        "curves": [],
        "legend": [],
        "uncertainty": [],
    }


# ---------------------------------------------------------------------------
# 图像元数据（标准库手写解析，不依赖 PIL）
# ---------------------------------------------------------------------------
def read_image_meta(path):
    """尽力读取宽高与格式；解析不了则如实返回 unknown，不抛异常。"""
    meta = {"path": path, "format": None, "width_px": None, "height_px": None}
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        meta["error"] = "stat 失败: %s" % exc
        return meta
    if size > MAX_BINARY_BYTES:
        meta["error"] = "超过二进制体积上限 %d" % MAX_BINARY_BYTES
        return meta
    if size < 8:
        meta["error"] = "文件过小，无法识别"
        return meta
    try:
        with open(path, "rb") as fh:
            head = fh.read(32)
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            meta["format"] = "png"
            if len(head) >= 24:
                width, height = struct.unpack(">II", head[16:24])
                meta["width_px"], meta["height_px"] = width, height
        elif head[:2] == b"\xff\xd8":
            meta["format"] = "jpeg"
            _jpeg_size(path, meta)
        elif head[:6] in (b"GIF87a", b"GIF89a"):
            meta["format"] = "gif"
            width, height = struct.unpack("<HH", head[6:10])
            meta["width_px"], meta["height_px"] = width, height
        elif head[:2] == b"BM":
            meta["format"] = "bmp"
            width, height = struct.unpack("<ii", head[18:26])
            meta["width_px"], meta["height_px"] = width, height
        elif head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            meta["format"] = "webp"
            _webp_size(path, meta)
        else:
            meta["format"] = "unknown"
    except Exception as exc:  # noqa: BLE001
        meta["error"] = "解析失败: %s" % exc
    return meta


def _jpeg_size(path, meta):
    """扫描 JPEG 段，读取 SOF 中的宽高。"""
    try:
        with open(path, "rb") as fh:
            fh.read(2)  # SOI
            for _ in range(4096):
                byte = fh.read(1)
                if not byte:
                    return
                if byte != b"\xff":
                    continue
                marker = fh.read(1)
                if not marker:
                    return
                while marker == b"\xff":
                    marker = fh.read(1)
                code = marker[0]
                if code in (0xD8, 0xD9):
                    continue
                if 0xC0 <= code <= 0xCF and code not in (0xC4, 0xC8, 0xCC):
                    seg = fh.read(7)
                    if len(seg) >= 7:
                        height, width = struct.unpack(">HH", seg[3:7])
                        meta["width_px"], meta["height_px"] = width, height
                    return
                length_bytes = fh.read(2)
                if len(length_bytes) < 2:
                    return
                length = struct.unpack(">H", length_bytes)[0]
                if length < 2:
                    return
                fh.seek(length - 2, 1)
    except Exception as exc:  # noqa: BLE001
        meta["error"] = "JPEG 解析失败: %s" % exc


def _webp_size(path, meta):
    """尽力解析 WebP 尺寸（VP8X / VP8L / VP8）。"""
    try:
        with open(path, "rb") as fh:
            fh.read(12)
            chunk = fh.read(4)
            if chunk == b"VP8X":
                data = fh.read(10)
                if len(data) >= 10:
                    width = 1 + (data[4] | (data[5] << 8) | (data[6] << 16))
                    height = 1 + (data[7] | (data[8] << 8) | (data[9] << 16))
                    meta["width_px"], meta["height_px"] = width, height
            elif chunk == b"VP8L":
                data = fh.read(5)
                if len(data) >= 5:
                    bits = (data[1] << 0) | (data[2] << 8) | (data[3] << 16) | (data[4] << 24)
                    width = (bits & 0x3FFF) + 1
                    height = ((bits >> 14) & 0x3FFF) + 1
                    meta["width_px"], meta["height_px"] = width, height
            elif chunk == b"VP8 ":
                fh.read(3)
                data = fh.read(7)
                if len(data) >= 7:
                    width = (data[1] | (data[2] << 8)) & 0x3FFF
                    height = (data[3] | (data[4] << 8)) & 0x3FFF
                    meta["width_px"], meta["height_px"] = width, height
    except Exception as exc:  # noqa: BLE001
        meta["error"] = "WebP 解析失败: %s" % exc


# ---------------------------------------------------------------------------
# 标定拟合与坐标映射
# ---------------------------------------------------------------------------
def _fit_axis(calib, coord_index):
    """对单轴锚点做最小二乘线性拟合：data = slope * pixel + intercept。

    返回 None 表示无锚点；1 个锚点降级为 offset（slope=1）；≥2 个锚点计算残差。
    """
    xs, ys = [], []
    for item in calib:
        pixel = item.get("pixel")
        data = item.get("data")
        if pixel is None or data is None:
            continue
        try:
            pv = float(pixel[coord_index])
            dv = float(data)
        except (TypeError, ValueError, IndexError):
            continue
        xs.append(pv)
        ys.append(dv)
    if not xs:
        return None
    if len(xs) == 1:
        return {
            "kind": "offset", "slope": 1.0, "intercept": ys[0] - xs[0], "n": 1,
            "pixel_mean": xs[0], "data_mean": ys[0],
            "max_abs_data_resid": None, "max_abs_pixel_resid": None,
        }
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    if sxx <= 1e-12:
        return {
            "kind": "degenerate", "slope": 0.0, "intercept": my, "n": n,
            "pixel_mean": mx, "data_mean": my,
            "max_abs_data_resid": max(abs(y - my) for y in ys),
            "max_abs_pixel_resid": None,
        }
    slope = sxy / sxx
    intercept = my - slope * mx
    resid_data = [y - (slope * x + intercept) for x, y in zip(xs, ys)]
    resid_px = [r / slope for r in resid_data] if abs(slope) > 1e-12 else [0.0] * n
    return {
        "kind": "linear", "slope": slope, "intercept": intercept, "n": n,
        "pixel_mean": mx, "data_mean": my,
        "max_abs_data_resid": max(abs(r) for r in resid_data),
        "max_abs_pixel_resid": max(abs(r) for r in resid_px),
    }


def _data_to_pixel(fit, data_val):
    if fit is None:
        return None
    slope = fit["slope"]
    if abs(slope) < 1e-12:
        return fit["pixel_mean"]
    return (data_val - fit["intercept"]) / slope


def _map_point(data, xfit, yfit):
    """把数据坐标映射为画布像素；数据缺失时返回 (None, None)。"""
    if not isinstance(data, dict):
        return None, None
    try:
        dx = float(data.get("x"))
        dy = float(data.get("y"))
    except (TypeError, ValueError):
        return None, None
    return _data_to_pixel(xfit, dx), _data_to_pixel(yfit, dy)


def compute_axis_residuals(model):
    """量化「数据坐标 ↔ 像素锚点」双向校验偏差。"""
    axes = model.get("axes") or {}
    rows = []
    for axis, index in (("x", 0), ("y", 1)):
        calib = (axes.get(axis) or {}).get("calibration") or []
        fit = _fit_axis(calib, index)
        if fit is None:
            rows.append({"axis": axis, "status": "uncalibrated", "n_anchors": 0})
        else:
            rows.append({
                "axis": axis,
                "status": "ok" if fit["n"] >= 2 else "degraded",
                "n_anchors": fit["n"],
                "max_abs_pixel_resid": fit["max_abs_pixel_resid"],
                "max_abs_data_resid": fit["max_abs_data_resid"],
            })
    return rows


def point_residuals(model):
    """逐点比较「数据映射像素」与「记录像素锚点」的欧氏残差。"""
    axes = model.get("axes") or {}
    xfit = _fit_axis((axes.get("x") or {}).get("calibration") or [], 0)
    yfit = _fit_axis((axes.get("y") or {}).get("calibration") or [], 1)
    rows = []
    for curve in model.get("curves") or []:
        for point in curve.get("points", []):
            mapped = _map_point(point.get("data") or {}, xfit, yfit)
            pixel = point.get("pixel")
            if mapped[0] is None or pixel is None or len(pixel) < 2:
                continue
            try:
                dx = mapped[0] - float(pixel[0])
                dy = mapped[1] - float(pixel[1])
            except (TypeError, ValueError):
                continue
            rows.append({
                "curve_id": curve.get("id"),
                "point_id": point.get("id"),
                "residual_px": round((dx * dx + dy * dy) ** 0.5, 3),
                "dx_px": round(dx, 3),
                "dy_px": round(dy, 3),
            })
    return rows


# ---------------------------------------------------------------------------
# 模型校验
# ---------------------------------------------------------------------------
def validate_model(model):
    issues, warnings = [], []
    if not model:
        issues.append("figure_model.json 为空或缺失")
        return issues, warnings
    axes = model.get("axes") or {}
    for axis in ("x", "y"):
        calib = (axes.get(axis) or {}).get("calibration") or []
        if len(calib) < 2:
            issues.append("轴 %s 标定锚点不足 2 个（当前 %d）" % (axis, len(calib)))
    curves = model.get("curves") or []
    if not curves:
        warnings.append("未提取任何曲线")
    for curve in curves:
        points = curve.get("points") or []
        if len(points) < 2:
            issues.append("曲线 %s 点数不足 2（当前 %d）" % (curve.get("id", "?"), len(points)))
        for point in points:
            if point.get("pixel") is None or point.get("data") is None:
                warnings.append("曲线 %s 点 %s 缺少像素或数据坐标" % (
                    curve.get("id", "?"), point.get("id", "?")))
    return issues, warnings


# ---------------------------------------------------------------------------
# SVG 渲染（确定性、分层、可编辑）
# ---------------------------------------------------------------------------
def xml_escape(text):
    if text is None:
        return ""
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&apos;"))


def _num(value):
    try:
        return "%.6g" % float(value)
    except (TypeError, ValueError):
        return "0"


def _points_string(points, xfit, yfit):
    coords = []
    for point in points:
        mapped = _map_point(point.get("data") or {}, xfit, yfit)
        if mapped[0] is None:
            pixel = point.get("pixel")
            if pixel and len(pixel) >= 2:
                try:
                    mapped = (float(pixel[0]), float(pixel[1]))
                except (TypeError, ValueError):
                    continue
            else:
                continue
        coords.append("%.3f,%.3f" % (mapped[0], mapped[1]))
    return " ".join(coords)


def render_svg(model, out_path):
    """把 figure_model.json 渲染为分层可编辑 SVG，返回 SVG 文本。"""
    canvas = model.get("canvas") or {}
    width = int(canvas.get("width_px") or 0) or 1200
    height = int(canvas.get("height_px") or 0) or 900
    axes = model.get("axes") or {}
    xaxis = axes.get("x") or {}
    yaxis = axes.get("y") or {}
    xfit = _fit_axis(xaxis.get("calibration") or [], 0)
    yfit = _fit_axis(yaxis.get("calibration") or [], 1)

    lines = []
    lines.append('<?xml version="1.0" encoding="UTF-8"?>')
    lines.append('<svg xmlns="http://www.w3.org/2000/svg" version="1.1" '
                 'viewBox="0 0 %d %d" width="%d" height="%d" role="img">' % (width, height, width, height))
    lines.append('  <metadata>curve-digitizer v%s (editable layered SVG)</metadata>' % SCHEMA_VERSION)

    lines.append('  <g id="layer-axes" data-layer="axes">')
    lines.append('    <rect x="1" y="1" width="%d" height="%d" fill="none" stroke="#999" stroke-width="1"/>' % (width - 2, height - 2))
    for axis, fit, index, is_x in (("x", xfit, 0, True), ("y", yfit, 1, False)):
        calib = (axes.get(axis) or {}).get("calibration") or []
        for item in calib:
            pixel = item.get("pixel")
            data = item.get("data")
            if pixel is None:
                continue
            try:
                px = float(pixel[0])
                py = float(pixel[1])
            except (TypeError, ValueError, IndexError):
                continue
            label = _num(data) if data is not None else ""
            if is_x:
                lines.append('    <line x1="%.3f" y1="%.3f" x2="%.3f" y2="%.3f" stroke="#666" stroke-width="1"/>' % (px, py, px, py + 5))
                lines.append('    <text x="%.3f" y="%.3f" font-size="11" fill="#333" text-anchor="middle">%s</text>' % (px, py + 18, xml_escape(label)))
            else:
                lines.append('    <line x1="%.3f" y1="%.3f" x2="%.3f" y2="%.3f" stroke="#666" stroke-width="1"/>' % (px - 5, py, px, py))
                lines.append('    <text x="%.3f" y="%.3f" font-size="11" fill="#333" text-anchor="end">%s</text>' % (px - 8, py + 4, xml_escape(label)))
    xlabel = (xaxis.get("label") or "") + ((" (%s)" % xaxis["unit"]) if xaxis.get("unit") else "")
    ylabel = (yaxis.get("label") or "") + ((" (%s)" % yaxis["unit"]) if yaxis.get("unit") else "")
    if xlabel:
        lines.append('    <text x="%.1f" y="%.1f" font-size="13" fill="#222" text-anchor="middle">%s</text>' % (width / 2.0, height - 8, xml_escape(xlabel)))
    if ylabel:
        lines.append('    <text x="14" y="%.1f" font-size="13" fill="#222" text-anchor="middle" transform="rotate(-90 14 %.1f)">%s</text>' % (height / 2.0, height / 2.0, xml_escape(ylabel)))
    lines.append('  </g>')

    lines.append('  <g id="layer-curves" data-layer="curves">')
    for curve in model.get("curves") or []:
        curve_id = curve.get("id") or "curve"
        style = curve.get("style") or {}
        color = style.get("stroke") or curve.get("color") or "#1f77b4"
        source_ref = curve.get("source_ref") or ""
        pts = _points_string(curve.get("points") or [], xfit, yfit)
        lines.append('    <g id="curve-%s" data-source-ref="%s" data-layer="curve">' % (xml_escape(curve_id), xml_escape(source_ref)))
        lines.append('      <polyline points="%s" fill="none" stroke="%s" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>' % (pts, xml_escape(color)))
        for point in curve.get("points") or []:
            mapped = _map_point(point.get("data") or {}, xfit, yfit)
            if mapped[0] is None:
                continue
            lines.append('      <circle cx="%.3f" cy="%.3f" r="2.5" fill="%s" data-point-id="%s" data-evidence-id="%s" data-source-ref="%s"/>' % (
                mapped[0], mapped[1], xml_escape(color), xml_escape(point.get("id", "")),
                xml_escape(point.get("evidence_id", "")), xml_escape(point.get("source_ref", ""))))
        lines.append('    </g>')
    lines.append('  </g>')

    lines.append('  <g id="layer-legend" data-layer="legend">')
    ypos = 24
    for item in model.get("legend") or []:
        label = item.get("label") or item.get("curve_id") or ""
        lines.append('    <text x="%.1f" y="%.1f" font-size="12" fill="#333">%s</text>' % (width - 180, ypos, xml_escape(label)))
        ypos += 18
    lines.append('  </g>')
    lines.append('</svg>')
    text = "\n".join(lines) + "\n"
    ok, err = write_text(out_path, text)
    if not ok:
        return "<!-- write error: %s -->" % err
    return text


def svg_inventory(svg_path):
    """解析已写出的 SVG，返回图元计数与 XML 合法性。"""
    inv = {"curves": 0, "points": 0, "texts": 0, "groups": 0, "valid_xml": False}
    try:
        import xml.etree.ElementTree as ET
        tree = ET.parse(svg_path)
        for elem in tree.getroot().iter():
            tag = elem.tag.rsplit("}", 1)[-1]
            if tag == "g":
                inv["groups"] += 1
            elif tag == "text":
                inv["texts"] += 1
            elif tag == "polyline":
                inv["curves"] += 1
                attr = elem.get("points") or ""
                inv["points"] += len([s for s in attr.split() if s])
        inv["valid_xml"] = True
    except Exception as exc:  # noqa: BLE001
        inv["error"] = str(exc)
    return inv


# ---------------------------------------------------------------------------
# 导出 PNG/PDF（外部渲染器经 subprocess，缺失则如实标注）
# ---------------------------------------------------------------------------
def _tool_command(tool, exe, svg_path, out_path, fmt):
    if tool == "rsvg-convert":
        if fmt == "png":
            return [exe, "-w", "1200", "-h", "900", "-o", out_path, svg_path]
        return [exe, "-f", "pdf", "-o", out_path, svg_path]
    if tool == "inkscape":
        if fmt == "png":
            return [exe, svg_path, "--export-type=png", "--export-filename=" + out_path,
                    "--export-width=1200", "--export-height=900"]
        return [exe, svg_path, "--export-type=pdf", "--export-filename=" + out_path]
    if tool in ("magick", "convert"):
        if fmt == "png":
            return [exe, svg_path, "-resize", "1200x900", out_path]
        return [exe, svg_path, out_path]
    return None


def _probe_tool(exe, timeout=20):
    """探测外部渲染器是否可用，避免误选 Windows 内置 convert.exe 等同名程序。"""
    for flag in ("--version", "-version"):
        try:
            proc = subprocess.run([exe, flag], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, timeout=timeout)
            if proc.returncode == 0:
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _run_export(tool, exe, svg_path, out_path, fmt, timeout=180):
    attempts = [_tool_command(tool, exe, svg_path, out_path, fmt)]
    if tool == "inkscape" and fmt == "png":
        attempts.append([exe, svg_path, "--export-png=" + out_path,
                         "--export-width=1200", "--export-height=900"])
    for cmd in attempts:
        if not cmd:
            continue
        try:
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  timeout=timeout)
            if proc.returncode == 0 and os.path.exists(out_path):
                return True, ""
            err = (proc.stderr or proc.stdout or b"").decode("utf-8", "replace").strip()
            if err:
                return False, err[:500]
            return False, "exit code %d" % proc.returncode
        except FileNotFoundError:
            return False, "渲染器不存在: %s" % exe
        except subprocess.TimeoutExpired:
            return False, "渲染超时"
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)
    return False, "无可执行命令"


def export_svg(svg_path, out_dir, work_dir):
    """把 SVG 导出为 PNG/PDF；缺渲染器时记录 failed+reason，绝不伪造。"""
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(svg_path))[0]
    tools = []
    for tool in ("rsvg-convert", "inkscape", "magick", "convert"):
        exe = shutil.which(tool)
        if exe and _probe_tool(exe):
            tools.append((tool, exe))
    records = []
    for fmt, suffix, width, height in (("png", "png", 1200, 900), ("pdf", "pdf", None, None)):
        out_path = os.path.join(out_dir, base + "." + suffix)
        record = {
            "path": base + "." + suffix, "format": fmt,
            "width_px": width, "height_px": height,
            "tool": None, "status": "failed", "reason": "",
        }
        if not tools:
            record["reason"] = "未找到 SVG 渲染器（rsvg-convert/inkscape/magick/convert）"
        else:
            for tool, exe in tools:
                ok, err = _run_export(tool, exe, svg_path, out_path, fmt)
                if ok:
                    record.update({"tool": tool, "status": "ok", "reason": ""})
                    break
                record["reason"] = record["reason"] or ("%s: %s" % (tool, err))
                record["tool"] = record["tool"] or tool
        records.append(record)
    save_json(os.path.join(work_dir, "export_records.json"),
              {"svg": svg_path, "records": records, "time": now_iso()})
    return records


# ---------------------------------------------------------------------------
# 契约校验
# ---------------------------------------------------------------------------
def validate_result(result_path, model_path, output_dir):
    issues, warnings = [], []
    result, err = load_json_robust(result_path)
    if result is None:
        issues.append("result.json 不可解析: %s" % (err or ""))
        return issues, warnings
    for key in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if key not in result:
            issues.append("result.json 缺少字段 %s" % key)
    if result.get("status") not in RESULT_STATUS:
        warnings.append("status 取值异常: %r" % result.get("status"))
    for field in ("primary_outputs", "data_files", "export_files",
                  "editable_source_files", "intermediate_artifacts"):
        value = result.get(field, [])
        if not isinstance(value, list):
            issues.append("%s 应为数组" % field)
            continue
        for item in value:
            if isinstance(item, dict) and item.get("path"):
                target = os.path.join(output_dir, item["path"])
                if not os.path.exists(target):
                    warnings.append("产物不存在: %s" % item["path"])
    for entry in result.get("evidence_map", []):
        if not isinstance(entry, dict):
            issues.append("evidence_map 存在非对象条目")
            continue
        if not entry.get("locator"):
            issues.append("evidence_map 条目缺少 locator: %s" % entry.get("id", "?"))
        if "quote" not in entry:
            issues.append("evidence_map 条目缺少 quote: %s" % entry.get("id", "?"))
    if model_path and os.path.exists(model_path):
        model, _ = load_json_robust(model_path)
        m_issues, m_warnings = validate_model(model or {})
        issues.extend("model: " + s for s in m_issues)
        warnings.extend("model: " + s for s in m_warnings)
    return issues, warnings


# ---------------------------------------------------------------------------
# 合并收尾：落数据文件、复制中间产物、回填 result.json
# ---------------------------------------------------------------------------
def _csv(value):
    if value is None:
        return ""
    return str(value).replace(",", ";").replace("\n", " ")


def merge_all(result_path, model_path, plan_path, evidence_path, output_dir, work_dir):
    result, _ = load_json_robust(result_path)
    if result is None:
        result = {}
    model, _ = load_json_robust(model_path)
    model = model or {}
    plan, _ = load_json_robust(plan_path)
    plan = plan or {}
    evidence, _ = load_json_robust(evidence_path)
    evidence = evidence or {}

    curves = model.get("curves") or []
    n_points = 0
    rows = ["curve_id,point_id,x,y,x_pixel,y_pixel,source_ref,evidence_id"]
    for curve in curves:
        for point in curve.get("points", []):
            n_points += 1
            data = point.get("data") or {}
            pixel = point.get("pixel") or [None, None]
            rows.append("%s,%s,%s,%s,%s,%s,%s,%s" % (
                _csv(curve.get("id")), _csv(point.get("id")),
                _csv(data.get("x")), _csv(data.get("y")),
                _csv(pixel[0]), _csv(pixel[1]),
                _csv(point.get("source_ref")), _csv(point.get("evidence_id"))))
    write_text(os.path.join(output_dir, "curves.csv"), "\n".join(rows) + "\n")
    save_json(os.path.join(output_dir, "curves.json"), {
        "schema_version": SCHEMA_VERSION,
        "case_id": result.get("case_id") or model.get("case_id") or "unknown",
        "axes": model.get("axes"),
        "legend": model.get("legend"),
        "curves": curves,
    })

    intermediates = [
        (plan_path, "plan.json"),
        (model_path, "figure_model.json"),
        (evidence_path, "evidence_map.json"),
    ]
    copied = []
    for src, name in intermediates:
        if src and os.path.exists(src):
            target = os.path.join(output_dir, name)
            try:
                shutil.copyfile(src, target)
                copied.append({"path": name, "kind": name.split(".")[0]})
            except OSError as exc:
                result.setdefault("degradations", []).append(_degradation(
                    name, "复制中间产物失败: %s" % exc, "输出缺该中间表示", "检查磁盘权限"))

    result["case_id"] = result.get("case_id") or model.get("case_id") or "unknown"
    result["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
    result["editable_source_files"] = [
        {"path": "figure.svg", "kind": "svg", "layers": True, "editable_text": True}]
    result["data_files"] = [
        {"path": "curves.csv", "kind": "csv"},
        {"path": "curves.json", "kind": "json"},
    ]
    result["intermediate_artifacts"] = copied or [
        {"path": "plan.json", "kind": "extraction-plan"},
        {"path": "figure_model.json", "kind": "figure-model"},
    ]
    export_records, _ = load_json_robust(os.path.join(work_dir, "export_records.json"))
    if isinstance(export_records, dict) and isinstance(export_records.get("records"), list):
        result["export_files"] = export_records["records"]

    if isinstance(evidence, dict) and isinstance(evidence.get("entries"), list):
        result["evidence_map"] = evidence["entries"]
    elif isinstance(evidence, list):
        result["evidence_map"] = evidence
    else:
        result.setdefault("evidence_map", [])

    provenance = []
    for curve in curves:
        for point in curve.get("points", []):
            provenance.append({
                "element": point.get("id"), "kind": "point",
                "evidence_id": point.get("evidence_id"), "source_ref": point.get("source_ref"),
                "mapping": "x=%s y=%s pixel=%s" % (
                    (point.get("data") or {}).get("x"), (point.get("data") or {}).get("y"),
                    point.get("pixel")),
                "version": "v1", "confirmed": point.get("origin") != "derived",
            })
    result["provenance"] = provenance

    axis_residuals = compute_axis_residuals(model)
    result["digitization"] = {
        "n_curves": len(curves), "n_points": n_points,
        "axis_residuals": axis_residuals,
        "point_residuals": point_residuals(model),
    }

    for res in axis_residuals:
        if res.get("max_abs_pixel_resid") is not None and res["max_abs_pixel_resid"] > 6.0:
            result.setdefault("uncertainty", []).append({
                "item": "axis-" + res["axis"],
                "reason": "标定残差 %.3f px 超过 6 px 阈值" % res["max_abs_pixel_resid"],
                "impact": "该轴映射可能不精确，重绘位置存在偏差",
                "mitigation": "复核锚点像素读数并重新标定",
            })

    change_log = result.setdefault("change_log", [])
    if not isinstance(change_log, list):
        change_log = []
    change_log.append({"time": now_iso(), "action": "merge",
                       "detail": "写入数据文件与中间产物，n_curves=%d n_points=%d" % (len(curves), n_points)})
    result["change_log"] = change_log

    ok, err = save_json(result_path, result)
    if not ok:
        result.setdefault("errors", []).append({"item": "result.json", "message": err})

    issues, warnings = validate_result(result_path, model_path, output_dir)
    has_svg = os.path.exists(os.path.join(output_dir, "figure.svg"))
    export_ok = any(r.get("status") == "ok" for r in result.get("export_files", []))
    if not has_svg:
        result["status"] = "failed"
    elif not curves:
        result["status"] = "insufficient_evidence"
    elif issues:
        result["status"] = "partial"
    elif not export_ok:
        result["status"] = "partial"
        result.setdefault("uncertainty", []).append({
            "item": "export", "reason": "未成功导出 PNG/PDF（缺渲染器或转换失败）",
            "impact": "交付物仅含可编辑 SVG 与数据文件",
            "mitigation": "安装 rsvg-convert/inkscape 后重跑 export"})
    else:
        result["status"] = "complete"
    save_json(result_path, result)
    return result, issues, warnings
