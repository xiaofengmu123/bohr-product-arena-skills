# 自查与验收清单（sci-library-organizer）

交付前逐条执行并勾选；括号内标注对应评分维度。可用
`python3 -B scripts/selftest.py` 自动验证 A/E 类，B/C/D 类以实际案例结果为准。

## A. 运行正确性（可靠体验·调用易用/运行稳定）

- [ ] `python3 -B scripts/main.py --help` 退出码 0，参数说明完整。
- [ ] 空输入（无材料文件）→ `status=insufficient_evidence`，退出码 0。
- [ ] 缺输入目录 → `status=input_error`，退出码 0。
- [ ] 坏 `case.json` → `degradations` 记录 invalid/unreadable，契约回退默认，不崩溃。
- [ ] 坏编码（GBK/乱码）→ 容错重读并记录 `text_errors`，不崩溃。
- [ ] 同一输入 + 同一 `decisions.json` 连跑两次，`catalog`/`claims`/`operations` 除时间戳外一致。
- [ ] `--apply` 后再次 `--apply`：同内容目标标 `already_present`，不重复复制、不覆盖。

## B. 结果完备性（实际效果·完整性/可核验性）

- [ ] `result.json` 可 `json.load`，含 `case_id` + 契约全字段 + `status`/`sources`/`uncertainty`/`change_log`。
- [ ] `library.catalog` 覆盖 `inventory.json` 每个材料文件；六类要素（文件类型/元数据/目录层级/重复/版本/权限与来源）均有记录。
- [ ] `evidence.claims` 每条都有非空 `locator + quote`；哈希与 `evidence.hashes` 一致。
- [ ] 冲突信息两处都记录（`source_conflict`），未隐藏。

## C. 正确性与诚实性（实际效果·正确性；降级）

- [ ] 元数据只来自原文/BibTeX/RIS/decisions；未提取字段为 `null`/`[]`，无凭空作者/年份/DOI。
- [ ] 字节级重复经 SHA-256 判定；版本组经 DOI/arXiv/标题+年份 聚合；版本角色有标记依据。
- [ ] 扫描件（无文本层）标 `has_text_layer=false`，元数据不臆测。
- [ ] 命名冲突以 `-N` 后缀解决，日志可定位；未把 `planned` 写成 `copied`。
- [ ] 弱信号（兜底分类 confidence ≤0.4、标签）如实标注，必要时进 `pending_human`。

## D. 增益可验证（使用增益·创新增益）

- [ ] 五层中间表示齐全：`inventory.json`/`decisions.json`/`plan.json`/`rollback.json`/`verification.json` 均可独立打开复核。
- [ ] 整理前后目录对照：`/input` 原样未动，`/app/output/library/` 是实际归位结果。
- [ ] `rollback.json` 列出本次创建的全部目标文件，删除即可回滚。
- [ ] 命名模板、标签词表、字段映射、版本聚合、evidence schema 在 `references/rules.md` 有可复用说明，非硬编码。
- [ ] 相同输入重跑结果确定（排序/哈希/命名均确定性），可作为公平对照证据。

## E. 失败场景→字段映射（可靠体验·异常处理）

| 场景 | 应写入 | status 影响 |
|---|---|---|
| 不可读文件 / stat 失败 | `failures.permission_errors` + `errors` | partial |
| 坏编码（替换字符/乱码） | 条目 `text_errors` + `degradations` | partial |
| 加密 PDF / 无文本层扫描件 | `has_text_layer=false` + `degradations` + `pending_human` | partial |
| 中文乱码 | `degradations`，改用 gb18030/latin-1 重读 | 视结果 |
| 同名不同内容 | `operations` 后缀日志 + `plan.conflicts` | 不误删 |
| 权限不足 | `evidence.permissions` 记录 `readable/writable` | partial |
| 缺 pdftotext/OCR | `degradations`，保留清单与哈希 | 不影响清单 |
| decisions 无证据 | `pending_human`，字段不采纳 | partial |
| 同名不同版本 | `failures.conflicts` + 版本组角色 | 不误删 |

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
claims = r.get('evidence', {}).get('claims', [])
assert claims and all(c.get('locator') and c.get('quote') for c in claims)
print('ok', r['status'], r['case_id'], len(claims), 'claims')
PY
```

> 示例仅验证接口，不冒充正式案例结果；正式结果以平台固定案例实际运行为准。
