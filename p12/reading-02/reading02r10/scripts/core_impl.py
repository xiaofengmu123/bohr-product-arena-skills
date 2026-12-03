#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研图元中间表示与读数助手（仅标准库）。

本模块是 sci-figure-reading 的“读图引擎”。与“PDF 文本版面解析”类参考包在
架构上的关键差异：
  1) 中间表示以**图元**为单位（轴/刻度/系列/数据点/标记），而非版面文本块；
  2) 每个结论都包装成 **Claim**，强制携带 evidence_class（direct_read /
     inferred / not_determined / not_reported）与 method，而非散落字符串；
  3) 校验顺序固定为：结构(schema) → 证据(locator+quote) → 完整性(契约字段)。

本模块既被 main.py 导入，也可独立运行读数助手命令：
  python3 -B scripts/core_impl.py classify --ticks 0,10,20,30
  python3 -B scripts/core_impl.py calibrate --px 50 --p1 0 --v1 0 --p2 100 --v2 100
  python3 -B scripts/core_impl.py logcal    --px 50 --p1 0 --v1 1 --p2 100 --v2 100
  python3 -B scripts/core_impl.py unit      --unit mV
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def _fix_stdio() -> None:
    """把标准流设为 UTF-8（Windows 控制台默认 GBK 会丢 µ 等字符）。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


_fix_stdio()


# --------------------------------------------------------------------------
# 单位量级：防 mV 当 V、防对数轴当线性轴
# --------------------------------------------------------------------------

KNOWN_BASE_UNITS = {
    "V", "A", "W", "s", "g", "mol", "L", "l", "Hz", "Pa", "J", "N", "C", "F",
    "Ohm", "ohm", "Ω", "S", "eV", "bar", "m", "cd", "K", "T", "H", "Bq",
    "Gy", "Sv", "kat", "lm", "lx", "M", "Da", "U", "bp", "Mbp",
}

PREFIXES = {
    "Y": 1e24, "Z": 1e21, "E": 1e18, "P": 1e15, "T": 1e12, "G": 1e9,
    "M": 1e6, "k": 1e3, "h": 1e2, "da": 1e1, "d": 1e-1, "c": 1e-2,
    "m": 1e-3, "µ": 1e-6, "μ": 1e-6, "u": 1e-6, "n": 1e-9, "p": 1e-12,
    "f": 1e-15, "a": 1e-18, "z": 1e-21, "y": 1e-24,
}


def unit_info(unit: Optional[str]) -> Dict[str, Any]:
    """解析单位量级，返回 SI 缩放倍率与基础单位，并提示漏读前缀风险。"""
    s = (unit or "").strip()
    if not s:
        return {"raw": unit, "ok": False, "magnitude": None, "base_unit": None,
                "si_scale": None, "note": "空单位，无法判读量级"}
    # 仅当去掉前缀后的剩余部分是已知基础单位时，才认定为前缀+单位组合，
    # 避免把 "min"(分钟) 误拆为 "m"+"in"。
    for pfx in sorted(PREFIXES, key=len, reverse=True):
        rest = s[len(pfx):]
        if s.startswith(pfx) and rest in KNOWN_BASE_UNITS:
            mag = PREFIXES[pfx]
            return {
                "raw": unit, "ok": True, "prefix": pfx, "magnitude": mag,
                "base_unit": rest, "si_scale": mag,
                "note": "%s = %.3g %s（请核对原图轴标签是否确为 %s）" % (s, mag, rest, s),
            }
    return {
        "raw": unit, "ok": True, "prefix": None, "magnitude": 1.0,
        "base_unit": s, "si_scale": 1.0,
        "note": "%s 未识别出前缀，按原样处理；若原图实为 mV/µV 等，须回到轴标签逐字核对" % s,
    }


def parse_tick(v: Any) -> Optional[float]:
    """把刻度字符串转为数值；无法解析返回 None。"""
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    s = s.replace("×10^", "e").replace("x10^", "e").replace("·", "").replace(" ", "")
    try:
        return float(s)
    except ValueError:
        return None


def classify_scale_type(values: List[Any]) -> Dict[str, Any]:
    """判读一组刻度是线性、对数还是无法判定（等差 vs 等比启发式）。"""
    vals = [f for f in (parse_tick(v) for v in values) if f is not None]
    if len(vals) < 3:
        return {"scale_type": "unknown", "is_log": False,
                "reason": "可解析刻度不足 3 个，无法判读轴类型", "values": vals}
    # 对数：相邻刻度比值接近常数且刻度均 > 0
    ratios = [b / a for a, b in zip(vals, vals[1:]) if a > 0 and b > 0]
    if len(ratios) == len(vals) - 1 and all(v > 0 for v in vals):
        mean_r = sum(ratios) / len(ratios)
        spread_r = max(ratios) - min(ratios)
        if mean_r > 1.05 and spread_r <= 0.15 * mean_r:
            return {"scale_type": "log", "is_log": True,
                    "ratio": round(mean_r, 6),
                    "reason": "相邻刻度比值接近常数 %.4g" % mean_r,
                    "values": vals}
    # 线性：相邻刻度差接近常数
    gaps = [b - a for a, b in zip(vals, vals[1:])]
    mean_g = sum(gaps) / len(gaps)
    spread_g = max(gaps) - min(gaps)
    if abs(mean_g) > 1e-12 and spread_g <= 0.20 * abs(mean_g):
        return {"scale_type": "linear", "is_log": False,
                "step": round(mean_g, 9),
                "reason": "相邻刻度差接近常数 %.4g" % mean_g,
                "values": vals}
    return {"scale_type": "unknown", "is_log": False,
            "reason": "相邻刻度既非等差也非等比，需人工确认", "values": vals}


def linear_calibrate(px: float, p1: float, v1: float, p2: float, v2: float) -> float:
    """线性像素→数据坐标标定。p1/p2 为两刻度像素坐标，v1/v2 为对应数据值。"""
    p1, p2, v1, v2, px = float(p1), float(p2), float(v1), float(v2), float(px)
    if p2 == p1:
        raise ValueError("两个标定点的像素坐标相同，无法标定")
    return v1 + (px - p1) * (v2 - v1) / (p2 - p1)


def log_calibrate(px: float, p1: float, v1: float, p2: float, v2: float) -> float:
    """对数轴像素→数据坐标标定：像素线性映射到 log10 值，再取幂。"""
    p1, p2, v1, v2, px = float(p1), float(p2), float(v1), float(v2), float(px)
    if p2 == p1:
        raise ValueError("两个标定点的像素坐标相同，无法标定")
    if v1 <= 0 or v2 <= 0:
        raise ValueError("对数标定要求刻度为正值")
    lv1, lv2 = math.log10(v1), math.log10(v2)
    lv = lv1 + (px - p1) * (lv2 - lv1) / (p2 - p1)
    return float(10 ** lv)


# --------------------------------------------------------------------------
# 中间表示（IR）数据模型
# --------------------------------------------------------------------------

@dataclass
class Axis:
    role: str = ""                       # x | y | y2(双轴右侧)
    label: Optional[str] = None
    unit: Optional[str] = None
    scale_type: str = "unknown"          # linear | log | dual | unknown
    tick_start: Optional[float] = None
    tick_step: Optional[float] = None
    tick_end: Optional[float] = None
    tick_labels: List[str] = field(default_factory=list)
    range_min: Optional[float] = None
    range_max: Optional[float] = None
    locator: Optional[str] = None        # 如 fig1.panel_a.axis_y
    quote: Optional[str] = None          # 逐字原文（轴标签/刻度）
    note: Optional[str] = None


@dataclass
class DataPoint:
    x: float
    y: Optional[float] = None
    x_err: Optional[float] = None
    y_err: Optional[float] = None


@dataclass
class Series:
    series_id: str
    label: Optional[str] = None
    visual: Optional[str] = None         # 图例视觉描述，如 solid blue circle
    data_points: List[DataPoint] = field(default_factory=list)
    n_points: int = 0
    trend: Optional[str] = None          # increasing/decreasing/plateau/unimodal/unknown
    peak_positions: List[Dict[str, Any]] = field(default_factory=list)
    locator: Optional[str] = None
    quote: Optional[str] = None
    note: Optional[str] = None


@dataclass
class SignificanceMarker:
    pairs: List[str] = field(default_factory=list)
    symbol: Optional[str] = None         # * ** *** ns # 等
    p_value: Optional[str] = None        # 如 <0.05
    locator: Optional[str] = None
    quote: Optional[str] = None


@dataclass
class ScaleBar:
    length_px: Optional[float] = None
    physical_value: Optional[float] = None
    unit: Optional[str] = None
    locator: Optional[str] = None
    quote: Optional[str] = None


@dataclass
class LegendEntry:
    label: str
    visual: Optional[str] = None


@dataclass
class Panel:
    panel_id: str
    type: str = "unknown"                # line|scatter|bar|box|spectrum|micrograph|heatmap|other
    axes: List[Axis] = field(default_factory=list)
    series: List[Series] = field(default_factory=list)
    significance_markers: List[SignificanceMarker] = field(default_factory=list)
    scale_bar: Optional[ScaleBar] = None
    legend: List[LegendEntry] = field(default_factory=list)
    caption_ref: Optional[str] = None
    locator: Optional[str] = None
    note: Optional[str] = None


@dataclass
class FigureIR:
    figure_id: str
    type: str = "unknown"                # single|multipanel|unknown
    n_panels: int = 0
    panels: List[Panel] = field(default_factory=list)
    caption: Optional[str] = None
    source_locator: Optional[str] = None
    note: Optional[str] = None


@dataclass
class Column:
    index: int
    header: Optional[str] = None
    unit: Optional[str] = None


@dataclass
class TableIR:
    table_id: str
    header_rows: List[List[str]] = field(default_factory=list)
    rows: List[List[str]] = field(default_factory=list)
    columns: List[Column] = field(default_factory=list)
    n_rows: int = 0
    n_cols: int = 0
    locator: Optional[str] = None
    quote: Optional[str] = None
    note: Optional[str] = None


@dataclass
class Source:
    locator: str
    quote: str
    page: Optional[str] = None
    type: Optional[str] = None


@dataclass
class Claim:
    field: str
    value: Any = None
    evidence_class: str = "not_determined"   # direct_read|inferred|not_determined|not_reported
    method: Optional[str] = None
    locator: Optional[str] = None
    quote: Optional[str] = None
    confidence: str = "low"                  # high|medium|low


def to_dict(obj: Any) -> Any:
    if isinstance(obj, list):
        return [to_dict(x) for x in obj]
    if hasattr(obj, "__dataclass_fields__"):
        return {k: to_dict(v) for k, v in asdict(obj).items()}
    return obj


# --------------------------------------------------------------------------
# 校验
# --------------------------------------------------------------------------

ALLOWED_SCALE = {"linear", "log", "dual", "unknown"}
ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
ALLOWED_EVIDENCE = {"direct_read", "inferred", "not_determined", "not_reported"}


def _nonempty(s: Any) -> bool:
    return isinstance(s, str) and bool(s.strip())


def validate_figure(fig: FigureIR) -> List[str]:
    errs: List[str] = []
    if not _nonempty(fig.figure_id):
        errs.append("FigureIR 缺 figure_id")
    for pi, panel in enumerate(fig.panels):
        tag = "panels[%d]" % pi
        if not _nonempty(panel.panel_id):
            errs.append("%s 缺 panel_id" % tag)
        for ai, ax in enumerate(panel.axes):
            atag = "%s.axes[%d]" % (tag, ai)
            if ax.role not in ("x", "y", "y2"):
                errs.append("%s.role 非法：%r" % (atag, ax.role))
            if ax.scale_type not in ALLOWED_SCALE:
                errs.append("%s.scale_type 非法：%r" % (atag, ax.scale_type))
        for si, ser in enumerate(panel.series):
            stag = "%s.series[%d]" % (tag, si)
            if not _nonempty(ser.series_id):
                errs.append("%s 缺 series_id" % stag)
            for di, dp in enumerate(ser.data_points):
                if not isinstance(dp.x, (int, float)):
                    errs.append("%s.data_points[%d].x 非数值" % (stag, di))
    return errs


def validate_table(tbl: TableIR) -> List[str]:
    errs: List[str] = []
    if not _nonempty(tbl.table_id):
        errs.append("TableIR 缺 table_id")
    if tbl.n_rows and tbl.rows and tbl.n_rows != len(tbl.rows):
        errs.append("TableIR.n_rows(%d) 与 rows 长度(%d) 不一致"
                    % (tbl.n_rows, len(tbl.rows)))
    return errs


def validate_claim(c: Claim) -> List[str]:
    errs: List[str] = []
    if not _nonempty(c.field):
        errs.append("Claim 缺 field")
    if c.evidence_class not in ALLOWED_EVIDENCE:
        errs.append("Claim.evidence_class 非法：%r" % c.evidence_class)
    if c.confidence not in ("high", "medium", "low"):
        errs.append("Claim.confidence 非法：%r" % c.confidence)
    # direct_read / inferred 必须有 locator+quote，否则证据不可复核
    if c.evidence_class in ("direct_read", "inferred"):
        if not _nonempty(c.locator) or not _nonempty(c.quote):
            errs.append("Claim[%s] evidence_class=%s 但缺 locator/quote"
                        % (c.field, c.evidence_class))
    return errs


def validate_result(obj: Dict[str, Any],
                    required_fields: Optional[List[str]] = None) -> List[str]:
    """结构(schema)→证据(locator+quote)→完整性(契约字段) 三段校验。"""
    errs: List[str] = []
    if not isinstance(obj, dict):
        return ["result 不是 JSON 对象"]
    if not _nonempty(obj.get("case_id")):
        errs.append("缺 case_id")
    if obj.get("status") not in ALLOWED_STATUS:
        errs.append("status 非法：%r（应为 %s）"
                    % (obj.get("status"), "|".join(sorted(ALLOWED_STATUS))))
    for key in ("sources", "uncertainty", "change_log"):
        if key not in obj:
            errs.append("缺顶层字段 %s" % key)
    unc = obj.get("uncertainty")
    if isinstance(unc, dict):
        for k in ("not_reported", "conflicts", "low_confidence"):
            if k not in unc:
                errs.append("uncertainty 缺 %s" % k)
            elif not isinstance(unc[k], list):
                errs.append("uncertainty.%s 非数组" % k)
    else:
        errs.append("uncertainty 非对象")
    sources = obj.get("sources")
    if not isinstance(sources, list):
        errs.append("sources 非数组")
    else:
        for i, s in enumerate(sources):
            if not isinstance(s, dict) or not _nonempty(s.get("locator")) \
                    or not _nonempty(s.get("quote")):
                errs.append("sources[%d] 缺 locator 或 quote" % i)
    if not isinstance(obj.get("change_log"), list):
        errs.append("change_log 非数组")
    # 证据一致性：source_conflict 的字段应出现在 sources 里且冲突两端都被记录
    for k in (required_fields or []):
        if k not in obj:
            errs.append("缺输出契约字段 %s" % k)
    return errs


# --------------------------------------------------------------------------
# 结果骨架与 CSV 导出
# --------------------------------------------------------------------------

RESERVED_KEYS = {
    "case_id", "status", "figure_ir", "table_irs", "claims", "sources",
    "uncertainty", "pending_human", "change_log", "runtime",
    "errors", "degradations", "limitations",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_skeleton(case_id: str, output_contract: Optional[Dict[str, Any]],
                  status: str = "partial", note: str = "") -> Dict[str, Any]:
    """生成合法骨架。契约字段原样回填（缺值 null），保留键冲突写 change_log。"""
    contract = output_contract if isinstance(output_contract, dict) else {"answer": None}
    result: Dict[str, Any] = {
        "case_id": case_id,
        "status": status,
        "figure_ir": None,
        "table_irs": [],
        "claims": [],
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "change_log": [],
        "runtime": {"started_at": now_iso(), "finished_at": None},
    }
    log: List[Dict[str, str]] = [{
        "t": now_iso(), "action": "skeleton",
        "note": note or "skeleton written; status=%s" % status,
    }]
    for k, v in contract.items():
        if k in RESERVED_KEYS:
            log.append({"t": now_iso(), "action": "skeleton",
                        "note": "输出契约字段 %s 与保留键冲突，未写入，请改由顶层保留键承载" % k})
            continue
        result[k] = v
    result["change_log"] = log
    return result


def export_series_csv(fig: FigureIR, out_dir: str) -> List[str]:
    """把 FigureIR 的系列数据点导出为 CSV（每 panel 一份），返回文件路径列表。"""
    os.makedirs(out_dir, exist_ok=True)
    paths: List[str] = []
    base = "".join(c for c in fig.figure_id if c.isalnum() or c in "._-") or "figure"
    for panel in fig.panels:
        rows = [["panel_id", "series_id", "x", "y", "x_err", "y_err"]]
        for ser in panel.series:
            for dp in ser.data_points:
                rows.append([panel.panel_id, ser.series_id, dp.x, dp.y,
                             dp.x_err, dp.y_err])
        if len(rows) > 1:
            path = os.path.join(out_dir, "%s_%s.csv" % (base, panel.panel_id))
            with open(path, "w", newline="", encoding="utf-8") as fh:
                csv.writer(fh).writerows(rows)
            paths.append(path)
    return paths


# --------------------------------------------------------------------------
# 读数助手命令行
# --------------------------------------------------------------------------

def _run_helper(argv: List[str]) -> int:
    p = argparse.ArgumentParser(
        prog="core_impl.py",
        description="科研图元读数助手：轴类型判读 / 坐标标定 / 单位量级归一化")
    sub = p.add_subparsers(dest="cmd")

    c1 = sub.add_parser("classify", help="判读一组刻度是线性还是对数")
    c1.add_argument("--ticks", required=True, help="逗号分隔刻度值，如 0,10,20,30")

    c2 = sub.add_parser("calibrate", help="线性像素→数据坐标标定")
    for f in ("px", "p1", "v1", "p2", "v2"):
        c2.add_argument("--" + f, type=float, required=True)

    c3 = sub.add_parser("logcal", help="对数轴像素→数据坐标标定")
    for f in ("px", "p1", "v1", "p2", "v2"):
        c3.add_argument("--" + f, type=float, required=True)

    c4 = sub.add_parser("unit", help="单位量级归一化，防 mV 当 V")
    c4.add_argument("--unit", required=True)

    args = p.parse_args(argv)
    if args.cmd == "classify":
        vals = [x.strip() for x in args.ticks.split(",")]
        print(json.dumps(classify_scale_type(vals), ensure_ascii=False))
    elif args.cmd == "calibrate":
        print(json.dumps({"value": linear_calibrate(args.px, args.p1, args.v1,
                                                    args.p2, args.v2)}))
    elif args.cmd == "logcal":
        print(json.dumps({"value": log_calibrate(args.px, args.p1, args.v1,
                                                 args.p2, args.v2)}))
    elif args.cmd == "unit":
        print(json.dumps(unit_info(args.unit), ensure_ascii=False))
    else:
        p.print_help()
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(_run_helper(sys.argv[1:]))
