#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研图「文字修正与中英双语排版」Skill 的鲁棒性实现层。

设计原则（本版侧重点 = 鲁棒性）：
  * 只用 Python 标准库；外部渲染器一律经 subprocess 调用并在失败时降级。
  * 每个公开入口都捕获异常并产出「合法 partial 结果」，绝不因空输入、坏 JSON、
    缺参数、超大文件、坏编码、缺工具而崩溃（退出码恒为 0，除非明确校验失败）。
  * 输出确定：无随机数、遍历顺序稳定、文件名与字段顺序固定。
  * 证据硬约束：evidence_map 每条必须带 locator + 逐字 quote，validate 缺一报错。
"""

import base64
import datetime
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import unicodedata
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as _xml_escape

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)

DEFAULT_INPUT = "/input"
DEFAULT_OUT = "/app/output"
DEFAULT_WORK = "/app/work"

MAX_FILE_BYTES = 16 * 1024 * 1024          # 单文件上限，超过则跳过并记录 degradation
MAX_TEXT_CHARS = 2_000_000                 # 文本抽取单文件字符上限
MAX_MATERIALS = 200                        # 输入目录扫描文件数上限
MAX_PDF_PAGES = 200                        # PDF 抽取页数上限
DEFAULT_EXPORT_WIDTH = 1600                # 默认 PNG 宽度（px）

# 材料文件扩展名（判定「是否属于材料」的弱信号，内容签名才是主判据）
MATERIAL_EXTS = {
    ".svg", ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".tif", ".tiff",
    ".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".html", ".htm",
    ".docx", ".xlsx", ".pptx", ".rst", ".yaml", ".yml",
}
# 从材料中排除的「运行/配置」类文件
IGNORE_BASENAMES = {"case.json", "task.md", "result.json", "resources.yaml", "environment.yaml"}

CONTRACT_KEY_ALIASES = ("output_contract", "outputContract", "contract",
                        "result_schema", "resultSchema", "output", "outputs_schema")

# list-7 契约（graphics 赛道平台口径）+ 本包信封
DEFAULT_CONTRACT_KEYS = [
    "case_id", "status", "editable_source", "export_artifact",
    "content_map", "compliance_checks", "exceptions",
]
ENVELOPE_KEYS = [
    "primary_outputs", "editable_source_files", "export_files",
    "provenance", "evidence_map", "sources", "uncertainty",
    "pending_human", "errors", "degradations", "change_log", "runtime",
]

STATUS_ORDER = {"input_error": 0, "insufficient_evidence": 1, "failed": 2,
                "partial": 3, "complete": 4, "ok": 5}


# --------------------------------------------------------------------------- #
# 时间与 JSON 工具
# --------------------------------------------------------------------------- #
def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _json_default(o):
    if isinstance(o, (datetime.datetime, datetime.date)):
        return o.isoformat()
    return str(o)


def save_json(path, obj):
    """写 JSON（utf-8，无 BOM），目录自动创建；写盘失败向上抛，由调用方降级。"""
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, default=_json_default)
        f.write("\n")
    os.replace(tmp, path)


def load_json(path, default=None):
    """容错读 JSON：BOM、坏编码、坏 JSON 均降级为 default（缺省 {}），不抛异常。"""
    default = {} if default is None else default
    try:
        raw = read_text(path, limit=MAX_TEXT_CHARS)
        if raw is None:
            return default
        raw = raw.lstrip("\ufeff \t\r\n")
        if not raw:
            return default
        try:
            return json.loads(raw)
        except ValueError:
            # 尝试截断到最后一个完整对象/数组再解析（常见被截断的坏 JSON）
            for end in (len(raw), _last_balanced_index(raw)):
                if end <= 0:
                    continue
                try:
                    return json.loads(raw[:end])
                except ValueError:
                    continue
            return default
    except Exception:
        return default


def _last_balanced_index(s):
    """返回 s 中最后一个可能构成完整 JSON 对象/数组的右括号位置。"""
    stack = []
    in_str = False
    esc = False
    last = -1
    for i, ch in enumerate(s):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append(ch)
        elif ch in "}]":
            if stack:
                stack.pop()
                if not stack:
                    last = i + 1
    return last


def read_text(path, limit=MAX_TEXT_CHARS, max_bytes=MAX_FILE_BYTES):
    """按多编码顺序容错读文本；超过 max_bytes 或不可读返回 None。"""
    try:
        size = os.path.getsize(path)
        if size > max_bytes:
            return None
        with open(path, "rb") as f:
            raw = f.read(min(size, max_bytes + 1))
        for enc in ("utf-8-sig", "utf-8", "gb18030", "big5", "latin-1"):
            try:
                text = raw.decode(enc)
                if text and "\x00" not in text[:4096]:
                    return text[:limit]
            except (UnicodeDecodeError, ValueError):
                continue
        return raw.decode("utf-8", errors="replace")[:limit]
    except OSError:
        return None


def sha256_hex(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------- #
# 输入发现
# --------------------------------------------------------------------------- #
def _file_signature(path, max_probe=4096):
    """按内容识别文件类型，返回 ('svg'|'pdf'|'png'|'jpeg'|'gif'|'text'|'binary', note)。"""
    try:
        with open(path, "rb") as f:
            head = f.read(max_probe)
    except OSError:
        return ("unknown", "unreadable")
    if not head:
        return ("unknown", "empty")
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("png", "png magic")
    if head.startswith(b"%PDF-"):
        return ("pdf", "pdf magic")
    if head.startswith(b"GIF87a") or head.startswith(b"GIF89a"):
        return ("gif", "gif magic")
    if head.startswith(b"\xff\xd8\xff"):
        return ("jpeg", "jpeg magic")
    if head[:4] == b"PK\x03\x04":
        return ("zip", "zip archive (docx/xlsx/pptx)")
    stripped = head.lstrip()
    low = stripped[:256].lower()
    if low.startswith(b"<?xml") or low.startswith(b"<svg") or b"<svg" in low[:2048]:
        return ("svg", "svg/xml content")
    if b"<text" in head.lower() and (b"<svg" in head.lower() or b"xmlns" in head.lower()):
        return ("svg", "svg content")
    # 可打印文本探测
    printable = sum(1 for b in head if b in (9, 10, 13) or 32 <= b < 127)
    if printable / max(len(head), 1) > 0.85:
        return ("text", "printable text")
    return ("binary", "binary content")


def discover_inputs(input_dir):
    """扫描输入目录，返回 (case_path, task_path, materials, warnings)。

    识别依据是文件名 + 内容签名，不假设固定文件名。材料按其扩展名与签名筛选，
    case.json / task.md 单独识别。所有异常都收集到 warnings，不中断。
    """
    warnings = []
    case_path = None
    task_path = None
    materials = []
    input_dir = input_dir or DEFAULT_INPUT
    if not os.path.isdir(input_dir):
        return case_path, task_path, materials, ["输入目录不存在: %s" % input_dir]

    try:
        entries = sorted(os.listdir(input_dir))
    except OSError as e:
        return None, None, [], ["无法列出输入目录: %s" % e]

    if len(entries) > MAX_MATERIALS:
        warnings.append("输入文件数 %d 超过上限 %d，仅处理前 %d 个"
                        % (len(entries), MAX_MATERIALS, MAX_MATERIALS))
        entries = entries[:MAX_MATERIALS]

    for name in entries:
        full = os.path.join(input_dir, name)
        if os.path.isdir(full):
            continue
        low = name.lower()
        try:
            size = os.path.getsize(full)
        except OSError:
            warnings.append("无法读取 %s" % name)
            continue

        if low == "case.json":
            case_path = full
            continue
        if low in ("task.md", "task.txt"):
            task_path = full
            continue
        if low in IGNORE_BASENAMES or low.startswith("."):
            continue

        sig, note = _file_signature(full)
        if sig == "unknown":
            warnings.append("无法识别文件类型，跳过: %s" % name)
            continue
        if size > MAX_FILE_BYTES:
            warnings.append("文件超过 %dMB，跳过并记录 degradation: %s"
                            % (MAX_FILE_BYTES // (1024 * 1024), name))
            materials.append({"path": full, "rel": name, "bytes": size,
                              "sig": sig, "skipped": True, "reason": "oversize"})
            continue
        materials.append({"path": full, "rel": name, "bytes": size,
                          "sig": sig, "skipped": False, "reason": ""})

    # case.json 也可用内容签名兜底：找不到就叫 discovery 扫描任何含 case_id 的 json
    if case_path is None:
        for m in materials:
            if m["sig"] == "text" and m["rel"].lower().endswith(".json"):
                obj = load_json(m["path"], None)
                if isinstance(obj, dict) and ("case_id" in obj or "id" in obj or "task" in obj):
                    case_path = m["path"]
                    break
    if task_path is None:
        for m in materials:
            if m["sig"] == "text" and m["rel"].lower().endswith((".md", ".txt")):
                text = read_text(m["path"], limit=4000) or ""
                if "output_contract" in text or "评分" in text or "case_id" in text:
                    task_path = m["path"]
                    break
    return case_path, task_path, materials, warnings


def scan_case(case_path, task_path):
    """读取 case.json 与 task.md，返回 (case_obj, task_text, warnings)。容错。"""
    warnings = []
    case_obj = {}
    task_text = ""
    if case_path and os.path.exists(case_path):
        case_obj = load_json(case_path, {})
        if not isinstance(case_obj, dict):
            warnings.append("case.json 不是 JSON 对象，降级为 {}")
            case_obj = {}
        if not case_obj:
            warnings.append("case.json 为空或不可解析，使用未知案例标识")
    else:
        warnings.append("未找到 /input/case.json")
    if task_path and os.path.exists(task_path):
        task_text = read_text(task_path, limit=MAX_TEXT_CHARS) or ""
        if not task_text.strip():
            warnings.append("task.md 为空")
    return case_obj, task_text, warnings


def extract_case_id(case_obj):
    """从 case 对象中尽可能取得 case_id。"""
    if not isinstance(case_obj, dict):
        return "unknown"
    for k in ("case_id", "caseId", "id", "challenge_id", "challengeId", "task_id"):
        v = case_obj.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
        if isinstance(v, (int, float)):
            return str(v)
    return "unknown"


def find_contract(case_obj):
    """递归定位 output_contract（兼容多种键名），返回 (contract_dict, key_path)。"""
    if not isinstance(case_obj, dict):
        return {}, None
    for alias in CONTRACT_KEY_ALIASES:
        if alias in case_obj:
            v = case_obj[alias]
            if isinstance(v, dict):
                return v, alias
            if isinstance(v, str):
                parsed = load_json_string(v)
                if isinstance(parsed, dict):
                    return parsed, alias
    # 深度递归一层
    for k, v in case_obj.items():
        if isinstance(v, dict):
            found, path = find_contract(v)
            if found or path:
                return found, (k + "." + path if path else k)
    return {}, None


def load_json_string(s):
    try:
        obj = json.loads(s.lstrip("\ufeff"))
        return obj
    except ValueError:
        return {}


def _value_default(v):
    """把契约值映射为默认空值，尽量贴合其类型。"""
    if isinstance(v, dict):
        inst = _instantiate_schema(v)
        return inst if inst is not None else {}
    if isinstance(v, list):
        return []
    if isinstance(v, bool):
        return False
    return None


def normalize_contract(contract):
    """把契约 dict 归一化为「字段名 → null/[]/{} 默认值」的模板。

    兼容两种形态：
      1) 直接字段映射（最常见）：{"editable_source": null, "content_map": []}
      2) JSON-schema 形态：{"required": [...], "properties": {...}}
    """
    if not isinstance(contract, dict):
        contract = {}
    out = {}
    required = contract.get("required")
    if isinstance(required, list):
        for k in required:
            if isinstance(k, str):
                out[k] = None
    props = contract.get("properties") or contract.get("fields")
    if isinstance(props, dict):
        for k, v in props.items():
            out[k] = _value_default(v)
    for k, v in contract.items():
        if k in ("required", "properties", "fields", "type", "items", "$schema", "title", "description"):
            continue
        out.setdefault(k, _value_default(v))
    if not out:
        out = {k: None for k in DEFAULT_CONTRACT_KEYS}
    return out


def _instantiate_schema(d):
    """把 JSON-schema-ish 描述实例化为默认值，尽量贴合实际类型。"""
    if not isinstance(d, dict):
        return None
    t = d.get("type")
    if t == "array":
        items = d.get("items", {})
        return []
    if t == "object":
        props = d.get("properties") or d.get("fields", {})
        if isinstance(props, dict):
            return {k: _instantiate_schema(v) for k, v in props.items()}
        return {}
    if t == "string":
        return ""
    if t in ("integer", "number"):
        return None
    if t == "boolean":
        return False
    if "enum" in d and isinstance(d.get("enum"), list) and d["enum"]:
        return d["enum"][0]
    return None


def make_skeleton(case_id, contract, started_at, warnings=None):
    """构造 result.json 骨架：回填契约键 + 信封字段，status=partial。"""
    contract_keys = list(contract.keys()) if isinstance(contract, dict) else []
    if not contract_keys:
        contract = {k: None for k in DEFAULT_CONTRACT_KEYS}
        contract_keys = list(contract.keys())

    res = {}
    for k, v in contract.items():
        res[k] = v
    res["case_id"] = case_id or "unknown"
    res["status"] = "partial"
    for k in DEFAULT_CONTRACT_KEYS:
        res.setdefault(k, None)
    res.setdefault("editable_source", None)
    res.setdefault("export_artifact", None)
    res.setdefault("content_map", [])
    res.setdefault("compliance_checks", [])
    res.setdefault("exceptions", [])

    # 信封字段
    res.setdefault("primary_outputs", [])
    res.setdefault("editable_source_files", [])
    res.setdefault("export_files", [])
    res.setdefault("provenance", [])
    res.setdefault("evidence_map", [])
    res.setdefault("sources", [])
    res.setdefault("uncertainty", [])
    res.setdefault("pending_human", [])
    res.setdefault("errors", [])
    res.setdefault("degradations", [])
    res.setdefault("change_log", [])
    res.setdefault("runtime", {
        "started_at": started_at,
        "contract_keys": contract_keys,
        "contract_alias": None,
        "text_count": 0,
        "evidence_count": 0,
        "input_files": [],
        "tools": {},
    })
    return res


def append_log(res, action, detail):
    if not isinstance(res, dict):
        return
    logs = res.setdefault("change_log", [])
    if not isinstance(logs, list):
        logs = []
        res["change_log"] = logs
    logs.append({"time": now_iso(), "action": action, "detail": detail})


def add_uncertainty(res, item, reason, impact="", mitigation=""):
    if not isinstance(res, dict):
        return
    arr = res.setdefault("uncertainty", [])
    if not isinstance(arr, list):
        arr = []
        res["uncertainty"] = arr
    arr.append({"item": item, "reason": reason, "impact": impact, "mitigation": mitigation})


def add_degradation(res, item, reason, impact=""):
    if not isinstance(res, dict):
        return
    arr = res.setdefault("degradations", [])
    if not isinstance(arr, list):
        arr = []
        res["degradations"] = arr
    arr.append({"item": item, "reason": reason, "impact": impact})


def add_error(res, item, reason):
    if not isinstance(res, dict):
        return
    arr = res.setdefault("errors", [])
    if not isinstance(arr, list):
        arr = []
        res["errors"] = arr
    arr.append({"item": item, "reason": reason})


# --------------------------------------------------------------------------- #
# SVG 解析与文字抽取
# --------------------------------------------------------------------------- #
_SVG_NS = {"svg": "http://www.w3.org/2000/svg"}


def _local(tag):
    return tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1] if "}" in tag or ":" in tag else tag


def parse_svg(path):
    """返回 (root, ns_map, is_valid, error)。坏 XML 返回 (None, {}, False, error)。"""
    if not path or not os.path.exists(path):
        return None, {}, False, "SVG 不存在: %s" % path
    try:
        tree = ET.parse(path)
        return tree.getroot(), {}, True, ""
    except ET.ParseError as e:
        return None, {}, False, "XML 解析失败: %s" % e
    except Exception as e:
        return None, {}, False, "读取失败: %s" % e


def _iter_text_elements(root):
    """遍历所有 <text> 元素（跳过 defs/pattern/clipPath/mask/marker 等）。返回生成器。"""
    skip_parents = {"defs", "pattern", "clippath", "mask", "marker", "metadata", "style"}

    def walk(el, in_skip):
        tag = _local(el.tag)
        now_skip = in_skip or tag in skip_parents
        if tag == "text" and not now_skip:
            yield el
        for child in el:
            yield from walk(child, now_skip)

    yield from walk(root, False)


def _element_text(el):
    """拼接元素内所有文本（含 tspan 子元素），返回 str。"""
    parts = []
    if el.text:
        parts.append(el.text)
    for child in el:
        parts.append(_element_text(child))
        if child.tail:
            parts.append(child.tail)
    return "".join(parts)


def _svg_text_meta(el, index):
    id_ = el.get("id") or ("t%03d" % index)
    x = el.get("x")
    y = el.get("y")
    fs = el.get("font-size")
    fill = el.get("fill")
    anchor = el.get("text-anchor")
    transform = el.get("transform")
    return {
        "id": id_,
        "index": index,
        "original_text": _element_text(el),
        "x": x,
        "y": y,
        "font_size": fs,
        "fill": fill,
        "text_anchor": anchor,
        "transform": transform,
    }


def extract_svg_texts(svg_path):
    """抽取 SVG 全部可编辑文字，返回 (texts, is_valid, error)。

    XML 合法时用 ElementTree（支持命名空间、tspan 嵌套、CDATA）；
    不合法时用正则兜底抽取 <text>…</text> 内容，尽量不丢失文字。
    """
    root, _, is_valid, error = parse_svg(svg_path)
    if not is_valid:
        # 正则兜底
        texts = _regex_extract_texts(svg_path)
        return texts, False, error
    out = []
    for i, el in enumerate(_iter_text_elements(root), start=1):
        meta = _svg_text_meta(el, i)
        if meta["original_text"].strip() == "" and not meta["original_text"]:
            continue
        out.append(meta)
    return out, True, ""


def _regex_extract_texts(svg_path):
    raw = read_text(svg_path, limit=MAX_TEXT_CHARS)
    if raw is None:
        return []
    # 去掉 CDATA 与注释
    raw = re.sub(r"<!--.*?-->", "", raw, flags=re.DOTALL)
    raw = re.sub(r"<!\[CDATA\[(.*?)\]\]>", lambda m: _xml_escape(m.group(1)), raw, flags=re.DOTALL)
    out = []
    idx = 1
    for m in re.finditer(r"<text\b([^>]*)>(.*?)</text>", raw, flags=re.DOTALL | re.IGNORECASE):
        attrs = m.group(1)
        inner = re.sub(r"<[^>]+>", "", m.group(2))
        inner = inner.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'")
        idm = re.search(r'\bid\s*=\s*["\']([^"\']+)["\']', attrs)
        xm = re.search(r'\bx\s*=\s*["\']([^"\']+)["\']', attrs)
        ym = re.search(r'\by\s*=\s*["\']([^"\']+)["\']', attrs)
        fsm = re.search(r'font-size\s*=\s*["\']([^"\']+)["\']', attrs)
        out.append({
            "id": idm.group(1) if idm else ("t%03d" % idx),
            "index": idx,
            "original_text": inner,
            "x": xm.group(1) if xm else None,
            "y": ym.group(1) if ym else None,
            "font_size": fsm.group(1) if fsm else None,
            "fill": None,
            "text_anchor": None,
            "transform": None,
        })
        idx += 1
    return out


# --------------------------------------------------------------------------- #
# PDF / 位图抽取
# --------------------------------------------------------------------------- #
def find_tool(name):
    return shutil.which(name)


def extract_pdf_text(pdf_path, work_dir):
    """用 pdftotext 抽 PDF 文本，返回 (pages_dict, note)。缺工具返回空。"""
    tool = find_tool("pdftotext")
    if not tool:
        return {}, "pdftotext 不可用，PDF 文本层需 OCR/视觉复核"
    out_base = os.path.join(work_dir, "pdf_" + sha256_hex(pdf_path)[:12])
    txt = out_base + ".txt"
    try:
        proc = subprocess.run(
            [tool, "-layout", "-enc", "UTF-8", pdf_path, txt],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)
    except (subprocess.TimeoutExpired, OSError) as e:
        return {}, "pdftotext 失败: %s" % e
    if proc.returncode != 0 or not os.path.exists(txt):
        return {}, "pdftotext 返回非 0 或未产出文本"
    pages = {}
    text = read_text(txt, limit=MAX_TEXT_CHARS) or ""
    formfeed = text.split("\f")
    for i, page in enumerate(formfeed, start=1):
        if i > MAX_PDF_PAGES:
            break
        if page.strip():
            pages[i] = page.strip()
    return pages, "ok" if pages else "PDF 无文本层（扫描件）"


def png_dimensions(path):
    """从 PNG 头解析 (width, height, dpi_x, dpi_y)。非法/缺字段返回 (None,None,None,None)。"""
    try:
        with open(path, "rb") as f:
            data = f.read(200 * 1024)
    except OSError:
        return None, None, None, None
    if not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) < 24:
        return None, None, None, None
    width, height = struct.unpack(">II", data[16:24])
    dpi_x = dpi_y = None
    pos = 8
    while pos + 12 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        if ctype == b"pHYs":
            if pos + 8 + 9 <= len(data):
                ppux, ppuy, unit = struct.unpack(">IIB", data[pos + 8:pos + 17])
                if unit == 1:
                    dpi_x = round(ppux * 0.0254, 1)
                    dpi_y = round(ppuy * 0.0254, 1)
            break
        if ctype == b"IEND":
            break
        pos += 12 + length
    return width, height, dpi_x, dpi_y


def pdf_is_valid(path):
    """校验 PDF：%PDF- 头 + /Type /Page 页对象 + 页数估计。"""
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
    except OSError:
        return False, 0
    if not head.startswith(b"%PDF-"):
        return False, 0
    full = read_text(path, limit=4 * 1024 * 1024) or ""
    if not full:
        return True, 1  # 有 %PDF- 头即视为可打开，页数按 1 估
    pages = len(re.findall(r"/Type\s*/Page[^s]", full))
    if pages == 0:
        m = re.search(r"/Count\s+(\d+)", full)
        if m:
            pages = int(m.group(1))
    return True, max(pages, 1)


def svg_viewbox_geometry(svg_path):
    """读取 SVG viewBox/width/height，返回 (w, h) 浮点；失败返回 (None, None)。"""
    root, _, ok, _ = parse_svg(svg_path)
    if not ok:
        raw = read_text(svg_path, limit=200000) or ""
        m = re.search(r'viewBox\s*=\s*["\']([\d\.\-\s]+)["\']', raw)
        if m:
            nums = [float(x) for x in m.group(1).split()]
            if len(nums) == 4:
                return nums[2], nums[3]
        wm = re.search(r'width\s*=\s*["\']([\d\.]+)', raw)
        hm = re.search(r'height\s*=\s*["\']([\d\.]+)', raw)
        return (float(wm.group(1)) if wm else None, float(hm.group(1)) if hm else None)
    vb = root.get("viewBox")
    if vb:
        nums = [float(x) for x in vb.split()]
        if len(nums) == 4:
            return nums[2], nums[3]
    w = _parse_len(root.get("width"))
    h = _parse_len(root.get("height"))
    return w, h


def _parse_len(s):
    if not s:
        return None
    m = re.match(r"([\d\.]+)\s*(px|pt|mm|cm|in)?", s.strip())
    if not m:
        return None
    v = float(m.group(1))
    unit = m.group(2)
    if unit == "in":
        v *= 96
    elif unit == "cm":
        v *= 96 / 2.54
    elif unit == "mm":
        v *= 96 / 25.4
    elif unit == "pt":
        v *= 96 / 72
    return v


# --------------------------------------------------------------------------- #
# 导出
# --------------------------------------------------------------------------- #
def available_tools():
    tools = {}
    for name in ("rsvg-convert", "inkscape", "magick", "convert", "chromium",
                 "chromium-browser", "google-chrome", "chrome", "pdftotext", "pdftoppm"):
        p = find_tool(name)
        if not p:
            continue
        # Windows 的 system32\\convert.EXE 是 NTFS 转换工具，不是 ImageMagick，排除
        if name == "convert":
            lp = p.lower()
            if "system32" in lp and lp.endswith("convert.exe"):
                continue
        tools[name] = p
    return tools


def export_svg(svg_path, out_dir, work_dir):
    """把 SVG 导出为 PNG/PDF，返回 (png_record, pdf_record)。尽量真实导出。"""
    os.makedirs(out_dir, exist_ok=True)
    tools = available_tools()
    png_record = {"path": "figure.png", "format": "png", "status": "failed",
                  "width_px": None, "height_px": None, "dpi": None,
                  "engine": None, "reason": "无可用渲染器"}
    pdf_record = {"path": "figure.pdf", "format": "pdf", "status": "failed",
                  "pages": 0, "vector": None, "engine": None,
                  "reason": "无可用渲染器"}

    png_path = os.path.join(out_dir, "figure.png")
    pdf_path = os.path.join(out_dir, "figure.pdf")
    vb_w, vb_h = svg_viewbox_geometry(svg_path)
    width = int(vb_w) if vb_w else DEFAULT_EXPORT_WIDTH
    height = int(round(width * (vb_h / vb_w))) if vb_w and vb_h else 1000

    # --- PNG ---
    if tools.get("rsvg-convert"):
        ok, err = _rsvg_png(tools["rsvg-convert"], svg_path, png_path, width, height)
        if ok:
            w, h, dx, dy = png_dimensions(png_path)
            png_record.update({"status": "ok", "width_px": w, "height_px": h,
                               "dpi": dx or 300, "engine": "rsvg-convert", "reason": ""})
    if png_record["status"] != "ok" and tools.get("inkscape"):
        ok, err = _inkscape_export(tools["inkscape"], svg_path, png_path, "png", width)
        if ok:
            w, h, dx, dy = png_dimensions(png_path)
            png_record.update({"status": "ok", "width_px": w, "height_px": h,
                               "dpi": dx or 300, "engine": "inkscape", "reason": ""})
    if png_record["status"] != "ok" and tools.get("magick"):
        ok, err = _magick_export(tools["magick"], svg_path, png_path, "png", 300)
        if ok:
            w, h, dx, dy = png_dimensions(png_path)
            png_record.update({"status": "ok", "width_px": w, "height_px": h,
                               "dpi": dx or 300, "engine": "magick", "reason": ""})
    if png_record["status"] != "ok" and tools.get("convert"):
        ok, err = _magick_export(tools["convert"], svg_path, png_path, "png", 300)
        if ok:
            w, h, dx, dy = png_dimensions(png_path)
            png_record.update({"status": "ok", "width_px": w, "height_px": h,
                               "dpi": dx or 300, "engine": "convert", "reason": ""})
    if png_record["status"] != "ok":
        try:
            import cairosvg  # type: ignore
            cairosvg.svg2png(url=svg_path, write_to=png_path, output_width=width, output_height=height)
            w, h, dx, dy = png_dimensions(png_path)
            png_record.update({"status": "ok", "width_px": w, "height_px": h,
                               "dpi": dx or 300, "engine": "cairosvg", "reason": ""})
        except Exception:
            pass

    # --- PDF ---
    if tools.get("rsvg-convert"):
        ok, err = _rsvg_pdf(tools["rsvg-convert"], svg_path, pdf_path)
        if ok:
            valid, pages = pdf_is_valid(pdf_path)
            pdf_record.update({"status": "ok", "pages": pages, "vector": True,
                               "engine": "rsvg-convert", "reason": ""})
    if pdf_record["status"] != "ok" and tools.get("inkscape"):
        ok, err = _inkscape_export(tools["inkscape"], svg_path, pdf_path, "pdf", None)
        if ok:
            valid, pages = pdf_is_valid(pdf_path)
            pdf_record.update({"status": "ok", "pages": pages, "vector": True,
                               "engine": "inkscape", "reason": ""})
    if pdf_record["status"] != "ok" and (tools.get("magick") or tools.get("convert")):
        tool = tools.get("magick") or tools.get("convert")
        ok, err = _magick_export(tool, svg_path, pdf_path, "pdf", 300)
        if ok:
            valid, pages = pdf_is_valid(pdf_path)
            pdf_record.update({"status": "ok", "pages": pages, "vector": True,
                               "engine": "magick", "reason": ""})
    if pdf_record["status"] != "ok":
        try:
            import cairosvg  # type: ignore
            cairosvg.svg2pdf(url=svg_path, write_to=pdf_path)
            valid, pages = pdf_is_valid(pdf_path)
            pdf_record.update({"status": "ok", "pages": pages, "vector": True,
                               "engine": "cairosvg", "reason": ""})
        except Exception:
            pass

    # 清理失败的空文件
    for p, rec in ((png_path, png_record), (pdf_path, pdf_record)):
        if rec["status"] != "ok" and os.path.exists(p):
            try:
                if os.path.getsize(p) == 0:
                    os.remove(p)
            except OSError:
                pass
    return png_record, pdf_record


def _rsvg_png(tool, svg, out, width, height):
    try:
        p = subprocess.run([tool, "-w", str(width), "-h", str(height),
                            "-f", "png", "-o", out, svg],
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=180)
        return p.returncode == 0 and os.path.exists(out), p.stderr.decode("utf-8", "replace")[:200]
    except (subprocess.TimeoutExpired, OSError) as e:
        return False, str(e)


def _rsvg_pdf(tool, svg, out):
    try:
        p = subprocess.run([tool, "-f", "pdf", "-o", out, svg],
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=180)
        return p.returncode == 0 and os.path.exists(out), p.stderr.decode("utf-8", "replace")[:200]
    except (subprocess.TimeoutExpired, OSError) as e:
        return False, str(e)


def _inkscape_export(tool, svg, out, kind, width):
    cmd = [tool, "--export-type=%s" % kind, "--export-filename=%s" % out, svg]
    if kind == "png" and width:
        cmd = [tool, "--export-type=png", "--export-filename=%s" % out,
               "--export-width=%d" % width, svg]
    try:
        p = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=240)
        return p.returncode == 0 and os.path.exists(out), p.stderr.decode("utf-8", "replace")[:200]
    except (subprocess.TimeoutExpired, OSError) as e:
        return False, str(e)


def _magick_export(tool, svg, out, kind, density):
    cmd = [tool, "-density", str(density), "-background", "white", svg, out]
    try:
        p = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=240)
        return p.returncode == 0 and os.path.exists(out), p.stderr.decode("utf-8", "replace")[:200]
    except (subprocess.TimeoutExpired, OSError) as e:
        return False, str(e)


# --------------------------------------------------------------------------- #
# plan 生成与应用（文字层编辑）
# --------------------------------------------------------------------------- #
def build_plan_template(texts):
    """从文字清单生成 plan 模板：原文字预填，修正/翻译留空待 Agent 填写。"""
    plan = []
    for t in texts:
        plan.append({
            "id": t["id"],
            "match_by": "id",
            "original_text": t["original_text"],
            "corrected_text": None,
            "correction": {"kind": "none", "note": ""},
            "translation": {"lang": "en", "text": None, "mode": "line_below", "font_scale": 0.78},
            "protected": False,
            "evidence_id": None,
            "source_ref": None,
            "status": "not_reported",
        })
    return plan


def _float_or_none(s):
    if s is None:
        return None
    m = re.match(r"([\d\.]+)", str(s))
    return float(m.group(1)) if m else None


def _set_text_content(el, primary, secondary, mode, font_scale, fill_secondary):
    """重写 <text> 内容：primary 为主行，secondary 为副行。清空旧子元素。"""
    # 清空子元素（保留 attributes）
    for child in list(el):
        el.remove(child)
    el.text = primary or ""
    if not secondary or mode in ("none", None):
        return
    fs = _float_or_none(el.get("font-size")) or 12.0
    sub_fs = max(fs * float(font_scale), 6.0)
    sub_fs_s = ("%g" % sub_fs)
    if mode == "inline":
        el.text = (primary or "") + "  " + secondary
        return
    if mode == "bracket":
        el.text = (primary or "") + " (" + secondary + ")"
        return
    # line_below / line_above
    x = el.get("x")
    dy = fs * 1.25
    if mode == "line_above":
        dy = -dy
    tsp = ET.SubElement(el, "tspan")
    if x is not None:
        tsp.set("x", x)
    tsp.set("dy", "%g" % dy)
    tsp.set("font-size", sub_fs_s)
    tsp.set("fill", fill_secondary or "#444444")
    tsp.text = secondary


def apply_plan(plan, src_svg, out_svg, work_dir):
    """按 plan 原位改字 + 双语 tspan，写 out_svg。返回统计 dict。"""
    stats = {"total": len(plan or []), "applied": 0, "not_applied": [],
             "svg_valid": False, "error": ""}
    root, _, ok, err = parse_svg(src_svg)
    if not ok:
        # 源 SVG 坏：若 plan 有坐标，可重建最小 SVG；否则原样复制并记录
        stats["error"] = err
        _copy_or_minimal_svg(src_svg, out_svg)
        stats["not_applied"] = [p.get("id") for p in (plan or [])]
        return stats

    texts = list(_iter_text_elements(root))
    by_id = {}
    by_index = {}
    for i, el in enumerate(texts, start=1):
        eid = el.get("id") or ("t%03d" % i)
        by_id[eid] = el
        by_index[i] = el

    for entry in (plan or []):
        if not isinstance(entry, dict):
            stats["not_applied"].append(str(entry))
            continue
        target = None
        if entry.get("match_by") == "index":
            target = by_index.get(entry.get("index"))
        else:
            target = by_id.get(entry.get("id"))
        if target is None:
            stats["not_applied"].append(entry.get("id") or str(entry))
            continue
        primary = entry.get("corrected_text")
        if primary is None:
            primary = entry.get("original_text")
        trans = entry.get("translation") or {}
        secondary = trans.get("text")
        mode = trans.get("mode") or "none"
        scale = trans.get("font_scale") or 0.78
        _set_text_content(target, primary, secondary, mode, scale, "#444444")
        # 证据与状态回写
        if entry.get("evidence_id"):
            target.set("data-evidence-id", str(entry["evidence_id"]))
        if entry.get("source_ref"):
            target.set("data-source-ref", str(entry["source_ref"]))
        kind = (entry.get("correction") or {}).get("kind") or "none"
        target.set("data-fix-kind", str(kind))
        target.set("data-status", str(entry.get("status") or "not_reported"))
        orig = entry.get("original_text") or ""
        if len(orig) <= 400:
            target.set("data-original", orig)
        stats["applied"] += 1

    # 序列化：保留命名空间与声明
    try:
        _serialize_svg(root, out_svg)
        stats["svg_valid"] = True
    except Exception as e:
        stats["error"] = "序列化失败: %s" % e
        _copy_or_minimal_svg(src_svg, out_svg)
        stats["svg_valid"] = False
    return stats


def _serialize_svg(root, out_svg):
    """写 SVG，保留 XML 声明与根命名空间，缩进文本可读。"""
    os.makedirs(os.path.dirname(os.path.abspath(out_svg)) or ".", exist_ok=True)
    # 注册常见 SVG 命名空间，避免输出 ns0 前缀
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    ET.register_namespace("xml", "http://www.w3.org/XML/1998/namespace")
    data = ET.tostring(root, encoding="unicode")
    with open(out_svg, "w", encoding="utf-8", newline="\n") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        f.write(data)
        f.write("\n")


def _copy_or_minimal_svg(src_svg, out_svg):
    os.makedirs(os.path.dirname(os.path.abspath(out_svg)) or ".", exist_ok=True)
    if src_svg and os.path.exists(src_svg) and src_svg != out_svg:
        try:
            shutil.copyfile(src_svg, out_svg)
            return
        except OSError:
            pass
    with open(out_svg, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600">'
                '<g id="layer-text"></g></svg>\n')


def svg_inventory(svg_path):
    """统计 SVG：可解析性、文字数、是否分层、sha256。"""
    texts, ok, err = extract_svg_texts(svg_path)
    raw = read_text(svg_path, limit=MAX_TEXT_CHARS) or ""
    layers = re.findall(r'<g[^>]*\bid\s*=\s*["\'](layer[^"\']*)["\']', raw)
    return {
        "valid": ok,
        "error": err,
        "text_count": len(texts),
        "layers": sorted(set(layers)),
        "sha256": sha256_hex(raw),
        "has_text_element": "<text" in raw.lower() or "tspan" in raw.lower(),
    }


# --------------------------------------------------------------------------- #
# 校验
# --------------------------------------------------------------------------- #
def validate_result(result_path, output_dir):
    """校验 result.json 与产物，返回 (errors, warnings)。"""
    errors = []
    warnings = []
    res = load_json(result_path, None)
    if not isinstance(res, dict):
        return ["result.json 不可解析"], []

    if not res.get("case_id"):
        errors.append("缺 case_id")
    for k in DEFAULT_CONTRACT_KEYS:
        if k not in res:
            errors.append("缺契约字段: %s" % k)

    # 产物校验
    svg_path = os.path.join(output_dir or "", "figure.svg")
    png_path = os.path.join(output_dir or "", "figure.png")
    pdf_path = os.path.join(output_dir or "", "figure.pdf")

    if os.path.exists(svg_path):
        inv = svg_inventory(svg_path)
        if not inv["valid"]:
            errors.append("figure.svg 无法解析: %s" % inv["error"])
        elif inv["text_count"] == 0:
            warnings.append("figure.svg 无可编辑 <text>（可能文字转曲或全位图）")
        else:
            warnings.append("figure.svg 可编辑，含 %d 处文字" % inv["text_count"])
    else:
        errors.append("figure.svg 不存在")

    if os.path.exists(png_path):
        w, h, dx, dy = png_dimensions(png_path)
        if w is None:
            errors.append("figure.png 非合法 PNG（缺 IHDR/魔数）")
        else:
            warnings.append("figure.png 合法，%dx%d px，dpi=%s" % (w, h, dx))
    else:
        warnings.append("figure.png 不存在（若无渲染器则应在 export_files 记 failed）")

    if os.path.exists(pdf_path):
        valid, pages = pdf_is_valid(pdf_path)
        if not valid:
            errors.append("figure.pdf 非合法 PDF（无 %PDF- 头）")
        else:
            warnings.append("figure.pdf 合法，页数≈%d" % pages)
    else:
        warnings.append("figure.pdf 不存在（若无渲染器则应在 export_files 记 failed）")

    # evidence 硬约束
    evs = res.get("evidence_map") or []
    if isinstance(evs, list):
        for i, ev in enumerate(evs):
            if not isinstance(ev, dict):
                errors.append("evidence_map[%d] 非对象" % i)
                continue
            if not (ev.get("locator")):
                errors.append("evidence_map[%d] 缺 locator" % i)
            if not (ev.get("quote")):
                errors.append("evidence_map[%d] 缺 quote（逐字）" % i)
    return errors, warnings


# --------------------------------------------------------------------------- #
# 合并
# --------------------------------------------------------------------------- #
def merge_result(result_path, plan_path, evidence_path, out_dir, work_dir,
                 png_record=None, pdf_record=None, sources=None):
    """把 plan/evidence/export 合并进 result.json，自动生成 content_map 等。"""
    res = load_json(result_path, {})
    if not isinstance(res, dict):
        res = {}
    # 确保 result 是全量骨架：缺 case_id 或缺契约键时补齐（防 merge 在空 result 上丢失字段）
    if not res or not res.get("case_id") or not all(k in res for k in DEFAULT_CONTRACT_KEYS):
        skel = make_skeleton(res.get("case_id") or "unknown", {}, now_iso())
        for k, v in res.items():
            if v not in (None, [], {}, ""):
                skel[k] = v
        res = skel
    plan = load_json(plan_path, []) if plan_path else []
    if not isinstance(plan, list):
        plan = []
    evidence = load_json(evidence_path, []) if evidence_path else []
    if not isinstance(evidence, list):
        evidence = []
    sources = sources if isinstance(sources, list) else []

    applied_ids = set()
    content_map = []
    provenance = []
    for entry in plan:
        if not isinstance(entry, dict):
            continue
        tid = entry.get("id") or ("t%03d" % (len(content_map) + 1))
        applied_ids.add(str(tid))
        orig = entry.get("original_text") or ""
        corr = entry.get("corrected_text")
        trans = entry.get("translation") or {}
        kind = (entry.get("correction") or {}).get("kind") or "none"
        src = {"source_id": entry.get("source_ref") or "figure.svg",
               "locator": "figure.svg#%s" % tid, "quote": orig}
        # 修正条目
        if corr is not None and corr != orig:
            content_map.append({"kind": "correction", "id": "c-" + str(tid),
                                "target": str(tid), "original": orig, "corrected": corr,
                                "issue_kind": kind, "source": src})
            provenance.append({"element": str(tid), "kind": "correction",
                               "evidence_id": entry.get("evidence_id") or "",
                               "source_ref": entry.get("source_ref") or "figure.svg",
                               "mapping": "%s -> %s" % (orig, corr),
                               "version": "v1", "confirmed": entry.get("status") == "confirmed"})
        elif corr is not None and orig:
            content_map.append({"kind": "text", "id": "t-" + str(tid), "label": corr,
                                "role": "label", "source": src})
        # 翻译条目
        if trans.get("text"):
            content_map.append({"kind": "translation", "id": "tr-" + str(tid),
                                "target": str(tid), "source_text": corr or orig,
                                "translation": trans["text"],
                                "term_kind": "standard_term",
                                "protected": bool(entry.get("protected")),
                                "source": src})

    # evidence 去重保序
    evs = []
    seen = set()
    for ev in evidence:
        if not isinstance(ev, dict):
            continue
        eid = ev.get("id") or sha256_hex(json.dumps(ev, ensure_ascii=False, sort_keys=True))[:12]
        if eid in seen:
            continue
        seen.add(eid)
        evs.append(ev)
    res["evidence_map"] = evs

    # 导出记录
    svg_path = os.path.join(out_dir, "figure.svg")
    inv = svg_inventory(svg_path) if os.path.exists(svg_path) else {}
    res["editable_source_files"] = [{
        "path": "figure.svg", "kind": "svg", "layers": bool(inv.get("layers")),
        "editable_text": inv.get("has_text_element", False),
        "note": inv.get("error", ""),
    }]
    res["editable_source"] = {
        "path": "figure.svg", "format": "svg", "editable": True,
        "layers": inv.get("layers", []), "text_count": inv.get("text_count", 0),
        "sha256": inv.get("sha256", ""),
    }

    png_rec = png_record or {}
    pdf_rec = pdf_record or {}
    export_files = []
    if png_rec:
        export_files.append({
            "path": png_rec.get("path", "figure.png"), "format": "png",
            "status": png_rec.get("status", "failed"),
            "width_px": png_rec.get("width_px"), "height_px": png_rec.get("height_px"),
            "dpi": png_rec.get("dpi"), "engine": png_rec.get("engine"),
            "reason": png_rec.get("reason", ""),
        })
    if pdf_rec:
        export_files.append({
            "path": pdf_rec.get("path", "figure.pdf"), "format": "pdf",
            "status": pdf_rec.get("status", "failed"), "pages": pdf_rec.get("pages"),
            "engine": pdf_rec.get("engine"), "reason": pdf_rec.get("reason", ""),
        })
    res["export_files"] = export_files
    res["export_artifact"] = {
        "png": {"path": png_rec.get("path", "figure.png"),
                "width": png_rec.get("width_px"), "height": png_rec.get("height_px"),
                "dpi": png_rec.get("dpi"), "engine": png_rec.get("engine"),
                "text_layer": png_rec.get("status") == "ok"},
        "pdf": {"path": pdf_rec.get("path", "figure.pdf"), "pages": pdf_rec.get("pages"),
                "vector": pdf_rec.get("status") == "ok", "engine": pdf_rec.get("engine")},
    }
    res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]

    res["content_map"] = content_map
    res["provenance"] = provenance
    if sources:
        existing = {s.get("path") for s in res.get("sources", []) if isinstance(s, dict)}
        for s in sources:
            if s.get("path") not in existing:
                res.setdefault("sources", []).append(s)

    # compliance_checks 自动生成
    checks = []
    checks.append({"id": "contract_fields", "required": True,
                   "measured": all(k in res for k in DEFAULT_CONTRACT_KEYS),
                   "verdict": "pass" if all(k in res for k in DEFAULT_CONTRACT_KEYS) else "fail"})
    checks.append({"id": "svg_editable", "required": True,
                   "measured": bool(inv.get("has_text_element")),
                   "verdict": "pass" if inv.get("has_text_element") else "fail"})
    checks.append({"id": "png_valid", "required": False,
                   "measured": png_rec.get("status") == "ok",
                   "verdict": "pass" if png_rec.get("status") == "ok" else "warn"})
    checks.append({"id": "pdf_valid", "required": False,
                   "measured": pdf_rec.get("status") == "ok",
                   "verdict": "pass" if pdf_rec.get("status") == "ok" else "warn"})
    checks.append({"id": "evidence_locator_quote", "required": True,
                   "measured": all(isinstance(e, dict) and e.get("locator") and e.get("quote") for e in evs),
                   "verdict": "pass" if all(isinstance(e, dict) and e.get("locator") and e.get("quote") for e in evs) else "fail"})
    res["compliance_checks"] = checks

    # exceptions：把所有未应用、失败导出解释清楚
    exc = list(res.get("exceptions") or [])
    if png_rec.get("status") != "ok":
        exc.append({"item": "figure.png", "reason": png_rec.get("reason", "导出失败"),
                    "impact": "无 PNG 交付件"})
    if pdf_rec.get("status") != "ok":
        exc.append({"item": "figure.pdf", "reason": pdf_rec.get("reason", "导出失败"),
                    "impact": "无 PDF 交付件"})
    res["exceptions"] = exc

    # status 终态
    has_blocker = not os.path.exists(svg_path) or not inv.get("valid")
    if has_blocker:
        res["status"] = "failed"
    elif png_rec.get("status") != "ok" or pdf_rec.get("status") != "ok":
        res["status"] = "partial"
    elif not evs:
        res["status"] = "partial"
    else:
        res["status"] = "complete"

    rt = res.setdefault("runtime", {})
    rt["text_count"] = inv.get("text_count", 0)
    rt["evidence_count"] = len(evs)
    rt["applied_count"] = len(applied_ids)

    append_log(res, "merge", "合并 plan(%d)/evidence(%d)/export，status=%s"
               % (len(plan), len(evs), res["status"]))
    save_json(result_path, res)
    return res


# --------------------------------------------------------------------------- #
# 顶层编排（供 main.py 调用）
# --------------------------------------------------------------------------- #
def run_scaffold(input_dir, out_dir, work_dir):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    started = now_iso()
    case_path, task_path, materials, warnings = discover_inputs(input_dir)
    case_obj, task_text, case_warnings = scan_case(case_path, task_path)
    warnings += case_warnings
    case_id = extract_case_id(case_obj)
    contract, alias = find_contract(case_obj)
    normalized = normalize_contract(contract)
    res = make_skeleton(case_id, normalized, started, warnings)
    res["runtime"]["contract_alias"] = alias
    res["runtime"]["input_files"] = [m["rel"] for m in materials if not m.get("skipped")]
    res["runtime"]["tools"] = available_tools()
    for m in materials:
        if m.get("skipped"):
            add_degradation(res, m["rel"], "文件超过大小上限，跳过", m.get("reason", ""))
        else:
            res.setdefault("sources", []).append({
                "ref": m["rel"], "path": m["path"], "locator": None,
                "used_for": "文字抽取与核对", "sig": m["sig"], "bytes": m["bytes"],
            })
    for w in warnings:
        add_uncertainty(res, "input", w, "输入不完整", "补足输入后重跑")
    if not case_obj:
        add_uncertainty(res, "case.json", "未找到或不可解析",
                        "无案例标识与契约", "补足 case.json 后重跑")
    if not contract:
        add_uncertainty(res, "output_contract", "case.json 未提供输出契约",
                        "使用默认 list-7 契约", "核对真实契约键")
    append_log(res, "scaffold", "落盘 partial 骨架（契约键 %d 个）"
               % len(normalized))
    out_path = os.path.join(out_dir, "result.json")
    save_json(out_path, res)
    return {"ok": True, "case_id": case_id, "out": out_path,
            "materials": len([m for m in materials if not m.get("skipped")]),
            "contract_keys": list(normalized.keys())}


def run_extract(input_dir, out_dir, work_dir):
    os.makedirs(work_dir, exist_ok=True)
    case_path, task_path, materials, warnings = discover_inputs(input_dir)
    case_obj, task_text, case_warnings = scan_case(case_path, task_path)
    warnings += case_warnings
    case_id = extract_case_id(case_obj)

    report = {"case_id": case_id, "materials": [], "warnings": warnings,
              "svg_files": [], "raster_files": [], "pdf_files": [], "ocr_needed": []}
    texts = []
    for m in materials:
        item = {"path": m["path"], "rel": m["rel"], "bytes": m["bytes"],
                "sig": m["sig"], "skipped": m.get("skipped", False),
                "reason": m.get("reason", "")}
        if m.get("skipped"):
            report["materials"].append(item)
            continue
        if m["sig"] == "svg":
            t, ok, err = extract_svg_texts(m["path"])
            item["svg_texts"] = len(t)
            item["svg_valid"] = ok
            item["note"] = err
            report["svg_files"].append(m["path"])
            texts.extend(t)
        elif m["sig"] == "pdf":
            pages, note = extract_pdf_text(m["path"], work_dir)
            item["pdf_pages"] = list(pages.keys())
            item["note"] = note
            if not pages:
                report["ocr_needed"].append(m["path"])
            report["pdf_files"].append(m["path"])
        elif m["sig"] in ("png", "jpeg", "gif"):
            report["raster_files"].append(m["path"])
            report["ocr_needed"].append(m["path"])
        elif m["sig"] in ("text", "zip"):
            item["note"] = "文本/存档材料，用于术语核对"
        report["materials"].append(item)

    # 去重：按 id + original_text
    seen = set()
    unique = []
    for t in texts:
        key = (t["id"], t["original_text"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(t)

    inventory = {"texts": unique, "count": len(unique)}
    save_json(os.path.join(work_dir, "text_inventory.json"), inventory)
    plan = build_plan_template(unique)
    save_json(os.path.join(work_dir, "plan_template.json"), plan)
    save_json(os.path.join(work_dir, "extraction_report.json"), report)

    # 更新 result.json 的 sources
    result_path = os.path.join(out_dir, "result.json")
    if not os.path.exists(result_path):
        contract, alias = find_contract(case_obj)
        res = make_skeleton(case_id, normalize_contract(contract), now_iso(), warnings)
        res["runtime"]["contract_alias"] = alias
        save_json(result_path, res)
    else:
        res = load_json(result_path, {})
        if isinstance(res, dict):
            res.setdefault("sources", [])
            for m in materials:
                if m.get("skipped"):
                    continue
                if not any(s.get("path") == m["path"] for s in res["sources"] if isinstance(s, dict)):
                    res["sources"].append({"ref": m["rel"], "path": m["path"],
                                           "locator": None, "used_for": "文字抽取与核对",
                                           "sig": m["sig"], "bytes": m["bytes"]})
            res["runtime"]["text_count"] = len(unique)
            append_log(res, "extract", "抽取 %d 处文字，%d 个 SVG" % (len(unique), len(report["svg_files"])))
            save_json(result_path, res)

    return {"ok": True, "text_count": len(unique), "svg_files": report["svg_files"],
            "ocr_needed": report["ocr_needed"],
            "inventory": os.path.join(work_dir, "text_inventory.json"),
            "plan_template": os.path.join(work_dir, "plan_template.json")}


def run_apply(plan_path, src_svg, out_svg, work_dir):
    plan = load_json(plan_path, [])
    if not isinstance(plan, list):
        plan = []
    if not src_svg or not os.path.exists(src_svg):
        # 无源 SVG：写最小空 SVG（后面由 Agent 补文字）
        _copy_or_minimal_svg(src_svg, out_svg)
        return {"ok": False, "error": "源 SVG 不存在: %s" % src_svg,
                "stats": {"total": len(plan), "applied": 0, "not_applied": []}}
    stats = apply_plan(plan, src_svg, out_svg, work_dir)
    return {"ok": stats["svg_valid"], "out": out_svg, "stats": stats}


def run_export(svg_path, out_dir, work_dir):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    if not svg_path or not os.path.exists(svg_path):
        png_rec = {"path": "figure.png", "format": "png", "status": "failed",
                   "reason": "SVG 不存在", "width_px": None, "height_px": None,
                   "dpi": None, "engine": None}
        pdf_rec = {"path": "figure.pdf", "format": "pdf", "status": "failed",
                   "reason": "SVG 不存在", "pages": 0, "engine": None}
    else:
        png_rec, pdf_rec = export_svg(svg_path, out_dir, work_dir)
    save_json(os.path.join(work_dir, "export_records.json"),
              {"svg": svg_path, "png": png_rec, "pdf": pdf_rec, "time": now_iso()})
    return {"ok": True, "png": png_rec, "pdf": pdf_rec}


def run_validate(result_path, out_dir):
    errors, warnings = validate_result(result_path, out_dir)
    return {"ok": not errors, "errors": errors, "warnings": warnings}


def run_merge(result_path, plan_path, evidence_path, out_dir, work_dir):
    records = load_json(os.path.join(work_dir, "export_records.json"), {}) if work_dir else {}
    if not isinstance(records, dict):
        records = {}
    png_rec = records.get("png") or {}
    pdf_rec = records.get("pdf") or {}
    sources = []
    res = merge_result(result_path, plan_path, evidence_path, out_dir, work_dir,
                       png_record=png_rec, pdf_record=pdf_rec, sources=sources)
    return {"ok": True, "status": res.get("status"),
            "evidence": len(res.get("evidence_map", [])),
            "content_map": len(res.get("content_map", []))}


def run_pipeline(input_dir, out_dir, work_dir):
    """一键编排：scaffold → extract → (有 plan 则 apply/export) → merge → validate。

    任一步失败都不抛异常；每一步先落盘合法结果再继续。
    """
    steps = []
    r1 = run_scaffold(input_dir, out_dir, work_dir)
    steps.append({"step": "scaffold", "ok": r1.get("ok", True)})
    r2 = run_extract(input_dir, out_dir, work_dir)
    steps.append({"step": "extract", "ok": r2.get("ok", True), "text_count": r2.get("text_count")})

    plan_path = os.path.join(work_dir, "plan.json")
    evidence_path = os.path.join(work_dir, "evidence_map.json")
    svg_path = os.path.join(out_dir, "figure.svg")

    # 找源 SVG
    case_path, _, materials, _ = discover_inputs(input_dir)
    src_svg = None
    for m in materials:
        if not m.get("skipped") and m["sig"] == "svg":
            src_svg = m["path"]
            break
    if not src_svg:
        for m in materials:
            if not m.get("skipped") and m["sig"] in ("png", "jpeg", "gif"):
                src_svg = None
                break

    if os.path.exists(plan_path) and src_svg:
        r3 = run_apply(plan_path, src_svg, svg_path, work_dir)
        steps.append({"step": "apply", "ok": r3.get("ok"), "applied": r3.get("stats", {}).get("applied")})
    elif src_svg:
        # 无 plan：直接复制源 SVG，保证有可交付源文件
        _copy_or_minimal_svg(src_svg, svg_path)
        steps.append({"step": "apply", "ok": True, "note": "无 plan，原样复制源 SVG"})
    else:
        _copy_or_minimal_svg(None, svg_path)
        steps.append({"step": "apply", "ok": False, "note": "无 SVG/位图源，写最小 SVG"})

    r4 = run_export(svg_path, out_dir, work_dir)
    steps.append({"step": "export", "ok": True,
                  "png": r4["png"].get("status"), "pdf": r4["pdf"].get("status")})

    r5 = run_merge(os.path.join(out_dir, "result.json"), plan_path, evidence_path,
                   out_dir, work_dir)
    steps.append({"step": "merge", "ok": r5.get("ok"), "status": r5.get("status")})

    r6 = run_validate(os.path.join(out_dir, "result.json"), out_dir)
    steps.append({"step": "validate", "ok": r6.get("ok"), "errors": len(r6.get("errors", []))})
    return {"ok": True, "steps": steps, "validate": r6}
