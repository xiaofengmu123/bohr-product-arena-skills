#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检（退出码 0 为通过）。

覆盖鲁棒性变体的关键场景：空输入、坏 JSON、坏编码、超大文件、缺参数、
SVG 局部最小替换、连续版本保护、产物可打开性校验。
只依赖标准库；失败时打印明确断言并退出非零。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core as C  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS  %-42s %s" % (name, detail))
    else:
        FAIL += 1
        print("FAIL  %-42s %s" % (name, detail))


def run_cli(args, cwd):
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run([sys.executable, "-B",
                           os.path.join(HERE, "main.py")] + args,
                          cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120,
                          env=env)


def main():
    tmp = tempfile.mkdtemp(prefix="sci-figure-patch-selftest-")
    try:
        # 1. 空输入目录：scaffold 不崩溃，写出合法 partial
        empty = os.path.join(tmp, "empty")
        os.makedirs(os.path.join(empty, "input"))
        os.makedirs(os.path.join(empty, "output"))
        os.makedirs(os.path.join(empty, "work"))
        r = run_cli(["scaffold", "--input", os.path.join(empty, "input"),
                     "--out", os.path.join(empty, "output"),
                     "--work", os.path.join(empty, "work")], empty)
        res_path = os.path.join(empty, "output", "result.json")
        res = C.read_json(res_path)[0] if os.path.exists(res_path) else None
        check("empty_input_scaffold", r.returncode == 0 and res is not None)
        check("empty_input_status", res is not None and res.get("status") == "partial")
        check("empty_input_uncertainty",
              res is not None and any("case.json" in str(u.get("item", ""))
                                      for u in res.get("uncertainty", [])))

        # 2. 坏 JSON：不崩溃，记录降级
        bad = os.path.join(tmp, "bad")
        os.makedirs(os.path.join(bad, "input"))
        os.makedirs(os.path.join(bad, "output"))
        os.makedirs(os.path.join(bad, "work"))
        with open(os.path.join(bad, "input", "case.json"), "w",
                  encoding="utf-8") as fh:
            fh.write('{"case_id": "x", broken')
        r = run_cli(["scaffold", "--input", os.path.join(bad, "input"),
                     "--out", os.path.join(bad, "output"),
                     "--work", os.path.join(bad, "work")], bad)
        bres = C.read_json(os.path.join(bad, "output", "result.json"))[0]
        check("bad_json_no_crash", r.returncode == 0 and bres is not None)
        check("bad_json_recorded", bres is not None and
              any("bad_json" in str(d.get("reason", ""))
                  for d in bres.get("degradations", [])))

        # 3. 坏编码（GBK 字节）读取不崩溃
        gbk = os.path.join(tmp, "gbk")
        os.makedirs(gbk)
        gpath = os.path.join(gbk, "notes.md")
        with open(gpath, "wb") as fh:
            fh.write("病例：对照组".encode("gbk"))
        text, enc, warn = C.read_text(gpath)
        check("gbk_decode", text is not None and "对照组" in text,
              "enc=%s" % enc)

        # 4. 超大文件跳过
        big = os.path.join(tmp, "big.md")
        with open(big, "w", encoding="utf-8") as fh:
            fh.write("x" * (C.MAX_TEXT_BYTES + 10))
        t2, _e2, w2 = C.read_text(big)
        check("oversized_skip", t2 is None and w2.startswith("oversized"))

        # 5. 缺参数：--help 退出 0
        r = run_cli(["--help"], tmp)
        check("help_exit0", r.returncode == 0)

        # 6. SVG 局部最小替换 + 版本保护
        svg_case = os.path.join(tmp, "svg")
        os.makedirs(os.path.join(svg_case, "input"))
        os.makedirs(os.path.join(svg_case, "output"))
        os.makedirs(os.path.join(svg_case, "work"))
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100">\n'
               '  <text id="a" x="10" y="20">Old Label</text>\n'
               '  <text id="b" x="10" y="40">Keep Me</text>\n'
               '  <rect id="r" x="0" y="0" width="5" height="5" fill="#ff0000"/>\n'
               '</svg>\n')
        src = os.path.join(svg_case, "input", "figure.svg")
        with open(src, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(svg)
        plan = {"source": "figure.svg", "label": "fix label",
                "edits": [
                    {"op": "set_text", "target": {"id": "a"},
                     "value": "New Label"},
                    {"op": "set_attr", "target": {"id": "r"}, "attr": "fill",
                     "value": "#00ff00"},
                ]}
        plan_path = os.path.join(svg_case, "work", "edit_plan.json")
        C.save_json(plan_path, plan)
        r = run_cli(["edit", "--input", os.path.join(svg_case, "input"),
                     "--out", os.path.join(svg_case, "output"),
                     "--work", os.path.join(svg_case, "work"),
                     "--plan", plan_path], svg_case)
        out_svg = os.path.join(svg_case, "output", "figure.svg")
        out_text = C.read_text(out_svg)[0]
        check("svg_edit_exit0", r.returncode == 0 and out_text is not None)
        check("svg_text_changed", out_text is not None and "New Label" in out_text)
        check("svg_untouched_preserved", out_text is not None and
              "Keep Me</text>" in out_text and '<text id="b" x="10" y="40">' in out_text)
        check("svg_attr_changed", out_text is not None and 'fill="#00ff00"' in out_text)
        ET.fromstring(out_text)  # 可解析
        check("svg_parseable", True)
        # 版本保护：original 快照 + 当前版快照至少 2 条
        man = C.read_manifest(os.path.join(svg_case, "work"))
        check("version_manifest", len(man.get("versions", [])) >= 2,
              "versions=%d" % len(man.get("versions", [])))
        orig = os.path.join(svg_case, "output", "versions", "v0", "figure.svg")
        check("original_preserved", os.path.exists(orig) and
              C.read_text(orig)[0] == svg)

        # 7. 导出：环境可能无工具，接受 ok 或诚实 failed
        r = run_cli(["export", "--svg", out_svg,
                     "--out", os.path.join(svg_case, "output"),
                     "--work", os.path.join(svg_case, "work")], svg_case)
        check("export_no_crash", r.returncode == 0)
        recs = C.read_json(os.path.join(svg_case, "work",
                                        "export_records.json"))[0]
        check("export_records_honest",
              recs is not None and all("status" in x for x in recs.get("records", [])))

        # 8. merge + validate
        mres = os.path.join(svg_case, "output", "result.json")
        C.save_json(mres, C.make_skeleton({"case_id": "case-x",
                                           "output_contract": None}))
        C.save_json(mres, {"case_id": "case-x", "status": "partial",
                           "editable_source_files": [{"path": "figure.svg"}],
                           "_output_contract": None})
        r = run_cli(["merge", "--result", mres,
                     "--plan", plan_path,
                     "--work", os.path.join(svg_case, "work")], svg_case)
        check("merge_ok", r.returncode == 0)
        r = run_cli(["validate", "--result", mres,
                     "--output-dir", os.path.join(svg_case, "output")], svg_case)
        check("validate_svg_ok", r.returncode == 0)
        # 缺产物时 validate 应报错
        C.save_json(mres, {"case_id": "case-x", "status": "partial",
                           "editable_source_files": [{"path": "nope.svg"}],
                           "_output_contract": None})
        r = run_cli(["validate", "--result", mres,
                     "--output-dir", os.path.join(svg_case, "output")], svg_case)
        check("validate_missing_detected", r.returncode == 1)

        # 9. output_contract 回填：list-of-str 与 dict 两种形态
        sk1 = C.make_skeleton({"case_id": "c1",
                               "output_contract": ["case_id", "status",
                                                   "export_files"]})
        check("contract_list_fill",
              "export_files" in sk1 and isinstance(sk1["export_files"], list))
        sk2 = C.make_skeleton({"case_id": "c2",
                               "output_contract": {"result_file": "x",
                                                   "notes": "y"}})
        check("contract_dict_fill", "result_file" in sk2 and "notes" in sk2)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n%d passed, %d failed" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
