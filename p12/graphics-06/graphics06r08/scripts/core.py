#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — 「电池充放电与循环性能作图」Skill 核心实现。

设计原则：只用 Python 标准库完成所有可离线确定的工作；matplotlib 仅通过
生成的绘图脚本调用，且当运行环境缺少 matplotlib 时回退到纯标准库 SVG 渲染器。

职责：
  1) 发现并解析 /input 下的 case.json、task.md 与电池数据文件（CSV/TSV/TXT）；
  2) 把数据表列名归一化为角色（cycle / capacity / voltage / CE / direction /
     rate / time / current），并推断单位；
  3) 生成 figure_spec.json 与 plot_data.json（已完成分组、选循环、拆充放电的
     可绘图序列），保证「改数据后重跑 generate 即重绘」；
  4) 生成可复现的 matplotlib 脚本，或回退到纯标准库 SVG 渲染器；
  5) 原样回填题目 output_contract 的全部键，组装 result.json，并做自检。
"""
import csv
import datetime
import io
import json
import math
import os
import re
import subprocess
import sys

# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

ISO = "%Y-%m-%dT%H:%M:%S%z"


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


def read_text(path, limit=None):
    """按 utf-8-sig 读取文本，容错 BOM 与常见坏编码，失败返回 None。"""
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
            if limit is None:
                return f.read()
            return f.read(limit)
    except Exception:
        return None


def load_json(path):
    """容错读取 JSON：BOM / 坏编码 / 坏 JSON 均不抛异常，返回 (obj|None, error|None)。"""
    text = read_text(path)
    if text is None:
        return None, "无法读取文件"
    try:
        return json.loads(text), None
    except Exception as exc:  # noqa: BLE001
        # 尽力剥离前导 BOM 后重试一次
        try:
            return json.loads(text.lstrip("\ufeff")), None
        except Exception as exc2:  # noqa: BLE001
            return None, "JSON 解析失败: %s" % exc2


def json_safe(obj):
    """把 NaN / Infinity 替换为 None，保证 JSON 可序列化。"""
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    if isinstance(obj, dict):
        return {k: json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [json_safe(v) for v in obj]
    return obj


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(json_safe(obj), f, ensure_ascii=False, indent=2)
        f.write("\n")


def makedirs(path):
    os.makedirs(path, exist_ok=True)
    return path


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------

DATA_EXTS = {".csv", ".tsv", ".txt", ".dat", ".xlsx", ".xls", ".json", ".jsonl"}
SKIP_NAMES = {"case.json", "task.md", "result.json", "resources.yaml"}


def discover_inputs(input_dir):
    """扫描输入目录，返回 (case_path, task_path, materials, warnings)。"""
    warnings = []
    case_path = None
    task_path = None
    materials = []
    if not os.path.isdir(input_dir):
        return None, None, [], ["输入目录不存在: %s" % input_dir]
    try:
        names = sorted(os.listdir(input_dir))
    except Exception as exc:  # noqa: BLE001
        return None, None, [], ["无法列出输入目录: %s" % exc]
    for name in names:
        if name.startswith("."):
            continue
        full = os.path.join(input_dir, name)
        low = name.lower()
        if not os.path.isfile(full):
            continue
        if low == "case.json":
            case_path = full
        elif low == "task.md":
            task_path = full
        elif low in SKIP_NAMES or low == "resources.yaml":
            continue
        elif os.path.splitext(low)[1] in DATA_EXTS or low.endswith((".md", ".json", ".csv")):
            materials.append(full)
    return case_path, task_path, materials, warnings


def load_case(case_path):
    """读取 case.json，返回 (data, error)。缺失/空/坏 JSON 都降级为 {}。"""
    if case_path is None or not os.path.exists(case_path):
        return {}, None
    data, err = load_json(case_path)
    if data is None:
        return {}, err
    if not isinstance(data, dict):
        return {}, "case.json 不是对象"
    return data, None


def load_task(task_path):
    if task_path is None or not os.path.exists(task_path):
        return ""
    return read_text(task_path) or ""


def case_id_of(case_data):
    for key in ("case_id", "id", "task_id", "challenge_id"):
        v = case_data.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return "unknown"


def output_contract_of(case_data):
    """从 case.json 中定位 output_contract，容忍多种嵌套位置。"""
    if isinstance(case_data, dict):
        for key in ("output_contract", "outputContract", "output"):
            v = case_data.get(key)
            if isinstance(v, dict) and v.get("contract") is not None:
                v = v["contract"]
            if v is not None:
                return v
    return None


# ---------------------------------------------------------------------------
# result.json 契约回填
# ---------------------------------------------------------------------------

def resolve_contract_value(key, template, ctx):
    """按 output_contract 里的键/模板给出一个诚实值。

    - ctx 中已有该键的真实产出 → 用它；
    - 模板是 dict 且带 "type"（JSON Schema 风格）→ 按类型给空结构；
    - 模板是 list → 空列表或按首个元素模板展开一次；
    - 模板是 dict → 递归；
    - 其余情况 → None（未知字段缺值，不编造）。
    """
    if key in ctx and ctx[key] not in (None, "", [], {}):
        return ctx[key]
    if isinstance(template, dict):
        if "type" in template and isinstance(template.get("type"), str):
            return _empty_for_type(template["type"])
        return {k: resolve_contract_value(k, v, ctx) for k, v in template.items()}
    if isinstance(template, list):
        if template and isinstance(template[0], (dict, list)):
            return [resolve_contract_value(key, template[0], ctx)]
        return []
    if isinstance(template, str):
        low = template.strip().lower()
        return _empty_for_type(low)
    return None


def _empty_for_type(type_name):
    t = str(type_name).strip().lower()
    if t in ("array", "list"):
        return []
    if t in ("object", "dict"):
        return {}
    if t in ("string", "number", "integer", "boolean", "null"):
        return None
    return None


def fill_contract(result, contract, ctx):
    """把 output_contract 全部键原样回填进 result（不改名、不删键）。

    优先使用 ctx 中的真实产出；ctx 无值或为空时给类型化的空结构。
    """
    if isinstance(contract, dict):
        for k, v in contract.items():
            resolved = resolve_contract_value(k, v, ctx)
            if resolved not in (None, "", [], {}):
                result[k] = resolved
            else:
                result.setdefault(k, resolved)
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                result.setdefault(item, resolve_contract_value(item, None, ctx))
            elif isinstance(item, dict):
                for k, v in item.items():
                    result.setdefault(k, resolve_contract_value(k, v, ctx))
    return result


def make_skeleton(case_data, task_text, started_at, contract=None):
    """构造合法 partial 结果骨架（前 3 分钟内必须落盘）。"""
    cid = case_id_of(case_data)
    result = {
        "case_id": cid,
        "status": "partial",
        "task": "电池充放电与循环性能作图",
        "started_at": started_at,
        "output_contract": contract,
        "outputs": {},
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [
            {"time": started_at, "action": "scaffold", "detail": "写入 partial 结果骨架"}
        ],
        "runtime": {"started_at": started_at, "case_keys": sorted(case_data.keys()) if case_data else []},
    }
    ctx = {"case_id": cid, "status": "partial"}
    if contract is not None:
        fill_contract(result, contract, ctx)
    if not cid or cid == "unknown":
        result["uncertainty"].append({
            "item": "case_id",
            "reason": "case.json 缺失或未提供 case_id",
            "impact": "无法关联到具体案例",
            "mitigation": "补足 /input/case.json 后重跑 scaffold",
        })
    return result


# ---------------------------------------------------------------------------
# 数据表解析与列角色归一化
# ---------------------------------------------------------------------------

ROLE_SYNONYMS = {
    "cycle": ["cycle", "cycle number", "cycle_number", "cycle no", "cycle index",
              "循环", "循环次数", "周数", "圈数", "cycleid", "cyc"],
    "charge_capacity": ["charge capacity", "charge_capacity", "chargecapacity",
                        "charging capacity", "charge", "charge cap", "chg capacity",
                        "chg cap", "充电比容量", "充电容量", "充电", "charge specific capacity",
                        "specific charge capacity"],
    "discharge_capacity": ["discharge capacity", "discharge_capacity", "dischargecapacity",
                           "discharging capacity", "discharge", "dis cap", "dis capacity",
                           "dchg capacity", "放电比容量", "放电容量", "放电",
                           "discharge specific capacity", "specific discharge capacity"],
    "coulombic_efficiency": ["coulombic efficiency", "coulombic_efficiency", "ce",
                             "c.e.", "c.e", "columbic efficiency", "库仑效率", "库伦效率",
                             "效率", "coulombic efficiency (%)", "ce (%)"],
    "voltage": ["voltage", "v", "电压", "potential", "voltage (v)", "potential (v)",
                "e (v)", "u (v)", "voltage/v"],
    "capacity": ["capacity", "cap", "比容量", "容量", "specific capacity",
                 "specific_capacity", "capacity (mah/g)", "cap (mah/g)",
                 "capacity (mah)", "cap (mah)"],
    "direction": ["state", "direction", "charge/discharge", "charge_discharge",
                  "charge/discharge", "充放电", "type", "step", "mode", "status",
                  "chg/dis", "phase", "process"],
    "time": ["time", "时间", "t (h)", "test time", "time (h)", "time (s)",
             "time (min)", "t/s", "t/h", "time/sec", "time/min"],
    "current": ["current", "i", "电流", "current (a)", "current density",
                "current (ma/g)", "current density (ma/g)", "i (ma)", "i (a)"],
    "rate": ["c-rate", "c rate", "c_rate", "crate", "倍率", "rate", "c rate (c)"],
}


def _norm_header(h):
    s = str(h).strip().lower()
    s = s.replace("\ufeff", "")
    # 去掉括号内的单位，便于角色匹配，但保留原始头用于单位推断
    s = re.sub(r"[（(][^）)]*[）)]", "", s)
    s = re.sub(r"\s+", " ", s).strip(" \t\r\n")
    return s


def match_role(header):
    """把表头映射到角色；命中多义（如 capacity 同时可作 charge/discharge）时返回容量通配。"""
    n = _norm_header(header)
    if not n:
        return None
    # 先做精确匹配，再做「包含」匹配
    for role, syns in ROLE_SYNONYMS.items():
        for syn in syns:
            syn_n = _norm_header(syn)
            if n == syn_n:
                return role
    for role, syns in ROLE_SYNONYMS.items():
        for syn in syns:
            syn_n = _norm_header(syn)
            if syn_n and (syn_n in n or n in syn_n):
                return role
    # 单元词启发：voltage/v 单独列
    if n in ("v",):
        return "voltage"
    if n in ("i",):
        return "current"
    return None


def infer_unit(header, role):
    """从表头文本推断单位；无法确定时返回 None（不编造）。"""
    h = str(header).lower()
    if role in ("voltage",):
        if "mv" in h and "v" not in h.replace("mv", ""):
            return "mV"
        return "V"
    if role in ("charge_capacity", "discharge_capacity", "capacity"):
        if "mah" in h or "ah" in h:
            if "g" in h:
                return "mAh/g" if "mah" in h else "Ah/g"
            return "mAh" if "mah" in h else "Ah"
        if "g" in h and ("cap" in h or "容量" in h):
            return "mAh/g"
        return None
    if role == "coulombic_efficiency":
        return "%"
    if role == "current":
        if "ma" in h:
            return "mA/g" if "g" in h else "mA"
        return "A"
    if role == "rate":
        return "C"
    if role == "time":
        if "min" in h:
            return "min"
        if "s" in h:
            return "s"
        return "h"
    return None


def sniff_delim(text):
    """用 csv.Sniffer 探测分隔符，失败回退到 '\t' 或 ','。"""
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;| ")
        return dialect.delimiter
    except Exception:  # noqa: BLE001
        if sample.count("\t") > sample.count(","):
            return "\t"
        return ","


def parse_table(path):
    """解析表格文件，返回 (headers|None, rows, delimiter, note)。"""
    text = read_text(path, limit=2_000_000)
    if text is None or not text.strip():
        return None, [], ",", "文件为空或不可读"
    delim = sniff_delim(text)
    try:
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        rows = [r for r in reader if any(cell.strip() for cell in r)]
    except Exception as exc:  # noqa: BLE001
        return None, [], delim, "表格解析失败: %s" % exc
    if not rows:
        return None, [], delim, "未解析到任何行"
    # 探测表头：首行是否多为非数值
    def looks_numeric(s):
        t = s.strip().replace(",", "").replace("%", "")
        if not t:
            return False
        try:
            float(t)
            return True
        except ValueError:
            return False
    first = rows[0]
    numeric_ratio = sum(1 for c in first if looks_numeric(c)) / max(1, len(first))
    if numeric_ratio < 0.5:
        return first, rows[1:], delim, "ok"
    return None, rows, delim, "未检测到表头行（已按无表头处理）"


def to_float(s):
    if s is None:
        return None
    t = str(s).strip().replace(",", "").replace("%", "").replace("~", "")
    if not t or t in ("-", "--", "na", "NA", "N/A", "null", "None", "NaN"):
        return None
    try:
        return float(t)
    except ValueError:
        m = re.search(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", t)
        if m:
            try:
                return float(m.group(0))
            except ValueError:
                return None
        return None


def classify_direction(v):
    s = str(v).strip().lower()
    if s in ("charge", "chg", "c", "charging", "充电", "1", "charge step"):
        return "charge"
    if s in ("discharge", "dis", "d", "dchg", "discharging", "放电", "0", "-1",
             "discharge step"):
        return "discharge"
    return None


def build_schema(headers):
    """表头 → {role: column_index} 与 {role: unit}。"""
    schema = {}
    units = {}
    if not headers:
        return schema, units
    for idx, h in enumerate(headers):
        role = match_role(h)
        if role and role not in schema:
            schema[role] = idx
            u = infer_unit(h, role)
            if u:
                units[role] = u
    # 若只有通配 capacity 而无 charge/discharge 列，保留通配，不硬拆
    return schema, units


# ---------------------------------------------------------------------------
# 数据文件扫描与 figure_spec / plot_data
# ---------------------------------------------------------------------------

def scan_data_files(materials):
    """对每个材料文件解析并产出 data_index 条目。"""
    items = []
    for path in materials:
        ext = os.path.splitext(path)[1].lower()
        if ext not in (".csv", ".tsv", ".txt", ".dat"):
            items.append({"path": path, "role": "unknown", "note": "暂不支持该格式，仅记录"})
            continue
        headers, rows, delim, note = parse_table(path)
        schema, units = build_schema(headers)
        item = {
            "path": path,
            "rel": os.path.basename(path),
            "delimiter": delim,
            "has_header": headers is not None,
            "headers": headers,
            "rows": len(rows),
            "columns": schema,
            "units": units,
            "note": note,
        }
        if schema:
            item["role"] = classify_file_role(schema)
        else:
            item["role"] = "unparseable"
        items.append(item)
    return items


def classify_file_role(schema):
    """按列角色判定文件用途：detail=电压曲线明细，summary=循环性能汇总。"""
    has_voltage = "voltage" in schema
    has_capacity = any(k in schema for k in ("capacity", "charge_capacity", "discharge_capacity"))
    has_cycle = "cycle" in schema
    has_ce = "coulombic_efficiency" in schema
    has_dir = "direction" in schema
    if has_voltage and (has_capacity or has_cycle or has_dir):
        return "detail"
    if has_cycle and (has_capacity or has_ce):
        return "summary"
    if has_voltage and has_capacity:
        return "detail"
    return "tabular"


def choose_cycles(values, max_curves=6):
    """从出现的循环编号中挑出有代表性的展示集（首个/第二个/中段/末段）。"""
    seen = []
    for v in values:
        if v is None:
            continue
        iv = int(round(v))
        if iv not in seen:
            seen.append(iv)
    seen.sort()
    if not seen:
        return []
    if len(seen) <= max_curves:
        return seen
    picks = [seen[0]]
    if len(seen) > 1:
        picks.append(seen[1])
    if len(seen) > 4:
        step = max(1, (len(seen) - 1) // (max_curves - 2))
        picks.extend(seen[2:-1:step])
    if seen[-1] not in picks:
        picks.append(seen[-1])
    # 去重保序并截断
    out, memo = [], set()
    for p in picks:
        if p not in memo:
            memo.add(p)
            out.append(p)
    return out[:max_curves]


PALETTE = ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd", "#17becf",
           "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22"]


def build_series_detail(rows, schema, cycle_idx, volt_idx, cap_idx, dir_idx,
                        selected_cycles):
    """从明细表构建充放电曲线系列（按 cycle + direction 分组，容量累计排序）。"""
    series = []
    groups = {}
    for r in rows:
        cyc = to_float(r[cycle_idx]) if cycle_idx < len(r) else None
        if cyc is None:
            continue
        ic = int(round(cyc))
        if ic not in selected_cycles:
            continue
        direction = classify_direction(r[dir_idx]) if dir_idx is not None and dir_idx < len(r) else None
        cap = to_float(r[cap_idx]) if cap_idx is not None and cap_idx < len(r) else None
        volt = to_float(r[volt_idx]) if volt_idx is not None and volt_idx < len(r) else None
        if cap is None or volt is None:
            continue
        groups.setdefault((ic, direction), []).append((cap, volt))
    for (ic, direction), pts in sorted(groups.items(), key=lambda kv: (kv[0][0], str(kv[0][1]))):
        pts.sort(key=lambda p: p[0])
        x = [p[0] for p in pts]
        y = [p[1] for p in pts]
        label = "Cycle %d" % ic + ((" - %s" % direction.capitalize()) if direction else "")
        series.append({"label": label, "x": x, "y": y, "axis": "left",
                       "color": PALETTE[len(series) % len(PALETTE)],
                       "linestyle": "-", "marker": "", "cycle": ic,
                       "direction": direction})
    return series


def build_series_summary(rows, schema):
    """从汇总表构建循环性能系列（容量 vs 循环数，CE 走右轴）。"""
    cyc_idx = schema.get("cycle")
    chg_idx = schema.get("charge_capacity")
    dis_idx = schema.get("discharge_capacity")
    cap_idx = schema.get("capacity")
    ce_idx = schema.get("coulombic_efficiency")
    series = []
    if cyc_idx is None:
        return series
    # 收集行
    cycles, chg, dis, cap, ce = [], [], [], [], []
    for r in rows:
        c = to_float(r[cyc_idx]) if cyc_idx < len(r) else None
        if c is None:
            continue
        cycles.append(c)
        chg.append(to_float(r[chg_idx]) if chg_idx is not None and chg_idx < len(r) else None)
        dis.append(to_float(r[dis_idx]) if dis_idx is not None and dis_idx < len(r) else None)
        cap.append(to_float(r[cap_idx]) if cap_idx is not None and cap_idx < len(r) else None)
        ce.append(to_float(r[ce_idx]) if ce_idx is not None and ce_idx < len(r) else None)
    # 按循环号排序（保持原始顺序，若乱序则按 cycle 排序）
    order = sorted(range(len(cycles)), key=lambda i: cycles[i])
    cx = [cycles[i] for i in order]
    series.append({"label": "Charge capacity", "x": cx,
                   "y": [chg[i] for i in order], "axis": "left",
                   "color": PALETTE[0], "linestyle": "-", "marker": "o"})
    if dis_idx is not None:
        series.append({"label": "Discharge capacity", "x": cx,
                       "y": [dis[i] for i in order], "axis": "left",
                       "color": PALETTE[1], "linestyle": "-", "marker": "o"})
    elif cap_idx is not None:
        series.append({"label": "Specific capacity", "x": cx,
                       "y": [cap[i] for i in order], "axis": "left",
                       "color": PALETTE[1], "linestyle": "-", "marker": "o"})
    if ce_idx is not None and any(v is not None for v in ce):
        series.append({"label": "Coulombic efficiency", "x": cx,
                       "y": [ce[i] for i in order], "axis": "right",
                       "color": PALETTE[2], "linestyle": "-", "marker": "s"})
    return series


def build_plot_data(data_index):
    """data_index → plot_data.json 的 figures 数组。"""
    figures = []
    detail_items = [d for d in data_index if d.get("role") == "detail"]
    summary_items = [d for d in data_index if d.get("role") == "summary"]
    for i, item in enumerate(detail_items):
        schema = item.get("columns", {})
        headers = item.get("headers") or []
        rows = parse_table(item["path"])[1] if item.get("rows") else []
        cyc_idx = schema.get("cycle")
        volt_idx = schema.get("voltage")
        cap_idx = schema.get("capacity") or schema.get("discharge_capacity") or schema.get("charge_capacity")
        dir_idx = schema.get("direction")
        if volt_idx is None or cap_idx is None:
            continue
        # 收集所有循环号
        all_cycles = []
        for r in rows:
            if cyc_idx is not None and cyc_idx < len(r):
                c = to_float(r[cyc_idx])
                if c is not None:
                    all_cycles.append(c)
        selected = choose_cycles(all_cycles)
        if not selected:
            selected = [1]
        series = build_series_detail(rows, schema, cyc_idx, volt_idx, cap_idx,
                                     dir_idx, set(selected))
        units = item.get("units", {})
        figures.append({
            "id": "fig_%02d_charge_discharge" % (i + 1),
            "kind": "charge_discharge",
            "title": "Charge/discharge curves",
            "x_label": "Specific capacity",
            "x_unit": units.get("capacity") or units.get("discharge_capacity") or units.get("charge_capacity"),
            "y_label": "Voltage",
            "y_unit": units.get("voltage"),
            "series": series,
            "twin": False,
            "source": item["rel"],
            "selected_cycles": selected,
            "note": item.get("note", ""),
        })
    for i, item in enumerate(summary_items):
        schema = item.get("columns", {})
        rows = parse_table(item["path"])[1] if item.get("rows") else []
        series = build_series_summary(rows, schema)
        units = item.get("units", {})
        figures.append({
            "id": "fig_%02d_cycling" % (i + 1),
            "kind": "cycling",
            "title": "Cycling performance",
            "x_label": "Cycle number",
            "x_unit": None,
            "y_label": "Specific capacity",
            "y_unit": units.get("charge_capacity") or units.get("discharge_capacity") or units.get("capacity"),
            "y2_label": "Coulombic efficiency",
            "y2_unit": units.get("coulombic_efficiency") or "%",
            "series": series,
            "twin": any(s.get("axis") == "right" for s in series),
            "source": item["rel"],
            "note": item.get("note", ""),
        })
    return {"figures": figures, "data_files": data_index}


def build_figure_spec(case_data, data_index, plot_data, task_text):
    return {
        "case_id": case_id_of(case_data),
        "generated_at": now_iso(),
        "task_title": "电池充放电与循环性能作图",
        "task_text": task_text[:2000],
        "data_index": data_index,
        "plot_data": plot_data,
        "preferences": {
            "dpi": 300,
            "width_in": 6.0,
            "height_in": 4.5,
            "font": "DejaVu Sans",
            "format": ["png", "svg", "pdf"],
        },
    }


# ---------------------------------------------------------------------------
# 绘图脚本生成与渲染（matplotlib / 纯标准库 SVG 回退）
# ---------------------------------------------------------------------------

PLOT_SCRIPT = r'''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generated by battery-performance-plotter.

用法：python plot_figures.py <plot_data.json> <输出目录>
只依赖 matplotlib；读取已分组好的 plot_data.json，保证确定性出图。
"""
import json
import os
import sys

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    HAS_MPL = True
except Exception:
    HAS_MPL = False


def main():
    data_path = sys.argv[1] if len(sys.argv) > 1 else "plot_data.json"
    out_dir = sys.argv[2] if len(sys.argv) > 2 else "."
    if not HAS_MPL:
        print("matplotlib unavailable; use the stdlib SVG fallback instead.")
        return 2
    with open(data_path, "r", encoding="utf-8") as f:
        payload = json.load(f)
    os.makedirs(out_dir, exist_ok=True)
    prefs = payload.get("preferences", {})
    dpi = int(prefs.get("dpi", 300))
    for fig in payload.get("figures", []):
        w = float(prefs.get("width_in", 6.0))
        h = float(prefs.get("height_in", 4.5))
        figobj, ax = plt.subplots(figsize=(w, h))
        ax2 = None
        if fig.get("twin"):
            ax2 = ax.twinx()
        for s in fig.get("series", []):
            target = ax2 if (s.get("axis") == "right" and ax2 is not None) else ax
            target.plot(s.get("x", []), s.get("y", []),
                        label=s.get("label", ""),
                        color=s.get("color"),
                        linestyle=s.get("linestyle", "-"),
                        marker=s.get("marker", "") or None,
                        linewidth=1.4, alpha=float(s.get("alpha", 1.0)))
        xl = fig.get("x_label", "x")
        if fig.get("x_unit"):
            xl += " (%s)" % fig["x_unit"]
        yl = fig.get("y_label", "y")
        if fig.get("y_unit"):
            yl += " (%s)" % fig["y_unit"]
        ax.set_xlabel(xl)
        ax.set_ylabel(yl)
        if ax2 is not None:
            y2l = fig.get("y2_label", "CE")
            if fig.get("y2_unit"):
                y2l += " (%s)" % fig["y2_unit"]
            ax2.set_ylabel(y2l)
        if fig.get("title"):
            ax.set_title(fig["title"], loc="left")
        ax.grid(True, linestyle="--", linewidth=0.5, alpha=0.6)
        # 合并双轴图例
        lines = ax.get_lines()
        labels = [l.get_label() for l in lines]
        if ax2 is not None:
            lines += ax2.get_lines()
            labels += [l.get_label() for l in ax2.get_lines()]
        if labels:
            ax.legend(lines, labels, loc="best", frameon=False, fontsize=8)
        figobj.tight_layout()
        base = fig.get("id", "figure")
        for ext in prefs.get("format", ["png"]):
            out = os.path.join(out_dir, base + "." + ext)
            if ext == "pdf":
                figobj.savefig(out, format="pdf", dpi=dpi, bbox_inches="tight")
            elif ext == "svg":
                figobj.savefig(out, format="svg", bbox_inches="tight")
            else:
                figobj.savefig(out, format=ext, dpi=dpi, bbox_inches="tight")
        plt.close(figobj)
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''


def write_plot_script(spec, out_path):
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(PLOT_SCRIPT)
    return out_path


def render_svg_fallback(plot_data, out_dir):
    """纯标准库 SVG 折线图渲染器（无 matplotlib 时的降级方案）。

    产出真实可打开的矢量图：坐标轴、刻度、网格、图例、折线。仅支持数值序列，
    无法做复杂排版；结果在 result.json 的 degradations 中如实标注。
    """
    os.makedirs(out_dir, exist_ok=True)
    produced = []
    for fig in plot_data.get("figures", []):
        W, H = 800, 600
        series = fig.get("series", [])
        # 汇总 x/y 范围
        xs, ys = [], []
        for s in series:
            for x in s.get("x", []):
                if x is not None:
                    xs.append(x)
            for y in s.get("y", []):
                if y is not None:
                    ys.append(y)
        if not xs or not ys:
            continue
        xmin, xmax = min(xs), max(xs)
        ymin, ymax = min(ys), max(ys)
        if xmax == xmin:
            xmax = xmin + 1
        if ymax == ymin:
            ymax = ymin + 1
        pad_x, pad_y = 70, 70
        plot_w, plot_h = W - pad_x - 40, H - pad_y - 50

        def px(x):
            return pad_x + (x - xmin) / (xmax - xmin) * plot_w

        def py(y):
            return H - pad_y - (y - ymin) / (ymax - ymin) * plot_h

        parts = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
            'viewBox="0 0 %d %d">' % (W, H, W, H),
            '<rect width="100%%" height="100%%" fill="white"/>',
        ]
        # 网格 + 轴
        for i in range(6):
            gx = pad_x + i / 5 * plot_w
            gy = H - pad_y - i / 5 * plot_h
            parts.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" '
                         'stroke="#e0e0e0" stroke-width="1"/>' % (gx, H - pad_y, gx, pad_y))
            parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" '
                         'stroke="#e0e0e0" stroke-width="1"/>' % (pad_x, gy, W - 40, gy))
        parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="black" stroke-width="1.5"/>'
                     % (pad_x, H - pad_y, W - 40, H - pad_y))
        parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="black" stroke-width="1.5"/>'
                     % (pad_x, H - pad_y, pad_x, pad_y))
        # 折线
        for si, s in enumerate(series):
            pts = [(x, y) for x, y in zip(s.get("x", []), s.get("y", []))
                   if x is not None and y is not None]
            if not pts:
                continue
            color = s.get("color") or PALETTE_FALLBACK[si % len(PALETTE_FALLBACK)]
            poly = " ".join("%.1f,%.1f" % (px(x), py(y)) for x, y in pts)
            parts.append('<polyline points="%s" fill="none" stroke="%s" '
                         'stroke-width="2"/>' % (poly, color))
        # 图例
        lx = W - 40 - 180
        ly = pad_y + 10
        for si, s in enumerate(series[:8]):
            color = s.get("color") or PALETTE_FALLBACK[si % len(PALETTE_FALLBACK)]
            parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" '
                         'stroke-width="2"/>' % (lx, ly + 6, lx + 22, ly + 6, color))
            parts.append('<text x="%d" y="%d" font-size="12" fill="black">%s</text>'
                         % (lx + 28, ly + 10, _esc(s.get("label", ""))))
            ly += 18
        xl = fig.get("x_label", "x")
        if fig.get("x_unit"):
            xl += " (%s)" % fig["x_unit"]
        yl = fig.get("y_label", "y")
        if fig.get("y_unit"):
            yl += " (%s)" % fig["y_unit"]
        parts.append('<text x="%d" y="%d" font-size="14" text-anchor="middle">%s</text>'
                     % (pad_x + plot_w / 2, H - 18, _esc(xl)))
        parts.append('<text x="%d" y="%d" font-size="14" text-anchor="middle" '
                     'transform="rotate(-90 %d %d)">%s</text>'
                     % (18, pad_y + plot_h / 2, 18, pad_y + plot_h / 2, _esc(yl)))
        parts.append('</svg>')
        out = os.path.join(out_dir, fig.get("id", "figure") + ".svg")
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(parts))
        produced.append(out)
    return produced


PALETTE_FALLBACK = ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd",
                    "#17becf", "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22"]


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def render_figures(spec, work_dir, out_dir):
    """执行绘图：优先 matplotlib 脚本，回退纯标准库 SVG。返回导出记录。"""
    makedirs(work_dir)
    makedirs(out_dir)
    plot_data = spec.get("plot_data", {})
    plot_data_path = os.path.join(work_dir, "plot_data.json")
    save_json(plot_data_path, {"preferences": spec.get("preferences", {}),
                               "figures": plot_data.get("figures", [])})
    script_path = os.path.join(work_dir, "plot_figures.py")
    write_plot_script(spec, script_path)
    records = []
    method = "matplotlib"
    # 优先 matplotlib
    try:
        env = dict(os.environ)
        proc = subprocess.run(
            [sys.executable, "-B", script_path, plot_data_path, out_dir],
            capture_output=True, text=True, timeout=180, env=env,
            cwd=work_dir,
        )
        if proc.returncode == 0:
            method = "matplotlib"
        else:
            method = "fallback-svg"
    except Exception:  # noqa: BLE001
        method = "fallback-svg"
    # matplotlib 失败或不可用时回退
    if method != "matplotlib":
        try:
            produced = render_svg_fallback(plot_data, out_dir)
            for p in produced:
                records.append({"path": os.path.basename(p), "format": "svg",
                                "tool": "stdlib-svg-fallback",
                                "note": "无 matplotlib，使用纯标准库 SVG 回退"})
            return records, method
        except Exception as exc:  # noqa: BLE001
            records.append({"path": None, "format": None, "tool": None,
                            "error": "SVG 回退失败: %s" % exc})
            return records, "failed"
    # 成功：枚举产物
    for fig in plot_data.get("figures", []):
        base = fig.get("id", "figure")
        for ext in ("png", "svg", "pdf"):
            p = os.path.join(out_dir, base + "." + ext)
            if os.path.exists(p) and os.path.getsize(p) > 0:
                records.append({"path": os.path.basename(p), "format": ext,
                                "tool": "matplotlib", "note": ""})
    if not records:
        records.append({"path": None, "format": None, "tool": None,
                        "error": "matplotlib 成功退出但未产出文件"})
    return records, method


# ---------------------------------------------------------------------------
# 产物校验
# ---------------------------------------------------------------------------

def check_png(path):
    try:
        with open(path, "rb") as f:
            return f.read(8) == b"\x89PNG\r\n\x1a\n"
    except Exception:  # noqa: BLE001
        return False


def check_pdf(path):
    try:
        with open(path, "rb") as f:
            return f.read(5) == b"%PDF-"
    except Exception:  # noqa: BLE001
        return False


def check_svg(path):
    text = read_text(path, limit=200000)
    if text is None:
        return False
    return "<svg" in text.lower()


def validate_result(result, out_dir):
    """校验 result.json 契约与产物可打开性，返回 (errors, warnings)。"""
    errors, warnings = [], []
    if not isinstance(result, dict):
        return ["result.json 不是对象"], []
    if not result.get("case_id"):
        errors.append("缺少 case_id")
    if result.get("status") not in ("complete", "partial", "insufficient_evidence", "failed"):
        errors.append("status 取值非法")
    for key in ("sources", "uncertainty", "change_log"):
        if key not in result:
            errors.append("缺少字段 %s" % key)
    outputs = result.get("outputs", {})
    fig_records = outputs.get("figures") or []
    for rec in fig_records:
        p = rec.get("path")
        if not p:
            continue
        full = os.path.join(out_dir, os.path.basename(p))
        if not os.path.exists(full):
            errors.append("产物不存在: %s" % p)
            continue
        fmt = rec.get("format")
        ok = True
        if fmt == "png":
            ok = check_png(full)
        elif fmt == "pdf":
            ok = check_pdf(full)
        elif fmt == "svg":
            ok = check_svg(full)
        if not ok:
            errors.append("产物格式损坏: %s" % p)
    if result.get("status") == "complete" and not fig_records:
        warnings.append("status=complete 但未列出任何图形产物")
    return errors, warnings


# ---------------------------------------------------------------------------
# 最终组装
# ---------------------------------------------------------------------------

def add_change(result, action, detail):
    result.setdefault("change_log", []).append({
        "time": now_iso(), "action": action, "detail": detail,
    })
    return result


def finalize(result, case_data, data_index, spec, records, method, out_dir,
             warnings=None):
    """把数据来源、产物、不确定性与变更记录合并进 result.json。"""
    result["status"] = "complete" if records and any(r.get("path") for r in records) else "partial"
    outputs = result.setdefault("outputs", {})
    figures = []
    for r in records:
        if r.get("path"):
            figures.append({"path": r["path"], "kind": r.get("format"),
                            "tool": r.get("tool"), "note": r.get("note", "")})
    outputs["figures"] = figures
    outputs["script"] = "plot_figures.py"
    outputs["spec"] = "figure_spec.json"
    outputs["plot_data"] = "plot_data.json"
    # 把可复现脚本/规格/数据复制到输出目录，供评审复核与复现
    if method in ("matplotlib", "fallback-svg") and spec.get("plot_data"):
        # 写出 spec / plot_data 到 out
        save_json(os.path.join(out_dir, "figure_spec.json"), spec)
        save_json(os.path.join(out_dir, "plot_data.json"),
                  {"preferences": spec.get("preferences", {}),
                   "figures": spec.get("plot_data", {}).get("figures", [])})
        src_script = os.path.join(out_dir, "..", "work", "plot_figures.py")
        if os.path.exists(src_script):
            try:
                with open(src_script, "r", encoding="utf-8") as f:
                    content = f.read()
                with open(os.path.join(out_dir, "plot_figures.py"), "w",
                          encoding="utf-8", newline="\n") as f:
                    f.write(content)
            except Exception:  # noqa: BLE001
                pass
    # 来源
    result["sources"] = []
    for item in data_index:
        result["sources"].append({
            "ref": item.get("rel") or os.path.basename(item.get("path", "")),
            "path": item.get("path"),
            "role": item.get("role", "unknown"),
            "used_for": ("充放电曲线" if item.get("role") == "detail"
                         else "循环性能" if item.get("role") == "summary"
                         else "数据参考"),
            "note": item.get("note", ""),
        })
    if not data_index:
        result["sources"] = []
    # 不确定性 / 降级
    if method != "matplotlib":
        result["degradations"].append({
            "item": "renderer", "reason": "运行环境无 matplotlib 或渲染失败",
            "actual": "使用纯标准库 SVG 回退" if method == "fallback-svg" else method,
        })
        result["uncertainty"].append({
            "item": "渲染质量", "reason": "未使用 matplotlib，图形排版简化",
            "impact": "SVG 可打开但无栅格导出与精细排版",
            "mitigation": "在含 matplotlib 的环境重跑 plot_figures.py",
        })
    no_schema = [d for d in data_index if d.get("role") in ("unparseable", "unknown")]
    for d in no_schema:
        result["uncertainty"].append({
            "item": os.path.basename(d.get("path", "")),
            "reason": d.get("note") or "无法识别数据表列角色",
            "impact": "未参与绘图",
            "mitigation": "补充标准列名或提供 CSV 后重跑",
        })
    if warnings:
        for w in warnings:
            result.setdefault("errors", []).append({"detail": w})
    if not data_index:
        result["status"] = "insufficient_evidence" if result["status"] != "failed" else result["status"]
        result["uncertainty"].append({
            "item": "材料", "reason": "/input 下未发现可解析的电池数据文件",
            "impact": "无法生成真实曲线",
            "mitigation": "补充 CSV/TSV 数据后重跑",
        })
    add_change(result, "finalize", "合并来源/产物/不确定性，status=%s" % result["status"])
    return result
