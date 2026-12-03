# 自检清单与降级场景

交付前、每次案例运行后逐条核对。勾选 = 通过；未勾选 = 缺陷，须修复或写入 `degradations`/`uncertainty`/`limitations`。

## A. 实际效果（拆得细 / 对得上 / 追得回 / 读得懂）

- [ ] 每条断言是单主体 + 单关系 + 单客体的原子句，复合句已拆分，条件/限定在 `scope`。
- [ ] 比较类断言保留两臂与参照物；`relation` 取自受控词表而非自由文本。
- [ ] 每条断言 `evidence.quote` 逐字复制原文且为最小充分片段，`locator` 可回到原文页/段。
- [ ] `support_level` / `confidence` 与证据强度一致；`not_reported` 未写成事实。
- [ ] 来源元数据仅写入材料中真实出现的信息；缺失标 `not_reported`，未编造 DOI/作者/年份。
- [ ] `result.json` 合法 JSON，含 `case_id` + 契约全部字段 + `status/sources/uncertainty/limitations/change_log`。

## B. 使用增益（质量 / 效率 / 可验证）

- [ ] 断言数明显多于“整段塞字段”的做法，且每条可逐条复核。
- [ ] 证据语料由 `index` 一次切好 locator，人工无需重复回原文定位。
- [ ] 重复运行两次结果一致（脚本确定性，无随机）。

## C. 创新增益（新增能力 / 方法改进 / 创新证据）

- [ ] 粒度判据（单主体/单关系/单客体）实际执行，未把整段摘要当一条断言。
- [ ] 证据最小充分性判据（`evidence_type` 四分）已用，未整段复制。
- [ ] 关系词表映射、去重合并（`merge` 按 id）、冲突并存（`source_conflict`）已在 `change_log` 留痕。

## D. 可靠体验（调用 / 稳定 / 异常）

- [ ] `python3 -B scripts/main.py --help` 退出码 0。
- [ ] `discover → skeleton → index → validate` 全链路可跑通。
- [ ] `python3 -B scripts/main.py selftest` 9 项全过（覆盖空目录、坏 JSON、缺契约、无文本层 PDF、merge 去重）。
- [ ] 空输入、坏编码、坏 JSON、缺 `output_contract`、PDF 无文本层均产出合法降级产物，进程不崩溃。

## E. 生态贡献（文档 / 复用 / 分享）

- [ ] `SKILL.md` 写清用途、适用条件、输入输出、异常处理、时间预算。
- [ ] `references/field-dictionary.md`、`references/checklist.md`、抽取脚本齐备，他人可直接复用。
- [ ] 示意输出明确标注“示例”，未冒充正式案例结果。

## 最终硬性门槛

- [ ] `/app/output/result.json` 存在、可 `json.load`、含 `case_id` 与 `status`。
- [ ] 未编造任何数值、DOI、引用、运行分数或缺失的软件状态。

## 降级场景与处置（缺数据/缺软件时如实标注 limitations）

| 场景 | status | 处置 |
|---|---|---|
| 输入目录为空 / 无 case.json | `insufficient_evidence` | 写最小结果，`pending_human` 列缺口，退出码 0 |
| case.json 坏 JSON / 坏编码 | `input_error` | `errors` 记录原因，`degradations` 标注，进程不崩溃 |
| 缺 `output_contract` | `partial` | 回退 `assertions/evidence_map/answer_summary`，`degradations` 注明 |
| PDF 无文本层 / OCR 失败 | `partial` | `degradations` 标 `no_text_layer`，建议改用平台 PDF/OCR 工具按页定位，不硬编数字 |
| 断言找不到支撑片段 | 视情况 | `support_level=unsupported` 或 `not_reported`，保留断言并说明，不删除 |
| 断言与证据冲突 | 视情况 | 两方都记录 + `uncertainty` 标 `source_conflict`，不静默择一 |
| 写盘失败 | `input_error` | 降级为最小合法 JSON（case_id+status+errors），进程不崩溃 |

## 最小调用示例（示例，非正式案例）

```bash
cd /skills/weekly-skill
python3 -B scripts/main.py discover --input /input --work /app/work
python3 -B scripts/main.py skeleton --input /input --output /app/output
python3 -B scripts/main.py index --input /input --work /app/work
# Agent 依据 evidence_corpus.jsonl 分批抽取断言后：
python3 -B scripts/main.py merge --partial /app/work/batch1.json --output /app/output
python3 -B scripts/main.py validate --input /input --output /app/output --work /app/work
```

示意输出（示例）：`result.json` 含 `case_id`、契约字段、`assertions` 数组（每条带 `evidence.quote` + `locator`）、`sources`、`uncertainty`、`limitations` 与 `change_log`。
