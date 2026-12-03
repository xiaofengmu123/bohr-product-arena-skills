# 自查与验收清单

交付前逐条执行并勾选；括号内对应评分维度。`python3 -B scripts/selftest.py` 自动验证 A/E/F/G/H/I 类，其余按条目人工核对。

## A. 调用与易用（可靠体验·调用易用）

- [ ] `python3 -B scripts/main.py --help` 退出码 0，参数说明完整。
- [ ] 相对路径 `scripts/main.py` 在任何 cwd 下均可运行（脚本自行插入自身目录到 `sys.path`）。
- [ ] `--input/--output/--work` 缺省指向 `/input`、`/app/output`、`/app/work`。

## B. 运行稳定与幂等（可靠体验·稳定性）

- [ ] 同一输入 + 同一 `facts.json` 连跑两次，`library`/`evidence`/`operations`（除时间戳）逐字节一致。
- [ ] `--apply` 后再次 `--apply`：同内容目标标 `already_present`，不覆盖、不重复复制。
- [ ] 不同文件类型（PDF/扫描件/Office/文本/图片）都能产出清单而不崩溃。

## C. 异常处理（可靠体验·异常处理）

| 场景 | 应写入 | status |
|---|---|---|
| 缺输入目录 | `errors` | `input_error` |
| 空输入（仅 case.json/task.md） | `uncertainty.total_files=0` | `insufficient_evidence` |
| 坏 `case.json` / 坏编码 | `degradations`，契约回退默认 | `partial` |
| 缺 pdftotext | `degradations`，保留清单与哈希 | 不影响清单 |
| 加密 PDF / 扫描件无文本层 | `has_text_layer=false`，元数据不臆测 | `partial` |
| 中文乱码 | 换 utf-8-sig/latin-1 重读并记录 | 视结果 |
| 同名不同内容 | 后缀 `-2/-3`，`operations` 可定位 | 不误删 |
| 不可读文件 | `failures.permission_errors` + `errors` | `partial` |

## D. 结果完备性（实际效果·完整性）

- [ ] `result.json` 可被 `json.load` 解析，含 `case_id` + 题目 `output_contract` 全部字段 + `status/sources/uncertainty/change_log`。
- [ ] `library.catalog` 覆盖 `manifest` 里每个材料文件（case.json/task.md 为控制文件，不计入）。
- [ ] 六类要素逐一交代：文件类型（`media_type/extension`）、元数据字段（`metadata`）、目录层级（`hierarchy/target_path`）、重复文件（`duplicates`）、版本差异（`version_groups/version_role`）、权限与来源（`permissions/sources`）。

## E. 正确性与可核验（实际效果·正确性/可核验性）

- [ ] `evidence.claims` 每条 `locator` 与 `quote` 非空；哈希与 `evidence.hashes` 一致。
- [ ] 元数据只来自原文/BibTeX/RIS/facts；未提取字段为 `null`，无凭空作者/年份/DOI。
- [ ] 字节级重复经 SHA-256 判定；版本组经 DOI/arXiv/标题+年份聚合；角色有依据。
- [ ] 冲突信息两处都记录（`source_conflict`），未隐藏。

## F. 增益可验证（使用增益·创新增益）

- [ ] `/input` 原样未动；`/app/output/library/` 是实际归位结果（复制非移动）。
- [ ] `rollback.json` 列出本次创建的目标文件，删除即可回滚。
- [ ] 命名模板、标签归一、哈希去重、版本聚合、BibTeX/RIS 解析、evidence schema 均在 `references/rules.md` 有可复用说明。

## G. 最小验收命令

```bash
cd /skills/weekly-skill
python3 -B scripts/main.py --input /input --output /app/output --work /app/work --apply
python3 -B scripts/selftest.py
python3 - <<'PY'
import json
r = json.load(open('/app/output/result.json', encoding='utf-8'))
assert r.get('case_id') and r.get('status') in {'ok','partial','insufficient_evidence','input_error'}
assert {'sources','uncertainty','change_log'} <= set(r)
claims = r.get('evidence', {}).get('claims', [])
assert all(c.get('locator') and c.get('quote') for c in claims)
print('ok', r['status'], r['case_id'], len(claims), 'claims')
PY
```

> 以上仅为接口验证；正式结果以平台固定案例实际运行为准，不冒充正式答案。
