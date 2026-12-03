#!/usr/bin/env python3
"""selftest.py -- 自检：契约校验 + 三种异常输入降级 + 标定正确性。

纯标准库。默认跑全部单元自测；也可用 --output 指定一份 result.json 做契约校验。
退出码 0 表示全部通过，非 0 表示存在失败项。

用法：
    python3 -B scripts/selftest.py
    python3 -B scripts/selftest.py --output /app/output/result.json
"""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
BOOTSTRAP = HERE / "bootstrap.py"
CALIBRATE = HERE / "calibrate.py"
STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")

failures = []


def check(name, cond, detail=""):
    tag = "PASS" if cond else "FAIL"
    print("%s %s%s" % (tag, name, ("" if cond else " -- " + detail)))
    if not cond:
        failures.append(name)
    return cond


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def validate_result(path):
    path = Path(path)
    ok = True
    if not path.exists():
        return check("result 存在", False, str(path))
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return check("result 为合法 JSON", False, str(exc))
    if not isinstance(data, dict):
        return check("result 为对象", False)
    ok &= check("case_id 为字符串", isinstance(data.get("case_id"), str))
    ok &= check("status 合法", data.get("status") in STATUSES,
                "got %r" % data.get("status"))
    ok &= check("sources 为数组", isinstance(data.get("sources"), list))
    unc = data.get("uncertainty")
    ok &= check("uncertainty 三数组齐备",
                isinstance(unc, dict)
                and all(isinstance(unc.get(k), list)
                        for k in ("not_reported", "conflicts", "low_confidence")))
    ok &= check("pending_human 为数组", isinstance(data.get("pending_human"), list))
    ok &= check("change_log 为数组", isinstance(data.get("change_log"), list))
    for src in data.get("sources") or []:
        if not (isinstance(src, dict) and src.get("locator") and src.get("quote")):
            ok &= check("sources 项含 locator+quote", False, json.dumps(src, ensure_ascii=False))
            break
    return ok


def run_bootstrap(tmp, files=None, input_exists=True):
    inp = Path(tmp) / "in"
    out = Path(tmp) / "out"
    work = Path(tmp) / "work"
    inp.mkdir(parents=True, exist_ok=True)
    for name, content in (files or {}).items():
        (inp / name).write_text(content, encoding="utf-8")
    if not input_exists:
        import shutil
        shutil.rmtree(inp, ignore_errors=True)
    r = run([sys.executable, "-B", str(BOOTSTRAP),
             "--input", str(inp), "--output", str(out), "--work", str(work)])
    return r, out / "result.json", inp


def test_empty_dir():
    with tempfile.TemporaryDirectory() as tmp:
        r, result, _ = run_bootstrap(tmp)
        ok = r.returncode == 0 and validate_result(result)
        data = json.loads(result.read_text(encoding="utf-8-sig"))
        ok &= check("空目录降级为 input_error", data.get("status") == "input_error",
                    "got %r" % data.get("status"))
        return ok


def test_bad_json():
    with tempfile.TemporaryDirectory() as tmp:
        r, result, _ = run_bootstrap(tmp, files={"case.json": "{not json"})
        ok = r.returncode == 0 and validate_result(result)
        data = json.loads(result.read_text(encoding="utf-8-sig"))
        ok &= check("坏 JSON 降级为 input_error", data.get("status") == "input_error",
                    "got %r" % data.get("status"))
        return ok


def test_missing_input():
    with tempfile.TemporaryDirectory() as tmp:
        r, result, _ = run_bootstrap(tmp, input_exists=False)
        ok = r.returncode == 0 and validate_result(result)
        data = json.loads(result.read_text(encoding="utf-8-sig"))
        ok &= check("缺输入降级为 input_error", data.get("status") == "input_error",
                    "got %r" % data.get("status"))
        return ok


def test_good_contract():
    contract = {
        "answer": {"axis": None, "units": []},
        "extra_notes": None,
        "x_scale": "linear",
    }
    case = {"case_id": "case-1", "output_contract": contract}
    files = {
        "case.json": json.dumps(case, ensure_ascii=False),
        "task.md": "# 示例任务",
        "fig.png": "\x89PNG\r\n\x1a\n" + ("0" * 32),
    }
    with tempfile.TemporaryDirectory() as tmp:
        r, result, _ = run_bootstrap(tmp, files=files)
        ok = r.returncode == 0 and validate_result(result)
        data = json.loads(result.read_text(encoding="utf-8-sig"))
        ok &= check("有材料时为 partial", data.get("status") == "partial",
                    "got %r" % data.get("status"))
        ok &= check("契约字段原样保留",
                    "answer" in data and "extra_notes" in data and "x_scale" in data)
        ok &= check("嵌套契约形状镜像", isinstance(data.get("answer"), dict)
                    and data["answer"].get("axis") is None
                    and data["answer"].get("units") == [])
        return ok


def test_calibrate():
    payload = {
        "x_axis": {"scale": "linear",
                   "ticks": [{"value": 0, "pixel": 100}, {"value": 10, "pixel": 500}]},
        "y_axis": {"scale": "log",
                   "ticks": [{"value": 0.1, "pixel": 600}, {"value": 10, "pixel": 200}]},
        "points": [{"id": "p1", "px": 300, "py": 400}],
    }
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "c.json"
        f.write_text(json.dumps(payload), encoding="utf-8")
        r = run([sys.executable, "-B", str(CALIBRATE), "--file", str(f)])
        ok = r.returncode == 0
        if not ok:
            return check("calibrate 退出码 0", False, r.stderr)
        data = json.loads(r.stdout)
        pt = data["points"][0]
        ok &= check("线性轴映射正确", abs(pt["x"] - 5.0) < 1e-6, "x=%r" % pt["x"])
        ok &= check("对数轴映射正确", abs(pt["y"] - 1.0) < 1e-6, "y=%r" % pt["y"])
        x = data["axes"]["x"]
        ok &= check("线性轴残差为 0", x["max_abs_rel_err"] < 1e-9,
                    "err=%r" % x["max_abs_rel_err"])
        return ok


def main(argv=None):
    ap = argparse.ArgumentParser(description="Skill 自检")
    ap.add_argument("--output", help="额外校验一份 result.json（文件或目录）")
    args = ap.parse_args(argv)

    print("== 单元自测 ==")
    all_ok = True
    all_ok &= test_calibrate()
    all_ok &= test_empty_dir()
    all_ok &= test_bad_json()
    all_ok &= test_missing_input()
    all_ok &= test_good_contract()

    if args.output:
        print("== 契约校验 ==")
        out = Path(args.output)
        if out.is_dir():
            out = out / "result.json"
        all_ok &= validate_result(out)

    print("== 汇总 ==")
    if failures:
        print("失败项：%s" % ", ".join(failures))
    print("全部通过" if all_ok else "存在失败")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
