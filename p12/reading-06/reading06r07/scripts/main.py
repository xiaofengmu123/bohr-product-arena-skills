#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""论文复现与方法验证 —— 确定性脚手架 + 容差比较助手。

仅依赖 Python 标准库。本脚本负责把“材料定位—环境配置—参数复原—代码运行—
结果比较—差异归因—复现结论”闭环中的可确定部分自动化，把判断部分留给 Agent：

1. 扫描 /input，不假设固定文件名或键名；按魔数识别 PDF/PNG/JPEG/文本/JSON/代码。
2. 容错读取 /input/case.json（utf-8-sig、坏 JSON、坏编码、空目录都不崩溃）。
3. 完整保留 case.json 的 output_contract 全部字段，缺值先填 null/[]。
4. 立即落盘一版合法 result.json 骨架（partial-first，任何中途异常都有产物）。
5. 提供确定性的数值容差比较（compare 子命令），供差异归因使用。

用法：
  python3 -B scripts/main.py --input /input --output /app/output --work /app/work
  python3 -B scripts/main.py compare --expected 0.91 --actual 0.905 --tol-rel 0.01
  python3 -B scripts/main.py compare --pairs '[{"name":"acc","expected":0.9,"actual":0.905,"tol_rel":0.01}]'
  python3 -B scripts/main.py --help
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import time
import traceback

try:
    from datetime import datetime, timezone
except Exception:  # pragma: no cover
    datetime = None
    timezone = None

# ---- 常量 ------------------------------------------------------------------
ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"
MAX_FILE_BYTES = 2_000_000  # 超过 2MB 跳过并记录（超大文件降级）
DEFAULT_TOL_REL = 1e-3
DEFAULT_TOL_ABS = 0.0
_TEXT_EXTS = {".md", ".txt", ".tex", ".rst", ".csv", ".tsv", ".yaml", ".yml",
              ".json", ".toml", ".ini", ".cfg", ".log", ".bib", ".html", ".xml"}
_CODE_EXTS = {".py", ".m", ".jl", ".r", ".sh", ".c", ".cpp", ".h", ".hpp",
              ".f", ".f90", ".ipynb"}
_OFFICE_EXTS = {".docx", ".pptx", ".xlsx", ".doc", ".ppt", ".xls"}
_PDF_MAGIC = b"%PDF-"
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC = b"\xff\xd8\xff"


# ---- 基础工具 ---------------------------------------------------------------
def now_utc() -> str:
    if datetime is not None:
        try:
            return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            pass
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def read_text(path: str) -> tuple:
    """容错读取文本：utf-8-sig -> utf-8 -> latin-1，任何编码都不抛异常。"""
    raw = None
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        return None, "unreadable", str(exc)
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc), enc, None
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("latin-1", errors="replace"), "latin-1", "replaced"


def load_json(path: str) -> tuple:
    """容错读 JSON，返回 (obj, error)。坏 JSON 返回 (None, 错误信息)。"""
    text, _enc, err = read_text(path)
    if text is None:
        return None, err
    try:
        return json.loads(text), None
    except (ValueError, TypeError) as exc:
        return None, "bad_json: %s" % exc


def sniff_type(path: str, head: bytes, size: int) -> str:
    if head.startswith(_PDF_MAGIC):
        return "pdf"
    if head.startswith(_PNG_MAGIC):
        return "png"
    if head.startswith(_JPEG_MAGIC):
        return "jpeg"
    ext = os.path.splitext(path)[1].lower()
    if ext == ".json":
        return "json"
    if ext in _OFFICE_EXTS:
        return "office"
    if ext in _CODE_EXTS:
        return "code"
    if ext in _TEXT_EXTS:
        return "text"
    # 无扩展名或未知扩展名：看内容是否像文本
    sample = head[:512]
    if sample:
        try:
            sample.decode("utf-8")
            return "text"
        except UnicodeDecodeError:
            pass
    if size > 0:
        return "binary"
    return "empty"


def discover(input_dir: str, max_bytes: int = MAX_FILE_BYTES) -> dict:
    """扫描输入目录，返回确定性清单（按路径排序）。"""
    files = []
    degradations = []
    skipped = []
    if not input_dir or not os.path.isdir(input_dir):
        return {"exists": False, "files": files, "degradations": degradations,
                "skipped": skipped, "root": input_dir}
    names = []
    try:
        for root, _dirs, filenames in os.walk(input_dir):
            for fn in filenames:
                names.append(os.path.join(root, fn))
    except OSError as exc:
        degradations.append({"scope": "scan", "reason": str(exc)})
    names.sort()  # 确定性
    for path in names:
        try:
            size = os.path.getsize(path)
        except OSError:
            skipped.append({"path": path, "reason": "unstatable"})
            continue
        if not os.path.isfile(path):
            continue
        rel = os.path.relpath(path, input_dir).replace(os.sep, "/")
        if size > max_bytes:
            skipped.append({"path": rel, "reason": "oversize", "bytes": size,
                            "limit": max_bytes})
            continue
        head = b""
        try:
            with open(path, "rb") as fh:
                head = fh.read(16)
        except OSError as exc:
            skipped.append({"path": rel, "reason": "unreadable: %s" % exc})
            continue
        files.append({
            "path": path,
            "rel": rel,
            "type": sniff_type(path, head, size),
            "bytes": size,
        })
    return {"exists": True, "files": files, "degradations": degradations,
            "skipped": skipped, "root": input_dir}


def parse_case(input_dir: str, inventory: dict) -> dict:
    """定位并容错解析 case.json，返回归一化信息。"""
    case_path = None
    for f in inventory["files"]:
        if os.path.basename(f["path"]).lower() == "case.json":
            case_path = f["path"]
            break
    if case_path is None:
        return {"case_id": None, "contract": None, "error": "missing_case_json",
                "case_path": None}
    obj, err = load_json(case_path)
    if obj is None:
        return {"case_id": None, "contract": None, "error": err,
                "case_path": case_path}
    if not isinstance(obj, dict):
        return {"case_id": None, "contract": None, "error": "case_json_not_object",
                "case_path": case_path}
    contract = obj.get("output_contract")
    if contract is None:
        contract = {}
    if not isinstance(contract, dict):
        contract = {"_raw_contract": contract}
    return {"case_id": obj.get("case_id") or obj.get("id") or None,
            "contract": dict(contract), "error": None, "case_path": case_path}


def empty_value_for(field: str) -> object:
    """按字段名给出诚实的缺省值；未知字段一律 null。"""
    field_l = field.lower()
    if field_l.endswith("s") and field_l[:-1] in ("source", "item", "entry",
                                                  "metric", "parameter", "claim"):
        return []
    if field_l in ("sources", "uncertainty", "pending_human", "change_log",
                   "errors", "degradations", "limitations", "artifacts",
                   "parameters", "metrics", "claims", "notes", "references"):
        return []
    return None


def build_skeleton(case_id: object, contract: dict, inventory: dict,
                   case_info: dict) -> dict:
    contract = contract if isinstance(contract, dict) else {}
    fields = {}
    for key in sorted(contract.keys()):
        fields[key] = empty_value_for(str(key))
    change_log = [{
        "seq": 1,
        "at": now_utc(),
        "action": "bootstrap",
        "detail": "main.py wrote partial skeleton before analysis",
    }]
    return {
        "case_id": case_id if isinstance(case_id, str) else None,
        "status": "partial",
        # output_contract 全部字段原样保留（缺值 null/[]，未知字段不改名）
        **fields,
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "errors": [] if case_info.get("error") is None else [case_info["error"]],
        "degradations": list(inventory.get("degradations", [])),
        "limitations": [],
        "artifacts": [],
        "change_log": change_log,
        "runtime": {
            "started_at": now_utc(),
            "python": platform.python_version(),
            "platform": platform.platform(),
        },
    }


def write_json(path: str, obj: object) -> str:
    """原子写入 JSON（写临时文件后替换）。失败则尝试最小降级。"""
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    except OSError:
        pass
    tmp = path + ".tmp"
    payload = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(payload + "\n")
        os.replace(tmp, path)
        return None
    except OSError as exc:
        return "write_failed: %s" % exc


def write_text(path: str, text: str) -> str:
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return None
    except OSError as exc:
        return "write_failed: %s" % exc


def final_status(skeleton: dict) -> str:
    if skeleton.get("case_id") is None and skeleton.get("errors"):
        if any("missing_case_json" in str(e) for e in skeleton["errors"]):
            return "insufficient_evidence"
        return "input_error"
    if skeleton.get("errors"):
        return "partial"
    return "partial"


def scaffold(args: argparse.Namespace) -> int:
    inventory = discover(args.input)
    case_info = parse_case(args.input, inventory)
    skeleton = build_skeleton(case_info["case_id"], case_info["contract"],
                              inventory, case_info)

    # 记录被跳过的超大/不可读文件到 degradations
    for sk in inventory.get("skipped", []):
        skeleton["degradations"].append({"scope": "skip", **sk})
    if not inventory["exists"]:
        skeleton["degradations"].append(
            {"scope": "input", "reason": "input directory missing or empty"})
    if case_info.get("error") == "missing_case_json":
        skeleton["status"] = "insufficient_evidence"
        skeleton["uncertainty"]["not_reported"].append("case_id")
    elif case_info.get("error"):
        skeleton["status"] = "input_error"
    else:
        skeleton["status"] = "partial"

    # 最小可用 report.md（诚实占位，Agent 后续增量改写）
    report = report_text(skeleton, inventory, case_info)
    skeleton["artifacts"] = [
        {"path": "result.json", "kind": "json", "role": "primary",
         "status": "skeleton"},
        {"path": "report.md", "kind": "markdown", "role": "report",
         "status": "skeleton"},
    ]

    result_path = os.path.join(args.output, "result.json")
    err = write_json(result_path, skeleton)
    if err:
        # 写盘失败降级：尝试当前目录，仍写最小合法 JSON
        fallback = os.path.join(os.getcwd(), "result.json")
        write_json(fallback, skeleton)
        skeleton["degradations"].append({"scope": "output", "reason": err,
                                         "fallback": fallback})
        write_json(result_path, skeleton)  # 再试一次
    report_err = write_text(os.path.join(args.output, "report.md"), report)
    if report_err:
        skeleton["degradations"].append({"scope": "output", "reason": report_err})
    # 工作区清单（供 Agent 增量改进使用）
    manifest = {
        "input_root": inventory["root"],
        "input_exists": inventory["exists"],
        "files": inventory["files"],
        "skipped": inventory["skipped"],
        "case": {"case_id": case_info["case_id"], "error": case_info["error"],
                 "contract": case_info["contract"],
                 "path": case_info["case_path"]},
    }
    write_json(os.path.join(args.work, "manifest.json"), manifest)

    print(json.dumps({
        "case_id": skeleton["case_id"],
        "status": skeleton["status"],
        "files": len(inventory["files"]),
        "skipped": len(inventory["skipped"]),
        "contract_fields": sorted(case_info["contract"].keys()) if case_info["contract"] else [],
        "result": result_path,
    }, ensure_ascii=False, indent=2))
    return 0


def report_text(skeleton: dict, inventory: dict, case_info: dict) -> str:
    lines = ["# 复现工作流骨架（partial）", "",
             "> 本文件为 main.py 自动生成的诚实占位，只描述已确定事实；",
             "> 数值结论与差异归因在后续阶段由 Agent 逐字段补入 result.json。", ""]
    lines.append("- case_id: %s" % (skeleton.get("case_id") or "未识别"))
    lines.append("- status: %s" % skeleton["status"])
    lines.append("- 输入材料文件数: %d（跳过 %d 个超大/不可读）"
                 % (len(inventory["files"]), len(inventory["skipped"])))
    if case_info.get("error"):
        lines.append("- case.json 状态: %s" % case_info["error"])
    contract = case_info.get("contract") or {}
    if contract:
        lines.append("- output_contract 字段: %s" % ", ".join(sorted(contract.keys())))
    else:
        lines.append("- output_contract 字段: 无（缺省按 answer 处理）")
    lines += ["", "## 待办", "",
              "- [ ] 读取 PDF 并提取论文声明的指标、超参与数据切分",
              "- [ ] 定位并运行两份候选数值方法，记录环境与随机种子",
              "- [ ] 以事前声明容差对比指标，逐项归因差异",
              "- [ ] 为每个结论回填 locator + 逐字 quote", ""]
    return "\n".join(lines)


# ---- compare 子命令 --------------------------------------------------------
def _num(value: object, name: str) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise SystemExit("invalid %s: %r" % (name, value))
    if v != v or v in (float("inf"), float("-inf")):
        raise SystemExit("non-finite %s: %r" % (name, value))
    return v


def compare_pair(name: str, expected: float, actual: float, tol_rel: float,
                 tol_abs: float) -> dict:
    diff = actual - expected
    abs_diff = abs(diff)
    denom = max(abs(expected), 1e-12)
    rel_err = abs_diff / denom
    allowed = tol_abs + tol_rel * abs(expected)
    passed = abs_diff <= allowed
    return {
        "name": name,
        "expected": expected,
        "actual": actual,
        "diff": diff,
        "abs_diff": abs_diff,
        "rel_err": rel_err,
        "tol_rel": tol_rel,
        "tol_abs": tol_abs,
        "allowed": allowed,
        "verdict": "within_tolerance" if passed else "outside_tolerance",
    }


def compare(args: argparse.Namespace) -> int:
    tol_rel = _num(args.tol_rel, "--tol-rel")
    tol_abs = _num(args.tol_abs, "--tol-abs")
    rows = []
    if args.pairs is not None:
        try:
            pairs = json.loads(args.pairs)
        except (ValueError, TypeError) as exc:
            raise SystemExit("invalid --pairs JSON: %s" % exc)
        if not isinstance(pairs, list):
            raise SystemExit("--pairs must be a JSON array")
        for p in pairs:
            if not isinstance(p, dict):
                continue
            rows.append(compare_pair(
                str(p.get("name", "item")),
                _num(p.get("expected"), "pairs.expected"),
                _num(p.get("actual"), "pairs.actual"),
                _num(p.get("tol_rel", args.tol_rel), "pairs.tol_rel"),
                _num(p.get("tol_abs", args.tol_abs), "pairs.tol_abs")))
    else:
        if args.expected is None or args.actual is None:
            raise SystemExit("compare 需要 --expected/--actual 或 --pairs")
        rows.append(compare_pair(args.name, _num(args.expected, "--expected"),
                                 _num(args.actual, "--actual"), tol_rel, tol_abs))
    out = {"pairs": rows, "passed_all": all(r["verdict"] == "within_tolerance"
                                            for r in rows)}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


# ---- run 子命令：确定性运行候选方法并采集环境/退出码 -------------------------
import subprocess  # noqa: E402

_ENV_ALLOWLIST = ("PATH", "PYTHONPATH", "LD_LIBRARY_PATH", "PYTHONHASHSEED",
                  "CUDA_VISIBLE_DEVICES", "HF_HOME", "VIRTUAL_ENV",
                  "CONDA_PREFIX", "OMP_NUM_THREADS")
_STDOUT_LIMIT = 20000
_STDERR_LIMIT = 20000


def _env_snapshot() -> dict:
    env = {k: os.environ.get(k) for k in _ENV_ALLOWLIST
           if os.environ.get(k) is not None}
    return {
        "python": platform.python_version(),
        "executable": sys.executable,
        "platform": platform.platform(),
        "cwd": os.getcwd(),
        "env_allowlist": env,
    }


def _tail(text: str, limit: int) -> tuple:
    if text is None:
        return "", False
    if len(text) <= limit:
        return text, False
    return text[-limit:], True


def run_method(args: argparse.Namespace) -> int:
    record = {
        "method": args.method,
        "interpreter": args.interpreter,
        "method_args": list(args.method_args or []),
        "timeout": args.timeout,
        "started_at": now_utc(),
        "environment": _env_snapshot(),
    }
    # 运行前检查：文件存在/可读/大小，任一不满足都不伪造运行记录
    if not os.path.isfile(args.method):
        record.update(status="missing", exit_code=None, elapsed_s=0.0,
                      reason="method file not found")
    else:
        try:
            size = os.path.getsize(args.method)
        except OSError as exc:
            record.update(status="error", exit_code=None, elapsed_s=0.0,
                          reason="unstatable: %s" % exc)
        else:
            if size > MAX_FILE_BYTES:
                record.update(status="error", exit_code=None, elapsed_s=0.0,
                              reason="oversize %d > %d" % (size, MAX_FILE_BYTES))
            else:
                cmd = [args.interpreter, "-B", args.method] + list(args.method_args or [])
                record["command"] = cmd
                started = time.time()
                try:
                    proc = subprocess.run(cmd, capture_output=True, text=True,
                                          timeout=args.timeout, cwd=args.cwd)
                    out, out_trunc = _tail(proc.stdout, _STDOUT_LIMIT)
                    err, err_trunc = _tail(proc.stderr, _STDERR_LIMIT)
                    record.update(status="completed", exit_code=proc.returncode,
                                  elapsed_s=round(time.time() - started, 3),
                                  stdout=out, stdout_truncated=out_trunc,
                                  stderr=err, stderr_truncated=err_trunc)
                except subprocess.TimeoutExpired as exc:
                    out, out_trunc = _tail(getattr(exc, "stdout", None) or "",
                                           _STDOUT_LIMIT)
                    err, err_trunc = _tail(getattr(exc, "stderr", None) or "",
                                           _STDERR_LIMIT)
                    record.update(status="timeout", exit_code=None,
                                  elapsed_s=round(time.time() - started, 3),
                                  timeout=args.timeout, stdout=out,
                                  stdout_truncated=out_trunc, stderr=err,
                                  stderr_truncated=err_trunc)
                except OSError as exc:
                    record.update(status="error", exit_code=None,
                                  elapsed_s=round(time.time() - started, 3),
                                  reason=str(exc))
    record["finished_at"] = now_utc()
    if getattr(args, "record", None):
        write_json(args.record, record)
    print(json.dumps(record, ensure_ascii=False, indent=2))
    # 方法超时/缺失/崩溃是“被记录的发现”，不是 harness 失败，故退出码恒 0
    return 0


# ---- CLI -------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="main.py",
        description="论文复现与方法验证：确定性脚手架 + 容差比较助手")
    sub = p.add_subparsers(dest="cmd")

    sc = sub.add_parser("scaffold", help="扫描输入并落盘 result.json 骨架")
    sc.add_argument("--input", default=DEFAULT_INPUT)
    sc.add_argument("--output", default=DEFAULT_OUTPUT)
    sc.add_argument("--work", default=DEFAULT_WORK)
    sc.add_argument("--max-bytes", type=int, default=MAX_FILE_BYTES)

    cp = sub.add_parser("compare", help="数值容差比较（差异归因用）")
    cp.add_argument("--name", default="metric")
    cp.add_argument("--expected", default=None)
    cp.add_argument("--actual", default=None)
    cp.add_argument("--tol-rel", default=DEFAULT_TOL_REL)
    cp.add_argument("--tol-abs", default=DEFAULT_TOL_ABS)
    cp.add_argument("--pairs", default=None,
                    help="JSON 数组，如 [{\"name\":\"acc\",\"expected\":0.9,"
                         "\"actual\":0.905,\"tol_rel\":0.01}]")

    rn = sub.add_parser("run", help="确定性运行候选方法并采集环境/退出码")
    rn.add_argument("--method", required=True, help="方法脚本绝对或相对路径")
    rn.add_argument("--interpreter", default=sys.executable,
                    help="解释器，默认当前 python；非 .py 方法需显式指定")
    rn.add_argument("--timeout", type=float, default=120.0, help="秒，默认 120")
    rn.add_argument("--cwd", default=None, help="子进程工作目录，默认当前目录")
    rn.add_argument("--record", default=None,
                    help="可选：把运行记录 JSON 写到该文件")
    rn.add_argument("method_args", nargs=argparse.REMAINDER,
                    help="传递给方法脚本的参数（放在 -- 之后更稳妥）")
    return p


def main(argv: list) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.cmd == "compare":
            return compare(args)
        if args.cmd == "run":
            return run_method(args)
        if args.cmd is None:
            # 兼容裸调用：等价于 scaffold
            args.input = getattr(args, "input", DEFAULT_INPUT)
            args.output = getattr(args, "output", DEFAULT_OUTPUT)
            args.work = getattr(args, "work", DEFAULT_WORK)
            return scaffold(args)
        return scaffold(args)
    except SystemExit:
        raise
    except Exception as exc:  # 任何意外异常都转成可解释的合法产物路径
        sys.stderr.write("unexpected_error: %s\n%s\n" % (exc, traceback.format_exc()))
        try:
            out = args.output if hasattr(args, "output") else DEFAULT_OUTPUT
            minimal = {"case_id": None, "status": "input_error",
                       "sources": [], "uncertainty": {"not_reported": [],
                       "conflicts": [], "low_confidence": []},
                       "pending_human": [], "errors": ["unexpected: %s" % exc],
                       "degradations": [], "limitations": [],
                       "change_log": [{"seq": 1, "at": now_utc(),
                                       "action": "crash_guard",
                                       "detail": str(exc)}]}
            write_json(os.path.join(out, "result.json"), minimal)
        except Exception:
            pass
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
