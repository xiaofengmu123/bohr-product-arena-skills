"""selftest.py — 提交前自检（纯标准库，可离线运行）。

覆盖评分维度中的「可靠体验」：调用与易用性、运行稳定性、异常处理。
通过子进程调用 repro.py，验证四类场景：
  1. --help 退出码 0；
  2. 空输入目录 -> insufficient_evidence 且 result.json 合法；
  3. 坏 JSON -> input_error 且 result.json 合法；
  4. 最小合法案例 -> bootstrap/ledger/verify 全链路退出码 0；
  5. 容差比较确定性（同一输入两次结果一致）。

退出码 0 = 全部通过；非 0 = 存在失败项。不产生任何正式测试产物，
临时文件写入系统临时目录并在结束后清理。
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPRO = Path(__file__).resolve().parent / "repro.py"


def run(args, cwd=None):
    return subprocess.run(
        [sys.executable, "-B", str(REPRO), *args],
        capture_output=True, text=True, cwd=cwd,
        encoding="utf-8", errors="replace",
        env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8",
             "PYTHONUTF8": "1"},
    )


def check(name, ok, detail=""):
    print(("PASS" if ok else "FAIL") + f"  {name}" + (f" — {detail}" if detail else ""))
    return ok


def main() -> int:
    passed = []

    # 1. --help 与各子命令 --help
    for argv in (["--help"], ["bootstrap", "--help"], ["verify", "--help"],
                 ["tolerance", "--help"]):
        proc = run(argv)
        passed.append(check(f"help {argv or ['--help']}", proc.returncode == 0,
                            f"rc={proc.returncode}"))

    with tempfile.TemporaryDirectory() as td:
        base = Path(td)

        # 2. 空输入目录
        empty_in = base / "empty_in"
        empty_out = base / "empty_out"
        empty_work = base / "empty_work"
        empty_in.mkdir()
        proc = run(["bootstrap", "--input", str(empty_in),
                    "--output", str(empty_out), "--work", str(empty_work)])
        result, err = None, "result.json not written"
        try:
            result = json.loads((empty_out / "result.json").read_text("utf-8"))
            err = None
        except Exception as exc:  # noqa: BLE001
            result, err = None, str(exc)
        ok2 = proc.returncode == 0 and err is None and result is not None \
            and result.get("status") == "insufficient_evidence" \
            and result.get("case_id")
        passed.append(check("empty input -> insufficient_evidence", ok2,
                            result.get("status") if result else err))

        # 3. 坏 JSON
        bad_in = base / "bad_in"
        bad_out = base / "bad_out"
        bad_work = base / "bad_work"
        bad_in.mkdir()
        (bad_in / "case.json").write_text("{ not json !!!", encoding="utf-8")
        (bad_in / "paper.pdf").write_bytes(b"%PDF-1.4 fake")
        proc = run(["bootstrap", "--input", str(bad_in),
                    "--output", str(bad_out), "--work", str(bad_work)])
        try:
            result = json.loads((bad_out / "result.json").read_text("utf-8"))
        except Exception as exc:  # noqa: BLE001
            result, err = None, str(exc)
        ok3 = proc.returncode == 0 and result is not None \
            and result.get("status") == "input_error"
        passed.append(check("bad JSON -> input_error", ok3,
                            result.get("status") if result else err))

        # 4. 最小合法案例全链路
        good_in = base / "good_in"
        good_out = base / "good_out"
        good_work = base / "good_work"
        good_in.mkdir()
        (good_in / "case.json").write_text(json.dumps({
            "case_id": "case-test-001",
            "output_contract": {"answer": None, "reproducibility": None,
                                "parameters": None},
        }), encoding="utf-8")
        (good_in / "task.md").write_text("# 复现任务\n", encoding="utf-8")
        (good_in / "paper.pdf").write_bytes(b"%PDF-1.4 fake content")
        proc = run(["bootstrap", "--input", str(good_in),
                    "--output", str(good_out), "--work", str(good_work)])
        proc2 = run(["ledger", "--input", str(good_in), "--work", str(good_work)])
        proc3 = run(["verify", "--input", str(good_in),
                     "--output", str(good_out), "--work", str(good_work)])
        ok4 = proc.returncode == 0 and proc2.returncode == 0 \
            and proc3.returncode == 0
        passed.append(check("minimal case bootstrap/ledger/verify", ok4,
                            f"rc={proc.returncode},{proc2.returncode},{proc3.returncode}"))

        # 5. 容差比较确定性
        t1 = run(["tolerance", "--paper", "0.912", "--observed", "0.905",
                  "--tol", "0.01", "--mode", "abs"])
        t2 = run(["tolerance", "--paper", "0.912", "--observed", "0.905",
                  "--tol", "0.01", "--mode", "abs"])
        ok5 = t1.returncode == 0 and t1.stdout == t2.stdout and '"within": true' in t1.stdout
        passed.append(check("tolerance compare deterministic", ok5))

    n_fail = passed.count(False)
    print(f"\nselftest: {len(passed) - n_fail}/{len(passed)} passed")
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())
