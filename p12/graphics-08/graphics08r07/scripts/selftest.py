#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检，退出码 0 为通过（鲁棒性覆盖加强版）。

覆盖场景（对应本版「鲁棒性」定向强化）：
  1) 正常案例：完整流水线 + 契约字段 + SVG 可解析 + 证据 locator/quote；
  2) 空输入目录：合法 insufficient_evidence，不抛异常；
  3) 坏 case.json：解析失败被记录，仍落盘 result.json；
  4) 坏材料 JSON：记录错误但不崩溃；
  5) 超大文件：超过护栏上限触发前缀解析/截断记录；
  6) 缺误差列/缺 n 列：如实降级为 partial，不臆造图元；
  7) 缺 case.json（仅数据文件）：仍能出图，case_id=unknown；
  8) 坏编码文件：编码回退，不崩；
  9) case.json 内嵌数据：dict 行按表头字段名解析；
  10) 缺参数：无子命令打印帮助退出 0，未知子命令不崩。

只依赖 Python 标准库，可跨平台（Windows / Linux）运行。
"""
import json
import os
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core_impl as C  # noqa: E402

FAILS = []


def check(cond, msg):
    if not cond:
        FAILS.append(msg)
        print("  [FAIL] %s" % msg)
    else:
        print("  [ ok ] %s" % msg)


def write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False)


def make_case(root, **kw):
    data_dir = os.path.join(root, "input")
    os.makedirs(data_dir, exist_ok=True)
    case = {"case_id": "demo-bio-count",
            "task": "生物实验样本计数与误差线：绘制各组菌落计数柱状图（SEM 误差线，标注 n）",
            "output_contract": ["case_id", "primary_outputs", "editable_source_files",
                                "export_files", "provenance", "status", "sources",
                                "uncertainty", "pending_human", "change_log"],
            "materials": ["counts.csv"]}
    case.update(kw)
    write_json(os.path.join(data_dir, "case.json"), case)
    write(os.path.join(data_dir, "task.md"),
          "# 科研绘图｜S04｜生物实验样本计数与误差线\n\n绘制柱状图并标注误差线与 n。\n")
    write(os.path.join(data_dir, "counts.csv"),
          "group,count,sem,n\n对照组,120,8,6\n处理A,85,6,6\n处理B,150,11,6\n")
    return data_dir


def run(data_dir, root):
    out = os.path.join(root, "output")
    work = os.path.join(root, "work")
    res = C.run_pipeline(data_dir, out, work)
    return out, work, res


def test_normal():
    print("== 用例1：正常演示案例 ==")
    with tempfile.TemporaryDirectory() as td:
        data_dir = make_case(td)
        out, work, res = run(data_dir, td)
        result_path = os.path.join(out, "result.json")
        result = C.read_json_safe(result_path).get("data")
        check(result is not None, "result.json 可解析")
        for f in ("case_id", "status", "primary_outputs", "editable_source_files",
                  "export_files", "provenance", "evidence_map", "sources",
                  "uncertainty", "pending_human", "change_log", "robustness"):
            check(f in result, "result.json 含字段 %s" % f)
        check(result.get("case_id") == "demo-bio-count", "case_id 正确")
        check("degradation_level" in result.get("robustness", {}),
              "robustness 含 degradation_level")
        svg = os.path.join(out, "figure.svg")
        check(os.path.exists(svg), "figure.svg 已生成")
        inv = C.svg_inventory(svg) if os.path.exists(svg) else {}
        check(inv.get("parsed"), "figure.svg 可解析")
        check(inv.get("bars", 0) >= 3, "图中至少 3 根柱")
        check(inv.get("errorbars", 0) >= 3, "图中至少 3 条误差线")
        check(inv.get("n_labels", 0) >= 3, "图中至少 3 处 n 标注")
        evs = result.get("evidence_map", [])
        check(len(evs) >= 3, "证据条目 >= 3")
        check(all(e.get("locator") and e.get("quote") for e in evs),
              "每条证据都带 locator + 逐字 quote")
        issues, warnings = C.validate_result(result_path, out)
        check(not issues, "validate 无错误（warnings=%d）" % len(warnings))
        for p in ("plan.json", "figure_model.json", "evidence_map.json"):
            check(os.path.exists(os.path.join(work, p)), "中间表示已产出 %s" % p)


def test_empty():
    print("== 用例2：空输入目录 ==")
    with tempfile.TemporaryDirectory() as td:
        data_dir = os.path.join(td, "input")
        os.makedirs(data_dir, exist_ok=True)
        out, work, res = run(data_dir, td)
        check(res.get("status") == "insufficient_evidence",
              "空输入返回 insufficient_evidence: %s" % res.get("status"))
        check(os.path.exists(os.path.join(out, "result.json")), "空输入仍落盘 result.json")
        check(res.get("uncertainty"), "空输入写明 uncertainty")


def test_bad_case_json():
    print("== 用例3：坏 case.json ==")
    with tempfile.TemporaryDirectory() as td:
        data_dir = os.path.join(td, "input")
        os.makedirs(data_dir, exist_ok=True)
        write(os.path.join(data_dir, "case.json"), '{"case_id": "bad", ')
        write(os.path.join(data_dir, "counts.csv"), "group,count,sem,n\na,10,1,3\n")
        out, work, res = run(data_dir, td)
        check(os.path.exists(os.path.join(out, "result.json")), "坏 case.json 仍落盘 result.json")
        check(res.get("status") in ("partial", "complete"),
              "坏 case.json 不阻塞数据出图: %s" % res.get("status"))
        joined = json.dumps(res.get("degradations", []), ensure_ascii=False)
        check("case.json" in joined, "case.json 解析失败被记录到 degradations")


def test_bad_material_json():
    print("== 用例4：坏材料 JSON ==")
    with tempfile.TemporaryDirectory() as td:
        data_dir = os.path.join(td, "input")
        os.makedirs(data_dir, exist_ok=True)
        write_json(os.path.join(data_dir, "case.json"),
                   {"case_id": "badmat", "materials": ["broken.json"]})
        write(os.path.join(data_dir, "broken.json"), "{ this is not valid json")
        out, work, res = run(data_dir, td)
        check(os.path.exists(os.path.join(out, "result.json")), "坏材料 JSON 仍落盘 result.json")
        check(res.get("status") in ("partial", "insufficient_evidence"),
              "坏材料 JSON 不崩溃: %s" % res.get("status"))


def test_oversized_file():
    print("== 用例5：超大文件前缀解析 ==")
    with tempfile.TemporaryDirectory() as td:
        data_dir = make_case(td)
        big = os.path.join(data_dir, "big.csv")
        with open(big, "wb") as fh:
            fh.write(b"group,count,sem,n\n")
            for i in range(300000):
                fh.write(("g%d,%d,1,3\n" % (i, i % 100)).encode("ascii"))
        out, work, res = run(data_dir, td)
        check(os.path.exists(os.path.join(out, "result.json")), "超大文件仍落盘 result.json")
        check(res.get("status") in ("partial", "complete"), "超大文件不崩溃")
        joined = json.dumps(res.get("degradations", []), ensure_ascii=False)
        check("超过上限" in joined or "前缀" in joined, "超大文件截断被记录")


def test_missing_error_and_n():
    print("== 用例6：缺误差列 / 缺 n 列 ==")
    with tempfile.TemporaryDirectory() as td:
        data_dir = make_case(td)
        write(os.path.join(data_dir, "counts.csv"), "group,count\na,10\nb,20\n")
        out, work, res = run(data_dir, td)
        svg = os.path.join(out, "figure.svg")
        check(os.path.exists(svg), "缺误差列仍出图")
        check(res.get("status") == "partial", "缺误差/n 诚实降级 partial: %s" % res.get("status"))
        check(any("误差" in u.get("item", "") for u in res.get("uncertainty", [])),
              "缺误差写入 uncertainty")
        inv = C.svg_inventory(svg) if os.path.exists(svg) else {}
        check(inv.get("errorbars", 0) == 0, "缺误差不臆造误差线")


def test_missing_case_json():
    print("== 用例7：缺 case.json（仅数据文件） ==")
    with tempfile.TemporaryDirectory() as td:
        data_dir = os.path.join(td, "input")
        os.makedirs(data_dir, exist_ok=True)
        write(os.path.join(data_dir, "counts.csv"), "group,mean,sd,n\na,10,1,5\nb,20,2,5\n")
        out, work, res = run(data_dir, td)
        check(res.get("case_id") == "unknown", "缺 case.json 时 case_id=unknown")
        check(os.path.exists(os.path.join(out, "figure.svg")), "缺 case.json 仍能出图")


def test_bad_encoding():
    print("== 用例8：坏编码文件（GBK 字节） ==")
    with tempfile.TemporaryDirectory() as td:
        data_dir = make_case(td)
        write_json(os.path.join(data_dir, "case.json"),
                   {"case_id": "enc", "materials": ["gbk.csv"]})
        with open(os.path.join(data_dir, "gbk.csv"), "wb") as fh:
            fh.write("组别,计数,标准误,n\n甲,10,1,3\n乙,20,2,3\n".encode("gb18030"))
        out, work, res = run(data_dir, td)
        check(os.path.exists(os.path.join(out, "result.json")), "坏编码仍落盘 result.json")
        check(res.get("status") in ("partial", "complete"), "坏编码不崩溃: %s" % res.get("status"))


def test_embedded_data():
    print("== 用例9：case.json 内嵌数据 ==")
    with tempfile.TemporaryDirectory() as td:
        data_dir = os.path.join(td, "input")
        os.makedirs(data_dir, exist_ok=True)
        write_json(os.path.join(data_dir, "case.json"), {
            "case_id": "embedded",
            "data": [{"group": "A", "count": 10, "sem": 1, "n": 4},
                     {"group": "B", "count": 20, "sem": 2, "n": 4}],
        })
        out, work, res = run(data_dir, td)
        check(res.get("case_id") == "embedded", "内嵌数据 case_id 正确")
        svg = os.path.join(out, "figure.svg")
        check(os.path.exists(svg), "内嵌数据仍出图")
        inv = C.svg_inventory(svg) if os.path.exists(svg) else {}
        check(inv.get("bars", 0) >= 2, "内嵌数据按 dict 行正确解析出 2 根柱")


def test_cli_no_args():
    print("== 用例10：缺参数（--help 与未知子命令） ==")
    import subprocess
    main_py = os.path.join(HERE, "main.py")
    r1 = subprocess.run([sys.executable, "-B", main_py], capture_output=True)
    check(r1.returncode == 0, "--help 路径（无子命令）退出码 0")
    r2 = subprocess.run([sys.executable, "-B", main_py, "no_such_cmd"],
                        capture_output=True)
    check(r2.returncode != 0, "未知子命令退出非 0（argparse 标准行为）")


def main():
    for fn in (test_normal, test_empty, test_bad_case_json, test_bad_material_json,
               test_oversized_file, test_missing_error_and_n, test_missing_case_json,
               test_bad_encoding, test_embedded_data, test_cli_no_args):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            FAILS.append("%s 异常: %s" % (fn.__name__, exc))
            print("  [FAIL] %s 异常: %s" % (fn.__name__, exc))
    print("\n%s" % ("全部通过" if not FAILS else "存在 %d 个失败项" % len(FAILS)))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
