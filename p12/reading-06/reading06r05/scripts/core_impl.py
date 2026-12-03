"""core_impl.py — sci-repro-verify 的纯标准库实现。

职责：输入发现、编码容错读取、PDF 文字层机械提取（pdftotext 可用时）、
输出契约对齐、证据登记、变更日志与确定性落盘。所有函数无随机成分，
重复运行结果一致。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件 2MB 上限

STATUS_ENUM = {"ok", "partial", "insufficient_evidence", "input_error"}
FIELD_STATE_ENUM = {"pending", "reported", "not_reported", "source_conflict", "extraction_failed"}
FINAL_FIELD_STATES = FIELD_STATE_ENUM - {"pending"}
UNCERTAINTY_KEYS = ("not_reported", "conflicts", "low_confidence")
DEFAULT_CONTRACT = ["answer"]
VERSION = "1.0.0"

_JSON_SAFE_TOP_KEYS = {
    "case_id", "status", "sources", "uncertainty", "pending_human", "field_status",
    "errors", "degradations", "limitations", "runtime", "change_log", "reproduction",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_text(path) -> str:
    return Path(path).read_text(encoding="utf-8-sig", errors="replace")


def read_json_tolerant(path) -> dict:
    try:
        raw = Path(path).read_bytes()
        text = raw.decode("utf-8-sig", errors="replace")
        data = json.loads(text)
        return {"ok": True, "data": data, "error": None}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "data": None, "error": f"{type(exc).__name__}: {exc}"}


def write_json(path, data) -> str:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2)
    tmp = p.with_name(p.name + ".tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, p)
    except OSError:  # 写盘失败降级：直接写
        p.write_text(text, encoding="utf-8")
    return str(p)


def write_text(path, text) -> str:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return str(p)


def detect_kind(path: Path) -> str:
    try:
        with path.open("rb") as fh:
            head = fh.read(8)
    except OSError:
        return "unreadable"
    if head.startswith(PDF_MAGIC):
        return "pdf"
    if head.startswith(PNG_MAGIC) or head.startswith(JPEG_MAGIC):
        return "image"
    ext = path.suffix.lower()
    if ext in {".txt", ".md", ".tex", ".rst", ".csv", ".tsv", ".json", ".yaml", ".yml", ".log"}:
        return "text"
    if ext in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".tif", ".tiff", ".bmp"}:
        return "image"
    return "other"


def discover_input_files(input_dir):
    root = Path(input_dir)
    if not root.exists():
        return [], "missing"
    files = []
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        try:
            size = p.stat().st_size
        except OSError:
            size = -1
        rel = p.relative_to(root).as_posix()
        files.append({
            "path": str(p),
            "rel": rel,
            "kind": detect_kind(p),
            "size": size,
            "skipped": size > MAX_FILE_BYTES,
        })
    return files, "ok"


def extract_case_id(case_json) -> str:
    if not isinstance(case_json, dict):
        return "unknown"
    for key in ("case_id", "id", "challenge_id", "armiId"):
        value = case_json.get(key)
        if isinstance(value, str) and value.strip():
            return value
        if isinstance(value, (int, float)):
            return str(value)
    return "unknown"


def extract_contract(case_json):
    if not isinstance(case_json, dict):
        return list(DEFAULT_CONTRACT)
    oc = case_json.get("output_contract")
    if isinstance(oc, dict):
        keys = [str(k) for k in oc.keys()]
        return keys if keys else list(DEFAULT_CONTRACT)
    if isinstance(oc, list):
        return [str(x) for x in oc]
    if isinstance(oc, str) and oc.strip():
        return [oc]
    return list(DEFAULT_CONTRACT)


def make_skeleton(case_id, contract) -> dict:
    result = {
        "case_id": case_id,
        "status": "partial",
        "sources": [],
        "uncertainty": {k: [] for k in UNCERTAINTY_KEYS},
        "pending_human": [],
        "field_status": {},
        "reproduction": {
            "materials": {"status": "pending", "summary": None, "evidence": [], "missing": []},
            "environment": {"status": "pending", "summary": None, "evidence": [], "missing": []},
            "parameters": {"status": "pending", "summary": None, "evidence": [], "missing": []},
            "execution": {"status": "pending", "summary": None, "evidence": [], "missing": []},
            "comparison": {"status": "pending", "summary": None, "evidence": [], "missing": []},
            "attribution": {"status": "pending", "summary": None, "evidence": [], "missing": []},
            "conclusion": {"status": "pending", "summary": None, "evidence": [], "missing": []},
        },
        "errors": [],
        "degradations": [],
        "limitations": [],
        "runtime": {"started_at": now_iso(), "finished_at": None, "duration_s": None},
        "change_log": [],
    }
    for field in contract:
        result[field] = None
        result["field_status"][field] = {"status": "pending", "evidence": [], "note": None}
    return result


def append_change_log(result, event, note="") -> None:
    result.setdefault("change_log", []).append({"at": now_iso(), "event": event, "note": note})


def load_result(result_path):
    path = Path(result_path)
    if not path.exists():
        return None
    rr = read_json_tolerant(path)
    if not rr["ok"] or not isinstance(rr["data"], dict):
        return None
    return rr["data"]


def extract_pdf_text(pdf_path, work_dir) -> dict:
    pdf = Path(pdf_path)
    tool = shutil.which("pdftotext")
    out_txt = Path(work_dir) / (pdf.stem + ".pdftotext.txt")
    if not tool:
        return {"ok": False, "method": None, "error": "pdftotext_not_found",
                "text": None, "out": str(out_txt)}
    try:
        proc = subprocess.run(
            [tool, "-layout", str(pdf), str(out_txt)],
            capture_output=True, text=True, timeout=180,
        )
        if proc.returncode != 0:
            err = (proc.stderr or "").strip()[:500]
            return {"ok": False, "method": "pdftotext", "error": err or "non-zero exit",
                    "text": None, "out": str(out_txt)}
        if not out_txt.exists():
            return {"ok": False, "method": "pdftotext", "error": "no output file produced",
                    "text": None, "out": str(out_txt)}
        text = read_text(out_txt)
        return {"ok": True, "method": "pdftotext", "error": None, "text": text, "out": str(out_txt)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "method": "pdftotext", "error": f"{type(exc).__name__}: {exc}",
                "text": None, "out": str(out_txt)}


def verify_result(case_json_path, result_path, relaxed=False):
    """校验 result.json。返回 (exit_code, errors, warnings)。"""
    errors, warnings = [], []
    rr = read_json_tolerant(result_path)
    if not rr["ok"]:
        return 1, [f"result.json 非法: {rr['error']}"], warnings
    result = rr["data"]
    if not isinstance(result, dict):
        return 1, ["result.json 顶层不是对象"], warnings

    contract = list(DEFAULT_CONTRACT)
    if case_json_path and Path(case_json_path).exists():
        cj = read_json_tolerant(case_json_path)
        if cj["ok"] and isinstance(cj["data"], dict):
            contract = extract_contract(cj["data"])

    if not result.get("case_id"):
        errors.append("缺 case_id")
    if result.get("status") not in STATUS_ENUM:
        errors.append(f"status 非法: {result.get('status')!r}")
    for f in contract:
        if f not in result:
            errors.append(f"缺 output_contract 字段: {f}")

    if not isinstance(result.get("sources"), list):
        errors.append("sources 必须是数组")
    else:
        for i, s in enumerate(result["sources"]):
            if not isinstance(s, dict) or "locator" not in s or "quote" not in s:
                warnings.append(f"sources[{i}] 缺 locator/quote")

    u = result.get("uncertainty")
    if not isinstance(u, dict) or any(k not in u for k in UNCERTAINTY_KEYS):
        errors.append("uncertainty 必须含 not_reported/conflicts/low_confidence 数组")

    if not isinstance(result.get("change_log"), list):
        errors.append("change_log 必须是数组")

    # 严格模式：状态为 ok/partial 时，契约字段不得悬空 pending（值 null 且未显式标状态）
    if not relaxed and result.get("status") in {"ok", "partial"}:
        fs = result.get("field_status") or {}
        for f in contract:
            state = (fs.get(f) or {}).get("status")
            if result.get(f) is None and state not in FINAL_FIELD_STATES:
                errors.append(f"契约字段 {f} 未填且未标 not_reported/conflict/extraction_failed (status={state})")

    return (1 if errors else 0), errors, warnings
