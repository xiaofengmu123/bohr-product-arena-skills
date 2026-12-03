# 自查与验收清单

交付前逐条勾选；括号内对应评分维度。`python3 -B scripts/selftest.py` 自动验证
A/D/F 类中的接口与幂等项目。

## A. 实际效果（40 分：完成度/正确性/完整性/可核验性）

- [ ] 真正完成目录归位、打标签、改名、去重、批量整理，而非停在建议层。
- [ ] `library.catalog` 覆盖输入批次全部文件，六类要素逐一交代：
      文件类型、元数据字段、目录层级、重复文件、版本差异、权限与来源。
- [ ] 每个目录归属、标签、文件名、去重结论都能由 `evidence_map.claims` 的
      `locator+quote` 或 `sha256` 核对，缺失字段写 `not_reported`。
- [ ] `evidence.hashes` 与文件实际 SHA-256 一致；版本组有锚点与角色依据。
- [ ] 操作日志、回滚清单、前后对照支持独立复核与回滚。

## B. 使用增益（25 分：质量/效率/增益可验证）

- [ ] 分类、标签、命名、去重质量优于不加载 Skill 的基础 Agent（平台对照）。
- [ ] 减少人工改名条目与重复核对：命名模板、哈希去重、版本聚合自动完成。
- [ ] 增益可验证：同一输入重跑两次，`catalog/evidence/operations`（除时间戳外）
      逐字节一致。

## C. 创新增益（15 分：新能力/方法改进/创新证据）

- [ ] 契约逐字段对齐（`contract_alignment` 报告每个字段来源与齐备状态）是基础
      工具不具备的：键名原样保留、未知键不删、缺值诚实占位。
- [ ] `change_log` 是 append-only 增量事件流（seq/ts/actor/action/field/before/after）。
- [ ] 哈希去重 + DOI/arXiv/标题年份版本 DAG + BibTeX/RIS 标题匹配有规则且可复用。

## D. 可靠体验（10 分：调用易用/运行稳定/异常处理）

- [ ] `--help` 退出码 0；`--input/--output/--work` 缺省指向 `/input`、`/app/output`、`/app/work`。
- [ ] 空目录→`insufficient_evidence`；缺输入→`input_error`；坏 JSON→`degradations`；均退出码 0。
- [ ] 损坏文件、加密 PDF、扫描件、中文乱码、同名不同版本、权限不足均识别并如实标注。
- [ ] 前 3 分钟先落盘 `status=partial` 骨架，中途异常不留空产物。

## E. 生态贡献（10 分：文档完整/资源复用/分享价值）

- [ ] `references/rules.md` 含目录规范、命名规则、标签词表、字段映射、依赖、示例、边界。
- [ ] 规则表、命名模板、标签词表、脚本不硬编码到单一文件，可被他人复用。
- [ ] 边界写清：不做单篇精读/翻译/写作/文献检索发现。

## F. 最小验收命令

```bash
cd /skills/weekly-skill
python3 -B scripts/main.py --input /input --output /app/output --work /app/work --apply
python3 -B scripts/selftest.py
python3 - <<'PY'
import json
r = json.load(open('/app/output/result.json', encoding='utf-8'))
assert r.get('case_id') and r.get('status') in {'ok','partial','insufficient_evidence','input_error'}
assert 'sources' in r and 'uncertainty' in r and 'change_log' in r
claims = r.get('evidence', {}).get('evidence_map', {}).get('claims', [])
assert claims and all(c.get('locator') and c.get('quote') for c in claims)
print('ok', r['status'], r['case_id'], len(claims), 'claims')
PY
```

> 示例仅验证接口，不冒充正式案例结果；正式结果以平台固定案例实际运行为准。
