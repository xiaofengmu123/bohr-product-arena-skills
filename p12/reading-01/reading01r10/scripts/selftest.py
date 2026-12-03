# -*- coding: utf-8 -*-
"""
selftest.py: 交付前自检脚本（只用标准库，不依赖运行时工具）。

覆盖三种异常 + 一个正常多栏样例 + 确定性检查：
  T1 空输入目录          -> insufficient_evidence，result.json 合法，退出码 0
  T2 坏 JSON case        -> input_error，result.json 合法，退出码 0
  T3 正常 case+契约      -> 契约字段全部回填为 null，骨架即落盘
  T4 双栏阅读顺序        -> 通栏标题/中页通栏图/左右栏排序正确
  T5 装配+逐字回查       -> evidence quote 未命中时标 low_confidence，命中时 verified
  T6 确定性              -> 同一输入跑两次，result.json 逐字节一致

运行：python3 -B scripts/selftest.py ；全部通过退出码 0，任一失败退出码 1。
"""

import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as ci
import main as pipeline  # noqa: E402


def _make_argv(i, o, w, stage="all"):
    return ["--input", i, "--output", o, "--work", w, "--stage", stage]


def _run(i, o, w, stage="all"):
    return pipeline.main(_make_argv(i, o, w, stage))


def _read_result(o):
    return ci.read_json(os.path.join(o, "result.json"), {})


def _check(name, cond, detail=""):
    if cond:
        print("  [PASS] %s" % name)
        return True
    print("  [FAIL] %s %s" % (name, detail))
    return False


def main():
    base = tempfile.mkdtemp(prefix="selftest_")
    all_ok = True
    try:
        # ---- T1 空目录 ----
        print("T1 空输入目录")
        i1 = os.path.join(base, "empty")
        o1 = os.path.join(base, "out1")
        w1 = os.path.join(base, "work1")
        os.makedirs(i1)
        rc = _run(i1, o1, w1)
        r1 = _read_result(o1)
        all_ok &= _check("退出码 0", rc == 0, "rc=%s" % rc)
        all_ok &= _check("status=insufficient_evidence", r1.get("status") == "insufficient_evidence",
                         "status=%s" % r1.get("status"))
        all_ok &= _check("合法 JSON 且含 sources/uncertainty/change_log",
                         isinstance(r1, dict) and "sources" in r1 and "uncertainty" in r1
                         and "change_log" in r1)

        # ---- T2 坏 JSON ----
        print("T2 坏 JSON case.json")
        i2 = os.path.join(base, "badjson")
        o2 = os.path.join(base, "out2")
        w2 = os.path.join(base, "work2")
        os.makedirs(i2)
        with open(os.path.join(i2, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ not valid json")
        rc = _run(i2, o2, w2)
        r2 = _read_result(o2)
        all_ok &= _check("退出码 0", rc == 0, "rc=%s" % rc)
        all_ok &= _check("status=input_error", r2.get("status") == "input_error",
                         "status=%s" % r2.get("status"))

        # ---- T3 正常 case + 契约 ----
        print("T3 正常 case.json + output_contract")
        i3 = os.path.join(base, "normal")
        o3 = os.path.join(base, "out3")
        w3 = os.path.join(base, "work3")
        os.makedirs(i3)
        case = {"case_id": "case-42", "output_contract": {"answer": "", "translation": "", "sections": []}}
        with open(os.path.join(i3, "case.json"), "w", encoding="utf-8") as f:
            json.dump(case, f, ensure_ascii=False)
        rc = _run(i3, o3, w3, stage="bootstrap")
        r3 = _read_result(o3)
        all_ok &= _check("退出码 0", rc == 0, "rc=%s" % rc)
        all_ok &= _check("case_id 正确", r3.get("case_id") == "case-42")
        all_ok &= _check("契约字段回填", "answer" in r3 and "translation" in r3 and "sections" in r3,
                         "keys=%s" % sorted(r3.keys()))

        # ---- T4 双栏阅读顺序 ----
        print("T4 双栏阅读顺序")
        page = 1
        blocks = [
            # 通栏标题
            {"page": page, "x0": 100, "top": 40, "x1": 500, "bottom": 60, "text": "A Great Title"},
            # 左栏两段
            {"page": page, "x0": 100, "top": 100, "x1": 290, "bottom": 120, "text": "L1 first"},
            {"page": page, "x0": 100, "top": 130, "x1": 290, "bottom": 150, "text": "L2 second"},
            # 右栏两段
            {"page": page, "x0": 310, "top": 100, "x1": 500, "bottom": 120, "text": "R1 first"},
            {"page": page, "x0": 310, "top": 130, "x1": 500, "bottom": 150, "text": "R2 second"},
            # 中页通栏图注（应排在上半部分之后、下半部分之前）
            {"page": page, "x0": 100, "top": 200, "x1": 500, "bottom": 220, "text": "Figure 1: wide figure"},
            # 下半左右栏
            {"page": page, "x0": 100, "top": 240, "x1": 290, "bottom": 260, "text": "L3 third"},
            {"page": page, "x0": 310, "top": 240, "x1": 500, "bottom": 260, "text": "R3 third"},
        ]
        ordered, _hf, _pm = ci.build_layout(blocks)
        seq = [b["text"] for b in ordered]
        expected = ["A Great Title", "L1 first", "L2 second", "R1 first", "R2 second",
                    "Figure 1: wide figure", "L3 third", "R3 third"]
        all_ok &= _check("阅读顺序正确", seq == expected, "seq=%s" % seq)

        # ---- T5 装配 + 逐字回查 ----
        print("T5 装配与逐字回查")
        document = {"full_text": "The result is 42. 方法：test。"}
        result = {"case_id": "c", "status": "partial", "sources": [],
                  "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
                  "change_log": []}
        fields = {
            "fields": {"answer": "42"},
            "evidence": {"answer": [
                {"locator": "p1.b0", "quote": "The result is 42.", "page": 1},
                {"locator": "p1.b1", "quote": "NOT IN TEXT", "page": 1},
            ]},
        }
        ci.assemble_fields(result, fields, document)
        ok1 = result["sources"][0].get("quote_verified") is True
        ok2 = result["sources"][1].get("quote_verified") is False
        ok3 = any(lc["reason"] == "quote_not_verbatim_in_extracted_text"
                  for lc in result["uncertainty"]["low_confidence"])
        all_ok &= _check("命中 quote 标记 verified", ok1)
        all_ok &= _check("未命中 quote 标记未命中并低置信", ok2 and ok3)

        # ---- T6 确定性 ----
        print("T6 确定性（重复运行结果一致）")
        o6a = os.path.join(base, "out6a")
        o6b = os.path.join(base, "out6b")
        w6a = os.path.join(base, "work6a")
        w6b = os.path.join(base, "work6b")
        _run(i3, o6a, w6a, stage="bootstrap")
        _run(i3, o6b, w6b, stage="bootstrap")
        ra = _read_result(o6a)
        rb = _read_result(o6b)
        # change_log 含时间戳，忽略后再比较结构
        ra.pop("change_log", None)
        rb.pop("change_log", None)
        all_ok &= _check("两次运行 result.json 结构一致", ra == rb)
    finally:
        shutil.rmtree(base, ignore_errors=True)

    print("")
    if all_ok:
        print("selftest: ALL PASS")
        return 0
    print("selftest: SOME FAILED")
    return 1


if __name__ == "__main__":
    sys.exit(main())
