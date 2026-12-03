#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sci-figure-reading 自检脚本：空输入/坏 JSON/缺参数/超大文件/标定正确性/契约校验。

不依赖任何第三方库，也不做网络或模型调用；直接 import 同目录的 main 与
axis_calibration 模块，在临时目录内构造输入并断言结果。全部通过退出码 0，
任一失败退出码 1。运行时由 Agent 在 Skill 根目录执行：

    python3 -B scripts/selftest.py

本脚本只检验工程正确性，不生成也不断言任何正式案例答案。
"""

import argparse
import json
import os
import shutil
import sys
import tempfile

import main as M
import axis_calibration as AC

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
_OVERSIZED = b"x" * (M.MAX_FILE_BYTES + 1)


def make_tree(spec):
    root = tempfile.mkdtemp(prefix="sfr-selftest-")
    for rel, content in spec.items():
        full = os.path.join(root, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        mode = "wb" if isinstance(content, bytes) else "w"
        kwargs = {} if isinstance(content, bytes) else {"encoding": "utf-8"}
        with open(full, mode, **kwargs) as fh:
            fh.write(content)
    return root


def run_bootstrap(root):
    inp = os.path.join(root, "input")
    outp = os.path.join(root, "output")
    work = os.path.join(root, "work")
    rc = M.cmd_bootstrap(argparse.Namespace(input=inp, output=outp, work=work))
    result_path = os.path.join(outp, "result.json")
    manifest_path = os.path.join(work, "manifest.json")
    with open(result_path, "r", encoding="utf-8") as fh:
        result = json.load(fh)
    with open(manifest_path, "r", encoding="utf-8") as fh:
        manifest = json.load(fh)
    return rc, result, manifest, (inp, outp, work)


def assert_true(cond, msg):
    if not cond:
        raise AssertionError(msg)


def test_empty_input():
    root = make_tree({})
    rc, result, _manifest, _paths = run_bootstrap(root)
    assert_true(rc == 0, "empty input: bootstrap must exit 0")
    assert_true(result["status"] == "insufficient_evidence", "empty input status")
    assert_true(result["case_id"] is None, "empty input case_id")
    assert_true(isinstance(result["uncertainty"]["not_reported"], list), "uncertainty arrays")
    shutil.rmtree(root, ignore_errors=True)
    return "empty input -> insufficient_evidence, exit 0"


def test_bad_json():
    root = make_tree({"input/case.json": "{ this is not json"})
    rc, result, _m, _p = run_bootstrap(root)
    assert_true(rc == 0, "bad json: bootstrap must exit 0")
    assert_true(result["status"] == "input_error", "bad json status")
    assert_true(any("parse failed" in e for e in result["errors"]), "bad json error recorded")
    shutil.rmtree(root, ignore_errors=True)
    return "bad case.json -> input_error with recorded error"


def test_missing_case_json():
    root = make_tree({"input/task.md": "# task\n", "input/figure.png": _PNG})
    rc, result, _m, _p = run_bootstrap(root)
    assert_true(rc == 0, "missing case.json: bootstrap must exit 0")
    assert_true(result["status"] == "input_error", "missing case.json status")
    assert_true("answer" in result, "default contract field answer")
    shutil.rmtree(root, ignore_errors=True)
    return "missing case.json (with materials) -> input_error + default contract"


def test_oversized_file():
    root = make_tree({
        "input/case.json": '{"case_id": "c1", "output_contract": {"answer": "str"}}',
        "input/big.bin": _OVERSIZED,
    })
    rc, result, manifest, _p = run_bootstrap(root)
    assert_true(rc == 0, "oversized: bootstrap must exit 0")
    assert_true(result["status"] == "insufficient_evidence", "oversized only -> no materials")
    assert_true(any("oversized" in d for d in result["degradations"]), "oversized degradation recorded")
    kinds = [f["kind"] for f in manifest["files"] if f["lower"] == "big.bin"]
    assert_true(kinds and kinds[0] == "skipped:oversized", "oversized kind in manifest")
    shutil.rmtree(root, ignore_errors=True)
    return "oversized file -> skipped and recorded, exit 0"


def test_normal_contract():
    root = make_tree({
        "input/case.json": json.dumps({
            "case_id": "case-x",
            "output_contract": {
                "answer": "str",
                "extracted_series": {"type": "array"},
                "notes": [],
            },
        }),
        "input/task.md": "# task\n",
        "input/figure.png": _PNG,
        "input/table.tsv": "x\ty\n1\t2\n",
    })
    rc, result, manifest, paths = run_bootstrap(root)
    assert_true(rc == 0, "normal: bootstrap exit 0")
    assert_true(result["status"] == "partial", "normal: skeleton status partial")
    assert_true(result["case_id"] == "case-x", "normal: case_id preserved")
    assert_true(result["answer"] is None, "normal: answer default null")
    assert_true(result["extracted_series"] == [], "normal: array field default []")
    assert_true(result["notes"] == [], "normal: list field default []")
    assert_true("sources" in result and "change_log" in result and "pending_human" in result,
                "normal: contract meta keys present")
    assert_true(manifest["material_count"] >= 2, "normal: materials counted")
    # verify on the intact skeleton must pass
    vrc = M.cmd_verify(argparse.Namespace(input=paths[0], output=paths[1]))
    assert_true(vrc == 0, "normal: verify exit 0")
    # break a contract field -> verify must fail
    del result["extracted_series"]
    with open(os.path.join(paths[1], "result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    vrc2 = M.cmd_verify(argparse.Namespace(input=paths[0], output=paths[1]))
    assert_true(vrc2 != 0, "broken contract -> verify must exit non-zero")
    shutil.rmtree(root, ignore_errors=True)
    return "normal contract -> skeleton + verify pass/fail both correct"


def test_convert_linear():
    data = {
        "x_axis": {"scale": "linear", "unit": "mM",
                   "anchors": [{"pixel": 100, "value": 0}, {"pixel": 500, "value": 100}]},
        "y_axes": {"left": {"scale": "linear", "unit": "mV",
                            "anchors": [{"pixel": 400, "value": 0}, {"pixel": 0, "value": 10}]}},
        "points": [{"pixel_x": 300, "pixel_y": 200, "label": "p1"}],
    }
    out = AC.cmd_convert(data)
    p = out["points"][0]
    assert_true(abs(p["data_x"] - 50.0) < 1e-6, "linear x conversion")
    assert_true(abs(p["data_y"] - 5.0) < 1e-6, "linear y conversion (y-down pixel)")
    assert_true(p["x_unit"] == "mM" and p["y_unit"] == "mV", "units preserved")
    return "linear 2D pixel->data conversion correct"


def test_convert_log():
    data = {
        "x_axis": {"scale": "linear", "unit": "",
                   "anchors": [{"pixel": 0, "value": 0}, {"pixel": 100, "value": 100}]},
        "y_axis": {"scale": "log", "unit": "a.u.",
                   "anchors": [{"pixel": 400, "value": 1}, {"pixel": 0, "value": 100}]},
        "points": [{"pixel_x": 50, "pixel_y": 200}],
    }
    out = AC.cmd_convert(data)
    p = out["points"][0]
    assert_true(abs(p["data_y"] - 10.0) < 1e-6, "log y conversion: pixel200 -> 10 (geometric midpoint)")
    return "log axis conversion correct (not treated as linear)"


def test_convert_dual_axis():
    data = {
        "x_axis": {"scale": "linear", "anchors": [{"pixel": 0, "value": 0}, {"pixel": 100, "value": 1}]},
        "y_axes": {
            "left": {"scale": "linear", "unit": "mV",
                     "anchors": [{"pixel": 100, "value": 0}, {"pixel": 0, "value": 10}]},
            "right": {"scale": "log", "unit": "%",
                      "anchors": [{"pixel": 100, "value": 1}, {"pixel": 0, "value": 100}]},
        },
        "points": [
            {"pixel_x": 50, "pixel_y": 50, "y_axis": "left", "label": "L"},
            {"pixel_x": 50, "pixel_y": 50, "y_axis": "right", "label": "R"},
        ],
    }
    out = AC.cmd_convert(data)
    left = out["points"][0]
    right = out["points"][1]
    assert_true(abs(left["data_y"] - 5.0) < 1e-6, "dual left y")
    assert_true(abs(right["data_y"] - 10.0) < 1e-6, "dual right log y: pixel50 -> 10")
    return "dual-axis left/right series matched to correct scale"


def test_detect_axis():
    lin = AC.cmd_detect_axis({"values": [0, 25, 50, 75, 100]})
    assert_true(lin["scale"] == "linear", "linear detection")
    logv = AC.cmd_detect_axis({"values": [1, 10, 100, 1000]})
    assert_true(logv["scale"] == "log", "log detection")
    lin_px = AC.cmd_detect_axis({"values": [0, 10, 20, 30], "pixels": [100, 200, 300, 400]})
    assert_true(lin_px["scale"] == "linear", "pixel-fit linear detection")
    log_px = AC.cmd_detect_axis({"values": [1, 10, 100], "pixels": [0, 100, 200]})
    assert_true(log_px["scale"] == "log", "pixel-fit log detection")
    return "axis-type discrimination linear/log (value & pixel basis) correct"


def test_help_flags():
    # 三个入口的 --help 都要能解析且退出码语义为 0。
    for module, argv in ((M, ["--help"]), (M, ["bootstrap", "--help"]), (M, ["verify", "--help"])):
        try:
            module.build_parser().parse_args(argv)
        except SystemExit as exc:
            assert_true(exc.code == 0, "%s --help exit 0" % module.__name__)
    for argv in (["--help"], ["convert", "--help"], ["detect-axis", "--help"]):
        try:
            AC.main(argv)
        except SystemExit as exc:
            assert_true(exc.code == 0, "axis_calibration %s exit 0" % argv[0])
    return "--help flags parse with exit 0"


TESTS = [
    ("empty input", test_empty_input),
    ("bad json", test_bad_json),
    ("missing case.json", test_missing_case_json),
    ("oversized file", test_oversized_file),
    ("normal contract + verify", test_normal_contract),
    ("convert linear", test_convert_linear),
    ("convert log", test_convert_log),
    ("convert dual-axis", test_convert_dual_axis),
    ("detect-axis", test_detect_axis),
    ("--help flags", test_help_flags),
]


def main():
    failures = 0
    for name, fn in TESTS:
        try:
            note = fn()
            print("PASS  %-28s %s" % (name, note))
        except Exception as exc:  # 任何断言/异常都计为失败并继续
            failures += 1
            print("FAIL  %-28s %s" % (name, exc))
    print("-" * 72)
    print("selftest: %d/%d passed" % (len(TESTS) - failures, len(TESTS)))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
