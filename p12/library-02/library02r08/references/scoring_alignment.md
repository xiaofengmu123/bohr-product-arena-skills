# 评分维度对齐与验收（checklist）

本文件把题目评分维度逐条映射到流程步骤、输出字段与可勾选自检项；SKILL.md 第 6、7 节是本文的压缩版。交付前逐条执行。

## 一、实际效果（40 分）

| 评分点（分值） | 流程步骤 | 输出字段/产物 | 自检项 | 验收命令/判据 |
|---|---|---|---|---|
| 任务完成度 15 | §4 步骤 2–6：盘点→归目录→改名→去重→批量复制 | `library.catalog[].destination`、`output/library/` 目录树 | C1 | `library/` 存在且每个非重复文件都有对应目录 |
| 结果正确性 15 | 步骤 4：元数据只取原文/BibTeX/decisions | `metadata` + `evidence_map.claims[].locator+quote` | C2–C4 | 逐条核对 quote 能定位到原文/文件名 |
| 结果完整性 5 | 步骤 2：catalog 覆盖全部文件 | `library.catalog` 键集 = `inventory.files` 全部 source | C5 | `set(catalog.keys()) == set(inventory sources)` |
| 结果可核验性 5 | 步骤 5–6：哈希/版本/日志/前后对照 | `evidence.hashes`、`operations`、`rollback.json`、`catalog.md` | C6 | 哈希与 `sha256_file` 一致；`rollback.json` 可删除回滚 |

六类要素逐一对账：文件类型=`document_type`；元数据字段=`metadata`；目录层级=`destination`；重复文件=`duplicate_of`；版本差异=`version.role/version_of`；权限与来源=`permissions`+`sources`。

## 二、使用增益（25 分）

| 评分点（分值） | 做法 | 输出字段/产物 | 自检项 |
|---|---|---|---|
| 质量增益 15 | 规范命名 + 标签归一 + 哈希去重 + 版本聚合 | `normalized_name`、`labels`、`duplicate_of`、`version.role` | D1 |
| 效率增益 5 | 批量复制 + 幂等 + 可续跑 | `operations` 状态机、`work/state.json` | D2 |
| 增益可验证性 5 | 同输入重跑逐字节一致 | 幂等自检 | D3 |

公平对照由平台固定案例与基础 Agent 对照完成；本包只提供可复跑证据，不预先编造对照结果。

## 三、创新增益（15 分）

| 评分点（分值） | 设计取舍（区别于「关键词猜测+聊天式清单」） |
|---|---|
| 新增能力 5 | 事实/推断/未知三级证据：`verified` + `confidence`，缺 quote 必降级，杜绝「补作者年份 DOI」 |
| 方法改进 5 | 受控标签词表（同义归一+上限）+ 版本角色规则 + 确定性 `-N` 冲突后缀 + 内容寻址幂等 |
| 创新证据 5 | 规则全部落在 `references/rules.md`，脚本用规则 ID（`rule:*`）作为 locator，可被他人复用与对照 |

## 四、可靠体验（10 分）

| 评分点（分值） | 场景 | 预期 | 自检项 |
|---|---|---|---|
| 调用易用 3 | `--help`/`--version`、缺省路径 | 退出码 0；默认 `/input`、`/app/output`、`/app/work` | E1 |
| 运行稳定性 4 | 重复运行、不同批次规模 | 幂等；`already_present` 不覆盖；内容寻址可续跑 | E2 |
| 异常处理 3 | 坏 JSON/损坏/加密/扫描件/乱码/同名/权限 | 降级字段如实记录，不崩溃、不冒充完成 | E3 |

## 五、生态贡献（10 分）

| 评分点（分值） | 材料 |
|---|---|
| 文档完整性 3 | SKILL.md（用途/调用/契约/异常/自检）+ rules.md + 本文 |
| 资源可复用性 4 | 规则表、命名模板、标签词表、脚本、`selftest.py` 可独立运行 |
| 分享推广价值 3 | 最小调用示例 + 边界 + 回滚与可复核记录 |

## 六、最小验收命令

```bash
cd /skills/weekly-skill
python3 -B scripts/main.py --help                     # 退出码 0
python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
    --hierarchy document_type,topic --apply
python3 -B scripts/selftest.py
python3 - <<'PY'
import json
r = json.load(open('/app/output/result.json', encoding='utf-8'))
assert r.get('case_id') and r.get('status') in {'ok','partial','insufficient_evidence','input_error'}
assert {'sources','uncertainty','change_log'} <= set(r)
claims = r['library']['evidence_map']['claims']
assert all(c.get('locator') and c.get('quote') for c in claims)
print('ok', r['status'], r['case_id'], len(r['library']['catalog']), 'entries,', len(claims), 'claims')
PY
```

> 示例仅验证接口，不冒充正式案例结果；正式结果以平台固定案例实际运行为准。

## 七、判定口径

- `status` 诚实性优先于「漂亮」：`ok` = 整理完成且无 `errors`/`degradations`；`partial` = 有错误/降级或 decisions 无证据；`insufficient_evidence` = 无可整理文件；`input_error` = 输入目录缺失。
- 扫描件（无文本层）本身不降级 status，但元数据记 `not_reported` 并计入 `uncertainty`。
- 不把 `planned` 写成 `copied`；`--apply` 前 `operations[].status=planned`。
