#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检（仅标准库，退出码 0 为通过）。

覆盖场景：
  A 空输入目录         → insufficient_evidence 骨架，退出码 0
  B 坏 JSON case.json  → 记录 error，不崩溃，退出码 0
  C 坏编码（latin-1）  → 回退解码成功
  D 缺参数/未知参数    → 缺省指向 /input /app/output /app/work
  E 超大文本文件       → 读取被拒绝并给出明确错误，不 OOM
  F 全链路（合成小案例）→ scaffold → render(SVG) → finalize → validate 通过
  G 确定性/重复运行    → 同一输入两次 scaffold 结构一致（时间戳除外）
  H CLI 帮助           → main.py --help 退出码 0

自检在系统临时目录中自建夹具，不写 /app/output、不依赖外部输入。
"""
import json
import os
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core as C  # noqa: E402
import main as M  # noqa: E402

PASS = []
FAIL = []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
    else:
        FAIL.append((name, detail))


def tmp_case(tmp, case_content=None, extra_files=None):
    """在 tmp 下建一个隔离的 input/out/work 结构。"""
    base = tempfile.mkdtemp(prefix="case_", dir=tmp)
    inp = os.path.join(base, "input")
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    os.makedirs(inp)
    os.makedirs(out)
    os.makedirs(work)
    if case_content is not None:
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            if isinstance(case_content, str):
                f.write(case_content)
            else:
                json.dump(case_content, f, ensure_ascii=False)
    for rel, content in (extra_files or {}).items():
        p = os.path.join(inp, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        mode = "wb" if isinstance(content, bytes) else "w"
        kw = {} if isinstance(content, bytes) else {"encoding": "utf-8"}
        with open(p, mode, **kw) as f:
            f.write(content)
    return inp, out, work


def run_main(args):
    """调用 main.main(argv)，返回退出码；捕获异常则视为失败。"""
    try:
        return M.main(args)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 0
    except Exception as e:  # noqa: BLE001
        return "exception:{}".format(e)


def test_empty_input(tmp):
    inp, out, work = tmp_case(tmp)
    rc = run_main(["scaffold", "--input", inp, "--out", out, "--work", work])
    check("A1 empty input exit 0", rc == 0, str(rc))
    rp = os.path.join(out, "result.json")
    check("A2 result.json exists", os.path.isfile(rp))
    if os.path.isfile(rp):
        res = json.load(open(rp, encoding="utf-8"))
        check("A3 status insufficient_evidence",
              res.get("status") == "insufficient_evidence", str(res.get("status")))
        check("A4 case_id present", bool(res.get("case_id")), str(res.get("case_id")))
        check("A5 unified fields present",
              all(k in res for k in ("sources", "uncertainty", "pending_human",
                                     "errors", "degradations", "change_log",
                                     "runtime")),
              str(sorted(res.keys())))


def test_bad_json(tmp):
    inp, out, work = tmp_case(tmp, case_content="{not valid json")
    rc = run_main(["scaffold", "--input", inp, "--out", out, "--work", work])
    check("B1 bad JSON exit 0", rc == 0, str(rc))
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("B2 error recorded", any("JSON" in e or "unreadable" in e
                                   for e in res.get("errors", [])),
          str(res.get("errors")))
    check("B3 case_id fallback unknown", res.get("case_id") == "unknown",
          str(res.get("case_id")))
    check("B4 status insufficient_evidence",
          res.get("status") == "insufficient_evidence")


def test_bad_encoding(tmp):
    # 仅用 latin-1 可编码字符构造坏编码夹具（é 在 latin-1 内）
    payload = "caf\u00e9 and r\u00e9sum\u00e9 latin1 text".encode("latin-1")
    inp, out, work = tmp_case(tmp, extra_files={"notes.md": payload})
    text, err = C.read_text_robust(os.path.join(inp, "notes.md"))
    check("C1 bad encoding fallback decodes", err is None and "caf\u00e9" in text,
          "err={} text={!r}".format(err, text[:30] if text else None))


def test_default_params(tmp):
    ap = M.build_parser()
    a = ap.parse_args(["scaffold"])
    check("D1 --input default", a.input == C.DEFAULT_INPUT, str(a.input))
    check("D2 --out default", a.out == C.DEFAULT_OUTPUT, str(a.out))
    check("D3 --work default", a.work == C.DEFAULT_WORK, str(a.work))


def test_oversized(tmp):
    big = os.path.join(tmp, "big.json")
    with open(big, "wb") as f:
        f.write(b"x" * (C.MAX_TEXT_BYTES + 1))
    text, err = C.read_text_robust(big)
    check("E1 oversized rejected", text is None and "exceeds" in err, str(err))


def test_full_pipeline(tmp):
    case = {
        "case_id": "case-demo-001",
        "title": "demo",
        "output_contract": {
            "figures": {"type": "list", "required": True},
            "style_config": {"type": "object", "required": True},
            "asset_mapping": {"type": "object", "required": True},
        },
        "materials": ["/input/fig1.png"],
    }
    inp, out, work = tmp_case(tmp, case_content=case,
                              extra_files={"fig1.png": b"\x89PNG fake"})
    rc = run_main(["scaffold", "--input", inp, "--out", out, "--work", work])
    check("F1 scaffold exit 0", rc == 0, str(rc))
    style_path = os.path.join(work, "style_config.json")
    spec_path = os.path.join(work, "figure_spec.json")
    C.write_json(style_path, C.default_style())
    spec = C.default_spec()
    spec["figures"] = [{
        "figure_id": "fig1", "source_ref": os.path.join(inp, "fig1.png"),
        "width": 600, "height": 300, "title": "demo",
        "objects": [
            {"id": "n1", "class": "node", "label": "Enzyme", "x": 150, "y": 150,
             "evidence_ids": ["ev_1"]},
            {"id": "n2", "class": "target", "label": "Product", "x": 420, "y": 150,
             "evidence_ids": ["ev_2"]},
        ],
        "relations": [
            {"id": "r1", "from": "n1", "to": "n2", "kind": "arrow",
             "label": "catalyzes", "evidence_ids": ["ev_3"]},
        ],
        "counts": {"node": 2},
        "preserve": ["direction", "node_count", "labels"],
    }]
    C.write_json(spec_path, spec)
    rc = run_main(["render", "--input", inp, "--out", out, "--work", work,
                   "--spec", spec_path, "--style", style_path])
    check("F2 render exit 0", rc == 0, str(rc))
    svg_path = os.path.join(out, "fig1.svg")
    check("F3 SVG produced", os.path.isfile(svg_path))
    if os.path.isfile(svg_path):
        ET.parse(svg_path)  # 可解析才算过
        check("F4 SVG valid XML", True)
        raw = open(svg_path, encoding="utf-8").read()
        check("F5 data-object-id present", 'data-object-id="n1"' in raw)
        check("F6 data-evidence-id present", 'data-evidence-id="ev_1"' in raw)
    evidence = [
        {"id": "ev_1", "claim_kind": "object", "claim": "Enzyme node",
         "source_ref": os.path.join(inp, "fig1.png"),
         "locator": {"page": 1, "anchor": "node n1"},
         "quote": "Enzyme", "status": "confirmed", "basis": "vision",
         "maps_to": ["n1"]},
        {"id": "ev_2", "claim_kind": "object", "claim": "Product node",
         "source_ref": os.path.join(inp, "fig1.png"),
         "locator": {"page": 1, "anchor": "node n2"},
         "quote": "Product", "status": "confirmed", "basis": "vision",
         "maps_to": ["n2"]},
        {"id": "ev_3", "claim_kind": "relation", "claim": "catalyzes",
         "source_ref": os.path.join(inp, "fig1.png"),
         "locator": {"page": 1, "anchor": "edge r1"},
         "quote": "catalyzes", "status": "confirmed", "basis": "vision",
         "maps_to": ["r1"]},
    ]
    ev_path = os.path.join(work, "evidence_map.json")
    assets_path = os.path.join(work, "asset_mapping.json")
    C.write_json(ev_path, evidence)
    C.write_json(assets_path, C.default_asset_mapping())
    rp = os.path.join(out, "result.json")
    rc = run_main(["finalize", "--input", inp, "--out", out, "--work", work,
                   "--result", rp, "--evidence", ev_path, "--assets", assets_path,
                   "--style", style_path, "--spec", spec_path])
    check("F7 finalize exit 0", rc == 0, str(rc))
    rc = run_main(["validate", "--input", inp, "--result", rp,
                   "--output-dir", out])
    check("F8 validate exit 0", rc == 0, str(rc))
    res = json.load(open(rp, encoding="utf-8"))
    check("F9 contract keys backfilled",
          all(k in res for k in ("figures", "style_config", "asset_mapping")),
          str(sorted(res.keys())))
    check("F10 style_config.json delivered",
          os.path.isfile(os.path.join(out, "style_config.json")))
    check("F11 asset_mapping.json delivered",
          os.path.isfile(os.path.join(out, "asset_mapping.json")))
    check("F12 status complete", res.get("status") == "complete",
          str(res.get("status")))


def test_determinism(tmp):
    case = {"case_id": "case-det-001",
            "output_contract": {"figures": {"type": "list"}}}
    inp, out, work = tmp_case(tmp, case_content=case)
    run_main(["scaffold", "--input", inp, "--out", out, "--work", work])
    r1 = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    del r1["runtime"]["started_at"], r1["change_log"]
    run_main(["scaffold", "--input", inp, "--out", out, "--work", work])
    r2 = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    del r2["runtime"]["started_at"], r2["change_log"]
    check("G1 deterministic scaffold", r1 == r2)


def test_help(tmp):
    rc = run_main([])
    check("H1 --help exit 0", rc == 0, str(rc))


def main():
    tmp = tempfile.mkdtemp(prefix="selftest_")
    tests = [test_empty_input, test_bad_json, test_bad_encoding,
             test_default_params, test_oversized, test_full_pipeline,
             test_determinism, test_help]
    for t in tests:
        try:
            t(tmp)
        except Exception as e:  # noqa: BLE001
            FAIL.append((t.__name__, "{}: {}".format(type(e).__name__, e)))
    print("PASS: {}/{}".format(len(PASS), len(PASS) + len(FAIL)))
    for name in PASS:
        print("  ok  {}".format(name))
    for name, detail in FAIL:
        print("FAIL  {}  ({})".format(name, detail))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
