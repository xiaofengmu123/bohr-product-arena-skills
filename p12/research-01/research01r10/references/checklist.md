# 自检清单与评分维度对照

本文件是 `selfcheck` 子命令所执行校验的人工可读版本。交付前逐条勾选；`selfcheck` 输出的“覆盖点清单”与本表一一对应。

## 一、覆盖点清单（逐条可勾选）

- [ ] **问题拆解**：`decomposition` 含 ≥2 个可独立检索子问题，每个子问题含 `id/text/depends_on/search_query`，依赖边不缺失、不循环。
- [ ] **检索覆盖**：`search_log` 记录每次检索/解析/抽取的 `action/params/result/status`，每个子问题至少有一个检索动作，来源范围与停止条件可读。
- [ ] **证据回链**：每条结论 `evidence_ids` 命中 `evidence_matrix`；证据矩阵每行含 `locator.unit_type + unit_id + quote`，`quote` 逐字取自材料。
- [ ] **冲突证据**：`uncertainty.conflicts` 逐条并列 `source_a/source_b/issue/resolution`，未静默择一；无法裁定者标 `undetermined`。
- [ ] **综合结论**：`research_product.conclusions` 非空，`summary` 与 `question`、证据范围一致，`strength` 取值合法。
- [ ] **研究空白**：`uncertainty.gaps`（`what/why/needed`）或 `pending_human` 显式写出缺什么、为何缺、需补什么，不写“尚存争议”式套话。
- [ ] **逐字回源**：`evidence_map.json` 的 `quote_integrity.verified` 覆盖全部证据行，无 `not_found`；`source_unreadable` 必须已写进 `degradations`。
- [ ] **契约完整**：`case_id` 非空、`status` 合法、`output_contract` 全部字段原样回填、`sources/change_log/runtime_seconds` 齐备。

## 二、与评分维度的对应关系

| 覆盖点 | 评分维度 | 分值归属 | 判断依据 |
|---|---|---|---|
| 问题拆解 | 实际效果·结果完整性 | 40 分内 | `decomposition` 结构与依赖边 |
| 检索覆盖 | 使用增益·效率增益 | 25 分内 | `search_log` 无重复检索、有停止条件 |
| 证据回链 | 实际效果·结果可核验性 | 40 分内 | 结论→证据→材料片段逐字对应 |
| 冲突证据 | 实际效果·结果正确性 | 40 分内 | 冲突被并列而非静默择一 |
| 综合结论 | 实际效果·任务完成度 | 40 分内 | 结论与问题、证据范围一致 |
| 研究空白 | 实际效果·结果完整性 | 40 分内 | 缺口基于检索缺口而非凭空 |
| 逐字回源 | 创新增益·方法改进 | 15 分内 | quote 子串回源校验 |
| 契约完整 | 可靠体验·运行稳定性 | 10 分内 | result.json 可解析、字段齐备 |

## 三、降级决策表

| 场景 | status | 必须落盘 | 禁止 |
|---|---|---|---|
| 空输入目录 | `insufficient_evidence` | `limitations` + `pending_human` | 编造结论/材料 |
| `case.json` 坏 JSON | `input_error` | `errors` + 默认契约回退 | 崩溃 |
| PDF 无文本层 | `partial` | `judgment=extraction_failed` + `pending_human` 建议 OCR | 硬读像素值 |
| 证据冲突无法裁定 | `partial` | 并列 `conflicts` + `undetermined` | 强行取一方 |
| quote 无法回源 | `partial`（若其他证据成立） | `quote_integrity.failed` + 强度降级 | 保留 `established` 强度 |
| 缺软件/缺权限 | `partial`/`insufficient_evidence` | `limitations`/`errors` | 伪造软件状态 |

## 四、交付前必跑命令

```bash
python3 -B scripts/cli.py selfcheck        # 必须输出 结论: PASS
python3 -B scripts/selftest.py             # 必须输出 3/3 PASS
python3 - <<'PY'
import json
r = json.load(open('/app/output/result.json'))
assert r.get('case_id') is not None and r.get('status') in (
    'ok', 'partial', 'insufficient_evidence', 'input_error')
print('result.json 可解析，status =', r['status'])
PY
```

空目录、坏 JSON、正常路径三种情况各跑一次；`selftest.py` 会自动完成这三类烟雾测试。
