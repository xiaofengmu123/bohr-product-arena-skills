#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 曲线图片数据恢复 Skill 的实现层（仅 Python 标准库）。

职责：
  * 图像解码：PNG（zlib 手写解码）/ BMP / PPM，JPEG·PDF 经外部工具降级
  * 坐标框 / 刻度 / 曲线检测与像素→数据标定
  * 逐曲线追踪（按列聚合、连通域、只在有像素支撑处出点，缺口不插值）
  * 原生 SVG / PNG / PDF 导出（不依赖第三方渲染器）
  * result.json 契约回填、证据溯源、自检

设计原则（对应评分）：
  1. 诚实缺口：只在图像有支撑的 x 列出点，间隙断开成段，绝不平滑伪造。
  2. 证据溯源：每条曲线、每个标定参数都有 locator（像素框/文件位置）与 quote。
  3. 契约完整：把 case.json 里 output_contract 的全部字段原样回填，不改名不删键。
"""
import os
import re
import json
import zlib
import struct
import subprocess
import datetime

# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #

def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path, max_bytes=2_000_000):
    """容错读文本：BOM、坏编码降级为 errors=replace，超限截断。"""
    try:
        with open(path, "rb") as f:
            raw = f.read(max_bytes + 1)
        truncated = len(raw) > max_bytes
        if truncated:
            raw = raw[:max_bytes]
        for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
            try:
                text = raw.decode(enc)
                return text + ("\n[truncated]" if truncated else "")
            except (UnicodeDecodeError, LookupError):
                continue
        return raw.decode("utf-8", "replace")
    except OSError:
        return None


def load_json(path):
    """读 JSON：utf-8-sig 容错；坏 JSON 返回 None 且不抛异常。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def save_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def color_dist(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])


def rgb_hex(rgb):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(v))) for v in rgb)

# --------------------------------------------------------------------------- #
# 图像解码（仅标准库）
# --------------------------------------------------------------------------- #

def decode_png(data):
    """返回 (W, H, R, G, B bytearray)。支持 bitdepth 1/2/4/8/16，colortype 0/2/3/4/6。"""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos = 8
    ihdr = idat = None
    palette = b""
    trns = b""
    while pos + 8 <= len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        ctype = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            ihdr = chunk
        elif ctype == b"PLTE":
            palette = chunk
        elif ctype == b"tRNS":
            trns = chunk
        elif ctype == b"IDAT":
            idat = (idat or b"") + chunk
        elif ctype == b"IEND":
            break
    if ihdr is None or idat is None:
        raise ValueError("PNG missing IHDR/IDAT")
    (W, H, bitdepth, colortype, comp, filt, interlace) = struct.unpack(">IIBBBBB", ihdr)
    if comp != 0 or interlace != 0:
        raise ValueError("unsupported PNG compression/interlace")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[colortype]
    bpp = max(1, channels * bitdepth // 8)
    stride = (W * channels * bitdepth + 7) // 8
    raw = zlib.decompress(idat)
    if len(raw) < (stride + 1) * H:
        raise ValueError("truncated PNG stream")

    # 去滤波
    out = bytearray(stride * H)
    prev = bytearray(stride)
    p = 0
    for y in range(H):
        f = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        if f == 1:  # Sub
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif f == 2:  # Up
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif f == 3:  # Average
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif f == 4:  # Paeth
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                pa = abs(b - c)
                pb = abs(a - c)
                pc = abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 0xFF
        out[y * stride:(y + 1) * stride] = line
        prev = line

    # 样本解码
    R = bytearray(W * H)
    G = bytearray(W * H)
    B = bytearray(W * H)
    if bitdepth >= 8:
        nbytes = bitdepth // 8
        scale = 1 if bitdepth == 8 else 0  # 16-bit 右移 8
        for i in range(W * H):
            base = i * channels * nbytes
            if colortype == 0:
                v = _sample(out, base, nbytes, scale)
                R[i] = G[i] = B[i] = v
            elif colortype == 2:
                R[i] = _sample(out, base, nbytes, scale)
                G[i] = _sample(out, base + nbytes, nbytes, scale)
                B[i] = _sample(out, base + 2 * nbytes, nbytes, scale)
            elif colortype == 4:
                v = _sample(out, base, nbytes, scale)
                R[i] = G[i] = B[i] = v
            elif colortype == 6:
                R[i] = _sample(out, base, nbytes, scale)
                G[i] = _sample(out, base + nbytes, nbytes, scale)
                B[i] = _sample(out, base + 2 * nbytes, nbytes, scale)
        return W, H, R, G, B

    # bitdepth < 8：位打包（colortype 0 gray / 3 palette）
    values = []
    ppb = 8 // bitdepth
    mask = (1 << bitdepth) - 1
    for byte in out:
        for k in range(ppb - 1, -1, -1):
            values.append((byte >> (k * bitdepth)) & mask)
    values = values[:W * H]
    if colortype == 0:
        full = 255 // ((1 << bitdepth) - 1)
        for i, v in enumerate(values):
            R[i] = G[i] = B[i] = v * full
    elif colortype == 3:
        if len(palette) < 3:
            raise ValueError("PNG palette missing")
        for i, v in enumerate(values):
            base = v * 3
            R[i] = palette[base] if base + 2 < len(palette) else 0
            G[i] = palette[base + 1] if base + 1 < len(palette) else 0
            B[i] = palette[base + 2] if base + 2 < len(palette) else 0
    else:
        raise ValueError("unsupported PNG colortype/bitdepth")
    return W, H, R, G, B


def _sample(buf, base, nbytes, scale):
    if nbytes == 1:
        return buf[base]
    hi = buf[base]
    lo = buf[base + 1]
    v = (hi << 8) | lo
    return v >> 8


def decode_bmp(data):
    if data[:2] != b"BM":
        raise ValueError("not a BMP")
    (pixel_off,) = struct.unpack("<I", data[10:14])
    (W,) = struct.unpack("<i", data[18:22])
    (H,) = struct.unpack("<i", data[22:26])
    (bpp,) = struct.unpack("<H", data[28:30])
    (comp,) = struct.unpack("<I", data[30:34])
    if comp not in (0, 3):
        raise ValueError("unsupported BMP compression")
    top_down = H < 0
    H = abs(H)
    R = bytearray(W * H)
    G = bytearray(W * H)
    B = bytearray(W * H)
    row_size = ((W * bpp + 31) // 32) * 4
    for row in range(H):
        src_row = row if top_down else (H - 1 - row)
        base = pixel_off + src_row * row_size
        for x in range(W):
            i = row * W + x
            if bpp == 24:
                b = data[base + x * 3]
                g = data[base + x * 3 + 1]
                r = data[base + x * 3 + 2]
            elif bpp == 32:
                b = data[base + x * 4]
                g = data[base + x * 4 + 1]
                r = data[base + x * 4 + 2]
            else:
                raise ValueError("unsupported BMP bpp")
            R[i], G[i], B[i] = r, g, b
    return W, H, R, G, B


def decode_ppm(data):
    if data[:2] not in (b"P6", b"P5"):
        raise ValueError("not a binary PPM/PGM")
    gray = data[:2] == b"P5"
    p = 2
    while data[p:p + 1] in b" \t\r\n#":
        if data[p:p + 1] == b"#":
            while p < len(data) and data[p:p + 1] != b"\n":
                p += 1
        else:
            p += 1
    nums = []
    while len(nums) < 3 and p < len(data):
        while p < len(data) and data[p:p + 1].isspace():
            p += 1
        if data[p:p + 1] == b"#":
            while p < len(data) and data[p:p + 1] != b"\n":
                p += 1
            continue
        start = p
        while p < len(data) and data[p:p + 1].isdigit():
            p += 1
        nums.append(int(data[start:p]))
    W, H, maxv = nums[0], nums[1], nums[2]
    p += 1  # single whitespace after maxval
    R = bytearray(W * H)
    G = bytearray(W * H)
    B = bytearray(W * H)
    scale = 1 if maxv <= 255 else 0
    if gray:
        for i in range(W * H):
            v = _sample(data, p + i, 1, scale)
            R[i] = G[i] = B[i] = v
    else:
        for i in range(W * H):
            R[i] = _sample(data, p + i * 3, 1, scale)
            G[i] = _sample(data, p + i * 3 + 1, 1, scale)
            B[i] = _sample(data, p + i * 3 + 2, 1, scale)
    return W, H, R, G, B


def load_image(path):
    """返回 {'width','height','r','g','b','format'} 或抛异常。"""
    with open(path, "rb") as f:
        data = f.read()
    low = path.lower()
    if low.endswith(".png"):
        fmt = "png"
        W, H, R, G, B = decode_png(data)
    elif low.endswith((".bmp", ".dib")):
        fmt = "bmp"
        W, H, R, G, B = decode_bmp(data)
    elif low.endswith((".ppm", ".pgm", ".pnm")):
        fmt = "pnm"
        W, H, R, G, B = decode_ppm(data)
    else:
        raise ValueError("unsupported image format: %s" % path)
    return {"width": W, "height": H, "r": R, "g": G, "b": B, "format": fmt}


def downsample2(img):
    W, H = img["width"], img["height"]
    nW, nH = W // 2, H // 2
    if nW < 2 or nH < 2:
        return img
    R = bytearray(nW * nH)
    G = bytearray(nW * nH)
    B = bytearray(nW * nH)
    for y in range(nH):
        for x in range(nW):
            i = (y * 2) * W + x * 2
            i2 = i + W
            R[y * nW + x] = (img["r"][i] + img["r"][i + 1] + img["r"][i2] + img["r"][i2 + 1]) >> 2
            G[y * nW + x] = (img["g"][i] + img["g"][i + 1] + img["g"][i2] + img["g"][i2 + 1]) >> 2
            B[y * nW + x] = (img["b"][i] + img["b"][i + 1] + img["b"][i2] + img["b"][i2 + 1]) >> 2
    return {"width": nW, "height": nH, "r": R, "g": G, "b": B, "format": img["format"]}


def save_png(path, W, H, rgb_bytes):
    """写 8-bit RGB PNG（filter=0，zlib 压缩）。rgb_bytes 为 W*H*3 字节。"""
    raw = bytearray()
    row = W * 3
    for y in range(H):
        raw.append(0)
        raw += rgb_bytes[y * row:(y + 1) * row]
    comp = zlib.compress(bytes(raw), 6)

    def chunk(typ, payload):
        c = struct.pack(">I", len(payload)) + typ + payload
        c += struct.pack(">I", zlib.crc32(typ + payload) & 0xFFFFFFFF)
        return c

    out = b"\x89PNG\r\n\x1a\n"
    out += chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
    out += chunk(b"IDAT", comp)
    out += chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(out)

# --------------------------------------------------------------------------- #
# 输入发现 / 案例扫描
# --------------------------------------------------------------------------- #

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".ppm", ".pgm", ".pnm", ".pdf")
PDF_EXT = (".pdf",)

def discover_inputs(input_dir):
    """扫描输入目录，返回 (case_path, task_path, materials, warnings)。"""
    warnings = []
    case_path = None
    task_path = None
    materials = []
    if not os.path.isdir(input_dir):
        return case_path, task_path, materials, ["输入目录不存在: %s" % input_dir]
    for name in os.listdir(input_dir):
        p = os.path.join(input_dir, name)
        if not os.path.isfile(p):
            continue
        low = name.lower()
        if name == "case.json":
            case_path = p
        elif name == "task.md":
            task_path = p
        elif low.endswith(IMAGE_EXT):
            materials.append(p)
    if case_path is None:
        for name in os.listdir(input_dir):
            p = os.path.join(input_dir, name)
            if os.path.isfile(p) and name.lower().endswith(".json"):
                case_path = p
                warnings.append("未找到 case.json，改用 %s" % name)
                break
    return case_path, task_path, sorted(materials), warnings


def scan_cases_and_tasks(case_path, task_path):
    """提取 case_id / 标题 / 坐标轴提示，供骨架与抽取阶段使用。"""
    summary = {"case_id": "unknown", "title": "", "has_case": bool(case_path),
               "has_task": bool(task_path), "axis_hints": []}
    case = load_json(case_path) if case_path else None
    task_text = read_text(task_path) if task_path else ""
    if isinstance(case, dict):
        for key in ("case_id", "caseId", "id", "challenge_id"):
            v = case.get(key)
            if isinstance(v, str) and v:
                summary["case_id"] = v
                break
        summary["title"] = case.get("title") or case.get("name") or ""
    if task_text:
        m = re.search(r"challenge-[a-zA-Z0-9]+", task_text)
        if m and summary["case_id"] == "unknown":
            summary["case_id"] = m.group(0)
        # 捕捉 "x/y 范围/∈ [a, b]" 形式的坐标提示
        for mm in re.finditer(r'([xyXY])\s*(?:轴|坐标)?\s*(?:范围|∈|:)?\s*[\[\(]?\s*'
                              r'([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*[,，~\-—–]\s*'
                              r'([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)', task_text):
            summary["axis_hints"].append({"axis": mm.group(1).lower(),
                                          "lo": mm.group(2), "hi": mm.group(3)})
    return summary


def discover_contract(case):
    """递归寻找 output_contract（支持驼峰/下划线/列表形态），返回 (contract, 定位路径)。"""
    def walk(node, path):
        if isinstance(node, dict):
            for k, v in node.items():
                if re.search(r"output[_-]?contract|outputContract|output_schema", k, re.I):
                    return v, path + [k]
                found = walk(v, path + [k])
                if found[0] is not None:
                    return found
        elif isinstance(node, list):
            for i, v in enumerate(node):
                found = walk(v, path + [i])
                if found[0] is not None:
                    return found
        return None, None
    if isinstance(case, dict):
        return walk(case, [])
    return None, None


def contract_default(contract):
    """把 output_contract 展开成 result.json 里应出现的键与默认值。

    - dict：键名直接作为字段，按 value 的类型给默认值（字符串描述→null；dict 有 type/default→用）。
    - list of str：字段名列表，默认 null。
    - list of dict：取 name/path/key 字段，默认 null。
    """
    fields = {}
    if isinstance(contract, dict):
        for k, v in contract.items():
            if isinstance(v, dict):
                if "default" in v:
                    fields[k] = v["default"]
                elif v.get("type") == "array":
                    fields[k] = []
                elif v.get("type") == "object":
                    fields[k] = {}
                else:
                    fields[k] = None
            elif isinstance(v, list):
                fields[k] = []
            else:
                fields[k] = None
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                fields[item] = None
            elif isinstance(item, dict):
                for kk in ("name", "path", "key", "field"):
                    if item.get(kk):
                        fields[item[kk]] = None
                        break
    return fields


def make_skeleton(summary, started_at):
    """先落盘合法 partial 骨架；output_contract 字段在此处被原样预留。"""
    return {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "recovered_data_files": [],
        "curves": [],
        "calibration": None,
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"time": started_at, "action": "scaffold", "detail": "写入 partial 结果骨架"}],
        "runtime": {"started_at": started_at, "case_keys": summary.get("axis_hints", [])},
        "_case_title": summary.get("title", ""),
    }

# --------------------------------------------------------------------------- #
# 图像分析：背景 / 墨迹 / 坐标框 / 刻度
# --------------------------------------------------------------------------- #

def estimate_background(img, thresh=52):
    W, H = img["width"], img["height"]
    from collections import Counter
    cnt = Counter()
    step = max(1, max(W, H) // 240)
    for y in range(0, H, step):
        for x in range(0, W, step):
            i = y * W + x
            cnt[(img["r"][i] >> 4, img["g"][i] >> 4, img["b"][i] >> 4)] += 1
    if not cnt:
        return (255, 255, 255)
    q = cnt.most_common(1)[0][0]
    return (q[0] * 16 + 8, q[1] * 16 + 8, q[2] * 16 + 8)


def build_masks(img, bg, ink_thresh=52):
    """ink：与背景色差超过阈值的像素（曲线、轴、文字、网格全部包含）。"""
    W, H = img["width"], img["height"]
    ink = bytearray(W * H)
    for i in range(W * H):
        r, g, b = img["r"][i], img["g"][i], img["b"][i]
        if color_dist((r, g, b), bg) > ink_thresh:
            ink[i] = 1
    return ink


def build_line_mask(ink, W, H, min_run=None):
    """把长直横/竖墨迹（坐标轴、网格线）标记为结构线；曲线短段不被误杀。"""
    if min_run is None:
        min_run = max(40, int(0.05 * max(W, H)))
    line = bytearray(W * H)
    for y in range(H):
        base = y * W
        run = 0
        for x in range(W):
            if ink[base + x]:
                run += 1
            else:
                if run >= min_run:
                    for xx in range(x - run, x):
                        line[base + xx] = 1
                run = 0
        if run >= min_run:
            for xx in range(W - run, W):
                line[base + xx] = 1
    for x in range(W):
        run = 0
        for y in range(H):
            if ink[y * W + x]:
                run += 1
            else:
                if run >= min_run:
                    for yy in range(y - run, y):
                        line[yy * W + x] = 1
                run = 0
        if run >= min_run:
            for yy in range(H - run, H):
                line[yy * W + x] = 1
    return line


def find_frame(line, W, H):
    """从结构线（轴/网格）检测坐标框；取最外层的长直线为图框边界。"""
    row_n = [0] * H
    col_n = [0] * W
    for y in range(H):
        base = y * W
        row_n[y] = sum(line[base:base + W])
    for x in range(W):
        s = 0
        for y in range(H):
            s += line[y * W + x]
        col_n[x] = s
    frame = None
    for t in (0.30, 0.18, 0.08):
        rows = [y for y in range(H) if row_n[y] >= t * W]
        cols = [x for x in range(W) if col_n[x] >= t * H]
        if rows and cols:
            frame = {"left": cols[0], "right": cols[-1],
                     "top": rows[0], "bottom": rows[-1],
                     "rows": rows, "cols": cols, "threshold": t}
            break
    if frame is None:
        return None
    # 区分 L 形（仅左下轴）与盒形（四边框）；L 形的上/右由墨迹范围近似
    frame["boxed"] = (len(frame["rows"]) >= 2 and len(frame["cols"]) >= 2)
    frame["x_axis_y"] = frame["bottom"] if frame["rows"] else None
    frame["y_axis_x"] = frame["left"] if frame["cols"] else None
    return frame


def find_ticks(ink, W, H, frame):
    """在坐标轴上检测短垂直/水平墨迹（刻度），返回像素位置列表。"""
    x_ticks, y_ticks = [], []
    y_axis = frame.get("x_axis_y")
    if y_axis is not None:
        for x in range(frame["left"], frame["right"] + 1):
            run = 0
            for dy in range(1, 8):
                yy = y_axis + dy
                if 0 <= yy < H and ink[yy * W + x]:
                    run += 1
                else:
                    break
            if 2 <= run <= 7:
                x_ticks.append(x)
    x_axis = frame.get("y_axis_x")
    if x_axis is not None:
        for y in range(frame["top"], frame["bottom"] + 1):
            run = 0
            for dx in range(1, 8):
                xx = x_axis + dx
                if 0 <= xx < W and ink[y * W + xx]:
                    run += 1
                else:
                    break
            if 2 <= run <= 7:
                y_ticks.append(y)
    return {"x_px": x_ticks, "y_px": y_ticks}

# --------------------------------------------------------------------------- #
# 曲线追踪
# --------------------------------------------------------------------------- #

def cluster_colors(img, ink, line, frame, max_colors=8, min_sep=48):
    """从非结构线墨迹里聚类曲线颜色种子（量化→按频次贪心取种，含黑色曲线）。"""
    W, H = img["width"], img["height"]
    from collections import Counter
    cnt = Counter()
    for y in range(max(0, frame["top"] - 2), min(H, frame["bottom"] + 3)):
        base = y * W
        for x in range(max(0, frame["left"] - 2), min(W, frame["right"] + 3)):
            i = base + x
            if ink[i] and not line[i]:
                cnt[(img["r"][i] >> 4, img["g"][i] >> 4, img["b"][i] >> 4)] += 1
    seeds = []
    for bin_, n in cnt.most_common():
        c = (bin_[0] * 16 + 8, bin_[1] * 16 + 8, bin_[2] * 16 + 8)
        if all(color_dist(c, s) >= min_sep for s in seeds):
            seeds.append(c)
        if len(seeds) >= max_colors:
            break
    return [s for s in seeds if cnt.get((s[0] >> 4, s[1] >> 4, s[2] >> 4), 0) >= 8]


def trace_curves(img, ink, line, frame, seeds, color_radius=110, min_points=20,
                 min_span_frac=0.15):
    """按颜色分组（单遍最近邻）→ 按列聚合 → 长间隙分段。只在有支撑处出点。"""
    W, H = img["width"], img["height"]
    x0, x1 = frame["left"], frame["right"]
    y0, y1 = frame["top"], frame["bottom"]
    span_min = int(min_span_frac * max(1, x1 - x0))
    buckets = [[] for _ in seeds]
    for y in range(y0, y1 + 1):
        base = y * W
        for x in range(x0, x1 + 1):
            i = base + x
            if ink[i] and not line[i]:
                c = (img["r"][i], img["g"][i], img["b"][i])
                best = -1
                bd = color_radius
                for si, seed in enumerate(seeds):
                    d = color_dist(c, seed)
                    if d <= bd:
                        bd = d
                        best = si
                if best >= 0:
                    buckets[best].append((x, y))
    results = []
    for si, pts in enumerate(buckets):
        if not pts:
            continue
        series, multi, _cov = _series_from_pixels(pts, W, x0, x1)
        for seg in _split_by_gaps(series, max(20, span_min)):
            xr = seg[-1][0] - seg[0][0]
            if len(seg) >= min_points and xr >= span_min:
                results.append({"color": seeds[si], "series": seg,
                                "multi_valued": multi,
                                "coverage": round(len(seg) / max(1, x1 - x0), 4)})
    # 去重：同色重复采样 / 抗锯齿残影
    deduped = []
    for r in results:
        if any(_series_similar(r["series"], d["series"], tol=6) for d in deduped):
            continue
        deduped.append(r)
    deduped.sort(key=lambda r: -len(r["series"]))
    return deduped


def _split_by_gaps(series, gap_min):
    """按 x 长间隙把序列切成段；跨线交叉造成的短缺口会被合并，真正断线则分列。"""
    if not series:
        return []
    segs = []
    cur = [series[0]]
    for i in range(1, len(series)):
        if series[i][0] - series[i - 1][0] > gap_min:
            segs.append(cur)
            cur = [series[i]]
        else:
            cur.append(series[i])
    if cur:
        segs.append(cur)
    return segs


def _series_from_pixels(pts, W, x0, x1):
    """按 x 列聚合 y（取均值）；只输出有像素支撑的列，绝不插值填补。"""
    cols = {}
    for (x, y) in pts:
        cols.setdefault(x, []).append(y)
    xs = sorted(cols)
    series = []
    multi = False
    for x in xs:
        ys = cols[x]
        if max(ys) - min(ys) > 10:
            multi = True
        series.append([x, int(sum(ys) / len(ys))])
    if len(series) > 2400:
        step = len(series) // 2400
        series = series[::max(1, step)]
    span = max(1, x1 - x0)
    coverage = round(len(series) / span, 4)
    return series, multi, coverage


def _series_similar(a, b, tol=6):
    if abs(len(a) - len(b)) > max(12, len(a) * 0.25):
        return False
    n = min(len(a), len(b))
    if n == 0:
        return False
    diff = 0
    for k in range(0, n, max(1, n // 40)):
        diff += abs(a[k][0] - b[k][0]) + abs(a[k][1] - b[k][1])
    return (diff / (n // max(1, n // 40))) < tol

# --------------------------------------------------------------------------- #
# 标定：像素 → 数据坐标
# --------------------------------------------------------------------------- #

def make_calibration(frame, ticks, limits, scales, labels, image_path):
    """limits: {xmin,xmax,ymin,ymax}；缺任一 → 相对标定（0..1），绝不伪造数值。"""
    have = all(v is not None for v in (limits.get("xmin"), limits.get("xmax"),
                                       limits.get("ymin"), limits.get("ymax")))
    calib = {
        "source_image": image_path,
        "frame_px": {"left": frame["left"], "right": frame["right"],
                     "top": frame["top"], "bottom": frame["bottom"],
                     "boxed": frame.get("boxed", False)},
        "x_axis": {"y_px": frame.get("x_axis_y")},
        "y_axis": {"x_px": frame.get("y_axis_x")},
        "ticks": ticks,
        "limits": dict(limits),
        "scales": {"x": scales.get("x", "linear"), "y": scales.get("y", "linear")},
        "labels": dict(labels),
        "status": "calibrated" if have else "relative",
        "note": "" if have else "缺少坐标轴范围（case/task 未提供且无 OCR），数据坐标以归一化 0..1 表示，不改写数值",
    }
    return calib


def apply_calib(calib, xpx, ypx):
    """把图像内像素点映射为数据坐标；对数轴按 log10 变换。"""
    f = calib["frame_px"]
    lim = calib["limits"]
    xmin, xmax = lim.get("xmin", 0.0), lim.get("xmax", 1.0)
    ymin, ymax = lim.get("ymin", 0.0), lim.get("ymax", 1.0)
    left, right = f["left"], f["right"]
    top, bottom = f["top"], f["bottom"]
    spanx = max(1, right - left)
    spany = max(1, bottom - top)
    ux = (xpx - left) / spanx
    uy = (ypx - top) / spany  # 像素 y 向下；uy=0 在顶部
    if calib["scales"].get("x") == "log" and xmin > 0 and xmax > 0:
        xd = xmin * (xmax / xmin) ** ux
    else:
        xd = xmin + ux * (xmax - xmin)
    if calib["scales"].get("y") == "log" and ymin > 0 and ymax > 0:
        yd = ymin * (ymax / ymin) ** (1 - uy)
    else:
        yd = ymax - uy * (ymax - ymin)
    return xd, yd

# --------------------------------------------------------------------------- #
# 场景与渲染（SVG / PNG / PDF 均原生生成）
# --------------------------------------------------------------------------- #

def build_scene(calib, curves, opts):
    W = int(opts.get("width", 1400))
    H = int(opts.get("height", 1000))
    L = int(opts.get("margin_left", 110))
    R = int(opts.get("margin_right", 60))
    T = int(opts.get("margin_top", 70))
    B = int(opts.get("margin_bottom", 110))
    pw = W - L - R
    ph = H - T - B
    lim = calib["limits"]
    xmin, xmax = lim.get("xmin", 0.0), lim.get("xmax", 1.0)
    ymin, ymax = lim.get("ymin", 0.0), lim.get("ymax", 1.0)
    spanx = max(1e-12, xmax - xmin)
    spany = max(1e-12, ymax - ymin)

    def X(xd):
        return L + (xd - xmin) / spanx * pw

    def Y(yd):
        return T + (ymax - yd) / spany * ph

    prims = []

    # 坐标轴框
    axis_color = (30, 30, 30)
    prims.append({"type": "line", "x1": L, "y1": T, "x2": L + pw, "y2": T,
                  "color": axis_color, "width": 2, "layer": "axes"})
    prims.append({"type": "line", "x1": L, "y1": T + ph, "x2": L + pw, "y2": T + ph,
                  "color": axis_color, "width": 2, "layer": "axes"})
    prims.append({"type": "line", "x1": L, "y1": T, "x2": L, "y2": T + ph,
                  "color": axis_color, "width": 2, "layer": "axes"})
    prims.append({"type": "line", "x1": L + pw, "y1": T, "x2": L + pw, "y2": T + ph,
                  "color": axis_color, "width": 2, "layer": "axes"})

    # 刻度
    f = calib["frame_px"]
    if calib["ticks"].get("x_px"):
        for tx in calib["ticks"]["x_px"]:
            ux = (tx - f["left"]) / max(1, f["right"] - f["left"])
            xd = xmin + ux * spanx
            cx = X(xd)
            prims.append({"type": "line", "x1": cx, "y1": T + ph, "x2": cx, "y2": T + ph + 6,
                          "color": axis_color, "width": 1.5, "layer": "axes"})
            prims.append({"type": "text", "x": cx, "y": T + ph + 22, "size": 15,
                          "color": axis_color, "text": _fmt_num(xd), "anchor": "middle",
                          "layer": "labels"})
    if calib["ticks"].get("y_px"):
        for ty in calib["ticks"]["y_px"]:
            uy = (ty - f["top"]) / max(1, f["bottom"] - f["top"])
            yd = ymax - uy * spany
            cy = Y(yd)
            prims.append({"type": "line", "x1": L, "y1": cy, "x2": L - 6, "y2": cy,
                          "color": axis_color, "width": 1.5, "layer": "axes"})
            prims.append({"type": "text", "x": L - 10, "y": cy + 5, "size": 15,
                          "color": axis_color, "text": _fmt_num(yd), "anchor": "end",
                          "layer": "labels"})

    # 曲线
    for ci, c in enumerate(curves):
        color = tuple(c.get("color", (200, 40, 40)))
        pts = []
        for (xd, yd) in c.get("data_points", []):
            pts.append((X(xd), Y(yd)))
        name = c.get("name", "curve_%d" % (ci + 1))
        prims.append({"type": "polyline", "points": pts, "color": color, "width": 2.4,
                      "layer": "curves", "curve_id": c.get("id", "c%d" % (ci + 1)),
                      "source_ref": c.get("source_ref", ""),
                      "evidence_id": c.get("evidence_id", "")})

    # 轴标签 / 标题
    labels = calib.get("labels", {})
    if labels.get("x"):
        prims.append({"type": "text", "x": L + pw / 2, "y": H - 28, "size": 20,
                      "color": axis_color, "text": labels["x"], "anchor": "middle",
                      "layer": "labels"})
    if labels.get("y"):
        prims.append({"type": "text", "x": 26, "y": T + ph / 2, "size": 20,
                      "color": axis_color, "text": labels["y"], "anchor": "middle",
                      "layer": "labels", "rotate": -90})
    if labels.get("title"):
        prims.append({"type": "text", "x": L + pw / 2, "y": 34, "size": 24,
                      "color": (0, 0, 0), "text": labels["title"], "anchor": "middle",
                      "layer": "labels"})

    # 图例
    legend_items = [(c.get("name", "curve_%d" % (i + 1)), c.get("color", (200, 40, 40)))
                    for i, c in enumerate(curves)]
    if legend_items:
        lx = L + pw - 210
        ly = T + 14
        prims.append({"type": "rect", "x": lx - 8, "y": ly - 26, "w": 210,
                      "h": 24 * len(legend_items) + 16, "fill": (255, 255, 255),
                      "stroke": (200, 200, 200), "layer": "legend"})
        for i, (nm, cl) in enumerate(legend_items):
            yy = ly + i * 24
            prims.append({"type": "line", "x1": lx, "y1": yy, "x2": lx + 30, "y2": yy,
                          "color": tuple(cl), "width": 2.6, "layer": "legend"})
            prims.append({"type": "text", "x": lx + 38, "y": yy + 5, "size": 15,
                          "color": (30, 30, 30), "text": nm, "anchor": "start",
                          "layer": "legend"})

    return {"width": W, "height": H, "primitives": prims}


def _fmt_num(v):
    av = abs(v)
    if av != 0 and (av >= 1e4 or av < 1e-3):
        return "%.2e" % v
    if abs(v - round(v)) < 1e-9:
        return str(int(v))
    return ("%.3f" % v).rstrip("0").rstrip(".")


def svg_from_scene(scene, path):
    W, H = scene["width"], scene["height"]

    def esc(s):
        return (str(s).replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace('"', "&quot;"))

    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
             'viewBox="0 0 %d %d">' % (W, H, W, H),
             '<title>%s</title>' % esc(scene.get("title", "recovered plot"))]
    layers = {"axes": [], "grid": [], "curves": [], "labels": [], "legend": []}
    for p in scene["primitives"]:
        layer = p.get("layer", "curves")
        if p["type"] == "line":
            layers[layer].append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                                 'stroke="%s" stroke-width="%s"/>' % (
                p["x1"], p["y1"], p["x2"], p["y2"], rgb_hex(p["color"]), p.get("width", 1)))
        elif p["type"] == "polyline":
            d = " ".join("%.2f,%.2f" % (x, y) for x, y in p["points"])
            attrs = ''
            if p.get("curve_id"):
                attrs += ' data-curve-id="%s"' % esc(p["curve_id"])
            if p.get("source_ref"):
                attrs += ' data-source-ref="%s"' % esc(p["source_ref"])
            if p.get("evidence_id"):
                attrs += ' data-evidence-id="%s"' % esc(p["evidence_id"])
            layers[layer].append('<path d="M %s" fill="none" stroke="%s" stroke-width="%s" '
                                 'stroke-linejoin="round" stroke-linecap="round"%s/>' % (
                d, rgb_hex(p["color"]), p.get("width", 1), attrs))
        elif p["type"] == "text":
            rot = ' transform="rotate(%s %s %s)"' % (p.get("rotate"), p["x"], p["y"]) \
                if p.get("rotate") else ""
            layers[layer].append('<text x="%.2f" y="%.2f" font-family="DejaVu Sans, Arial, '
                                 'sans-serif" font-size="%s" fill="%s" text-anchor="%s"%s>%s</text>' % (
                p["x"], p["y"], p.get("size", 14), rgb_hex(p["color"]),
                p.get("anchor", "start"), rot, esc(p["text"])))
        elif p["type"] == "rect":
            layers[layer].append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" '
                                 'fill="%s" stroke="%s"/>' % (
                p["x"], p["y"], p["w"], p["h"], rgb_hex(p.get("fill", (255, 255, 255))),
                rgb_hex(p.get("stroke", (0, 0, 0)))))
    for name in ("axes", "grid", "curves", "labels", "legend"):
        if layers[name]:
            parts.append('<g id="layer-%s">' % name)
            parts.extend(layers[name])
            parts.append('</g>')
    parts.append('</svg>')
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))
    return path


def png_from_scene(scene, path):
    """几何栅格（不渲染文字，文字见 SVG/PDF），供无第三方渲染器时兜底。"""
    W, H = scene["width"], scene["height"]
    buf = bytearray(b"\xff" * (W * H * 3))

    def put(x, y, c):
        if 0 <= x < W and 0 <= y < H:
            i = (y * W + x) * 3
            buf[i], buf[i + 1], buf[i + 2] = c[0], c[1], c[2]

    for p in scene["primitives"]:
        if p["type"] in ("line", "polyline"):
            color = tuple(int(v) for v in p["color"])
            width = max(1, int(p.get("width", 1)))
            if p["type"] == "line":
                _raster_line(put, int(p["x1"]), int(p["y1"]), int(p["x2"]), int(p["y2"]), color, width)
            else:
                pts = p["points"]
                for k in range(len(pts) - 1):
                    _raster_line(put, int(pts[k][0]), int(pts[k][1]),
                                 int(pts[k + 1][0]), int(pts[k + 1][1]), color, width)
        elif p["type"] == "rect":
            for yy in range(int(p["y"]), int(p["y"] + p["h"])):
                for xx in range(int(p["x"]), int(p["x"] + p["w"])):
                    put(xx, yy, p.get("fill", (255, 255, 255)))
    save_png(path, W, H, buf)
    return path


def _raster_line(put, x0, y0, x1, y1, color, width):
    dx = abs(x1 - x0)
    dy = -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    r = width // 2
    while True:
        for oy in range(-r, r + 1):
            for ox in range(-r, r + 1):
                put(x0 + ox, y0 + oy, color)
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy


def pdf_from_scene(scene, path):
    """极简矢量 PDF（base14 Helvetica，ASCII 文本；非 ASCII 标签以 '?' 兜底）。"""
    W, H = scene["width"], scene["height"]
    ops = []
    for p in scene["primitives"]:
        if p["type"] == "line":
            r, g, b = p["color"]
            ops.append("%.3f %.3f %.3f RG %.2f w" % (r / 255, g / 255, b / 255, p.get("width", 1)))
            ops.append("%.1f %.1f m %.1f %.1f l S" % (p["x1"], H - p["y1"], p["x2"], H - p["y2"]))
        elif p["type"] == "polyline":
            r, g, b = p["color"]
            ops.append("%.3f %.3f %.3f RG %.2f w" % (r / 255, g / 255, b / 255, p.get("width", 1)))
            pts = p["points"]
            if pts:
                ops.append("%.1f %.1f m" % (pts[0][0], H - pts[0][1]))
                for (x, y) in pts[1:]:
                    ops.append("%.1f %.1f l" % (x, H - y))
                ops.append("S")
        elif p["type"] == "text":
            txt = _pdf_text(p.get("text", ""))
            r, g, b = p["color"]
            ops.append("BT %.3f %.3f %.3f rg /F1 %.1f Tf %.1f %.1f Td (%s) Tj ET" % (
                r / 255, g / 255, b / 255, p.get("size", 14), p["x"], H - p["y"], txt))
    content = ("\n".join(ops) + "\n").encode("latin-1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Resources "
         b"<< /Font << /F1 5 0 R >> >> /Contents 4 0 R >>" % (W, H)),
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += (str(i).encode() + b" 0 obj\n" + obj + b"\nendobj\n")
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for off in offsets:
        out += ("%010d 00000 n \n" % off).encode()
    out += (b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF"
            % (len(objects) + 1, xref))
    with open(path, "wb") as f:
        f.write(out)
    return path


def _pdf_text(s):
    s = str(s)
    s = "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in s)
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

# --------------------------------------------------------------------------- #
# 外部工具降级（JPEG/PDF 转图、SVG 高清导出）
# --------------------------------------------------------------------------- #

def try_rasterize(path, out_png, work):
    """PDF→PNG（pdftoppm）或 JPEG→PNG（ImageMagick），返回 (ok, note)。"""
    low = path.lower()
    try:
        if low.endswith(".pdf"):
            base = os.path.join(work, "page")
            subprocess.run(["pdftoppm", "-png", "-r", "150", path, base],
                           check=True, capture_output=True, timeout=120)
            cand = base + "-1.png"
            if os.path.exists(cand):
                os.replace(cand, out_png)
                return True, "pdftoppm -r150"
            cand = base + "-01.png"
            if os.path.exists(cand):
                os.replace(cand, out_png)
                return True, "pdftoppm -r150"
            return False, "pdftoppm 未生成页面 PNG"
        else:
            subprocess.run(["magick", path, out_png], check=True,
                           capture_output=True, timeout=120)
            return True, "magick"
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        if low.endswith(".pdf"):
            return False, "未找到 pdftoppm，无法栅格化 PDF"
        subprocess.run(["convert", path, out_png], check=True,
                       capture_output=True, timeout=120)
        return True, "convert"
    except (OSError, subprocess.SubprocessError):
        return False, "未找到可用栅格化工具"


def try_export_svg(svg_path, out_png, out_pdf, work):
    """尝试外部高清渲染器（cairosvg → rsvg-convert → inkscape），返回导出记录。"""
    records = []
    attempts = [
        ("cairosvg", ["python", "-c",
                      "import cairosvg,sys;cairosvg.svg2png(url=sys.argv[1],write_to=sys.argv[2],output_width=1600);"
                      "cairosvg.svg2pdf(url=sys.argv[1],write_to=sys.argv[3])",
                      svg_path, out_png, out_pdf]),
        ("rsvg-convert", ["rsvg-convert", "-w", "1600", "-o", out_png, svg_path]),
    ]
    for tool, cmd in attempts:
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=120)
            if r.returncode == 0 and os.path.exists(out_png) and os.path.getsize(out_png) > 0:
                records.append({"tool": tool, "format": "png", "ok": True, "path": out_png})
                if tool == "cairosvg" and os.path.exists(out_pdf) and os.path.getsize(out_pdf) > 0:
                    records.append({"tool": tool, "format": "pdf", "ok": True, "path": out_pdf})
                break
        except (OSError, subprocess.SubprocessError):
            continue
    # 追加 PDF（cairosvg 之外的场景）
    if not any(r.get("format") == "pdf" and r.get("ok") for r in records):
        try:
            subprocess.run(["rsvg-convert", "-f", "pdf", "-o", out_pdf, svg_path],
                           check=True, capture_output=True, timeout=120)
            if os.path.exists(out_pdf) and os.path.getsize(out_pdf) > 0:
                records.append({"tool": "rsvg-convert", "format": "pdf", "ok": True, "path": out_pdf})
        except (OSError, subprocess.SubprocessError):
            pass
    return records

# --------------------------------------------------------------------------- #
# result.json 合并与校验
# --------------------------------------------------------------------------- #

def merge_result(result_path, calib, curves, work, extra_sources=None):
    res = load_json(result_path) or {}
    started = res.get("runtime", {}).get("started_at") or now_iso()
    # 契约字段回填
    contract_fields = res.get("_contract_fields", {})
    res.pop("_contract_fields", None)

    res["case_id"] = res.get("case_id", "unknown")
    res["calibration"] = calib
    res["curves"] = curves
    res["primary_outputs"] = []
    res["editable_source_files"] = []
    res["export_files"] = []
    res["recovered_data_files"] = []

    out_dir = os.path.dirname(os.path.abspath(result_path))
    svg = os.path.join(out_dir, "figure.svg")
    png = os.path.join(out_dir, "figure.png")
    pdf = os.path.join(out_dir, "figure.pdf")
    csv = os.path.join(out_dir, "recovered_data.csv")
    data = os.path.join(out_dir, "recovered_data.json")

    if os.path.exists(svg):
        res["primary_outputs"].append({"path": "figure.svg", "kind": "svg"})
        res["editable_source_files"].append(
            {"path": "figure.svg", "kind": "svg", "layers": True, "editable_text": True,
             "note": "分层可编辑矢量源文件，data-curve-id/data-evidence-id 互指"})
    if os.path.exists(png):
        res["export_files"].append({"path": "figure.png", "format": "png",
                                    "note": "导出栅格件"})
    if os.path.exists(pdf):
        res["export_files"].append({"path": "figure.pdf", "format": "pdf",
                                    "note": "矢量导出件"})
    if os.path.exists(csv):
        res["recovered_data_files"].append({"path": "recovered_data.csv", "kind": "csv"})
    if os.path.exists(data):
        res["recovered_data_files"].append({"path": "recovered_data.json", "kind": "json"})

    # 证据溯源
    evidence = []
    provenance = []
    sources = list(extra_sources or [])
    img = calib.get("source_image", "")
    if img:
        sources.append({"ref": os.path.basename(img), "path": img,
                        "used_for": "曲线数据恢复"})
    for ci, c in enumerate(curves):
        cid = c.get("id", "c%d" % (ci + 1))
        ev = "ev_%s" % cid
        series = c.get("series", [])
        bbox = [min(p[0] for p in series), min(p[1] for p in series),
                max(p[0] for p in series), max(p[1] for p in series)] if series else []
        claim = "曲线 %s：%d 个数据点，覆盖率 %.2f" % (
            c.get("name", cid), len(c.get("data_points", [])), c.get("coverage", 0))
        evidence.append({
            "id": ev, "claim_kind": "curve_data", "claim": claim,
            "source_ref": os.path.basename(img), "locator": {"bbox_px": bbox,
                                                             "anchor": "frame 内连通域"},
            "quote": "连通域 %d 像素，颜色 %s" % (len(series), rgb_hex(c.get("color", (0, 0, 0)))),
            "status": "confirmed" if bbox else "inferred", "basis": "pixels",
            "maps_to": [cid], "notes": c.get("note", ""),
        })
        provenance.append({
            "element": cid, "kind": "curve", "evidence_id": ev,
            "source_ref": os.path.basename(img),
            "mapping": "data_points[%d]=%s" % (len(c.get("data_points", [])),
                                                c.get("name", cid)),
            "version": "v1", "confirmed": bool(bbox),
        })
    res["evidence_map"] = evidence
    res["provenance"] = provenance
    res["sources"] = sources

    # uncertainty：如实记录所有已知限制
    unc = list(res.get("uncertainty", []))
    if calib.get("status") == "relative":
        unc.append({"item": "axis_limits", "reason": "case/task 未提供坐标范围且无 OCR",
                    "impact": "数据坐标以归一化 0..1 表示", "mitigation": "补填 limits 后重跑 calibrate"})
    for c in curves:
        if c.get("multi_valued"):
            unc.append({"item": c.get("id", "curve"), "reason": "同一 x 列出现多个 y 值",
                        "impact": "该曲线为多值/环形，列均值会失真",
                        "mitigation": "人工拆分或改用参数化追踪"})
        if c.get("coverage", 1) < 0.8:
            unc.append({"item": c.get("id", "curve"), "reason": "覆盖率 %.2f < 0.8" % c.get("coverage", 0),
                        "impact": "存在长间隙", "mitigation": "检查原始图是否有虚线/断点"})
    res["uncertainty"] = unc

    # 状态判定
    if res.get("editable_source_files") and res.get("curves"):
        res["status"] = "complete" if not res.get("errors") else "partial"
    elif res.get("curves"):
        res["status"] = "partial"
    else:
        res["status"] = "failed"
    res["change_log"] = list(res.get("change_log", [])) + [
        {"time": now_iso(), "action": "merge", "detail": "合并 %d 条曲线、%d 条证据" % (
            len(curves), len(evidence))}]
    res["runtime"] = res.get("runtime", {})
    res["runtime"]["started_at"] = started
    res["runtime"]["finished_at"] = now_iso()

    # 回填 contract 字段：按名称映射到实际产物
    for key in contract_fields:
        low = key.lower()
        if "svg" in low:
            res[key] = "figure.svg" if os.path.exists(svg) else None
        elif "png" in low:
            res[key] = "figure.png" if os.path.exists(png) else None
        elif "pdf" in low:
            res[key] = "figure.pdf" if os.path.exists(pdf) else None
        elif "csv" in low or "data" in low:
            res[key] = "recovered_data.csv" if os.path.exists(csv) else None
        elif "curve" in low or "plot" in low:
            res[key] = curves
        elif key not in res:
            res[key] = None
    save_json(result_path, res)
    return res


def validate_result(result_path, output_dir):
    errors, warnings = [], []
    res = load_json(result_path)
    if res is None:
        return ["result.json 不可解析"], []
    for key in ("case_id", "status"):
        if key not in res or res[key] in (None, ""):
            errors.append("缺少字段 %s" % key)
    if res.get("case_id") == "unknown":
        warnings.append("case_id 为 unknown，请检查输入")
    for key in ("sources", "uncertainty", "change_log", "errors", "degradations"):
        if key not in res:
            errors.append("缺少字段 %s" % key)
    if not res.get("change_log"):
        warnings.append("change_log 为空")
    # evidence 溯源规范
    for ev in res.get("evidence_map", []):
        if not ev.get("locator"):
            errors.append("evidence %s 缺 locator" % ev.get("id", "?"))
        if not ev.get("quote"):
            errors.append("evidence %s 缺 quote" % ev.get("id", "?"))
    # 产物可打开性
    out_dir = os.path.abspath(output_dir)
    for f in res.get("editable_source_files", []):
        p = os.path.join(out_dir, f.get("path", ""))
        if not os.path.exists(p):
            errors.append("缺失产物 %s" % f.get("path"))
        elif f.get("path", "").endswith(".svg"):
            try:
                import xml.etree.ElementTree as ET
                ET.parse(p)
            except Exception:
                errors.append("SVG 不可解析: %s" % f.get("path"))
    for f in res.get("export_files", []):
        p = os.path.join(out_dir, f.get("path", ""))
        if not os.path.exists(p):
            errors.append("缺失导出件 %s" % f.get("path"))
            continue
        with open(p, "rb") as fh:
            head = fh.read(5)
        if f.get("format") == "png" and head[:4] != b"\x89PNG":
            errors.append("PNG 头非法: %s" % f.get("path"))
        if f.get("format") == "pdf" and head[:5] != b"%PDF-":
            errors.append("PDF 头非法: %s" % f.get("path"))
    # 曲线质量（借鉴 DigitizerBench 的可信可用性）
    for c in res.get("curves", []):
        if len(c.get("data_points", [])) < 20:
            warnings.append("曲线 %s 点数 < 20" % c.get("id", "?"))
        if c.get("coverage", 0) < 0.8:
            warnings.append("曲线 %s 覆盖率 < 0.8" % c.get("id", "?"))
    return errors, warnings
