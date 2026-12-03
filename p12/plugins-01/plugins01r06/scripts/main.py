#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""证据抽取主脚本（纯标准库）。

职责：发现 /input 下的材料 -> 抽取带出处(locator)与逐字引文(quote)的事实 ->
生成证据表、证据映射、以及一份"先落盘"的 result.json 骨架。
本脚本确定性运行、无随机性，可重复执行得到一致结果。
"""
import argparse
import csv
import io
import json
import os
import re
import sys
import time
from pathlib import Path

MAX_FILE_BYTES = 2 * 1024 * 1024
TEXT_EXTS = {'.md', '.txt', '.text', '.csv', '.tsv', '.json', '.jsonl',
             '.rst', '.tex', '.yaml', '.yml', '.log', '.bib'}
BINARY_EXTS = {'.pdf', '.doc', '.docx', '.pptx', '.xlsx', '.xls',
               '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.svg',
               '.zip', '.gz', '.tar', '.7z', '.rar'}

NUM = r'[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?'
NUM_RE = re.compile(r'(?<![\w.])(' + NUM + r')(?![\w.])')
UNIT_RE = re.compile(
    r'(?i)\s*([%‰]|[A-Za-zμµ°×]{1,8}(?:/[A-Za-zμµ°]{1,8})?(?:[²³])?)')
CLAIM_SIGNALS = re.compile(
    r'(?i)\b(indicate[ds]?|show[n]?|suggest[s]?|found|findings?|observ[esd]?|'
    r'reveal[eds]?|demonstrat[esd]?|confirm[eds]?|support[s]?|correlat[esd]?|'
    r'associat[esd]?|increas[esd]?|decreas[esd]?|differ[s]?|significant|'
    r'effect|impact|caus[a-z]*|compared|measured|detected)\w*|'
    r'表明|显示|发现|认为|提示|相关|升高|降低|差异|显著|作用|影响|导致|支持|证实|测得|检出')
SENT_SPLIT_RE = re.compile(r'(?<=[。！？.!?])\s*|\n+')


def now_iso():
    return time.strftime('%Y-%m-%dT%H:%M:%S%z')


def read_text(p):
    """utf-8-sig 优先，坏编码降级，绝不抛异常。"""
    data = p.read_bytes()
    for enc in ('utf-8-sig', 'utf-8', 'gb18030', 'latin-1'):
        try:
            return data.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode('utf-8', errors='replace'), 'utf-8(replace)'


def parse_json(text):
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        return {'__json_error__': str(e)}


def norm_key(s, maxlen=24):
    """规范化度量键：去数字、去标点/下划线、只留字母/汉字。"""
    s = re.sub(r'[0-9]+', ' ', s or '')
    s = re.sub(r'[\W_]+', ' ', s, flags=re.UNICODE)
    toks = [t for t in s.lower().split() if t]
    return ' '.join(toks)[:maxlen]


def make_line_facts(text, relpath, kind='text'):
    """按行抽取数值事实 + 信号句事实。返回事实列表。"""
    facts = []
    for i, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        locator = '%s#L%d' % (relpath, i)
        # 数值事实：每个数字附带其后可能的单位与前置上下文（短窗口，避免跨指标误并）
        for m in NUM_RE.finditer(line):
            val = m.group(1)
            um = UNIT_RE.match(line[m.end():])
            unit = um.group(1).strip() if um else ''
            pre = line[max(0, m.start() - 12):m.start()]
            quote = line[:400]
            facts.append({
                'fact_id': None,
                'source': relpath,
                'locator': locator,
                'quote': quote,
                'value': val,
                'unit': unit,
                'key': norm_key(pre),
                'kind': 'number',
                'confidence': 'high' if unit else 'medium',
            })
        # 信号句事实（只取无数字的句子，避免与数值事实重复过多）
        if not NUM_RE.search(line) and CLAIM_SIGNALS.search(line):
            facts.append({
                'fact_id': None,
                'source': relpath,
                'locator': locator,
                'quote': line[:400],
                'value': None,
                'unit': None,
                'key': norm_key(line),
                'kind': 'claim',
                'confidence': 'medium',
            })
    return facts


def make_csv_facts(text, relpath):
    """CSV/TSV：逐行逐格抽取数值；key 取表头同列单元格。"""
    facts = []
    delim = '\t' if relpath.endswith('.tsv') else ','
    try:
        reader = list(csv.reader(io.StringIO(text), delimiter=delim))
    except csv.Error as e:
        return [{
            'fact_id': None, 'source': relpath,
            'locator': relpath + '#parse_error', 'quote': str(e),
            'value': None, 'unit': None, 'key': '',
            'kind': 'parse_error', 'confidence': 'low',
        }]
    header = [c.strip() for c in reader[0]] if reader else []
    for r, row in enumerate(reader[1:], 2):
        if not row:
            continue
        for c, cell in enumerate(row):
            cell = (cell or '').strip()
            if not cell:
                continue
            m = NUM_RE.fullmatch(cell)
            if m:
                colkey = header[c] if c < len(header) and header[c] else 'col%d' % (c + 1)
                facts.append({
                    'fact_id': None,
                    'source': relpath,
                    'locator': '%s#r%d:c%d' % (relpath, r, c + 1),
                    'quote': cell,
                    'value': m.group(1),
                    'unit': None,
                    'key': norm_key(colkey),
                    'kind': 'csv_cell',
                    'confidence': 'high',
                })
    return facts


def walk_json(obj, relpath, facts, pointer='$'):
    if isinstance(obj, dict):
        for k, v in obj.items():
            walk_json(v, relpath, facts, '%s.%s' % (pointer, k))
    elif isinstance(obj, list):
        for idx, v in enumerate(obj):
            walk_json(v, relpath, facts, '%s[%d]' % (pointer, idx))
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        facts.append({
            'fact_id': None, 'source': relpath,
            'locator': '%s#%s' % (relpath, pointer), 'quote': str(obj),
            'value': str(obj), 'unit': None,
            'key': norm_key(pointer), 'kind': 'json_value',
            'confidence': 'medium',
        })
    elif isinstance(obj, str):
        s = obj.strip()
        if re.fullmatch(NUM, s):
            facts.append({
                'fact_id': None, 'source': relpath,
                'locator': '%s#%s' % (relpath, pointer), 'quote': s,
                'value': s, 'unit': None,
                'key': norm_key(pointer), 'kind': 'json_value',
                'confidence': 'high',
            })
        else:
            m = NUM_RE.search(s)
            if m and len(s) <= 200 and UNIT_RE.match(s[m.end():]):
                facts.append({
                    'fact_id': None, 'source': relpath,
                    'locator': '%s#%s' % (relpath, pointer), 'quote': s,
                    'value': m.group(1), 'unit': UNIT_RE.match(s[m.end():]).group(1).strip(),
                    'key': norm_key(pointer), 'kind': 'json_string',
                    'confidence': 'medium',
                })


def discover(root):
    """扫描输入目录，返回文件记录列表；不假设固定文件名。"""
    root = Path(root)
    records = []
    if not root.exists():
        return records
    for p in sorted(root.rglob('*')):
        if not p.is_file():
            continue
        size = p.stat().st_size
        rel = str(p.relative_to(root)).replace(os.sep, '/')
        if size > MAX_FILE_BYTES:
            records.append({'path': str(p), 'rel': rel, 'status': 'skipped_size',
                            'size': size, 'text': None, 'ext': p.suffix.lower()})
            continue
        ext = p.suffix.lower()
        if ext in BINARY_EXTS:
            records.append({'path': str(p), 'rel': rel, 'status': 'binary_unsupported',
                            'size': size, 'text': None, 'ext': ext})
            continue
        try:
            text, enc = read_text(p)
        except Exception as e:  # noqa: BLE001
            records.append({'path': str(p), 'rel': rel, 'status': 'read_error',
                            'size': size, 'text': None, 'ext': ext, 'error': str(e)})
            continue
        records.append({'path': str(p), 'rel': rel, 'status': 'ok',
                        'size': size, 'text': text, 'ext': ext, 'encoding': enc})
    return records


def build(records):
    """从文件记录构建 facts / sources / errors / degradations / conflicts。"""
    facts, sources, errors, degradations = [], [], [], []
    for r in records:
        sources.append({
            'path': r['rel'], 'status': r['status'], 'size': r['size'],
            'encoding': r.get('encoding'),
        })
        if r['status'] == 'skipped_size':
            degradations.append({'path': r['rel'],
                                 'issue': 'file exceeds %d bytes, skipped' % MAX_FILE_BYTES})
            continue
        if r['status'] == 'binary_unsupported':
            degradations.append({'path': r['rel'],
                                 'issue': 'binary format not parsed by stdlib (e.g. pdf/docx); '
                                          'text not extracted'})
            continue
        if r['status'] == 'read_error':
            errors.append({'path': r['rel'], 'issue': r.get('error', 'read failed')})
            continue
        rel, ext, text = r['rel'], r['ext'], r['text']
        try:
            if ext == '.json':
                obj = parse_json(text)
                if isinstance(obj, dict) and '__json_error__' in obj:
                    errors.append({'path': rel, 'issue': obj['__json_error__']})
                    facts.extend(make_line_facts(text, rel))
                else:
                    walk_json(obj, rel, facts)
            elif ext in ('.csv', '.tsv'):
                facts.extend(make_csv_facts(text, rel))
            else:
                facts.extend(make_line_facts(text, rel))
        except Exception as e:  # noqa: BLE001
            errors.append({'path': rel, 'issue': 'processing failed: %s' % e})

    # 赋 fact_id（确定性顺序）
    for idx, f in enumerate(facts, 1):
        f['fact_id'] = 'F%04d' % idx

    conflicts = detect_conflicts(facts)
    return facts, sources, errors, degradations, conflicts


def detect_conflicts(facts):
    """保守启发式：仅当两个正文数值事实的规范化键完全相同、值不同、且定位不同时判冲突。

    语义层面"同一指标不同措辞"的冲突由 Agent 在复核步骤补充识别，不靠此启发式硬猜。
    """
    grouped = {}
    for f in facts:
        if f.get('kind') != 'number' or f.get('value') is None or not f.get('key'):
            continue
        grouped.setdefault(f['key'], {})
        grouped[f['key']].setdefault(f['value'], set()).add(f['fact_id'])
    conflicts = []
    for key, vals in sorted(grouped.items()):
        if len(vals) > 1 and len(key) >= 2:
            all_ids = sorted(i for v in vals.values() for i in v)
            locs = {f['locator'] for f in facts if f['fact_id'] in all_ids}
            if len(locs) > 1:
                conflicts.append({
                    'metric_key': key,
                    'value_sets': {v: sorted(ids) for v, ids in vals.items()},
                    'fact_ids': all_ids,
                    'note': 'heuristic: same normalized key, different values, '
                            'different locators; verify against original before citing',
                })
    return conflicts


def extract_case_id(records, root):
    for r in records:
        if r['status'] == 'ok' and r['ext'] == '.json':
            obj = parse_json(r['text'])
            if isinstance(obj, dict) and '__json_error__' not in obj:
                for k in ('case_id', 'id', 'armiId', 'challenge_id'):
                    v = obj.get(k)
                    if v:
                        return str(v)
    for r in records:
        if r['status'] == 'ok' and r['rel'].lower().endswith(('.md', '.txt')):
            m = re.search(r'(?:challenge_id|case_id)[:\s]*([A-Za-z0-9_\-]+)', r['text'])
            if m:
                return m.group(1)
    return None


def extract_output_contract(records):
    """若 case.json 里声明了 output_contract，则原样回填；否则 {}。"""
    for r in records:
        if r['status'] == 'ok' and r['ext'] == '.json':
            obj = parse_json(r['text'])
            if isinstance(obj, dict) and '__json_error__' not in obj:
                oc = obj.get('output_contract')
                if isinstance(oc, dict):
                    return oc
    return {}


def load_task_meta(records):
    meta = {}
    for r in records:
        if r['status'] != 'ok':
            continue
        if r['rel'].lower().endswith('.md') and 'task' in r['rel'].lower():
            m = re.search(r'^\s*#\s*(.+)$', r['text'], re.M)
            if m:
                meta['task_title'] = m.group(1).strip()
            c = re.search(r'challenge_id[:：]\s*([A-Za-z0-9_\-]+)', r['text'])
            if c:
                meta['challenge_id'] = c.group(1)
    return meta


def write_result(result, out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / 'result.json'
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    return path


def write_csv(facts, out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / 'evidence_table.csv'
    cols = ['fact_id', 'source', 'locator', 'value', 'unit', 'key',
            'kind', 'confidence', 'quote']
    with open(path, 'w', encoding='utf-8-sig', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for f in facts:
            w.writerow([f.get(c, '') for c in cols])
    return path


def main(argv=None):
    t0 = time.time()
    ap = argparse.ArgumentParser(description='evidence extraction skeleton')
    ap.add_argument('--input', default=os.environ.get('SKILL_INPUT', '/input'))
    ap.add_argument('--output', default=os.environ.get('SKILL_OUTPUT', '/app/output'))
    ap.add_argument('--work', default=os.environ.get('SKILL_WORK', '/app/work'))
    args = ap.parse_args(argv)

    root, out_dir, work_dir = Path(args.input), Path(args.output), Path(args.work)
    work_dir.mkdir(parents=True, exist_ok=True)

    records = discover(root)
    facts, sources, errors, degradations, conflicts = build(records)
    case_id = extract_case_id(records, root) or 'unknown'
    meta = load_task_meta(records)
    output_contract = extract_output_contract(records)

    evidence_map = [
        {k: f[k] for k in ('fact_id', 'source', 'locator', 'value', 'unit',
                           'kind', 'confidence', 'quote', 'key')}
        for f in facts
    ]

    # 先落盘一版骨架：任何后续异常都不影响已有合法结果
    result = {
        'case_id': case_id,
        'status': 'partial',
        'task_title': meta.get('task_title'),
        'challenge_id': meta.get('challenge_id'),
        'output_contract': output_contract,
        'deliverables': [],
        'evidence_map': evidence_map,
        'sources': sources,
        'source_conflicts': conflicts,
        'uncertainty': [],
        'pending_human': [],
        'limitations': [],
        'errors': errors,
        'degradations': degradations,
        'change_log': [{
            'time': now_iso(), 'step': 'skeleton',
            'action': 'main.py wrote result skeleton before analysis',
            'reason': 'guarantee a valid partial result within first 3 minutes',
        }],
        'runtime': {'started_at': now_iso(),
                    'seconds': round(time.time() - t0, 2)},
    }
    if case_id == 'unknown':
        result['pending_human'].append('case_id not found in inputs; set manually')

    write_result(result, out_dir)
    table_path = write_csv(facts, out_dir)
    (out_dir / 'evidence_map.json').write_text(
        json.dumps(evidence_map, ensure_ascii=False, indent=2),
        encoding='utf-8')
    # 工作目录中间产物：抽取摘要，供 Agent 快速浏览，减少 LLM 请求
    (work_dir / 'extraction_summary.json').write_text(
        json.dumps({
            'files_found': len(records),
            'files_ok': sum(1 for r in records if r['status'] == 'ok'),
            'facts_total': len(facts),
            'conflicts': len(conflicts),
            'errors': len(errors),
            'degradations': len(degradations),
            'top_facts': evidence_map[:200],
        }, ensure_ascii=False, indent=2),
        encoding='utf-8')

    # 状态初判
    status = 'partial'
    if not records:
        status = 'insufficient_evidence'
    elif not facts and errors:
        status = 'input_error'
    elif not facts:
        status = 'insufficient_evidence'
    result['status'] = status
    write_result(result, out_dir)

    print(json.dumps({
        'case_id': case_id, 'status': status, 'files_found': len(records),
        'files_ok': sum(1 for r in records if r['status'] == 'ok'),
        'facts_total': len(facts), 'conflicts': len(conflicts),
        'result': str(out_dir / 'result.json'),
        'evidence_table': str(table_path),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
