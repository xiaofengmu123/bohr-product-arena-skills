# 自检清单与降级规则

收口前逐条勾选；未通过按右侧动作处置。脚本侧自动化项标 `[脚本]`。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 对应节 | 关键抓手 |
|-|-:|-|-|
| 任务与结果 | 40 | A/B/D | 完成度、正确性、完整性、可核验性（可回查） |
| 质量与效率增益 | 25 | B/C/E | 相同材料下返工下降、逐条可溯源、对照公平 |
| 能力与方法 | 15 | C | 全图引用校验、去重提案、稳定 ID（本包核心新增） |
| 使用与运行 | 10 | F/G/H | 易用性、稳定性、异常处理 |
| 交付与复用 | 10 | 全部 | 文档、资源、schema 齐全可复用 |

### 0.1 逐项处置（R01–R16）

| 编号 | 分值 | 判分点 | 本包对应物 | 处置动作 |
|-|-:|-|-|-|
| R01 | 15 | 任务完成度 | C01/C02/C03 逐案例工作流 | 按 §4.1 走完读→核→归并→校验→落盘 |
| R02 | 15 | 结果正确性 | terms/evidence/sources 三表 | 每条术语有定义+边界+证据，证据有 locator+quote |
| R03 | 5 | 结果完整性 | 7 交付物 + result.json | `emit` 后 7 文件齐全，缺则 partial |
| R04 | 5 | 结果可核验性 | 稳定 ID + 双向引用 + summary | 评审可沿 ID 追到原文 locator |
| R05 | 15 | 质量增益 | 全图校验 + 去重提案 | `validate` 全绿；重复词形有依据才并 |
| R06 | 5 | 效率增益 | 一次 init + 增量改 | 先落盘骨架，断点续跑不重做 |
| R07 | 5 | 增益可验证性 | run-log 记录条件与步骤 | 对照须同输入/同预算/同模型 |
| R08 | 5 | 新增能力 | 稳定 ID、五表互查、merge 提案 | 基础 Agent 无此结构化校验 |
| R09 | 5 | 方法改进 | working.json 单一 IR | 中间表示先于成稿，避免多文件漂移 |
| R10 | 5 | 创新证据 | 确定性 ID + 全图完整性 | selftest/validate 报告即证据 |
| R11 | 3 | 调用与易用性 | 6 个子命令 + 缺省路径 | `main.py init/…/emit` 相对路径可跑 |
| R12 | 4 | 运行稳定性 | 幂等、确定性 | 同输入两次运行结果一致 |
| R13 | 3 | 异常处理 | 降级策略 F | 空/坏/缺输入不崩溃 |
| R14 | 3 | 文档完整性 | SKILL.md + conventions + checklist | 契约/流程/清单齐备 |
| R15 | 4 | 资源可复用性 | 纯标准库、schema 版本化 | 换领域只改 domain/subdomain |
| R16 | 3 | 分享推广价值 | 领域无关流水线 + 公开任务结构 | 提供 GITHUB_URL.txt 与使用说明 |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且可 `json.load` `[脚本 validate]`
- [ ] 含 `case_id`，与 case.json 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含 output_contract 全部字段（缺省 7 个交付物），未知键不删不改名
- [ ] 含 `status/sources/uncertainty/pending_human/change_log`
- [ ] `status` 与实际完成度一致；有缺项用 `partial`，不虚标 `complete`
- [ ] 7 个交付物文件真实存在 `[脚本 emit]`

## B. 事实与证据一致（写得实）

- [ ] 每个术语含中英文、定义、使用边界、别名、证据 ID、收录状态
- [ ] 每条 evidence 有 `locator + 逐字 quote + read_status` `[脚本 validate]`
- [ ] 每个证据真正支撑该术语；关键词共现不等于定义
- [ ] 未凭领域常识补造材料中不存在的事实；补写处进 pending/uncertainty
- [ ] 来源卡与 sources.json 同材料只计一次，不重复计数

## C. 引用对应（引得对）

- [ ] 每条 evidence 的 `source_id` 在 sources.json 有定义 `[脚本 validate]`
- [ ] 每条 term 的 `evidence_ids` 全部解析，无悬空 ID `[脚本 validate]`
- [ ] evidence.term_ids 与 terms.evidence_ids 双向回指 `[脚本 validate]`
- [ ] DOI/卷期缺失写 `unknown`，不杜撰；取不到全文仅用给定元数据
- [ ] 重复词形已去重或给出合并提案 `[脚本 reconcile]`

## D. 完整性与关联（全得起来）

- [ ] 覆盖 7 个交付物；待补证表可为空但结构齐备
- [ ] 变更记录保留原始版本 + 稳定 ID + before/after + 去向 `[脚本 validate]`
- [ ] run-log 记录公开输入、原始输出、修改、执行条件、工具、未完成部分
- [ ] 摘要（summary.md）与各 JSON 数字一致（条目数、待补证数）

## E. 可维护性（改得动）

- [ ] 术语表为结构化 JSON + Markdown 摘要，可直接继续编辑
- [ ] 稳定 ID 保证插入/修订不改变既有 ID，重跑结果一致
- [ ] 人工修订保留原始输出与修订记录

## F. 降级策略（缺数据/缺软件）

规则：**缺什么标什么，绝不编造。**

| 情况 | 处置 |
|-|-|
| 缺 case.json/task.md | `input_error` 骨架，记录到 `errors`，不抛异常 |
| 坏 JSON / 坏编码 | 捕获并记录，继续处理其余材料 |
| 材料缺来源 / 访问失败 | 该 evidence 标 `missing/access_failed`，候选进 pending 并写原因 |
| 概念确实不对应 | `concept_mismatch`，进 pending，不硬收 |
| 材料间数值/口径冲突 | 并列各方 + 来源，标 `[冲突待确认]` 进 uncertainty |
| 材料超长 / 格式不认识 | 按可用部分产出 `partial`，unfinished 说明原因 |
| 脚本运行失败 | 保留骨架，手工补字段，失败原因写 `errors` |

## G. 收口前最后三查 `[脚本 validate]`

1. result.json 可 `json.load`；
2. 五张表（terms/evidence/sources/pending/changes）之间无悬空引用；
3. `uncertainty` 覆盖全部 `[待确认]/[缺失]/[冲突待确认]/[无法解析]/[待核]` 标记。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help      # 退出码 0
python3 -B scripts/selftest.py         # 退出码 0（最小夹具全流程）
```

空目录、坏 JSON、缺输入三种情况均需验证：写合法 result.json、不抛异常、状态诚实。

## I. 常见故障排查

| 症状 | 原因 | 处置 |
|-|-|-|
| `validate` 报 empty quote / empty locator | 材料未解析或 quote 非原文字串 | 重读 source-cards，摘逐字短引文 + 段落定位 |
| `duplicate term_id` | 手工建条后未跑 normalize | 跑 `normalize` 重填稳定 ID，或保留旧表 ID 避免冲突 |
| merge proposal 未消失 | 已合并但未写 change 记录 | 写 `changes.json`（type=merge、merged_into、before/after）后重跑 reconcile |
| result.json 仍 partial | 有未消化的 validation.errors | 读 `/app/work/validation_report.json` 逐条修正再 emit |
| evidence 引用 missing source | sources 未收录该文献 | 先补 sources.json，再回指 evidence.source_id |
| 术语已收但无证据 | 凭常识补写 | 补证据；补不出则降级进 pending 并写原因 |
| 运行中断 | 骨架已落盘 | 直接从 working.json 继续，不重跑 init |

## J. Harness 运行约定（交付前确认）

- Skill 装载于 `/skills/weekly-skill`，脚本一律用 `scripts/main.py` 相对路径调用；
- 原始输入在 `/input/case.json` + `/input/task.md`，材料随 case.json 提供；
- 最终产物写到 `/app/output/`（含 result.json 与 7 个交付物）；
- 脚本只依赖 Python 标准库，Python 3.8+ 可运行（无第三方依赖、无网络请求）。

