#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py —— 阶段 0（cp0）：发现输入、解析 case.json/task.md、落盘 result.json 骨架与 manifest.json。

纯 Python 标准库；确定性；任何输入（空目录 / 坏 JSON / 缺输入）都必须产出合法 result.json，退出码 0。
用法:
    python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
MAX_FILE_BYTES = 2 * 1024 * 1024  # 2MB，超限跳过并记录
MAGIC_PDF = b"%PDF-"
MAGIC_PNG = b"\x89PNG"
MAGIC_JPEG = b"\xff\xd8\xff"


def utcnow() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def read_head(path: Path, n: int = 5) -> bytes:
    try:
        with open(path, "rb") as fh:
            return fh.read(n)
    except OSError:
        return b""


def read_text(path: Path) -> str:
    """utf-8-sig 优先，坏编码回退 latin-1（保留字节不抛异常）。"""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        raise IOError(str(exc))
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def sniff_kind(path: Path) -> str:
    head = read_head(path, 5)
    if head.startswith(MAGIC_PDF):
        return "pdf"
    if head.startswith(MAGIC_PNG):
        return "image_png"
    if head.startswith(MAGIC_JPEG):
        return "image_jpeg"
    low = path.name.lower()
    if low.endswith((".txt", ".md", ".json", ".jsonl", ".csv", ".tex", ".xml")):
        return "text"
    # 对无扩展名文件尝试按文本解码探测
    try:
        raw = path.read_bytes()[:4096]
        raw.decode("utf-8")
        return "text"
    except (OSError, UnicodeDecodeError):
        return "other"


def discover(root: Path):
    """递归发现文件，返回 (files, oversized)。"""
    files = []
    oversized = []
    if not root.is_dir():
        return files, oversized
    for dirpath, _dirnames, filenames in os.walk(str(root)):
        for name in sorted(filenames):
            p = Path(dirpath) / name
            try:
                size = p.stat().st_size
            except OSError:
                continue
            if size > MAX_FILE_BYTES:
                oversized.append({"path": str(p), "size": size, "reason": "oversized>2MB"})
                continue
            files.append({"path": str(p), "rel": str(p.relative_to(root)), "size": size,
                          "kind": sniff_kind(p)})
    return files, oversized


def load_case_json(files):
    """定位并解析 case.json。返回 (case, path, error)。"""
    cand = [f for f in files if Path(f["path"]).name.lower() == "case.json"]
    if not cand:
        cand = [f for f in files if Path(f["path"]).name.lower().startswith("case")
                and Path(f["path"]).suffix.lower() == ".json"]
    if not cand:
        return None, None, "case.json not found"
    path = cand[0]["path"]
    try:
        text = read_text(Path(path))
        data = json.loads(text)
    except (IOError, ValueError) as exc:
        return None, path, "case.json unreadable/bad JSON: %s" % exc
    if not isinstance(data, dict):
        return None, path, "case.json top-level is not an object"
    return data, path, None


def contract_fields(case):
    """从 output_contract 抽取契约字段键；缺失时缺省 ['answer']。"""
    oc = case.get("output_contract")
    if isinstance(oc, dict) and oc:
        keys = [str(k) for k in oc.keys()]
        return keys, oc
    if isinstance(oc, (list, tuple)) and oc:
        return [str(k) for k in oc], {"_keys": list(oc)}
    return ["answer"], {"answer": None}


def find_material(files):
    return [f for f in files if f["kind"] in ("pdf", "image_png", "image_jpeg", "text")]


def build_skeleton(case_id, status, contract_keys, files, oversized, case_error, material_error):
    out = {"case_id": case_id, "status": status}
    for key in contract_keys:
        out[key] = None
    out.update({
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "change_log": [{
            "ts": utcnow(), "phase": "0-skeleton", "action": "created result skeleton (cp0)",
            "status": status,
        }],
        "errors": [],
        "degradations": [],
        "runtime": {"started_at": utcnow(), "skeleton_written_at": utcnow()},
    })
    if case_error:
        out["errors"].append(case_error)
        out["degradations"].append({"level": "input_error", "reason": case_error})
    if material_error:
        out["degradations"].append({"level": "insufficient_evidence", "reason": material_error})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="阶段 0：发现输入并落盘 result.json 骨架")
    ap.add_argument("--input", default="/input", help="输入目录（缺省 /input）")
    ap.add_argument("--output", default="/app/output", help="产物目录（缺省 /app/output）")
    ap.add_argument("--work", default="/app/work", help="工作目录（缺省 /app/work）")
    args = ap.parse_args(argv)

    in_root = Path(args.input)
    out_root = Path(args.output)
    work_root = Path(args.work)
    for d in (out_root, work_root):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    files, oversized = discover(in_root)
    case, case_path, case_error = load_case_json(files)
    keys, _oc_meta = contract_fields(case) if case is not None else (["answer"], {"answer": None})

    case_id = "unknown"
    if case is not None:
        case_id = str(case.get("case_id") or case.get("id") or Path(case_path).stem or "unknown")

    material = find_material(files)
    material_error = None if material else "no readable material found under /input"
    missing_case_only = (case_error == "case.json not found")

    if not in_root.is_dir():
        status = "input_error"
        if not case_error:
            case_error = "input directory not found: %s" % in_root
    elif case_error and not missing_case_only:
        # 坏 JSON 等真正的输入错误
        status = "input_error"
    elif material_error and missing_case_only:
        # 空输入目录：既无 case.json 也无材料
        status = "insufficient_evidence"
        case_error = None  # 归入 insufficient，而非 input_error
        material_error = "empty input directory: no case.json and no material"
    elif material_error:
        # case.json 正常但无材料
        status = "insufficient_evidence"
    else:
        status = "partial"
    if missing_case_only and status != "insufficient_evidence":
        case_error = None  # 缺 case.json 但有材料：软降级，仍可处理（缺省契约 answer）

    result = build_skeleton(case_id, status, keys, files, oversized, case_error, material_error)

    # 落盘最小合法产物；写盘失败时也尽力写一个最小结果，不抛异常
    try:
        with open(out_root / "result.json", "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    except OSError as exc:
        fallback = {"case_id": case_id, "status": status, "sources": [],
                    "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
                    "change_log": [], "errors": [str(exc)], "degradations": ["write_failed"]}
        try:
            with open(out_root / "result.json", "w", encoding="utf-8") as fh:
                json.dump(fallback, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
        except OSError:
            pass

    manifest = {
        "input_root": str(in_root),
        "case_json": case_path,
        "case_error": case_error,
        "contract_keys": keys,
        "files": files,
        "oversized": oversized,
        "material_found": bool(material),
        "status": status,
        "discovered_at": utcnow(),
    }
    try:
        with open(work_root / "manifest.json", "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    except OSError:
        pass

    # 摘要打印到 stdout（供日志），不阻断
    print(json.dumps({"case_id": case_id, "status": status, "contract_keys": keys,
                      "files": len(files), "oversized": len(oversized)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
