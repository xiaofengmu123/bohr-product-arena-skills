# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过时按右侧动作处置。脚本自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 对应节 | 关键抓手 |
|-|-:|-|-|
| 任务与结果 | 40 | A/B/C/D | 术语表可回查、概念正确、字段完整、逐条可核验（R01–R04） |
| 质量与效率增益 | 25 | B/C/E | 同材料下可核验度提升、返工条目下降、对照公平（R05–R07） |
| 能力与方法 | 15 | B/C | 术语↔证据↔来源三层对齐、中英概念绑定、缺项检测（R08–R10） |
| 使用与运行 | 10 | F/G/H | 常见材料可喂入、换领域稳定、异常诚实处置（R11–R13） |
| 交付与复用 | 10 | 全部 + conventions.md | SKILL.md、schema、依赖、自检、适用范围齐全（R14–R16） |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本 check]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 `id/case_id` 一致 `[脚本 init]`
- [ ] 含 output_contract **全部字段**（terms/pending/sources/evidence/changes/run_log/summary），
      未知键不改名不删除，缺失值给 `null`/`[]`/`""` `[脚本 check]`
- [ ] 含固定字段 `status/uncertainty/pending_human/change_log`
- [ ] 每个契约字段有 `<field>__meta`（file/path/present/sha256）
- [ ] `status` 与实际完成度一致；有缺项用 `partial`，不虚标 `complete`
- [ ] `change_log` 从骨架到成稿每次改动留痕（ts/step/note），非空

## B. 事实一致（写得实）

- [ ] 术语表是完整可编辑数据，不是提纲/建议/素材堆叠
- [ ] 每个 `collected` 术语的 zh/en/定义/使用边界都有 evidence 支撑
- [ ] 每条 evidence 有 `locator` + **逐字 quote**，quote 来自材料原文字串 `[脚本 evidence]`
- [ ] `concept_match=match/partial` 的证据，其来源 `status=read` `[脚本 evidence]`
- [ ] 无凭领域常识补写、材料中不存在的定义；补写处进 `pending.json`
- [ ] 同一术语多来源冲突时并列各方并标 `conflicting`

## C. 关联对应（引得对）

- [ ] 每条 evidence 的 `source_id` 在 sources.json 存在 `[脚本 evidence]`
- [ ] 每个术语的 `evidence_ids` 全部解析且至少一条强证据 `[脚本 evidence]`
- [ ] 无孤儿证据、无悬空 read 来源（脚本警告需清零或说明）
- [ ] DOI/卷期缺失写 `null`/`unknown`，不杜撰；取不到全文只依给定元数据
- [ ] 来源卡与 sources.json 不重复计数

## D. 结构完整（全得起来）

- [ ] 7 个产物全部落盘：terms/pending/sources/evidence/changes/run-log/summary `[脚本 check]`
- [ ] 术语含稳定 ID、中英文、子方向、定义、使用边界、别名、证据 ID、收录状态
- [ ] 待补证表可为空但不缺失；每条 pending 有 `reason+detail+next_action`
- [ ] changes 记录合并去向与修改前后值（merge 必含 merged_from）
- [ ] summary 覆盖：适用范围/建表结果/待补证/修改记录/局限/核验状态

## E. 可维护性（改得动）

- [ ] 稳定 ID 不因排序/增删改变；修订保留原 ID，写 changes.json
- [ ] 术语表为 JSON/Markdown，可直接继续编辑并逐条复核
- [ ] 区分已有、补证、新增内容（维护场景）

## F. 降级策略（缺数据/缺软件）

规则：**缺什么标什么，绝不编造。** 无法产出部分写 `partial`，在 uncertainty/limitations 说明。

| 情况 | 处置 |
|-|-|
| PDF 解析工具缺失/失败 | 用 pdftotext/渲染/OCR 兜底；失败标 `[无法解析]`，不凭文件名/标签补内容 |
| 来源未提供 | 记 `status=missing`，术语进 pending `reason=missing_source` |
| 来源访问失败 | 记 `status=access_failed`，术语进 pending `reason=access_failed` |
| 概念不对应 | evidence 记 `concept_match=concept_mismatch`，术语进 pending `reason=concept_mismatch` |
| 证据不足（只有关键词命中） | 进 pending `reason=insufficient_evidence`，关键词命中不等于定义成立 |
| 材料冲突 | 并列各方+来源，标 `conflicting`，需取舍时显式声明依据 |
| 材料超长 | 按可用部分产出 partial，说明未处理部分 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记录失败到 `uncertainty`/`change_log` |
| 空输入/坏 JSON/坏编码 | 写合法 result.json（`insufficient_evidence`/`input_error`），不崩溃 `[脚本]` |

## G. 收口前最后三查 `[脚本 check]`

1. result.json 能被 `json.load` 读取；
2. 每个 `evidence_id`/`source_id`/`term_id` 交叉引用都解析；
3. uncertainty 覆盖全部 `[待确认]/[缺失]/[冲突待确认]/[无法解析]/[待核]` 标记。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help         # 退出码 0
python3 -B scripts/selftest.py            # 退出码 0（正常/空输入/坏JSON/缺输入四种场景）
```

空目录、坏 JSON、缺输入三种情况均验证：写合法 result.json、不抛异常、状态诚实。
