# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：合成数据端到端 + CLI 冒烟 + 确定性验证。

运行：python3 -B scripts/selftest.py
退出码 0 = 通过；非 0 = 存在失败项（打印 FAIL 行）。
只用标准库，不联网，不依赖 Harness 工具；合成输入仅用于验证脚本本身，
不代表任何正式案例。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core_impl as ci  # noqa: E402

HERE = Path(__file__).resolve().parent
MAIN = HERE / "main.py"

# 固定假时钟，保证字节级确定性验证
os.environ["SKILL_FAKE_TIME"] = "2026-01-02T03:04:05+00:00"


def run_py(args, cwd=None):
    return subprocess.run(
        [sys.executable, "-B", str(MAIN), *args],
        cwd=str(cwd or HERE),
        capture_output=True,
        text=True,
    )


def check(name, cond, detail=""):
    if cond:
        print(f"PASS {name}")
        return True
    print(f"FAIL {name} {detail}")
    return False


def make_synthetic_case(tmp: Path, kind="two-column"):
    """构造一个合成 case（仅测试脚本，非正式案例）。"""
    inp = tmp / "input"
    out = tmp / "output"
    work = tmp / "work"
    inp.mkdir(parents=True)
    out.mkdir(parents=True)
    work.mkdir(parents=True)
    case = {
        "case_id": "synthetic-001",
        "output_contract": {
            "answer": "string",
            "extracted_title": "string",
            "key_number": "number",
        },
    }
    (inp / "case.json").write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
    (inp / "task.md").write_text(
        "# 合成任务\n解析材料并回答，给出 locator + 逐字 quote。\n", encoding="utf-8"
    )
    # 伪造 PDF 魔数（仅用于发现逻辑，脚本不解 PDF）
    (inp / "paper.pdf").write_bytes(b"%PDF-1.7\nsynthetic\n")

    # 双栏合成块：左栏标题块 + 跨栏标题 + 左右栏内容 + 页脚页码
    blocks = [
        {"page": 1, "x0": 72, "top": 60, "x1": 540, "bottom": 80, "text": "Title of the Synthetic Paper", "source": "pdf-text"},
        {"page": 1, "x0": 72, "top": 90, "x1": 540, "bottom": 110, "text": "1 Introduction", "source": "pdf-text"},
        {"page": 1, "x0": 72, "top": 115, "x1": 280, "bottom": 135, "text": "Left column paragraph one.", "source": "pdf-text"},
        {"page": 1, "x0": 330, "top": 115, "x1": 540, "bottom": 135, "text": "Right column paragraph one.", "source": "pdf-text"},
        {"page": 1, "x0": 72, "top": 140, "x1": 280, "bottom": 160, "text": "Left column paragraph two.", "source": "pdf-text"},
        {"page": 1, "x0": 330, "top": 140, "x1": 540, "bottom": 160, "text": "Right column paragraph two.", "source": "pdf-text"},
        {"page": 1, "x0": 300, "top": 740, "x1": 330, "bottom": 760, "text": "1", "source": "pdf-text"},
    ]
    (work / "blocks.jsonl").write_text(
        "\n".join(json.dumps(b, ensure_ascii=False) for b in blocks) + "\n",
        encoding="utf-8",
    )
    return inp, out, work


def main():
    all_ok = True
    tmp = Path(tempfile.mkdtemp(prefix="skill-selftest-"))
    print(f"tmp={tmp}")

    # 1) CLI 帮助
    r = run_py(["--help"])
    all_ok &= check("cli_help", r.returncode == 0, r.stderr[:200])
    for sub in ("bootstrap", "layout", "finalize", "verify", "run", "import-blocks", "import-text"):
        r = run_py([sub, "--help"])
        all_ok &= check(f"cli_help_{sub}", r.returncode == 0, r.stderr[:200])

    # 2) 空目录 -> insufficient_evidence
    empty = tmp / "empty_input"
    empty.mkdir()
    r = run_py(["bootstrap", "--input", str(empty), "--output", str(tmp / "o_empty"), "--work", str(tmp / "w_empty")])
    res = json.loads((tmp / "o_empty" / "result.json").read_text(encoding="utf-8"))
    all_ok &= check("empty_input", r.returncode == 0 and res["status"] == "input_error", res.get("status"))

    # 3) 坏 JSON -> input_error（不崩溃）
    bad = tmp / "bad_input"
    bad.mkdir()
    (bad / "case.json").write_text("{ not json", encoding="utf-8")
    (bad / "paper.pdf").write_bytes(b"%PDF-1.7\n")
    r = run_py(["bootstrap", "--input", str(bad), "--output", str(tmp / "o_bad"), "--work", str(tmp / "w_bad")])
    res = json.loads((tmp / "o_bad" / "result.json").read_text(encoding="utf-8"))
    all_ok &= check("bad_json", r.returncode == 0 and res["status"] == "input_error", res.get("status"))

    # 4) 完整合成流程
    inp, out, work = make_synthetic_case(tmp)
    r = run_py(["bootstrap", "--input", str(inp), "--output", str(out), "--work", str(work)])
    res = json.loads((out / "result.json").read_text(encoding="utf-8"))
    all_ok &= check("bootstrap_partial", r.returncode == 0 and res["status"] == "partial", res.get("status"))
    plan = json.loads((work / "plan.json").read_text(encoding="utf-8"))
    all_ok &= check("plan_contract", plan["contract_fields"] == ["answer", "extracted_title", "key_number"])

    r = run_py(["layout", "--input", str(inp), "--output", str(out), "--work", str(work)])
    all_ok &= check("layout_ok", r.returncode == 0, r.stderr[:300])
    dm = json.loads((out / "document_model.json").read_text(encoding="utf-8"))
    # 阅读顺序：跨栏标题后应左栏两段再右栏两段（直接验证核心函数）
    blocks, _berrs, _meta = ci.load_blocks(work)
    ordered, _marg, _info = ci.reading_order(blocks)
    body_texts = [b["text"] for b in ordered]
    all_ok &= check(
        "reading_order",
        body_texts.index("Left column paragraph one.") < body_texts.index("Right column paragraph one.")
        and body_texts.index("Left column paragraph two.") < body_texts.index("Right column paragraph two."),
        str(body_texts),
    )
    all_ok &= check("sections_detected", any("Introduction" in s["title"] for s in dm["sections"]), "no section")
    all_ok &= check("page_number_separated", any(m["is_page_number"] for m in dm["meta"]["page_numbers"]), "no page number")

    # 5) fields.json -> finalize（locator 由脚本回填逐字 quote）
    full_text = (out / "full_text.md").read_text(encoding="utf-8")
    import re
    loc1 = re.search(r"p1\.c1\.b1", full_text).group(0)
    fields = {
        "fields": {
            "answer": {"value": "left before right", "status": "reported", "locator": loc1, "confidence": "high"},
            "extracted_title": {"value": "Title of the Synthetic Paper", "status": "reported", "locator": "p1.w.b1", "confidence": "high"},
            "key_number": {"value": None, "status": "not_reported"},
        }
    }
    (work / "fields.json").write_text(json.dumps(fields, ensure_ascii=False), encoding="utf-8")
    r = run_py(["finalize", "--input", str(inp), "--output", str(out), "--work", str(work)])
    all_ok &= check("finalize_ok", r.returncode == 0, r.stderr[:300])
    res = json.loads((out / "result.json").read_text(encoding="utf-8"))
    all_ok &= check("finalize_status", res["status"] == "partial", res.get("status"))
    all_ok &= check("finalize_quote", any(s.get("quote") == "Left column paragraph one." for s in res["sources"]), str(res["sources"]))
    all_ok &= check("uncertainty_not_reported", "key_number" in res["uncertainty"]["not_reported"], str(res["uncertainty"]))

    # 6) verify 通过
    r = run_py(["verify", "--input", str(inp), "--output", str(out), "--work", str(work)])
    all_ok &= check("verify_ok", r.returncode == 0, r.stdout[:300])

    # 7) 确定性：重跑 layout，比较 document_model.json
    before = (out / "document_model.json").read_bytes()
    run_py(["layout", "--input", str(inp), "--output", str(out), "--work", str(work)])
    after = (out / "document_model.json").read_bytes()
    all_ok &= check("deterministic_layout", before == after, "layout differs across runs")

    # 8) 整文件 JSON 数组回退（非严格 JSONL）
    arr_work = tmp / "w_arr"
    arr_work.mkdir()
    (arr_work / "blocks.jsonl").write_text(
        json.dumps([{"page": 1, "x0": 72, "top": 60, "x1": 540, "bottom": 80, "text": "Arr", "source": "pdf-text"}]),
        encoding="utf-8",
    )
    blocks, berr, _ = ci.load_blocks(arr_work)
    all_ok &= check("whole_file_json_fallback", len(blocks) == 1 and blocks[0]["text"] == "Arr", str(berr))

    print()
    print("selftest:", "ALL PASS" if all_ok else "HAS FAILURES")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
