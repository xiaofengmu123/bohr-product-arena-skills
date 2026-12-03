#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — minimal end-to-end fixture for the academic paper writing skill.

Creates a temporary case.json (with an output_contract), a task.md, a material
file, and a small manuscript, then runs init -> evidence -> check -> merge and
verifies that result.json is valid, contract-complete, and reaches status
"complete" for a clean fixture.

Exit code 0 means the skill's scripts pass the full pipeline.
"""

from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def main() -> int:
    report = core_impl.selfcheck()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
