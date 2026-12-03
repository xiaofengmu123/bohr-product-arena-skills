#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sci-repro-verify main：论文复现核验的确定性脚手架。

职责
  1. 确定性、容错地发现输入材料；
  2. 读取 /input/case.json 并解析 output_contract（缺省回填 answer）；
  3. 落盘 result.json 骨架（partial）以及 report.md / materials.csv / manifest.json；
  4. 支持 --merge 把 Agent 增量补写的字段确定性、幂等地合并进 result.json。

确定性契约
  - 全程无随机数、无挂钟时间戳；
  - 文件与键遍历一律先排序，JSON 用 sort_keys 稳定序列化；
  - 同一输入目录、同一参数两次运行，产物字节一致。

仅依赖 Python 标准库。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import sys

VERSION = "1.0.0"
STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")
MAX_TEXT_BYTES = 2 * 1024 * 1024  # 2MB：超限仅记清单，不读正文
RESERVED = frozenset({"case_id", "change_log", "runtime"})


# ---------------------------------------------------------------- 通用工具
def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def stable_json(obj) -> str:
    """确定性序列化：固定键序、2 空格缩进、保留非 ASCII、结尾换行。"""
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def read_text_tolerant(path: str):
    """按 utf-8-sig / utf-8 / latin-1 依次容错解码。"""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        return "", b"", f"read_error:{e}"
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return raw.decode(enc), raw, None
        except UnicodeDecodeError:
            pass
    return raw.decode("latin-1", errors="replace"), raw, "undecodable"


# ---------------------------------------------------------------- 输入发现
def sniff_kind(rel: str, head: bytes) -> str:
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image_png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image_jpeg"
    if head.startswith(b"GIF8"):
        return "image_gif"
    ext = rel.rsplit(".", 1)[-1].lower() if "." in rel else ""
    if ext in {"md", "txt", "rst", "tex", "log", "bib", "ini", "cfg", "toml"}:
        return "text"
    if ext == "json":
        return "json"
    if ext in {"yaml", "yml"}:
        return "yaml"
    if ext in {"py", "sh", "r", "ipynb", "c", "cpp", "h", "jl", "m"}:
        return "code"
    if ext in {"csv", "tsv"}:
        return "tabular"
    if ext in {"png", "jpg", "jpeg", "gif", "webp", "svg", "bmp"}:
        return "image"
    return "unknown"


def is_readable_text(kind: str) -> bool:
    return kind in {"text", "json", "yaml", "tabular", "code"}


def discover_files(input_dir: str):
    """确定性扫描输入目录，返回按相对路径排序的文件清单。"""
    if not os.path.isdir(input_dir):
        return []
    found = []
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        for name in sorted(files):
            full = os.path.join(root, name)
            rel = os.path.relpath(full, input_dir).replace(os.sep, "/")
            try:
                size = os.path.getsize(full)
            except OSError:
                size = -1
            try:
                with open(full, "rb") as f:
                    head = f.read(16)
            except OSError:
                head = b""
            found.append({
                "rel": rel,
                "abs": full,
                "size": size,
                "kind": sniff_kind(rel, head),
                "sha256": sha256_file(full) if size >= 0 else "",
            })
    found.sort(key=lambda x: x["rel"])
    return found


# ---------------------------------------------------------------- case 与契约
def load_case(input_dir: str):
    path = os.path.join(input_dir, "case.json")
    if not os.path.isfile(path):
        return None, "missing_case_json"
    text, _raw, _derr = read_text_tolerant(path)
    try:
        data = json.loads(text)
    except Exception as e:  # noqa: BLE001
        return None, f"bad_case_json:{e}"
    if not isinstance(data, dict):
        return None, "case_json_not_object"
    return data, None


def contract_fields(case) -> dict:
    if not isinstance(case, dict):
        return {"answer": None}
    oc = case.get("output_contract")
    if isinstance(oc, dict):
        return dict(oc)
    if isinstance(oc, list):
        out = {}
        for item in oc:
            if isinstance(item, str):
                out[item] = None
            elif isinstance(item, dict) and "name" in item:
                out[item["name"]] = item.get("default")
        return out if out else {"answer": None}
    return {"answer": None}


def default_for_spec(spec):
    if isinstance(spec, dict):
        t = str(spec.get("type", "")).lower()
        if t in {"array", "list"} or "items" in spec:
            return []
        if t in {"object", "dict"} or "properties" in spec:
            return {}
        return spec.get("default")
    if isinstance(spec, list):
        return []
    if spec is None:
        return None
    if isinstance(spec, (str, int, float, bool)):
        return spec
    return None


def inventory_digest(files) -> str:
    parts = [f"{f['rel']}\t{f['size']}\t{f['sha256']}" for f in files]
    return sha256_bytes(("\n".join(parts)).encode("utf-8"))


def derive_case_id(case, input_dir: str, files) -> str:
    for key in ("case_id", "id", "challenge_id"):
        v = case.get(key) if isinstance(case, dict) else None
        if isinstance(v, str) and v.strip():
            return v.strip()
    p = os.path.join(input_dir, "case.json")
    if os.path.isfile(p):
        return "case-" + sha256_file(p)[:12]
    return "case-" + inventory_digest(files)[:12]


# ---------------------------------------------------------------- 结果构建
def build_change_log(result) -> list:
    core = {k: v for k, v in result.items() if k != "change_log"}
    digest = sha256_bytes(stable_json(core).encode("utf-8"))[:16]
    sources = result.get("sources") or []
    unc = result.get("uncertainty") or {}
    has_evidence = bool(sources) or bool(
        unc.get("not_reported") or unc.get("conflicts") or unc.get("low_confidence")
    )
    return [
        {"step": 0, "action": "bootstrap", "status": result.get("status"),
         "note": "确定性骨架落盘，内容字段为缺省值"},
        {"step": 1, "action": "evidence_attach",
         "note": "已附证据溯源" if has_evidence else "未附证据（待填充）"},
        {"step": 2, "action": "finalize", "status": result.get("status"),
         "note": "定稿", "digest": digest},
    ]


def build_result(case, case_err, files, input_dir: str):
    contract = contract_fields(case)
    case_id = derive_case_id(case, input_dir, files)
    malformed = case_err is not None and case_err != "missing_case_json"
    if malformed:
        status = "input_error"
    elif not files:
        status = "insufficient_evidence"
    else:
        status = "partial"

    result = {"case_id": case_id, "status": status}
    for k, spec in contract.items():
        result[k] = default_for_spec(spec)
    result["sources"] = []
    result["uncertainty"] = {"not_reported": [], "conflicts": [], "low_confidence": []}
    result["pending_human"] = []
    result["errors"] = [case_err] if case_err else []
    result["degradations"] = []
    limitations = []
    if malformed:
        limitations.append("input_error:" + case_err)
    elif case_err:  # missing_case_json
        limitations.append("input_incomplete:" + case_err)
    result["limitations"] = limitations
    result["runtime"] = {
        "engine": "sci-repro-verify",
        "version": VERSION,
        "python": sys.version.split()[0],
        "input_digest": inventory_digest(files),
        "file_count": len(files),
        "files": [
            {"path": f["rel"], "kind": f["kind"], "size": f["size"], "sha256": f["sha256"]}
            for f in files
        ],
    }
    result["change_log"] = build_change_log(result)
    return result, contract


# ---------------------------------------------------------------- 产物生成
def build_report(result, files, contract) -> str:
    lines = [
        "# 复现核验报告",
        "",
        f"- case_id: `{result.get('case_id')}`",
        f"- status: `{result.get('status')}`",
        f"- 生成: sci-repro-verify v{VERSION} 确定性脚手架",
        "",
        "## 输入材料清单",
        "",
        "| 路径 | 类型 | 大小(B) | SHA256(前16) | 正文可读 |",
        "|---|---|---|---|---|",
    ]
    if not files:
        lines.append("| （无材料） | - | - | - | - |")
    for f in files:
        readable = "是" if is_readable_text(f["kind"]) else "否"
        lines.append(f"| `{f['rel']}` | {f['kind']} | {f['size']} | {f['sha256'][:16]} | {readable} |")
    lines += [
        "",
        "## 输出契约字段（骨架缺省值）",
        "",
    ]
    for k, spec in contract.items():
        lines.append(f"- `{k}`: `{stable_json(default_for_spec(spec)).strip()}`")
    lines += ["", "## 缺口与限制", ""]
    for item in result.get("limitations") or []:
        lines.append(f"- {item}")
    if not result.get("limitations"):
        lines.append("- 无（骨架阶段，待 Agent 填充）")
    lines.append("")
    return "\n".join(lines)


def build_materials_csv(files) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(["path", "kind", "size", "sha256"])
    for f in files:
        w.writerow([f["rel"], f["kind"], f["size"], f["sha256"]])
    return out.getvalue()


def build_manifest(files, case_err, input_dir: str) -> dict:
    return {
        "engine": "sci-repro-verify",
        "version": VERSION,
        "input_dir": input_dir,
        "case_error": case_err,
        "inventory_digest": inventory_digest(files),
        "files": [
            {"path": f["rel"], "kind": f["kind"], "size": f["size"], "sha256": f["sha256"]}
            for f in files
        ],
    }


def ensure_dir(path: str):
    os.makedirs(path, exist_ok=True)


def write_all(output_dir, work_dir, result, files, case_err, input_dir, contract):
    ensure_dir(output_dir)
    ensure_dir(work_dir)
    wrote = []
    for name, content in (
        ("result.json", stable_json(result)),
        ("report.md", build_report(result, files, contract)),
        ("materials.csv", build_materials_csv(files)),
    ):
        p = os.path.join(output_dir, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
        wrote.append(p)
    mp = os.path.join(work_dir, "manifest.json")
    with open(mp, "w", encoding="utf-8") as f:
        f.write(stable_json(build_manifest(files, case_err, input_dir)))
    wrote.append(mp)
    return wrote


# ---------------------------------------------------------------- merge
def deep_merge(base: dict, patch: dict) -> dict:
    """确定性、幂等合并：dict 递归，其余整体替换；保留运行时属主字段。"""
    for k, v in patch.items():
        if k in RESERVED:
            continue
        if k in base and isinstance(base[k], dict) and isinstance(v, dict):
            deep_merge(base[k], v)
        else:
            base[k] = v
    return base


# ---------------------------------------------------------------- 入口
def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="sci-repro-verify 确定性脚手架：生成/合并 result.json 与配套产物",
    )
    ap.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    ap.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    ap.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    ap.add_argument("--merge", metavar="PATCH.json", help="合并 Agent 增量补写字段（确定性、幂等）")
    args = ap.parse_args(argv)

    files = discover_files(args.input)
    case, case_err = load_case(args.input)
    result, contract = build_result(case, case_err, files, args.input)

    if args.merge:
        try:
            with open(args.merge, "r", encoding="utf-8-sig") as f:
                patch = json.load(f)
        except Exception as e:  # noqa: BLE001
            print(f"ERROR: 无法读取 patch: {e}", file=sys.stderr)
            return 2
        if not isinstance(patch, dict):
            print("ERROR: patch 必须是 JSON 对象", file=sys.stderr)
            return 2
        result = deep_merge(result, patch)
        result["change_log"] = build_change_log(result)

    try:
        wrote = write_all(args.output, args.work, result, files, case_err, args.input, contract)
    except Exception as e:  # noqa: BLE001
        print(f"WARN: 主输出写盘失败: {e}", file=sys.stderr)
        minimal = {
            "case_id": result.get("case_id", ""),
            "status": "partial",
            "limitations": [f"write_failed:{e}"],
            "errors": [f"write_failed:{e}"],
            "sources": [],
            "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
            "pending_human": [],
            "change_log": [{"step": 0, "action": "write_fallback", "note": f"write_failed:{e}"}],
        }
        try:
            ensure_dir(args.work)
            with open(os.path.join(args.work, "result.minimal.json"), "w", encoding="utf-8") as f:
                f.write(stable_json(minimal))
        except Exception:  # noqa: BLE001
            pass
        return 1

    print(f"case_id={result.get('case_id')} status={result.get('status')} files={len(files)}")
    print(f"output={args.output} work={args.work}")
    for w in wrote:
        print(f"  wrote {w}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
