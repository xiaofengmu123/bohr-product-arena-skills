#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""定稿与校验脚本（纯标准库）。

读取 main.py 写出的 result.json 骨架，合并 Agent 阶段产出的主产物
（draft.md / analysis.md 等），按输出契约补齐字段、判断 status、
追加 change_log 与 runtime，并做 schema 自检。可重复执行。
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

REQUIRED_KEYS = [
    'case_id', 'status', 'output_contract', 'deliverables', 'evidence_map',
    'sources', 'source_conflicts', 'uncertainty', 'pending_human',
    'limitations', 'errors', 'degradations', 'change_log', 'runtime',
]
VALID_STATUS = {'ok', 'partial', 'insufficient_evidence', 'input_error'}
MAIN_PRODUCT_HINTS = re.compile(
    r'(?i)^(draft|analysis|report|manuscript|notes|conclusion)\.(md|txt|json)$')


def now_iso():
    return time.strftime('%Y-%m-%dT%H:%M:%S%z')


def load_result(path):
    with open(path, 'r', encoding='utf-8') as fh:
        return json.load(fh)


def discover_deliverables(out_dir):
    out = Path(out_dir)
    items = []
    if not out.exists():
        return items
    for p in sorted(out.rglob('*')):
        if not p.is_file():
            continue
        rel = str(p.relative_to(out)).replace(os.sep, '/')
        if rel == 'result.json':
            continue
        items.append({
            'path': rel,
            'size_bytes': p.stat().st_size,
            'is_main_product': bool(MAIN_PRODUCT_HINTS.match(p.name)),
        })
    return items


def decide_status(result):
    if result.get('status') in VALID_STATUS and result.get('_status_override'):
        return result['status']
    # 尊重 Agent 明确给出的 status，但以证据为硬约束校正
    status = result.get('status')
    if status not in VALID_STATUS:
        status = 'partial'
    n_sources_ok = sum(1 for s in result.get('sources', []) if s.get('status') == 'ok')
    n_facts = len(result.get('evidence_map', []))
    if n_sources_ok == 0 and not result.get('sources'):
        return 'insufficient_evidence'
    if n_facts == 0 and result.get('errors'):
        return 'input_error'
    if n_facts == 0:
        return 'insufficient_evidence'
    if result.get('errors'):
        return 'partial'
    if result.get('degradations'):
        return 'partial'
    if not result.get('_status_override'):
        return 'ok' if any(d.get('is_main_product') for d in result.get('deliverables', [])) else 'partial'
    return status


def main(argv=None):
    t0 = time.time()
    ap = argparse.ArgumentParser(description='finalize and validate result.json')
    ap.add_argument('--input', default=os.environ.get('SKILL_INPUT', '/input'))
    ap.add_argument('--output', default=os.environ.get('SKILL_OUTPUT', '/app/output'))
    ap.add_argument('--work', default=os.environ.get('SKILL_WORK', '/app/work'))
    ap.add_argument('--status', default=None,
                    help='explicit status override (ok/partial/insufficient_evidence/input_error)')
    args = ap.parse_args(argv)

    out = Path(args.output)
    result_path = out / 'result.json'
    if not result_path.exists():
        # 骨架缺失：写最小合法结果，诚实标注
        result = {k: ([] if k not in ('case_id', 'status') else None)
                  for k in REQUIRED_KEYS}
        result['case_id'] = 'unknown'
        result['status'] = 'input_error'
        result['output_contract'] = {}
        result['change_log'] = [{
            'time': now_iso(), 'step': 'finalize',
            'action': 'result.json missing; wrote minimal valid result',
            'reason': 'avoid leaving no result artifact',
        }]
        result['errors'] = ['result.json not found at finalize time']
        result['runtime'] = {'started_at': now_iso(), 'seconds': 0.0}
        out.mkdir(parents=True, exist_ok=True)
        with open(result_path, 'w', encoding='utf-8') as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
        print('wrote minimal result.json (input_error)')
        return 0

    result = load_result(result_path)

    # 补齐缺失键（null / []），保留未知键
    for k in REQUIRED_KEYS:
        result.setdefault(k, None if k in ('case_id', 'status') else
                          ({} if k == 'output_contract' else
                           ({'started_at': None, 'seconds': 0} if k == 'runtime' else [])))

    if args.status in VALID_STATUS:
        result['_status_override'] = True
        result['status'] = args.status

    # 发现产出物
    result['deliverables'] = discover_deliverables(out)

    # 冲突 -> 待人工核对
    if result.get('source_conflicts'):
        result.setdefault('pending_human', [])
        ph = set(result['pending_human'])
        ph.add('source_conflicts found; verify conflicting values against original before citing')
        result['pending_human'] = sorted(ph)

    # 主产物缺失时如实标注
    if not any(d.get('is_main_product') for d in result.get('deliverables', [])):
        result.setdefault('limitations', [])
        result['limitations'].append(
            'no main product (draft.md/analysis.md) found; evidence table only')

    # 二进制材料未解析时如实标注
    if result.get('degradations'):
        result.setdefault('limitations', [])
        result['limitations'].append(
            'some inputs were not parsed (see degradations); no values fabricated from them')

    # 状态判定
    result['status'] = decide_status(result)
    result.pop('_status_override', None)

    # 运行时与 change_log
    started = result.get('runtime', {}).get('started_at') or now_iso()
    result['runtime'] = {'started_at': started,
                         'seconds': round(time.time() - t0, 2)}
    result['change_log'] = list(result.get('change_log', [])) + [{
        'time': now_iso(), 'step': 'finalize',
        'action': 'finalize.py validated schema and set status=%s' % result['status'],
        'reason': 'enforce output contract before delivery',
    }]

    # 写回
    with open(result_path, 'w', encoding='utf-8') as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)

    # schema 自检
    ok = (isinstance(result, dict) and result.get('case_id')
          and result.get('status') in VALID_STATUS
          and isinstance(result.get('evidence_map'), list)
          and isinstance(result.get('sources'), list))
    print(json.dumps({
        'case_id': result.get('case_id'), 'status': result.get('status'),
        'deliverables': result.get('deliverables'),
        'schema_valid': ok,
    }, ensure_ascii=False, indent=2))
    return 0 if ok else 2


if __name__ == '__main__':
    sys.exit(main())
