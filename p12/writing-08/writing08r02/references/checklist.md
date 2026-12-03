# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过时按右侧动作处置。脚本自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 对应节 | 关键抓手 |
|-|-:|-|-|
| 任务与结果 R01–R04 | 40 | A/B/C/D | 七产物齐备；术语可回查；概念可修订；逐条溯源 locator+quote |
| 质量与效率增益 R05–R07 | 25 | B/C/E | 同材料下术语正确性提升、返工下降；对照须同输入/模型/工具/预算 |
| 能力与方法 R08–R10 | 15 | B/C/E | 术语↔证据↔来源三向对齐、归并留痕、待补证分流、早落盘 |
| 使用与运行 R11–R13 | 10 | F/G/H | 空输入/坏 JSON/缺文件不崩；缺证标 limitations 不编造 |
| 交付与复用 R14–R16 | 10 | 全部 + conventions.md | SKILL.md、schema、清单、脚本、示例、适用范围齐全可复用 |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且可被 `json.load` 读取 `[脚本 check]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含 output_contract 全部字段（默认 terms/pending/sources/evidence/changes/run_log/summary），未知键不改名不删除 `[脚本 init]`
- [ ] 含 `status` / `source_map` / `uncertainty` / `pending_human` / `change_log`
- [ ] 七个产物文件均存在且为合法 JSON / 非空 Markdown `[脚本 check]`
- [ ] `status` 诚实：有缺项用 `partial`，不得虚标 `complete`；无材料用 `insufficient_evidence`

## B. 事实正确（写对）

- [ ] 每条术语含 `term_id`/`zh`/`en`/`definition`/`usage_boundary`/`aliases`/`evidence_ids`/`status`
- [ ] 定义、使用边界来自证据短引文，不是仅凭关键词出现就下定义
- [ ] 中文与英文是同一概念对应，疑似不对应标 `concept_mismatch` 进 pending
- [ ] 数值/单位/样本量/图注类术语的量化内容与材料一致，无裸数字无凭常识补写
- [ ] 归并重复词形有 `before`/`after` 与依据，不静默删条目

## C. 溯源对应（引得对）

- [ ] 每条术语 `evidence_ids` 非空且都能解析到 evidence.json `[脚本 evidence]`
- [ ] 每条 evidence 有 `source_id`（可解析）+ `locator` + 逐字 `quote`，quote 来自材料原文字串 `[脚本 evidence]`
- [ ] 每条 evidence 的 `source_id` 能解析到 sources.json；source 状态与 `read/unread/missing/access_failed` 一致 `[脚本 evidence]`
- [ ] DOI/卷期/页缺失写 `unknown`，不杜撰；取不到全文只依给定元数据引用
- [ ] 无悬空 `term_id`/`evidence_id`/`source_id`，孤立证据已清理或说明 `[脚本 evidence]`

## D. 完整（全得起来）

- [ ] 术语表、待补证表（可为空）、来源表、证据表、变更记录、运行日志、摘要七件齐备
- [ ] 待补证表逐项给出 reason（missing/unread/access_failed/concept_mismatch/insufficient_evidence/conflict/unverified）与下一步
- [ ] changes.json 记录合并去向与 before/after 值；保留原始版本与稳定 ID
- [ ] summary.md 说明范围、完成度、未完成部分与 limitations
- [ ] run-log.json 记录公开输入、修改记录、执行条件、实际工具

## E. 可编辑与可复用（改得动）

- [ ] 产物为 JSON + Markdown，可直接被脚本/人继续修改并逐条复核
- [ ] 术语稳定 ID 跨版本不变，便于增量维护
- [ ] 既有词库/来源注明版本、来源、使用方式，区分已有、补证、新增
- [ ] 声称增益时有同输入/模型/工具/预算的基础 Agent 对照；无对照不声称增益

## F. 降级策略（缺数据/缺软件）

规则：**缺什么标什么，绝不编造。** 无法产出部分写 `partial`，在 `uncertainty`/`change_log`/`degradations` 说明。

| 情况 | 处置 |
|-|-|
| PDF 解析缺失/失败 | 用 pdftotext/渲染/OCR；失败标 `[无法解析]`，不凭文件名或领域标签补内容 |
| 来源未提供 | sources 中 `status=missing`，相关术语进 pending，reason=missing |
| 已有未读取 | `status=unread`，进 pending，reason=unread，说明剩余预算 |
| 访问失败 | `status=access_failed`，进 pending，reason=access_failed，不杜撰引文 |
| 概念不对应 | `status=concept_mismatch`，进 pending，reason=concept_mismatch |
| 材料间冲突 | 并列各方 + 来源，标 `[冲突待确认]`；取舍显式声明依据 |
| 未取得全文 | 只用给定元数据引用，pending_human 说明全文缺失对结论的影响 |
| 归并依据不足 | 暂不归并，两方并列并标 `[待确认]` |
| 材料超长 | 按可用部分产出 partial，说明未处理部分及原因 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，失败原因写入 `errors` |

## G. 收口前最后三查 `[脚本 check]`

1. result.json 能被 `json.load` 正常读取；
2. source_map 每条 term_id/evidence_id/source_id 都能在产物中找到；
3. uncertainty 覆盖全部 `[待确认]`/`[缺失]`/`[冲突待确认]`/`[无法解析]`/`[待核]` 标记。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/selftest.py           # 退出码 0（最小夹具全流程）
```

空目录、坏 JSON、缺输入三种情况均需验证：写合法 result.json、不抛异常、状态诚实。
