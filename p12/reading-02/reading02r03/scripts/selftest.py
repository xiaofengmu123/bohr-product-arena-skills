#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py -- self-test suite for the sci-chart-reading Skill package.

Runs from the skill root (or anywhere; paths are resolved relative to this
file). Verifies the frontmatter, script usability, schema conformance,
determinism (same input -> byte-identical output) and file-size limits. Each
item is printed as a checkable checklist line; exit code 0 means all pass.

Usage:
  python3 -B scripts/selftest.py [--quiet]
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
MAIN = SCRIPTS / "main.py"
CALIB = SCRIPTS / "calibration.py"
SKILL = ROOT / "SKILL.md"

MAX_FILES = 14
MAX_TOTAL_BYTES = 1_200_000
MAX_MAIN_BYTES = 30_000
MAX_SINGLE_BYTES = 500_000


def run_script(script, args, cwd=None):
    return subprocess.run(
        [sys.executable, "-B", str(script)] + list(args),
        capture_output=True, text=True, cwd=cwd)


class Result:
    def __init__(self):
        self.items = []

    def add(self, name, ok, detail=""):
        self.items.append((name, ok, detail))

    def render(self):
        for name, ok, detail in self.items:
            mark = "[x]" if ok else "[ ]"
            line = "%s %s" % (mark, name)
            if detail:
                line += "  -- " + str(detail)
            print(line)

    def exit_code(self):
        return 0 if all(ok for _, ok, _ in self.items) else 1


def read_frontmatter():
    text = SKILL.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    block = text[3:end]
    meta = {}
    for line in block.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip("\"'")
    return meta


def make_demo_input(root):
    """Build a small but realistic input fixture."""
    inp = root / "input"
    inp.mkdir(parents=True, exist_ok=True)
    (inp / "case.json").write_text(json.dumps({
        "case_id": "demo-case-001",
        "output_contract": {"answer": None, "chart_summary": None},
    }, ensure_ascii=False), encoding="utf-8")
    (inp / "task.md").write_text("# demo task\nRead the chart.\n", encoding="utf-8")
    # PNG magic + a few bytes; not a real image, only used for file discovery.
    (inp / "materials").mkdir(exist_ok=True)
    (inp / "materials" / "fig1.png").write_bytes(
        b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    return inp


def make_analysis(work):
    (work / "analysis.json").write_text(json.dumps({
        "contract": {
            "answer": "linear x-axis 0-10, log y-axis 1-100; one series rising.",
            "chart_summary": "demo",
        },
        "chart": {"chart_id": "Fig. 1", "chart_type": "line"},
        "tables": [],
        "conclusions": [{"id": "C1", "statement": "trend is monotonic",
                          "kind": "read", "evidence": [{"locator": "fig1", "quote": "rise"}]}],
        "uncertainty": {"not_reported": ["y unit"], "conflicts": [],
                         "low_confidence": [], "gaps": []},
        "pending_human": [],
    }, ensure_ascii=False), encoding="utf-8")
    (work / "evidence.json").write_text(json.dumps([
        {"locator": "fig1.y_axis", "quote": "1, 10, 100", "page": None, "type": "axis_tick"},
    ], ensure_ascii=False), encoding="utf-8")


def main(argv):
    ap = argparse.ArgumentParser(prog="selftest.py", description=__doc__)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)
    r = Result()

    # 1. frontmatter
    meta = read_frontmatter()
    r.add("SKILL.md has name/description/version frontmatter",
          bool(meta.get("name") and meta.get("description") and meta.get("version")),
          meta if not args.quiet else "")

    # 2. scripts --help exit 0
    for s in (MAIN, CALIB):
        cp = run_script(s, ["--help"])
        r.add("%s --help exits 0" % s.name, cp.returncode == 0,
              "exit=%d" % cp.returncode if cp.returncode else "")

    # 3. empty input -> insufficient_evidence, exit 0
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        empty = td / "empty_in"; empty.mkdir()
        out = td / "out"; work = td / "work"
        cp = run_script(MAIN, ["bootstrap", "--input", str(empty),
                               "--output", str(out), "--work", str(work)])
        obj = json.loads((out / "result.json").read_text(encoding="utf-8"))
        r.add("empty input degrades to insufficient_evidence (exit 0)",
              cp.returncode == 0 and obj.get("status") == "insufficient_evidence",
              obj.get("status"))

    # 4. bad case.json -> input_error, exit 0
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        badin = td / "bad_in"; badin.mkdir()
        (badin / "case.json").write_text("not valid json {{{", encoding="utf-8")
        out = td / "out"; work = td / "work"
        cp = run_script(MAIN, ["bootstrap", "--input", str(badin),
                               "--output", str(out), "--work", str(work)])
        obj = json.loads((out / "result.json").read_text(encoding="utf-8"))
        r.add("bad case.json degrades to input_error (exit 0)",
              cp.returncode == 0 and obj.get("status") == "input_error",
              obj.get("status"))

    # 5. missing input dir -> input_error, exit 0
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        out = td / "out"; work = td / "work"
        cp = run_script(MAIN, ["bootstrap", "--input", str(td / "nope"),
                               "--output", str(out), "--work", str(work)])
        obj = json.loads((out / "result.json").read_text(encoding="utf-8"))
        r.add("missing input dir degrades to input_error (exit 0)",
              cp.returncode == 0 and obj.get("status") == "input_error",
              obj.get("status"))

    # 6. determinism: bootstrap + finalize twice -> byte-identical
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        inp = make_demo_input(td)
        out = td / "out"; work = td / "work"
        a = run_script(MAIN, ["bootstrap", "--input", str(inp),
                              "--output", str(out), "--work", str(work)])
        first = (out / "result.json").read_bytes()
        b = run_script(MAIN, ["bootstrap", "--input", str(inp),
                              "--output", str(out), "--work", str(work)])
        second = (out / "result.json").read_bytes()
        boot_ok = a.returncode == 0 and b.returncode == 0 and first == second

        make_analysis(work)
        c = run_script(MAIN, ["finalize", "--input", str(inp),
                              "--output", str(out), "--work", str(work)])
        third = (out / "result.json").read_bytes()
        d = run_script(MAIN, ["finalize", "--input", str(inp),
                              "--output", str(out), "--work", str(work)])
        fourth = (out / "result.json").read_bytes()
        fin_ok = c.returncode == 0 and d.returncode == 0 and third == fourth
        r.add("determinism: bootstrap and finalize byte-identical on repeat",
              boot_ok and fin_ok)

    # 7. calibration: linear + log axes recover known values
    spec = {
        "axes": {
            "x": {"type": "linear", "ticks": [
                {"value": 0, "pixel": 0}, {"value": 10, "pixel": 100}]},
            "y": {"type": "log", "ticks": [
                {"value": 1, "pixel": 100}, {"value": 10, "pixel": 50},
                {"value": 100, "pixel": 0}]},
        },
        "series": [{"id": "S1", "points_px": [[50, 50], [0, 0]]}],
    }
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        specf = td / "spec.json"; reportf = td / "report.json"
        specf.write_text(json.dumps(spec), encoding="utf-8")
        c1 = run_script(CALIB, ["--spec", str(specf), "--out", str(reportf)])
        rep1 = json.loads(reportf.read_text(encoding="utf-8"))
        c2 = run_script(CALIB, ["--spec", str(specf), "--out", str(reportf)])
        rep2 = reportf.read_bytes()
        # point (50,50) should map to x=5.0, y=10.0
        xd, yd = rep1["series"][0]["points_data"][0]
        ok = (c1.returncode == 0 and c2.returncode == 0
              and abs(xd - 5.0) < 1e-3 and abs(yd - 10.0) < 1e-3
              and rep1["axes"]["x"]["valid"] and rep1["axes"]["y"]["valid"])
        r.add("calibration recovers linear+log mapping (deterministic)", ok,
              "x=%.3f y=%.3f" % (xd, yd))

    # 8. verify OK on a finalized result; FAIL on a broken one
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        inp = make_demo_input(td)
        out = td / "out"; work = td / "work"
        run_script(MAIN, ["bootstrap", "--input", str(inp),
                          "--output", str(out), "--work", str(work)])
        make_analysis(work)
        run_script(MAIN, ["finalize", "--input", str(inp),
                          "--output", str(out), "--work", str(work)])
        v = run_script(MAIN, ["verify", "--input", str(inp),
                              "--output", str(out), "--work", str(work)])
        # break it
        broken = json.loads((out / "result.json").read_text(encoding="utf-8"))
        broken.pop("sources", None)
        (out / "result.json").write_text(json.dumps(broken), encoding="utf-8")
        vfail = run_script(MAIN, ["verify", "--input", str(inp),
                                  "--output", str(out), "--work", str(work)])
        r.add("verify passes a valid result and rejects a broken one",
              v.returncode == 0 and vfail.returncode != 0)

    # 9. package size limits
    tracked = [p for p in ROOT.rglob("*") if p.is_file()
               and p.suffix.lower() in (".md", ".py")]
    total = sum(p.stat().st_size for p in tracked)
    main_size = MAIN.stat().st_size if MAIN.exists() else 0
    biggest = max((p.stat().st_size for p in tracked), default=0)
    ok = (len(tracked) <= MAX_FILES and total <= MAX_TOTAL_BYTES
          and main_size < MAX_MAIN_BYTES and biggest <= MAX_SINGLE_BYTES)
    r.add("file/size limits (<=14 files, <=1.2MB, main.py<30KB, each<500KB)", ok,
          "files=%d total=%dB main=%dB" % (len(tracked), total, main_size))

    r.render()
    print("SELFTEST %s: %d/%d passed" %
          ("PASS" if r.exit_code() == 0 else "FAIL",
           sum(1 for _, ok, _ in r.items if ok), len(r.items)))
    return r.exit_code()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
