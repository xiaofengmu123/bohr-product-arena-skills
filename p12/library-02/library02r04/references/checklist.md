# 交付前自查清单（逐条可勾选；括号内为对应评分维度）

可用 `python3 -B scripts/selftest.py` 自动验证 A/F 类；B–E 类需人工复核。

## A. 运行正确性（可靠体验·调用易用/运行稳定）

- [ ] `python3 -B scripts/main.py --help` 退出码 0，参数说明完整。
- [ ] 空输入目录：退出码 0，`result.json.status == "insufficient_evidence"`。
- [ ] 缺输入目录：退出码 0，`status == "input_error"`，不抛异常。
- [ ] 坏 `case.json`：不崩溃，`degradations` 记录 invalid/unreadable，契约回退默认。
- [ ] 同一输入 + 同一 `decisions.json` 连跑两次，`catalog/evidence_map.claims/operations`
      除时间戳外逐字节一致。
- [ ] `--apply` 后再次 `--apply`：目标标 `already_present`，不重复复制、不覆盖。

## B. 结果完备性（实际效果·完整性/可核验性）

- [ ] `result.json` 可被 `json.load` 解析，含 `case_id` + 契约全字段 +
      `status/sources/uncertainty/limitations/pending_human/change_log`。
- [ ] `library.inventory` 覆盖输入批次**每个**文件；六类要素
      （文件类型/元数据/目录层级/重复/版本/权限与来源）逐一交代。
- [ ] `evidence_map.claims` 每条 `locator` 与 `quote` 非空；哈希与 `evidence.hashes` 一致。
- [ ] 冲突信息两处都记录（`source_conflict`），未隐藏。

## C. 正确性与诚实性（实际效果·正确性；降级）

- [ ] 元数据只来自 BibTeX/RIS/PDF 文本/decisions；未提取字段为 `not_reported`，
      无凭空作者/年份/DOI。
- [ ] 字节级重复经 SHA-256 判定；版本组经 DOI/arXiv/标题+年份+首作者 聚合；角色不臆断。
- [ ] 扫描件（无文本层）标 `has_text_layer=false`，元数据不猜测。
- [ ] 命名冲突以 `-N` 后缀解决，日志可定位；未把 `planned` 写成 `copied`。

## D. 增益可验证（使用增益·创新增益）

- [ ] 整理前后目录对照：`/input` 原样未动，`/app/output/library/` 是实际归位结果。
- [ ] `work/rollback.json` 列出本次创建的全部目标文件，删除即可回滚。
- [ ] 命名模板、分类规则、字段映射、哈希去重、版本聚合、evidence schema
      在 `references/rules.md` 有可复用说明，非硬编码到单一文件。
- [ ] 中文乱码：utf-8 后尝试 gb18030 解码（`degradations` 注明），优于纯 latin-1。

## E. 失败场景 → 字段映射（可靠体验·异常处理）

| 场景 | 应写入 | status 影响 |
|---|---|---|
| 不可读文件 / stat 失败 | `failures.permission_errors` + `errors` | partial |
| 坏编码（latin-1 兜底/截断） | 文件条目 `text_errors` + `degradations` | partial |
| 加密 PDF / 无文本层扫描件 | `has_text_layer=false` + `limitations[no_text_layer]` | partial |
| 中文 GBK 文本 | 尝试 gb18030 解码，`degradations` 注明 | 视结果 |
| 同名不同版本 | `failures.conflicts` + operations 后缀日志 | 不误删 |
| 权限不足 | `evidence.permissions` 记录 readable/writable | partial |
| 缺 pdftotext | `degradations` + `limitations[tool_unavailable]` | 保留清单与哈希 |
| decisions 无证据 | `pending_human`，字段不采纳 | partial |
| 缺元数据字段 | `not_reported` + `limitations[missing_field]` | partial |

## F. 最小验收命令（在 Skill 根目录执行）

```bash
cd /skills/weekly-skill
python3 -B scripts/main.py --input /input --output /app/output --work /app/work --apply
python3 -B scripts/selftest.py
python3 - <<'PY'
import json
r = json.load(open('/app/output/result.json', encoding='utf-8'))
assert r.get('case_id') and r.get('status') in {'ok','partial','insufficient_evidence','input_error'}
for k in ('sources','uncertainty','limitations','pending_human','change_log'):
    assert k in r, k
claims = r['library']['evidence_map']['claims']
assert claims and all(c.get('locator') and c.get('quote') for c in claims)
print('ok', r['status'], r['case_id'], len(claims), 'claims')
PY
```

> 该示例只验证接口，不冒充正式案例结果；正式结果以平台固定案例实际运行为准。
