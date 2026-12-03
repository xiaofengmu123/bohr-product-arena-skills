"""selftest.py — sci-repro-verify 自检脚本。

覆盖场景：空目录 / 坏 JSON / 缺 case.json / 正常契约 + 严格 verify。
全部通过退出码 0，任一失败退出码 1。
运行：python3 -B scripts/selftest.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAIN = HERE / "main.py"


def run_main(*argv, timeout=120):
    return subprocess.run(
        [sys.executable, "-B", str(MAIN), *argv],
        capture_output=True, text=True, timeout=timeout,
    )


def check(label, cond, detail=""):
    tag = "PASS" if cond else "FAIL"
    print(f"[{tag}] {label}" + (f" — {detail}" if detail else ""))
    return bool(cond)


def read_result(root):
    p = Path(root) / "result.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def main():
    ok = True
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)

        # 1. 空目录
        d1 = base / "empty"
        d1.mkdir()
        proc = run_main("run", "--input", str(d1), "--output", str(d1 / "out"), "--work", str(d1 / "work"))
        r = read_result(d1 / "out")
        ok &= check(
            "空目录→合法 result.json 且 status=insufficient_evidence",
            proc.returncode == 0 and r is not None and r.get("status") == "insufficient_evidence",
            f"rc={proc.returncode} status={r.get('status') if r else None}",
        )

        # 2. 坏 JSON
        d2 = base / "badjson"
        d2.mkdir()
        (d2 / "case.json").write_text("{not valid json", encoding="utf-8")
        proc = run_main("run", "--input", str(d2), "--output", str(d2 / "out"), "--work", str(d2 / "work"))
        r = read_result(d2 / "out")
        ok &= check(
            "坏 JSON→合法 result.json 且 status=input_error",
            proc.returncode == 0 and r is not None and r.get("status") == "input_error",
            f"rc={proc.returncode} status={r.get('status') if r else None}",
        )

        # 3. 缺 case.json（只有材料）
        d3 = base / "nocase"
        d3.mkdir()
        (d3 / "paper.md").write_text("# demo paper\nsome claim\n", encoding="utf-8")
        proc = run_main("run", "--input", str(d3), "--output", str(d3 / "out"), "--work", str(d3 / "work"))
        r = read_result(d3 / "out")
        ok &= check(
            "缺 case.json→合法 result.json 且 status=input_error",
            proc.returncode == 0 and r is not None and r.get("status") == "input_error",
            f"rc={proc.returncode} status={r.get('status') if r else None}",
        )

        # 4. 正常契约 + set-field + 严格 verify
        d4 = base / "normal"
        d4.mkdir()
        case = {"case_id": "case-test-1", "output_contract": {"answer": "string", "evidence": "string"}}
        (d4 / "case.json").write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
        (d4 / "material.md").write_text("## Results\nmetric=0.92\n", encoding="utf-8")
        proc = run_main("bootstrap", "--input", str(d4), "--output", str(d4 / "out"), "--work", str(d4 / "work"))
        ok &= check("bootstrap 退出码 0", proc.returncode == 0, f"rc={proc.returncode}")
        proc = run_main(
            "set-field", "--output", str(d4 / "out"), "--field", "answer", "--value", "0.92",
            "--status", "reported", "--locator", "material.md:2", "--quote", "metric=0.92",
        )
        ok &= check("set-field(reported) 退出码 0", proc.returncode == 0, f"rc={proc.returncode}")
        proc = run_main(
            "set-field", "--output", str(d4 / "out"), "--field", "evidence",
            "--value", "null", "--status", "not_reported",
        )
        ok &= check("set-field(not_reported) 退出码 0", proc.returncode == 0, f"rc={proc.returncode}")
        proc = run_main("verify", "--input", str(d4 / "case.json"), "--output", str(d4 / "out" / "result.json"))
        ok &= check("严格 verify 通过（契约字段全部对齐）", proc.returncode == 0, "rc=%s" % proc.returncode)

    print("selftest " + ("ok" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
